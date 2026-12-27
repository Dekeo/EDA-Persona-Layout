"""Candidate gates use the saved folder project and the frozen shell, not the solver state."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from io import BytesIO
from math import dist
from pathlib import Path

from ..core.revision_diff import compare_revisions
from ..core.revision_inputs import RevisionInputs
from ..core.revision_meta import digest, sha256
from ..eda.board_copy import copper_records
from ..eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from ..eda.eprj3 import Eprj3IO
from ..eda.eprj3_stream import Eprj3FormatError
from ..eda.saved_pads import Footprints
from ..eda.saved_sheet import verify_saved_sheet
from ..eda.svg_preview import render_enclosure_overlay_svg, render_pcb_svg, render_schematic_svg
from ..mechanical.assembly import check_assembly
from ..mechanical.port import Mouth
from ..persona.schematic_restyler import verify_netlist_equivalence
from ..placement.autorouter import verify_copper_paths
from ..placement.continuity import retained_contacts
from ..placement.copper_clearance import (
    displaced_vias,
    mounting_frame,
    nearby_copper,
    require_clearance,
)
from ..placement.local_revision import enforce_protected
from ..placement.metrics import evaluate_layout
from ..placement.wire_sizes import WireSizes, require_gauges
from .panel import panel_errors
from .store import StalePlan, project_files, project_hash, verify_readback, verify_saved_sources


def save(path, data):
    content = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    return _write(path, content)


def _write(path, content):
    path.write_bytes(content)
    return sha256(content)


_format_edition = ContextVar("boardfit_format_edition", default="auto")


@contextmanager
def format_edition(edition):
    """Scope CLI selection to one rehearsal. None keeps the replay entirely offline."""
    token = _format_edition.set(edition)
    try:
        yield
    finally:
        _format_edition.reset(token)


def official(project):
    edition = _format_edition.get()
    exe = None
    if edition is not None:
        exe = (
            discover_lceda_executable() if edition == "auto" else discover_lceda_executable(edition)
        )
        if edition == "international" and (not exe or Path(exe).stem.lower() != "easyeda-pro"):
            raise ValueError("国际版格式校验需要 easyeda-pro，请检查 EASYEDA_PRO_PATH。")
    files = sorted(p for p in Path(project).rglob("*") if p.suffix.lower() in (".esch2", ".epcb2"))

    def validate(path):
        row = {
            "file": path.relative_to(project).as_posix(),
            "sha256": sha256(path.read_bytes()),
            "status": "not_run",
            "errors": None,
        }
        if exe:
            result = LcedaCliBridge(exe, dry_run=False).validate_file_official(path)
            errors = result.format_summary.get("error")
            passed = result.ok and not result.dry_run and type(errors) is int and errors == 0
            row.update(status="passed" if passed else "failed", errors=errors)
        return row

    # Independent CLI invocations, no shared editor sessions or validation cache.
    # map preserves the stable path order even if the second stream finishes first.
    if exe and len(files) > 1:
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(validate, files))
    return [validate(path) for path in files]


def verify_saved_design(design, *, generated_kit=False):
    source = design._eprj3_source
    if source.errors:
        raise ValueError(" / ".join(source.errors))
    if source.warnings:
        raise ValueError("缺少可靠封装尺寸 " + " / ".join(source.warnings))
    if missing := sorted(
        c.designator for c in design.components if "height_mm" not in c.model_fields_set
    ):
        raise ValueError("缺少器件高度 " + "、".join(missing))
    # The copy writer preserves the full locked records, so record order,
    # reversed endpoints and editor flags need not equal the original index.
    Eprj3IO.verify_offline_routing(design, geometry_only=True)
    copper = Eprj3IO.read_copper(design)
    if not copper["tracks"] or design.metadata.get("routing", {}).get("unrouted_pairs"):
        raise ValueError("铜线缺失或存在未布通连接")
    nets = {net.net_name for net in design.nets}
    if any(t["net"] not in nets for t in [*copper["tracks"], *copper["vias"]]):
        raise ValueError("铜线或过孔缺少可核对的网络归属")
    if generated_kit:
        footprints = Footprints.read(design, require_bindings=True)
        footprints.check_generated_kit(design)
    else:
        footprints = Footprints.read(design)
    pads = footprints(design)
    verify_copper_paths(design, pads, copper)
    copper["clearance"] = require_clearance(
        design, pads, copper, corner_radius_mm=footprints.corner_radius_mm
    )
    copper["saved_pad_count"] = len(pads)
    copper["mounting_drills_mm"] = dict(footprints.holes)
    copper["unrouted_pairs"] = []
    copper["schematic"] = verify_saved_sheet(design)
    return copper


def verify_kit_readback(design):
    """Use saved copper, embedded sheet symbols and footprint records before publishing."""
    verify_saved_sources(design)
    copper = verify_saved_design(design, generated_kit=True)
    verify_saved_sources(design)
    return {
        k: copper[k] for k in ("saved_pad_count", "mounting_drills_mm", "schematic", "clearance")
    }


def read_verified(project, *, measurements=None):
    try:
        design = Eprj3IO.read(project, measurements=measurements)
    except (OSError, Eprj3FormatError) as exc:
        raise ValueError(f"Structure: {exc}") from exc
    validation = Eprj3IO.validate_loaded(design, geometry_only=True)
    if not validation.is_valid:
        raise ValueError(" / ".join(validation.errors))
    copper = verify_saved_design(design)
    if not Eprj3IO.has_offline_routing(design):
        # Old folders may have no routing summary. Seed in memory from the
        # validated PCB itself, without rewriting the original index.
        design.metadata["routing"] = {
            "tracks": copper["tracks"],
            "vias": copper["vias"],
            "routed_nets": sorted({t["net"] for t in copper["tracks"]}),
            "unrouted_pairs": [],
        }
    return design, copper


def revision(rev, design, spec, hash_value, copper):
    return RevisionInputs(rev, "eprj3_readback", hash_value, design, True, spec, {}, [], [], copper)


def snapshot(folder, project, design, spec, rules, *, expected_hash=None):
    # Keep the content digests returned by the writers. Reading a directory
    # after rendering would silently bless an edit made between these writes.
    path = folder / "enclosure_spec.json"
    evidence = {path.name: _write(path, (spec.model_dump_json(indent=2) + "\n").encode())}
    for name, render, args in (
        ("pcb_preview.svg", render_pcb_svg, ()),
        ("sch_preview.svg", render_schematic_svg, ()),
        ("enclosure_preview.svg", render_enclosure_overlay_svg, (rules, spec)),
    ):
        svg = render(design, *args, BytesIO())
        evidence[name] = _write(folder / name, svg.getvalue())
    evidence["design_snapshot.json"] = _write(
        folder / "design_snapshot.json", design.model_dump_json().encode()
    )
    formats = official(project)
    evidence["format.json"] = save(folder / "format.json", formats)
    if any(row["status"] == "failed" for row in formats):
        raise ValueError("官方格式校验未通过，请检查 format.json")
    manifest = project_files(project)
    verify_readback(design, manifest)
    fingerprint = digest(manifest)
    if expected_hash and fingerprint != expected_hash:
        raise StalePlan("工程副本在校验过程中发生变化。")
    if any(manifest.get(row["file"]) != row["sha256"] for row in formats):
        raise StalePlan("格式检查时读取的工程文件与当前副本不符。")
    return {
        "project": str(project),
        "hash": fingerprint,
        "spec": str(path),
        "spec_hash": evidence[path.name],
        "evidence": evidence,
        "formats": formats,
    }


def geometry(design, spec, rules, tolerance, *, mouths=None, plug_overrides=None):
    layout = evaluate_layout(design, rules, mouths=mouths)
    errors, offsets = panel_errors(design, spec, tolerance, mouths=mouths)
    errors.extend(f"{','.join(v.designators)} {v.code} {v.message}" for v in layout.violations)
    assembly = check_assembly(design, spec, mouths=mouths, plug_overrides=plug_overrides)
    for problem in assembly["issues"]:
        if problem["status"] != "needs_manual_review":
            errors.append(
                "、".join(problem["objects"]) + " " + problem.get("instruction", problem["status"])
            )
    return errors, offsets, assembly


def _nearest_edges(low, high, start, end):
    if high < start:
        return high, start
    if end < low:
        return low, end
    mid = (max(low, start) + min(high, end)) / 2
    return mid, mid


def height_margins(design, rules):
    """Nominal XY distance to a lower zone or Z allowance inside one.

    Geometry gates still test every applicable zone. For inspection keep
    the four nearest constraints per component, in board-relative mm.
    """
    origin = design.board.origin

    def relative(x, y):
        return [round(x - origin.x, 7), round(y - origin.y, 7)]

    def extent(box):
        return relative(box.min_x, box.min_y) + relative(box.max_x, box.max_y)

    output = {}
    zones = rules.enclosure.height_keepout_zones
    for part in design.components:
        if part.role == "mounting_hole" or not zones:
            continue
        body = part.pcb_bbox()
        rows = []
        for index, zone in enumerate(zones):
            area = zone.bbox
            allowance = zone.max_height_mm - part.height_mm
            covered = body.intersects(area, -1e-7)
            if allowance >= -1e-7 and not covered:
                continue
            x, u = _nearest_edges(body.min_x, body.max_x, area.min_x, area.max_x)
            y, v = _nearest_edges(body.min_y, body.max_y, area.min_y, area.max_y)
            rows.append(
                {
                    "index": index,
                    "name": zone.name,
                    "kind": "z" if covered else "xy",
                    "gap_mm": round(allowance if covered else dist((x, y), (u, v)), 7),
                    "limit_mm": zone.max_height_mm,
                    "height_mm": part.height_mm,
                    "body_mm": extent(body),
                    "zone_mm": extent(area),
                    "body_point_mm": relative(x, y),
                    "zone_point_mm": relative(u, v),
                }
            )
        if rows:
            output[part.designator] = sorted(rows, key=lambda r: (r["gap_mm"], r["index"]))[:4]
    return output


def mounting_clearance(design, copper, rules):
    physical, expanded = mounting_frame(design, rules)
    if not expanded:
        return copper["clearance"]
    footprints = Footprints.read(design)
    return require_clearance(
        physical, footprints(design), copper, corner_radius_mm=footprints.corner_radius_mm
    )


def routing_impact(before, after, diff, *, copper=None, rules=None):
    """Measure the effect of moving the saved pads onto the old copper.

    A pad that would violate clearance explains the need to alter that
    net at this pose. Other changes are reported without inferring necessity.
    """
    moved = {p["ref"] for p in diff.layout["moved"]}
    spacing = after.dfm.min_trace_spacing_mm
    origin = after.board.origin
    hits = {}
    pads = Footprints.read(after)(after)
    physical, expanded = mounting_frame(after, rules)
    conflicts = nearby_copper(
        physical,
        pads,
        before.saved_copper,
        moved=moved | expanded.keys(),
        reach=spacing,
        by_pad=True,
    )
    conflicts.extend(displaced_vias(pads, before.saved_copper, moved))
    for hit in conflicts:
        for point in ("pad_xy_mm", "xy_mm", "land_xy_mm"):
            x, y = hit[point]
            hit[point] = [round(x - origin.x, 6), round(y - origin.y, 6)]
        hit.setdefault("required_mm", spacing)
        hits.setdefault(hit["net"], []).append(hit)

    def length(items):
        return sum(dist(t["start"], t["end"]) for t in items["tracks"])

    previous = WireSizes.read(before.saved_copper)
    current = WireSizes.read(copper if copper is not None else Eprj3IO.read_copper(after))
    provenance = copper_records(before.design, after, diff.routing["preserved_nets"])
    rows = {}
    for name, change in diff.routing["changes"].items():
        added, removed = change["added"], change["removed"]
        rows[name] = {
            "category": "direct" if change["affected_refs"] else "other",
            "records": provenance[name],
            "connected_refs": change["refs"],
            "moved_refs": change["affected_refs"],
            "pad_conflict": hits[name][0] if name in hits else None,
            "pad_conflicts": hits.get(name, []),
            "sizes": previous.compare(name, current),
            "length_delta_mm": round(length(added) - length(removed), 6),
            "via_delta": len(added["vias"]) - len(removed["vias"]),
            "segments_removed": len(removed["tracks"]),
            "segments_added": len(added["tracks"]),
        }
    other = sorted(set(diff.routing["other_nets"]))
    return {
        "scope": "按回读位姿与原壳安装禁区核对原线段和过孔，坐标相对板框左下角，单位 mm。未发现直接干涉不代表存在可布通的替代方案。",
        "expanded_mounts_mm": expanded,
        "record_retention": provenance,
        "other_pad_conflicts": sorted(set(other) & hits.keys()),
        "other_without_pad_conflict": sorted(set(other) - hits.keys()),
        "size_review": sorted(name for name, row in rows.items() if row["sizes"]["needs_review"]),
        "retained_contacts": retained_contacts(
            after, pads, before.saved_copper["tracks"], moved, set(diff.routing["preserved_nets"])
        ),
        "changed": rows,
    }


def check_candidate(
    kind,
    folder,
    project,
    before,
    spec,
    rules,
    locks,
    tolerance,
    *,
    protected=(),
    expected_hash=None,
    gauges=None,
    replacement=None,
    zones=(),
):
    fingerprint = project_hash(project)
    if expected_hash and expected_hash != fingerprint:
        raise StalePlan("回读的候选与写出的工程文件不符。")
    after, copper = read_verified(project)
    require_gauges(copper, gauges)
    exchange_proof = None
    mouths = None
    plugs = None
    if replacement:
        from .replacement import plug_for, verify_exchange

        exchange_proof = verify_exchange(before.design, after, spec, replacement, zones=zones)
        mouths = {replacement["ref"]: Mouth.from_mm(replacement["new"]["mm"])}
        plugs = plug_for(replacement)
    errors, offsets, assembly = geometry(
        after, spec, rules, tolerance, mouths=mouths, plug_overrides=plugs
    )
    if exchange_proof:
        exchange_proof["plug"] = next(
            (r for r in assembly["interfaces"] if r["ref"] == exchange_proof["ref"]), None
        )
        if plugs and not (exchange_proof["plug"] or {}).get("plug_clearance_verified"):
            errors.append("换型接口的插头包络未能通过独立扫掠复核")
    evidence = {"assembly.json": save(folder / "assembly.json", assembly)}
    equivalent = verify_netlist_equivalence(before.design, after, {})
    if not equivalent.is_equivalent:
        errors.extend(equivalent.diff_errors or ["网表不一致"])
    target = revision(2, after, spec, fingerprint, copper)
    diff = compare_revisions(before, target, pos_tol_mm=1e-5, angle_tol_deg=1e-5)
    evidence["diff.json"] = save(folder / "diff.json", diff.model_dump())
    if diff.added or diff.removed or diff.endpoints_added or diff.endpoints_removed:
        errors.append("违反器件清单或网络端点保护")
    drift = []
    for ref, expected in locks.items():
        part = after.get_component(ref)
        if (
            not part
            or dist((part.pcb_pos.x, part.pcb_pos.y), (expected["x"], expected["y"])) > 1e-5
            or part.layer != expected["layer"]
            or abs((part.pcb_rotation - expected["pcb_rotation"] + 180) % 360 - 180) > 1e-5
        ):
            drift.append(ref)
    if drift:
        errors.append("锁定漂移 " + "、".join(drift))
    if diff.routing["status"] != "compared":
        errors.append("逐网铜线证据不足")
    else:
        enforce_protected(diff.routing, protected)
    if errors:
        raise ValueError(" / ".join(errors))
    clearance = mounting_clearance(after, copper, rules)
    artifact = snapshot(folder, project, after, spec, rules, expected_hash=fingerprint)
    impact = routing_impact(before, after, diff, copper=copper, rules=rules)
    evidence["routing-impact.json"] = save(folder / "routing-impact.json", impact)
    checks = {
        "unrouted_pairs": len(copper["unrouted_pairs"]),
        "offline_copper": "passed",
        "offline_schematic": copper["schematic"],
        "continuity_method": "分层追踪走线中心线、过孔中心和实际焊盘，检查所有网表端点及孤立铜线。仅靠线宽或铜面搭接需原生复核。",
        "saved_pad_count": copper["saved_pad_count"],
        "mounting_drills_mm": copper["mounting_drills_mm"],
        "offline_clearance": clearance,
        "mounting_keepouts_mm": {
            r.designator: r.keepout_radius_mm for r in rules.mounting_keepouts
        },
        "netlist_equal": equivalent.is_equivalent,
        "violations": errors,
        "lock_drift": drift,
        "height_margins": height_margins(after, rules),
        "protected_nets": sorted(protected),
        "gauge_locks": gauges or {},
        "size_review": impact["size_review"],
        "center_offsets_mm": offsets,
        "overlaps": after.find_pcb_overlaps(),
        "assembly": assembly["status"],
        "native_erc": "not_run",
        "native_drc": "not_run",
        "physical_fit": "not_run",
        "plug_clearance_verified": assembly["plug_clearance_verified"],
        "review": [p for p in assembly["issues"] if p["status"] == "needs_manual_review"],
        "contact_review": [p for p in impact["retained_contacts"] if p.get("edge_review", True)],
        "step": assembly["coverage"]["step_scope"],
    }
    report = dict(
        **artifact,
        kind=kind,
        moved=[m["ref"] for m in diff.layout["moved"]],
        added=diff.added,
        removed=diff.removed,
        checks=checks,
        routing_impact=impact,
        **{
            k: diff.routing[k]
            for k in ("changed_nets", "preserved_nets", "other_nets", "direct_nets")
        },
        displacement_mm=round(sum(m["dist_mm"] for m in diff.layout["moved"]), 6),
        track_length_mm=round(sum(dist(t["start"], t["end"]) for t in copper["tracks"]), 6),
        via_count=len(copper["vias"]),
        track_count=len(copper["tracks"]),
    )
    if exchange_proof:
        if replacement.get("anchored"):
            from .b5_impact import contact_review, copper_witnesses, pending_evidence

            proof = copper_witnesses(
                after, before.saved_copper, copper, replacement["ref"], report["changed_nets"]
            )
            if pending := pending_evidence(proof):
                raise ValueError(" / ".join(pending))
            checks["connector_trace_review"] = contact_review(proof)
            if checks["connector_trace_review"] != replacement.get("contact_review"):
                raise ValueError("换型回读的焊盘接触复核项与预览不一致")
            exchange_proof["necessary_changes"] = proof
        expected = replacement["routing_preview"]
        for key in ("moved", "changed_nets", "other_nets", "via_count", "track_length_mm"):
            if expected[key] != report[key]:
                raise ValueError(f"换型回读 {key} 与已确认改动范围不一致")
        report["exchange"] = exchange_proof
        evidence["exchange.json"] = save(folder / "exchange.json", exchange_proof)
    evidence["checks.json"] = save(folder / "checks.json", checks)
    report["evidence"].update(evidence)
    return report
