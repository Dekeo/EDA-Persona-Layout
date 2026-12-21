"""Deterministic comparisons of revision evidence, in millimetres and CCW degrees."""

from collections import defaultdict
from dataclasses import replace
from math import hypot, isfinite
from pathlib import Path
from typing import Literal

from .copper_diff import compare_copper
from .models import CircuitDesign
from .revision_inputs import RevisionInputs, index_parts, read_revision_files
from .revision_meta import STRUCTURE_GROUPS, RevisionError, StrictModel, assembly_status

Endpoint = tuple[str, str, str]
GEOMETRY_VERSION = 6


class RevisionDiffReport(StrictModel):
    schema_version: Literal[1] = 1
    base_rev: int
    target_rev: int
    base_hash: str
    target_hash: str
    base_source: Literal["snapshot", "eprj3_readback"]
    target_source: Literal["snapshot", "eprj3_readback"]
    added: list[str]
    removed: list[str]
    endpoints_added: list[Endpoint]
    endpoints_removed: list[Endpoint]
    moved_count: int
    edge_changes: list[dict[str, str]]
    missing_inputs: list[str]
    integrity_warnings: list[str]
    recommended_rechecks: list[dict[str, str]]
    summary_counts: dict[str, int]
    components: dict
    electrical: dict
    layout: dict
    structure: dict
    routing: dict


def load_revision_inputs(session_dir: Path, rev: int, *, direct: bool = False) -> RevisionInputs:
    return read_revision_files(session_dir, rev, direct=direct).load()


def _changes(old, new):
    return {
        key: {"old": old.get(key), "new": new.get(key)}
        for key in sorted(old.keys() | new.keys())
        if old.get(key) != new.get(key)
    }


def _details(part, design):
    number = (part.lcsc_part or "").strip()
    return {
        "ref": part.designator,
        "lcsc_part": number or None,
        "lcsc_status": "present" if number else "missing",
        "value": part.value,
        "package": part.package,
        "role": part.role,
        "name": part.name,
        "assembly": assembly_status(part, design.metadata),
    }


def _endpoints(design: CircuitDesign) -> set[Endpoint]:
    return {(net.net_name, ref, pin) for net in design.nets for ref, pin in net.nodes}


def _components(old, new, before, after):
    added, removed = sorted(new.keys() - old.keys()), sorted(old.keys() - new.keys())
    modified = []
    for ref in sorted(old.keys() & new.keys()):
        if changes := _changes(old[ref], new[ref]):
            modified.append({"ref": ref, "changes": changes})

    def signature(part, endpoints):
        return {(net, pin) for net, ref, pin in endpoints if ref == part["ref"]}

    hints = []
    if len(removed) == len(added) == 1:
        a, b = old[removed[0]], new[added[0]]
        pins = signature(a, before)
        if (
            (a["package"], a["value"]) == (b["package"], b["value"])
            and pins
            and pins == signature(b, after)
        ):
            hints.append({"from": removed[0], "to": added[0]})

    def details(ref, parts, endpoints):
        return {
            **parts[ref],
            "pins": [
                {"number": pin, "net": net} for net, pin in sorted(signature(parts[ref], endpoints))
            ],
        }

    return {
        "added": added,
        "removed": removed,
        "modified": modified,
        "added_details": [details(ref, new, after) for ref in added],
        "removed_details": [details(ref, old, before) for ref in removed],
        "possible_renames": hints,
        "lcsc_missing": {
            side: sorted(r for r, part in parts.items() if part["lcsc_status"] == "missing")
            for side, parts in (("base", old), ("target", new))
        },
    }


def _electrical(base, target, before, after):
    def nets(design):
        return {n.net_name: frozenset(n.nodes) for n in design.nets}

    old, new = nets(base), nets(target)
    hints = {}
    for name in sorted(old.keys() - new.keys()):
        matches = [n for n in new.keys() - old.keys() if old[name] and old[name] == new[n]]
        if len(matches) == 1:
            hints[name] = matches[0]
    return {
        "base_net_count": len(base.nets),
        "target_net_count": len(target.nets),
        "base_endpoint_count": len(before),
        "target_endpoint_count": len(after),
        "endpoints_added": sorted(after - before),
        "endpoints_removed": sorted(before - after),
        "net_rename_hints": hints,
    }


