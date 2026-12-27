"""Revisions of existing, verified, two-layer folder projects.

The original codec remains responsible for creating a new project. Here the
schematic is a byte copy except for an explicit, linked same-land exchange.
Attachments remain byte copies. There is no in-place destination.
"""

import json
from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from ..core.copper_diff import compare_copper
from ..core.units import oriented_offset
from .board_shape import mechanical_pads
from .component_dimensions import KEY as MEASUREMENTS
from .eprj3 import (
    EXT,
    Eprj3IO,
    _is_routing,
    _name,
    _parts,
    _paths,
    _pcb_routing,
    _routing_records,
    _update_components,
    _write_silk,
    install_new_directory,
    publish_files,
    record_written_files,
)
from .eprj3_stream import _Editor, serialize_document_blocks
from .port_exchange import Exchange
from .saved_pads import Footprints


def file_locks(design):
    source = getattr(design, "_eprj3_source", None)
    if source is None:
        return set(), set()
    block = source.main("PCB")
    refs = {
        attrs["Designator"]
        for _, body, attrs in _parts(block)
        if body.get("locked") and attrs.get("Designator")
    }
    nets = {b["netName"] for _, b in _pcb_routing(block) if b.get("locked") and b.get("netName")}
    return refs, nets


def copper_records(before, after, unchanged):
    """Compare live PCB records, independently of the geometry matcher."""

    def indexed(design):
        by_net = defaultdict(dict)
        for r in design._eprj3_source.main("PCB").records:
            kind, uid = r.header["type"], str(r.header.get("id", ""))
            if r.body and not r.is_tombstone and _is_routing(kind, uid, r.body):
                by_net[r.body["netName"]][kind, uid] = r
        return by_net

    original, saved = indexed(before), indexed(after)
    result = {}
    for name in sorted(original.keys() | saved.keys()):
        a, b = original[name], saved[name]
        same = [key for key in a if a[key] == b.get(key)]
        kept = set(same)
        in_order = same == [key for key in b if key in kept]
        if name in unchanged and (len(same) != len(a) or len(same) != len(b) or not in_order):
            raise ValueError(f"{name} 几何未变，原铜线 ID、顺序或属性发生变化")
        result[name] = {
            "before": len(a),
            "after": len(b),
            "intact": len(same),
            "in_order": in_order,
        }
    return result


def _check_inputs(original, new):
    Eprj3IO.verify_offline_routing(original, geometry_only=True)
    if (
        original.project_name != new.project_name
        or original.board != new.board
        or original.nets != new.nets
    ):
        raise ValueError("副本不允许修改板框、工程标识或网表")
    fields = {"pcb_pos", "pcb_rotation", "layer"}
    previous = {c.designator: c for c in original.components}
    if previous.keys() != {c.designator for c in new.components} or len(previous) != len(
        new.components
    ):
        raise ValueError("副本不允许新增或删除器件")
    locked, fixed = file_locks(original)
    for part in new.components:
        prior = previous[part.designator]
        if prior.model_dump(exclude=fields) != part.model_dump(exclude=fields):
            raise ValueError(f"{part.designator} 器件或引脚属性发生变化")
        if (part.designator in locked or part.role == "mounting_hole") and prior != part:
            raise ValueError(f"{part.designator} 工程锁定项不能移动")
    diff = compare_copper(Eprj3IO.read_copper(original), new.metadata["routing"])
    if diff["status"] != "compared":
        raise ValueError("源 PCB 缺少可核对的线段或过孔")
    changed = set(diff["changed_nets"])
    if unsafe := fixed & changed:
        raise ValueError("工程锁定走线不能修改 " + "、".join(sorted(unsafe)))
    return changed


def _move_native_labels(pcb, previous):
    origins = {uid: body for uid, body, _ in _parts(previous)}
    moved = {uid: body for uid, body, _ in _parts(pcb.block) if body != origins.get(uid)}
    for _, label in pcb.block.active("ATTR"):
        uid = label.get("parentId")
        if uid not in moved or label.get("x") is None or label.get("y") is None:
            continue
        a, b = origins[uid], moved[uid]
        if a["layerId"] != b["layerId"]:
            raise ValueError("原生标注切换板面需在编辑器中复核")
        angle = b.get("angle", 0) - a.get("angle", 0)
        dx, dy = oriented_offset(label["x"] - a["x"], label["y"] - a["y"], angle, "top")
        label.update(x=b["x"] + dx, y=b["y"] + dy)
        if angle and label.get("angle") is not None:
            label["angle"] = (label["angle"] + angle) % 360


def _edit_copper(pcb, route, changed):
    """Retain live record IDs, flags and order even within a changed net."""

    def key(kind, body):
        # The router converts mil → mm → mil. Absorb that arithmetic noise
        # only, far below the geometry report's tolerance of 1e-5 mm.
        def n(field):
            return round(body[field], 8)

        if kind == "VIA":
            values = tuple(n(k) for k in ("centerX", "centerY", "holeDiameter", "viaDiameter"))
        else:
            a, b = sorted(((n("startX"), n("startY")), (n("endX"), n("endY"))))
            values = body["layerId"], n("width"), a, b
        return kind, body["netName"], values

    pending = [pair for pair in _routing_records(route) if pair[1]["netName"] in changed]
    needed = defaultdict(deque)
    for i, (kind, body) in enumerate(pending):
        needed[key(kind, body)].append(i)
    matched = set()

    def obsolete(kind, uid, body):
        if not _is_routing(kind, uid, body) or body["netName"] not in changed:
            return False
        if choices := needed.get(key(kind, body)):
            matched.add(choices.popleft())
            return False
        return True

    pcb.remove(obsolete)
    for i, (kind, body) in enumerate(pending):
        if i not in matched:
            pcb.add(kind, body)


