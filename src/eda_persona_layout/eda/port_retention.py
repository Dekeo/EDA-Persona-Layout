"""Verify the editable surface of a 6+4 test exchange against raw records.

A coordinate/endpoint check alone cannot detect a lost tombstone, edited label,
or re-created record that happened to have the same electrical geometry.
"""

from collections import Counter
from copy import deepcopy
from itertools import zip_longest
from math import isclose

from ..core.copper_diff import compare_copper
from ..core.revision_meta import digest
from .eprj3 import EXT, Eprj3IO, _is_routing
from .eprj3_stream import Eprj3FormatError, compact
from .port_exchange import MPN, instance
from .record_defaults import complete_record

_COPPER_KEYS = {
    "LINE": {
        "groupId",
        "locked",
        "zIndex",
        "layerId",
        "netName",
        "startX",
        "startY",
        "endX",
        "endY",
        "width",
    },
    "VIA": {
        "groupId",
        "locked",
        "netName",
        "ruleName",
        "centerX",
        "centerY",
        "holeDiameter",
        "viaDiameter",
        "viaType",
        "topSolderExpansion",
        "bottomSolderExpansion",
    },
}


def _key(rec):
    return rec.header["type"], str(rec.header.get("id", ""))


_GEOMETRY_KEYS = {
    "tracks": {"net", "layer", "start", "end", "width"},
    "vias": {"net", "center", "drill", "diameter"},
}


def _checked_routing(design, route):
    if not isinstance(route, dict):
        raise Eprj3FormatError("工程索引缺少走线及过孔记录")
    if route.get("unrouted_pairs") != []:
        raise ValueError("工程索引未布通清单缺失或非空")
    observed = Eprj3IO.read_copper(design)
    nets = {row["net"] for row in observed["tracks"]}
    names = route.get("routed_nets")
    if (
        not isinstance(names, list)
        or not all(isinstance(v, str) for v in names)
        or Counter(names) != Counter(sorted(nets))
        or nets != {n.net_name for n in design.nets}
    ):
        raise ValueError("工程索引的网络统计与实际 PCB 铜线或网表不符")
    changes = compare_copper(route, observed)["changed_nets"]
    if changes != []:
        raise ValueError("工程索引走线或过孔与 PCB 不一致 " + "、".join(changes or ()))
    return {"nets": len(nets), "tracks": len(observed["tracks"]), "vias": len(observed["vias"])}


def _check_label(design, ref, settings):
    source = design._eprj3_source
    attrs = instance(source.main("PCB"), ref)[3]
    tags = [r for r in attrs if r.get("key") == "Designator"]
    labels = [
        label
        for label in settings.get("silkscreen", [])
        if label.get("kind") == "designator" and label.get("ref") == ref
    ]
    if len(labels) != 1 or len(tags) != 1:
        raise ValueError(f"{ref} 索引标注与 PCB 位号未能唯一对应")
    label, tag = labels[0], tags[0]
    if (
        label.get("text") != tag["value"]
        or tag.get("valueVisible") is not True
        or tag.get("layerId") != 3
        or any(
            type(label.get(k)) not in (int, float)
            or type(tag.get(field)) not in (int, float)
            or label[k] != tag[field]
            for k, field in (("x", "x"), ("y", "y"), ("size", "fontSize"), ("angle", "angle"))
        )
    ):
        raise ValueError(f"{ref} 索引标注与 PCB 位号的位置或样式不符")
    return label


def check_source_index(design, ref):
    """Reject contradictory summary evidence before offering the copy action."""
    settings = design._eprj3_source.index["metadata"][EXT]["metadata"]
    _check_label(design, ref, settings)
    return _checked_routing(design, settings.get("routing"))


def routing_view(design):
    """The router consumes physical fields only. The source remains untouched."""
    route = dict(design.metadata["routing"])
    for key, fields in _GEOMETRY_KEYS.items():
        route[key] = [{k: row[k] for k in fields} for row in route[key]]
    return design.model_copy(update={"metadata": {**design.metadata, "routing": route}})