def _pose(part, origin):
    return {
        "x_mm": round(part.pcb_pos.x - origin.x, 12),
        "y_mm": round(part.pcb_pos.y - origin.y, 12),
        "rotation_deg": part.pcb_rotation % 360,
        "layer": part.layer,
        "edge_preference": part.edge_preference,
    }


def _layout(base, target, old, new, pos_tol_mm, angle_tol_deg):
    first, second = base.design.board, target.design.board
    dx = round(second.origin.x - first.origin.x, 12)
    dy = round(second.origin.y - first.origin.y, 12)
    shift = {"dx_mm": dx, "dy_mm": dy} if hypot(dx, dy) > pos_tol_mm else None
    moved, flips, edges, preferences = [], [], [], []

    # An unconstrained connector ("any") can still have a documented, physical side.
    def sides(version):
        return (
            {s.designator: s.edge for s in version.enclosure.side_cutouts}
            if version.enclosure
            else {}
        )

    left, right = sides(base), sides(target)
    for ref in sorted(old.keys() & new.keys()):
        a, b = _pose(old[ref], first.origin), _pose(new[ref], second.origin)
        start, end = a["edge_preference"], b["edge_preference"]
        if start != end:
            preferences.append({"ref": ref, "from": start, "to": end})
        if start != end or (ref in left and ref in right):
            start = left.get(ref, start) if start == "any" else start
            end = right.get(ref, end) if end == "any" else end
            if start != end:
                edges.append({"ref": ref, "from": start, "to": end})
        layer_changed = a["layer"] != b["layer"]
        if layer_changed:
            flips.append({"ref": ref, "from": a["layer"], "to": b["layer"]})
        x = round(b["x_mm"] - a["x_mm"], 12)
        y = round(b["y_mm"] - a["y_mm"], 12)
        distance = round(hypot(x, y), 12)
        rotation = round(abs((a["rotation_deg"] - b["rotation_deg"] + 180) % 360 - 180), 12)
        if distance > pos_tol_mm or rotation > angle_tol_deg or layer_changed:
            moved.append(
                {
                    "ref": ref,
                    "dx_mm": x,
                    "dy_mm": y,
                    "dist_mm": distance,
                    "d_rot_deg": rotation,
                    "layer_changed": layer_changed,
                    "old": a,
                    "new": b,
                    "needs_confirmation": True,
                }
            )
    return {
        "base_board": first.model_dump(),
        "target_board": second.model_dump(),
        "delta_width_mm": round(second.width_mm - first.width_mm, 12),
        "delta_height_mm": round(second.height_mm - first.height_mm, 12),
        "origin_shift": shift,
        "moved_count": len(moved),
        "moved": moved,
        "layer_flips": flips,
        "edge_preference_changes": preferences,
        "edge_changes": edges,
    }


def _structure(base, target):
    if base.include_enclosure is False and target.include_enclosure is False:
        status = "not_applicable"
    elif False in (base.include_enclosure, target.include_enclosure):
        status = "mode_changed"
    elif base.enclosure is None or target.enclosure is None:
        status = "missing_input"
    else:
        status = "compared"

    def records(version, group):
        result = {}
        for item in getattr(version.enclosure, group):
            key = (item.designator, getattr(item, "kind", group))
            if key in result:
                raise RevisionError(
                    "duplicate_structure", f"v{version.rev} 重复结构项 {group} {key}"
                )
            result[key] = item.model_dump()
        return result

    result = {"status": status}
    for group in STRUCTURE_GROUPS:
        changes = result[group] = {"added": [], "removed": [], "modified": []}
        if status != "compared":
            continue
        old, new = records(base, group), records(target, group)
        changes["added"] = [new[k] for k in sorted(new.keys() - old.keys())]
        changes["removed"] = [old[k] for k in sorted(old.keys() - new.keys())]
        for key in sorted(old.keys() & new.keys()):
            if fields := _changes(old[key], new[key]):
                changes["modified"].append(
                    {
                        "designator": key[0],
                        "kind": key[1],
                        "old": old[key],
                        "new": new[key],
                        "changes": fields,
                    }
                )
    return result