def write_board_copy(
    original, new, parent, *, written_hashes=None, exchange: Exchange | None = None
):
    """Stage the complete result and rename once. Existing targets are never reused."""
    source = original._eprj3_source
    root = Path(parent).resolve() / _name(original.project_name)
    if root.exists() or root.is_relative_to(source.root) or source.root.is_relative_to(root):
        raise ValueError("候选必须使用尚不存在的独立工程目录")
    changed = _check_inputs(original, new)
    if exchange:
        exchange.check_write(original, new)
        if any(
            c != original.get_component(c.designator)
            for c in new.components
            if c.designator != exchange.ref
        ):
            raise ValueError("换型副本中其他器件必须保持原位")
        related = {n.net_name for n in original.nets if any(r == exchange.ref for r, _ in n.nodes)}
        if changed - related:
            raise ValueError("换型不允许改动其他网络 " + "、".join(sorted(changed - related)))
        if exchange.permitted_nets is not None and changed - exchange.permitted_nets:
            raise ValueError(
                "换型将改动受保护网络 " + "、".join(sorted(changed - exchange.permitted_nets))
            )
    index = deepcopy(source.index)
    metadata = index.setdefault("metadata", {})
    native = metadata.get("nativeParts", {})
    blocks = deepcopy(source.docs["PCB"])
    pcb = _Editor(blocks[-1])
    refs = _update_components(
        pcb,
        new,
        original,
        True,
        native_holes={r for r, _ in mechanical_pads(pcb.block)},
        offsets=metadata.get("nativeCenterOffsetsMil", {}),
    )
    for part in new.components:
        if part.designator in native:
            native[part.designator].update(
                part.model_dump(include={"pcb_pos", "pcb_rotation", "layer"})
            )
    stored = metadata.setdefault(EXT, {}).setdefault("metadata", {})
    stored["enclosure_profile"] = new.metadata["enclosure_profile"]
    if MEASUREMENTS in original.metadata:
        stored[MEASUREMENTS] = deepcopy(original.metadata[MEASUREMENTS])
    route = new.metadata["routing"]
    moved = any(original.get_component(p.designator) != p for p in new.components)
    # Decide which records to keep by physical geometry, also for locally
    # generated boards that were edited and locked in a later editor session.
    if changed:
        _edit_copper(pcb, route, changed)
    if exchange:
        exchange.apply_position(pcb.block)
        # Only a designator attached to the moved instance follows its origin.
        # Do not regenerate free silkscreen, strings or unrelated attributes.
        _move_native_labels(pcb, source.main("PCB"))
        if moved or changed:
            stored["routing"] = route
            for _, attr in pcb.block.active("ATTR"):
                if attr.get("parentId") == refs[exchange.ref] and attr.get("key") == "Designator":
                    for label in stored.get("silkscreen", []):
                        if label.get("kind") == "designator" and label.get("ref") == exchange.ref:
                            label.update(x=attr.get("x"), y=attr.get("y"))
        exchange.apply(pcb)
    elif Eprj3IO.has_offline_routing(original):
        if moved or changed:
            _write_silk(
                pcb, refs, new.metadata["silkscreen"], original.metadata.get("silkscreen", [])
            )
            stored["routing"] = route
            stored["silkscreen"] = new.metadata["silkscreen"]
    else:
        # Incoming records may carry native style and rule properties. Keep the
        # full original stream for every net whose physical geometry survives.
        _move_native_labels(pcb, source.main("PCB"))
        if "routing" in stored and changed:
            stored["routing"] = route
        if "silkscreen" in stored and (moved or changed):
            stored["silkscreen"] = new.metadata["silkscreen"]
    if "routing_pads" in stored and moved:
        stored["routing_pads"] = [asdict(pad) for pad in Footprints.read(original)(new)]
    paths = _paths(original.schematic_title, original.sheet_title, original.pcb_title)
    files = {
        Path(root.name + ".eprj3"): json.dumps(
            index, ensure_ascii=False, indent=2, allow_nan=False
        ).encode("utf-8"),
    }
    if exchange:
        sheets = deepcopy(source.docs["SCH_PAGE"])
        exchange.apply(_Editor(sheets[-1]))
        files[paths["SCH_PAGE"]] = serialize_document_blocks(sheets).encode("utf-8")
    if moved or changed or exchange:
        files[paths["PCB"]] = serialize_document_blocks(blocks).encode("utf-8")
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root.parent) as temp:
        stage = Path(temp) / root.name

        def ignore(folder, names):
            here = Path(folder).relative_to(source.root)
            return {name for name in names if here / name in files}

        copytree(source.root, stage, ignore=ignore)
        publish_files(stage, files)
        if root.exists():
            raise ValueError("候选路径已被占用，拒绝覆盖")
        install_new_directory(stage, root)
    record_written_files(files, written_hashes)
    return root