def _transfer_extensions(previous, route):
    # Do not associate per-primitive extensions by list position, nearest
    # point or net. Require a unique match of all original geometric fields.
    for key, fields in _GEOMETRY_KEYS.items():
        old = previous[key]
        annotated = [r for r in old if r.keys() - fields]
        if not annotated:
            continue

        def fingerprint(row, keys=fields):
            return digest({k: row[k] for k in keys})

        counts = Counter(map(fingerprint, old))
        positions = {}
        for index, row in enumerate(route[key]):
            positions.setdefault(fingerprint(row), []).append(index)
        for row in annotated:
            ident = fingerprint(row)
            found = positions.get(ident, [])
            if counts[ident] != 1 or len(found) != 1:
                raise ValueError(f"{row['net']} 的 {key} 含未知属性，不能拆除或重配")
            route[key][found[0]] = deepcopy(row)


def keep_route_metadata(original, trial, changed):
    """Preflight index and file properties before making a writable plan."""
    from .board_copy import _edit_copper
    from .eprj3_stream import _Editor

    source = original._eprj3_source
    previous = source.index["metadata"][EXT]["metadata"]["routing"]
    route = trial.metadata["routing"]
    _transfer_extensions(previous, route)
    trial.metadata["routing"] = {**previous, **route}
    if changed:
        block = source.main("PCB")
        projected = deepcopy(block)
        _edit_copper(_Editor(projected), route, set(changed))
        # The writer removes only obsolete records. Unchanged copper on a
        # changed net must not be rejected for carrying an opaque property.
        for _ in _retained(block, projected, None, changed):
            pass


def _index(design, ref, known_fields, *, expected=None):
    value = deepcopy(design._eprj3_source.index)
    settings = value["metadata"][EXT]["metadata"]
    route = settings.get("routing")
    counts = _checked_routing(design, route)
    # Exempt only values with independent evidence, never entire subtrees.
    for key, fields in _GEOMETRY_KEYS.items():
        route[key] = sorted(digest(r) for r in route[key] if r.keys() - fields)
    del route["routed_nets"]
    label = _check_label(design, ref, settings)
    counts["designator_mil"] = [label.pop("x"), label.pop("y")]
    profile = settings.get("enclosure_profile")
    if not isinstance(profile, dict):
        raise Eprj3FormatError("工程索引缺少原壳规格")
    for key in sorted(known_fields):
        if expected is not None and (
            key not in profile or digest(profile[key]) != digest(expected[key])
        ):
            raise ValueError(f"工程索引原壳参数与冻结原板、开孔或限高不一致 · {key}")
        profile.pop(key, None)
    return value, counts


def _new_model_attribute(block, rec):
    row = rec.body
    expected = {k: row[k] for k in ("key", "parentId", "value", "valueVisible")}
    complete_record(block.doc_type, "ATTR", expected)
    if (
        digest(expected) != digest(row)
        or set(rec.header) != {"type", "ticket", "id"}
        or not isinstance(rec.header["id"], str)
        or not rec.header["id"]
        or type(rec.header["ticket"]) is not int
    ):
        raise ValueError(f"{block.doc_type} 新型号属性带有未授权内容或显示样式")


def _retained(block, opposite, uid, allowed, attrs=None):
    # Changed routes can delete or append records. Any common ID
    # still belongs to the exact same record in the same order.
    ids = {_key(r) for r in opposite.records}
    for r in block.records:
        kind, rid = _key(r)
        row = r.body
        if row is not None and not r.is_tombstone and (kind, rid) not in ids:
            if (
                block.doc_type == "PCB"
                and _is_routing(kind, rid, row)
                and row.get("netName") in allowed
                and not row.get("locked")
            ):
                if row.keys() - _COPPER_KEYS.get(kind, set()) or r.header.keys() - {
                    "type",
                    "ticket",
                    "id",
                }:
                    raise ValueError(f"{row['netName']} 的 {kind} {rid} 有未核定属性，拒绝替换")
                continue
            if (
                attrs is not None
                and kind == "ATTR"
                and row.get("parentId") == uid
                and row.get("key") in ("Value", MPN)
                and row["key"] not in attrs
                and row.get("valueVisible") is False
            ):
                _new_model_attribute(block, r)
                continue
        yield r


