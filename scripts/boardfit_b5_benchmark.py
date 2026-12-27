"""Read A/B/B2/C trials or B5 synthetic readbacks. Compare within each frozen trial only.

Both input directories must be newly generated local case folders. This
script has no EDA project argument and never creates or approves candidates.
"""

import argparse
import csv
import json
import re
from math import dist, isclose
from pathlib import Path

from eda_persona_layout.boardfit.panel import rules_for, validate_zone
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.store import (
    ReviewStore,
    file_hash,
    local_path,
    output_path,
    verify_readback,
    verify_review,
)
from eda_persona_layout.boardfit.verification import geometry, height_margins, read_verified, save
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.models import CircuitDesign
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.eda.saved_pads import Footprints
from eda_persona_layout.persona.schematic_restyler import verify_netlist_equivalence
from eda_persona_layout.placement.enclosure_handoff import EnclosureSpec
from eda_persona_layout.placement.local_revision import (
    apply_target_poses,
    enforce_protected,
    moved_parts,
    pose,
    route_candidate,
)

LABELS = {
    "local": "局部改版",
    "keep": "优先保线",
    "retrace": "同位置整板重布",
    "full": "整体重排",
    "radial": "放射布局",
    "panel": "面板定位",
    "redraw": "同位置重布允许网（仅内存）",
    "rejoin": "局部重接",
}
NUMERICAL = ("displacement_mm", "track_length_mm", "via_count", "unrouted_pairs")
NAMES = ("moved", "changed_nets", "other_nets", "preserved_nets")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _read(folder, name):
    path = local_path(folder / name)
    require(path.is_relative_to(folder) and path.stat().st_size <= 64 * 1024**2, "无效本机证据")
    return json.loads(path.read_bytes())


def _bound_run(studio, rid):
    require(isinstance(rid, str) and re.fullmatch("[a-f0-9]{32}", rid), "无效的评审编号")
    folder = local_path(studio / rid)
    run = ReviewStore(studio).get(rid)
    for key, row in [("baseline", run["baseline"]), *run["candidates"].items()]:
        require(key in LABELS.keys() | {"baseline"} and key != "redraw", "未识别的候选类型")
        for entry in ("project", "spec"):
            require(local_path(row[entry]).parent == folder / key, "仅允许本轮目录中的冻结资料")
    plan = _read(folder, "plan.json")
    frozen = _read(folder, "constraints.json")
    require(run["id"] == rid and run["plan"] == plan, "评审计划不一致")
    for key in ("protected_nets", "zones", "gauge_locks", "component_measurements"):
        require(plan[key] == frozen[key], "冻结约束不一致 · " + key)
    require(len({v["spec_hash"] for v in run["candidates"].values()}) == 1, "候选没有共用目标壳")
    return run, frozen, folder


def _pose_key(design):
    return digest({p.designator: pose(p) for p in design.components})


def _check_locks(actual, locks):
    for ref, expected in locks.items():
        measured = pose(actual.get_component(ref))
        require(
            measured["layer"] == expected["layer"]
            and dist([measured["x"], measured["y"]], [expected["x"], expected["y"]]) <= 1e-5
            and abs((measured["pcb_rotation"] - expected["pcb_rotation"] + 180) % 360 - 180)
            <= 1e-5,
            f"{ref} 位置、旋转或板面与冻结约束不符",
        )


def _nets_of(design, components):
    return {n.net_name for n in design.nets if any(ref in components for ref, _ in n.nodes)}


def _count(copper):
    return {
        "track_length_mm": round(sum(dist(t["start"], t["end"]) for t in copper["tracks"]), 6),
        "via_count": len(copper["vias"]),
        "unrouted_pairs": len(copper["unrouted_pairs"]),
    }


def _projection(design, copper):
    """A compact board-relative view, not used to compute the metrics."""
    board = design.board.bbox()

    def point(x, y):
        return [round(x - board.min_x, 7), round(y - board.min_y, 7)]

    return {
        "size_mm": [board.width, board.height],
        "parts": {
            p.designator: {
                "pos": point(p.pcb_pos.x, p.pcb_pos.y),
                "width": p.width_mm,
                "depth": p.footprint_depth_mm,
                "rotation": p.pcb_rotation,
                "mount": p.role == "mounting_hole",
            }
            for p in design.components
        },
        "tracks": [
            [v["net"], v["layer"], v["width"], *point(*v["start"]), *point(*v["end"])]
            for v in copper["tracks"]
        ],
        "vias": [[v["net"], v["diameter"], *point(*v["center"])] for v in copper["vias"]],
    }