def _routing_summary(version):
    routing = version.design.metadata.get("routing")
    sources = [routing, version.delivery.get("routing"), version.delivery]
    if version.saved_copper is not None:
        sources = [version.saved_copper]
    result, pairs = {}, None
    for name, alt in (
        ("track_segments", "tracks"),
        ("via_count", "vias"),
        ("unrouted_pairs", "unrouted_pairs"),
    ):
        result[name] = None
        for source in sources:
            if not isinstance(source, dict):
                continue
            value = source.get(name, source.get(alt))
            if isinstance(value, list):
                if name == "unrouted_pairs" and all(
                    isinstance(p, (list, tuple)) and all(isinstance(s, str) for s in p)
                    for p in value
                ):
                    pairs = {tuple(p) for p in value}
                value = len(value)
            if type(value) is int and value >= 0:
                result[name] = value
                break
    return result, pairs


def _routing(base, target):
    old, before = _routing_summary(base)
    new, after = _routing_summary(target)
    known = before is not None and after is not None
    delta = {
        k: new[k] - old[k] if new[k] is not None and old[k] is not None else None
        for k in sorted(old)
    }
    versions = (base, target)
    # A historical snapshot can provide counts, but never proves that copper
    # survived on disk. In particular, the index and the PCB can both vanish.
    geometry = compare_copper(
        *(v.saved_copper for v in versions),
        origins=[(v.design.board.origin.x, v.design.board.origin.y) for v in versions],
        expected=[{n.net_name for n in v.design.nets if len(n.nodes) > 1} for v in versions],
    )
    disk = all(v.saved_copper is not None for v in versions)
    return {
        **geometry,
        "geometry_version": GEOMETRY_VERSION,
        "geometry_source": "pcb" if disk else "includes_snapshot",
        "connectivity_failed": any(
            (v.saved_copper or {}).get("connectivity_failed") for v in versions
        ),
        "continuity_issues": {
            label: (v.saved_copper or {}).get("continuity_issues", [])
            for label, v in zip(("base", "target"), versions, strict=True)
        },
        "base": old,
        "target": new,
        "delta": delta,
        "unrouted_pairs_added": sorted(after - before) if known else None,
        "unrouted_pairs_removed": sorted(before - after) if known else None,
        "copper_equivalence_verified": disk and geometry["changed_nets"] == [],
    }


def _rechecks(components, electrical, layout, structure, routing):
    checks = defaultdict(list)

    def recommend(reason, *names):
        for name in names:
            checks[name].append(reason)

    if components["added"] or components["removed"] or components["modified"]:
        recommend(
            "器件清单或属性变化", "bom_cost", "schematic_review", "pcb_layout_drc", "gerber_pnp"
        )
    if electrical["endpoints_added"] or electrical["endpoints_removed"]:
        recommend("网络端点变化", "netlist_erc", "schematic_review", "pcb_layout_drc", "gerber_pnp")
    if layout["moved_count"] or layout["edge_changes"] or layout["edge_preference_changes"]:
        recommend("器件位姿或板边变化", "pcb_layout_drc", "gerber_pnp")
    if layout["delta_width_mm"] or layout["delta_height_mm"] or layout["origin_shift"]:
        recommend("板框或原点变化", "pcb_layout_drc", "gerber_pnp")
        if structure["status"] != "not_applicable":
            recommend("板框或原点变化", "enclosure_cutouts")
    if structure["status"] in {"missing_input", "mode_changed"}:
        recommend("外壳清单缺失或装配模式变化", "enclosure_cutouts")
    elif any(any(structure[group].values()) for group in STRUCTURE_GROUPS):
        recommend("外壳开孔或孔柱变化", "enclosure_cutouts")
    if (
        routing["changed_nets"]
        or any(routing["delta"].values())
        or routing["unrouted_pairs_added"]
        or routing["unrouted_pairs_removed"]
    ):
        recommend("走线几何或统计变化", "pcb_layout_drc", "gerber_pnp")
    if routing["connectivity_failed"]:
        recommend("走线中心线未连接全部焊盘或存在孤立铜线，请核对实际搭接", "pcb_layout_drc")
    return [{"check": name, "reason": "，".join(checks[name])} for name in sorted(checks)]