def check_retained(original, actual, ref, allowed, expected_enclosure):
    """Only changes to the named part, its labels and authorized copper are legal."""
    a, b = (d._eprj3_source for d in (original, actual))
    previous, before_counts = _index(original, ref, expected_enclosure.keys())
    saved, after_counts = _index(
        actual, ref, expected_enclosure.keys(), expected=expected_enclosure
    )
    if digest(previous) != digest(saved):
        raise ValueError("工程索引出现未授权的属性改动")
    evidence = {}
    for section in ("SCH_PAGE", "PCB"):
        old, new = a.main(section), b.main(section)
        uid, origin, attrs, _ = instance(old, ref)
        other, target, _, _ = instance(new, ref)
        if uid != other:
            raise ValueError(f"{ref} 在 {section} 中的实体 ID 发生变化")
        deltas = {k: target[k] - origin[k] for k in ("x", "y")}
        if section == "SCH_PAGE" and any(deltas.values()):
            raise ValueError(f"{ref} 的原理图位置发生变化")
        kept = 0
        tombstones = 0
        labels = 0

        for left, right in zip_longest(
            _retained(old, new, uid, allowed), _retained(new, old, uid, allowed, attrs)
        ):
            if not left or not right or compact(left.header) != compact(right.header):
                record = left or right
                raise ValueError(f"{section} 记录丢失、错序或新增 · {' '.join(_key(record))}")
            if left.is_tombstone == right.is_tombstone and compact(left.body) == compact(
                right.body
            ):
                kept += 1
                tombstones += int(left.is_tombstone)
                continue
            kind, rid = _key(left)
            x = deepcopy(left.body)
            y = right.body
            if x is None or y is None or left.is_tombstone != right.is_tombstone:
                raise ValueError(f"{section} 墓碑记录发生变化 · {rid}")
            if kind == "COMPONENT" and rid == uid:
                for key in ("Value", MPN):
                    if key in x.get("attrs", {}):
                        x["attrs"][key] = y.get("attrs", {}).get(key)
                if section == "PCB":
                    x["x"], x["y"] = target["x"], target["y"]
                    x["metadata"][EXT]["height_mm"] = actual.get_component(ref).height_mm
            elif kind == "ATTR" and x.get("parentId") == uid:
                if x.get("key") in ("Value", MPN):
                    x["value"] = y.get("value")
                if section == "PCB" and x.get("x") is not None and x.get("y") is not None:
                    for axis, delta in deltas.items():
                        if not isclose(x[axis] + delta, y[axis], rel_tol=0, abs_tol=1e-7):
                            raise ValueError(f"{ref} 标注 {rid} 未随封装平移")
                        x[axis] = y[axis]
                    # Earlier copies added a zero rotation to a numeric label
                    # angle (0 became 0.0). Booleans are not angles.
                    if (
                        type(x.get("angle")) in (int, float)
                        and type(y.get("angle")) in (int, float)
                        and x["angle"] == y["angle"]
                    ):
                        x["angle"] = y["angle"]
                labels += 1
            if compact(x) != compact(y):
                net = x.get("netName") or ""
                raise ValueError(f"{section} 记录越界修改 · {kind} {rid} {net}".strip())
        evidence[section] = {
            "retained": kept,
            "tombstones": tombstones,
            "updated_attributes": labels,
            "before": len(old.records),
            "after": len(new.records),
        }
    evidence["PCB"]["index"] = {
        "before": before_counts,
        "after": after_counts,
        "enclosure_sha256": digest(expected_enclosure),
    }
    return evidence