def _measure(base, old, actual, copper, plan, frozen, kind):
    require(
        base.board == actual.board and verify_netlist_equivalence(base, actual, {}).is_equivalent,
        "板框或网络端点不同",
    )
    _check_locks(actual, frozen["poses"])
    moved = moved_parts(base, actual)
    names = {n.net_name for n in base.nets}
    direct = _nets_of(base, moved)
    initial = set(plan["original_direct_nets"])
    comparison = compare_copper(old, copper, expected=(names, names))
    require(comparison["status"] == "compared", "铜线证据不足")
    enforce_protected(comparison, frozen["protected_nets"])
    changed = set(comparison["changed_nets"])
    unmodified = set(comparison["preserved_nets"])
    require(
        not changed & unmodified and changed | unmodified == names, "变化及保留网络没有完整覆盖原板"
    )
    return {
        "mode": kind,
        "strategy": LABELS[kind],
        "source": "in_memory" if kind == "redraw" else "saved",
        "poses_sha256": _pose_key(actual),
        "projection": _projection(actual, copper),
        "moved": sorted(moved),
        "displacement_mm": round(sum(moved.values()), 6),
        "changed_nets": sorted(changed),
        "other_nets": sorted(changed - direct),
        "outside_original_nets": sorted(changed - initial),
        "preserved_nets": sorted(unmodified),
        "net_count": len(names),
        **_count(copper),
    }


def _ordinary(actual, spec, plan, rules, expected):
    errors, offsets, assembly = geometry(actual, spec, rules, plan["tolerance_mm"])
    require(not errors and offsets == expected["center_offsets_mm"], "面板中心或离线装配复算不符")
    heights = height_margins(actual, rules)
    require(heights == expected["height_margins"], "横梁间距复算不符")
    margins = [(r["gap_mm"], ref, r["kind"]) for ref, rows in heights.items() for r in rows]
    closest = None
    if margins:
        gap, ref, direction = min(margins)
        closest = {"ref": ref, "kind": direction, "gap_mm": gap}
    port = next((v for v in assembly["interfaces"] if v["ref"] == "J1"), None)
    return {
        "max_panel_offset_mm": max(offsets.values(), default=None),
        "j1_along_error_mm": offsets.get("J1"),
        "j1_z_error_mm": None,
        "nominal_min_mm": round(min(port["margins_mm"]), 8)
        if port and port.get("margins_mm")
        else None,
        "worst_remaining_mm": None,
        "closest_zone": closest,
        "assembly": assembly["status"],
    }


def _opening(audit):
    measured = audit["measured"]
    return {
        "max_panel_offset_mm": None,
        "j1_along_error_mm": measured["along_error_mm"],
        "j1_z_error_mm": measured["z_error_mm"],
        "nominal_min_mm": round(audit["plug"]["min_clearance_mm"], 8),
        "worst_remaining_mm": audit["worst_remaining_mm"],
        "closest_zone": None,
        "assembly": audit["assembly"],
    }


def _match(row, expected):
    for name in NAMES:
        require(row[name] == sorted(expected[name]), "独立复算不符 · " + name)
    for name in NUMERICAL:
        value = expected[name] if name in expected else expected["checks"][name]
        require(isclose(row[name], value, abs_tol=1e-6, rel_tol=0), "独立复算不符 · " + name)


def _redraw(base, old, local, plan, frozen, rules):
    """Unnecessary redraw is an ablation only. None of it reaches a board copy."""
    require(not frozen["gauge_locks"], "同位置重布暂不支持用户额外线规")
    protected = frozen["protected_nets"]
    controlled = apply_target_poses(
        CircuitDesign.model_validate(base.model_dump()), frozen["poses"]
    )
    expected = plan["replacement"]["scope"]
    require(
        _pose_key(controlled) == local["poses_sha256"]
        and len(frozen["poses"]) == len(base.components)
        and sorted(protected) == sorted(expected["protected"])
        and not set(expected["allowed"]) & set(protected)
        and set(expected["allowed"]) | set(protected) == {n.net_name for n in base.nets},
        "不能在相同位置、相同保护范围下重布",
    )
    result = route_candidate(
        base,
        controlled,
        partial=False,
        pads_for=Footprints.read(base),
        protected=protected,
        rules=rules,
    )
    copper = controlled.metadata["routing"]
    row = _measure(base, old, controlled, copper, plan, frozen, "redraw")
    require(
        row["poses_sha256"] == local["poses_sha256"]
        and row["moved"] == local["moved"]
        and row["changed_nets"] == result["changed_nets"]
        and not set(row["changed_nets"]) - set(expected["allowed"])
        and not row["unrouted_pairs"],
        "受限重布未保持位姿与受保护网络",
    )
    row["opening"] = local["opening"]
    row["same_poses_as"] = local["mode"]
    row["geometry_from_saved_position"] = True
    row["not_necessary"] = sorted(set(row["changed_nets"]) - set(local["required_nets"]))
    row["status"] = "comparison_only"
    return row