def _actual_geometry(version):
    pcb = version.saved_pcb
    if pcb is None or version.source != "snapshot":
        return version
    original = index_parts(version.design, version.rev)
    items = []
    for part in pcb.components:
        previous = original.get(part.designator)
        # BOM and other snapshot-only fields still come from the snapshot.
        items.append(
            previous.model_copy(
                update={k: getattr(part, k) for k in ("pcb_pos", "pcb_rotation", "layer")}
            )
            if previous
            else part
        )
    design = version.design.model_copy(
        update={"components": items, "board": pcb.board, "nets": pcb.nets}
    )
    return replace(version, design=design)


def compare_revisions(
    base: RevisionInputs,
    target: RevisionInputs,
    *,
    pos_tol_mm: float = 0.001,
    angle_tol_deg: float = 0.001,
) -> RevisionDiffReport:
    if not all(isfinite(v) and v >= 0 for v in (pos_tol_mm, angle_tol_deg)):
        raise RevisionError("invalid_tolerance", "容差必须是非负有限值")
    missing = sorted(set(base.missing_inputs + target.missing_inputs))
    if base.design is None or target.design is None:
        raise RevisionError("missing_inputs", "缺少可比较的工程输入 " + ", ".join(missing))
    base, target = _actual_geometry(base), _actual_geometry(target)
    old = index_parts(base.design, base.rev)
    new = index_parts(target.design, target.rev)
    before, after = _endpoints(base.design), _endpoints(target.design)
    components = _components(
        {r: _details(c, base.design) for r, c in old.items()},
        {r: _details(c, target.design) for r, c in new.items()},
        before,
        after,
    )
    electrical = _electrical(base.design, target.design, before, after)
    layout = _layout(base, target, old, new, pos_tol_mm, angle_tol_deg)
    structure = _structure(base, target)
    routing = _routing(base, target)
    affected = {m["ref"] for m in layout["moved"]} | set(
        components["added"] + components["removed"]
    )
    connected = defaultdict(set)
    for version in (base, target):
        for net in version.design.nets:
            connected[net.net_name].update(ref for ref, _ in net.nodes)
    if routing["changed_nets"] is not None:
        direct, other = [], []
        for name, change in routing["changes"].items():
            change["refs"] = sorted(connected[name])
            change["affected_refs"] = sorted(affected & connected[name])
            (direct if change["affected_refs"] else other).append(name)
        routing.update(direct_nets=direct, other_nets=other)
    counts = {
        **{k: len(components[k]) for k in ("added", "removed", "modified")},
        **{k: len(electrical[k]) for k in ("endpoints_added", "endpoints_removed")},
        **{k: len(layout[k]) for k in ("edge_changes", "edge_preference_changes", "layer_flips")},
        "moved_count": layout["moved_count"],
        **{
            f"{group}_{k}": len(items)
            for group in STRUCTURE_GROUPS
            for k, items in structure[group].items()
        },
    }
    return RevisionDiffReport(
        base_rev=base.rev,
        target_rev=target.rev,
        base_hash=base.input_hash,
        target_hash=target.input_hash,
        base_source=base.source,
        target_source=target.source,
        added=components["added"],
        removed=components["removed"],
        endpoints_added=electrical["endpoints_added"],
        endpoints_removed=electrical["endpoints_removed"],
        moved_count=layout["moved_count"],
        edge_changes=layout["edge_changes"],
        missing_inputs=missing,
        integrity_warnings=sorted(set(base.integrity_warnings + target.integrity_warnings)),
        recommended_rechecks=_rechecks(components, electrical, layout, structure, routing),
        summary_counts=dict(sorted(counts.items())),
        components=components,
        electrical=electrical,
        layout=layout,
        structure=structure,
        routing=routing,
    )