def trial(studio, rid, case):
    """Reopen the sealed baseline once and compare each saved alternative to it."""
    run, frozen, folder = _bound_run(studio, rid)
    manifests = verify_review(run)
    plan = run["plan"]
    b5 = case.startswith("B5-")
    require(
        b5 == bool(plan.get("replacement", {}).get("synthetic_fixture"))
        and (b5 or "replacement" not in plan),
        "仅接受本轮合成案例",
    )
    baseline = run["baseline"]
    base, old = read_verified(baseline["project"])
    verify_readback(base, manifests[0])
    specification = next(iter(run["candidates"].values()))
    if case in ("B", "B2") or b5:
        require(baseline["spec_hash"] == specification["spec_hash"], "原壳与目标壳摘要不同")
    spec = EnclosureSpec.model_validate_json(local_path(specification["spec"]).read_bytes())
    rules = rules_for(base, spec, [validate_zone(z) for z in frozen["zones"]])
    source_refs = ["J1"] if b5 else plan["original_conflict_refs"]
    require(
        sorted(_nets_of(base, source_refs)) == sorted(plan["original_direct_nets"]),
        "冻结的初始冲突件和直接网络不匹配",
    )
    scope = {
        "baseline": baseline["hash"],
        "target": specification["spec_hash"],
        "constraints": file_hash(folder / "constraints.json"),
        "plan": file_hash(folder / "plan.json"),
    }
    group = {
        "case": case,
        "id": rid,
        "frozen_sha256": digest(scope),
        "inputs": scope,
        "initial_refs": source_refs,
        "initial_nets": sorted(plan["original_direct_nets"]),
        "protected": frozen["protected_nets"],
        "locked": sorted(plan["locks"]),
        "zones": frozen["zones"],
        "before": {**_count(old), "projection": _projection(base, old)},
        "modes": {},
        "recommended": run["recommended"],
    }
    modes = group["modes"]
    for kind, item in run["candidates"].items():
        actual, copper = read_verified(item["project"])
        verify_readback(actual, manifests[1][kind])
        row = _measure(base, old, actual, copper, plan, frozen, kind)
        _match(row, item)
        row.update(project_sha256=item["hash"], frozen_sha256=group["frozen_sha256"])
        if b5:
            audit = audit_replacement(folder)
            require(
                audit["passed"] and kind == "local" and audit["original_unchanged"],
                "合成副本独立复核未通过",
            )
            _match(row, audit)
            row["opening"] = _opening(audit)
            group["model"] = audit["identity"]["PCB"]["manufacturer_part"]
            row["required_nets"] = audit["necessary_changes"]["required_nets"]
            row["equals_lower_bound"] = audit["necessary_changes"]["equals_lower_bound"]
        else:
            row["opening"] = _ordinary(actual, spec, plan, rules, item["checks"])
        modes[kind] = row
    if "retrace" in modes:
        reference = run["candidates"]["retrace"]["reference_kind"]
        require(
            modes[reference]["poses_sha256"] == modes["retrace"]["poses_sha256"],
            "同位置比较的器件位姿不一致",
        )
        modes["retrace"]["same_poses_as"] = reference
    if b5:
        group["note"] = (
            "除 J1 外全部固定，不能整体重排。仅在内存用相同位置重布所有允许网，不产生候选或写入计划。"
        )
        modes["redraw"] = _redraw(base, old, modes["local"], plan, frozen, rules)
        modes["redraw"]["frozen_sha256"] = group["frozen_sha256"]
    require(verify_review(run) == manifests, "对照过程中工程发生变化")
    return group


def compare(*, cases=None, b5=None):
    groups = {}
    if cases is not None:
        root = local_path(cases)
        summary = _read(root, "summary.json")
        require(set(summary) == {"A", "B", "B2", "C"}, "请选择新生成的 --case all 输出目录")
        for key in ("A", "B", "B2", "C"):
            saved = summary[key]
            require(saved["case"] == key and saved["outcome"] == "passed", "案例未通过 " + key)
            groups[key] = trial(root / key, saved["run"]["id"], key)
    if b5 is not None:
        root = local_path(b5)
        source = _read(root, "B5.json")["B5"]
        require(
            source["outcome"] == "passed" and source["evidence"]["origin"] == "synthetic",
            "请选择新生成的合成 B5 案例",
        )
        inputs = source["evidence"]["groups"]
        for key in ("direct", "negative", "shift"):
            label = "B5-" + key
            g = trial(root / "B5", inputs[key]["id"], label)
            require(
                g["inputs"]["baseline"] == source["evidence"]["source_hash"]
                and g["model"] == inputs[key]["model"]
                and g["modes"]["local"]["project_sha256"] == inputs[key]["candidate_hash"],
                "所选 B5 组的原板或资料不一致",
            )
            groups[label] = g
    require(groups, "请至少指定 --cases 或 --b5 之一")
    return {
        "version": "BoardFit-same-board/1",
        "synthetic": True,
        "groups": groups,
        "units": "mm",
        "native_delta": None,
        "physical_fit": None,
        "definitions": {
            "same_board": "每组共享冻结原板、目标壳、约束和计划，按组内比较。B 和 B2 横梁范围不同。",
            "other_nets": "变化网中没有连接本方案实际移动件的网。整体重排移动很多器件时这个数可能很小。",
            "outside_original_nets": "变化网中不接原始冲突件或指定换型件的网。该分母和范围不会随移动件增加。",
            "preserved": "保留网与变化网合计应等于冻结原板的全部网。走线长度为各层线段中心线总长，位移为器件平移距离之和。",
            "opening": "A/B/B2/C 仅计面板名义偏差、J1 名义最小四边间隙和横梁净距。无实际插头和公差叠加数据。B5 另算沿边与 Z 偏差及扣除要求后的最坏余量。",
            "redraw": "B5 以已保存位姿在内存重新布全部允许网，原焊盘和保护网固定。未另存该重布方案，不作为必要改动或工程回读。",
            "limits": "数字与离线连通仅限本轮合成板。未做原生 ERC、DRC 增量、飞线或实体试装。空值表示无对应依据。",
        },
    }


def write(out, data):
    out.mkdir(parents=True, exist_ok=False)
    save(out / "comparison.json", data)
    with (out / "comparison.csv").open("x", encoding="utf-8-sig", newline="") as f:
        table = csv.writer(f)
        table.writerow(
            [
                "组",
                "冻结 SHA-256",
                "策略",
                "位移 mm",
                "移动件",
                "变化网",
                "与移动件无关",
                "超出原始冲突范围",
                "保留网",
                "总网",
                "线长 mm",
                "过孔",
                "未布通",
                "J1 沿边偏差 mm",
                "J1 Z 偏差 mm",
                "J1 最小名义间隙 mm",
                "最坏剩余 mm",
                "横梁最小净距 mm",
                "移动件明细",
                "变化网明细",
                "无关网明细",
                "超出原始冲突范围明细",
            ]
        )
        for key, group in data["groups"].items():
            for item in group["modes"].values():
                g = item["opening"]
                table.writerow(
                    [
                        key,
                        item["frozen_sha256"],
                        item["strategy"],
                        item["displacement_mm"],
                        len(item["moved"]),
                        len(item["changed_nets"]),
                        len(item["other_nets"]),
                        len(item["outside_original_nets"]),
                        len(item["preserved_nets"]),
                        item["net_count"],
                        item["track_length_mm"],
                        item["via_count"],
                        item["unrouted_pairs"],
                        g["j1_along_error_mm"],
                        g["j1_z_error_mm"],
                        g["nominal_min_mm"],
                        g["worst_remaining_mm"],
                        (g["closest_zone"] or {}).get("gap_mm"),
                        *[
                            "、".join(item[k])
                            for k in (
                                "moved",
                                "changed_nets",
                                "other_nets",
                                "outside_original_nets",
                            )
                        ],
                    ]
                )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases", type=Path, help="本机新生成的 --case all 目录")
    p.add_argument("--b5", type=Path, help="本机新生成的 --case B5 目录")
    p.add_argument("--out", type=Path, required=True, help="未使用的独立本机目录")
    args = p.parse_args()
    folder = output_path(args.out)
    require(
        not folder.exists()
        and all(not folder.is_relative_to(local_path(v)) for v in (args.cases, args.b5) if v),
        "请选择输入以外的新输出目录",
    )
    report = compare(cases=args.cases, b5=args.b5)
    write(folder, report)
    print(json.dumps({k: list(v["modes"]) for k, v in report["groups"].items()}))


if __name__ == "__main__":
    main()
