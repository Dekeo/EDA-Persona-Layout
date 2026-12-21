"""Paired routing comparison on identical frozen placements, including failed controls."""

import json
from dataclasses import asdict
from math import dist
from pathlib import Path
from time import perf_counter

from eda_persona_layout.boardfit.panel import rules_for
from eda_persona_layout.boardfit.store import local_path
from eda_persona_layout.boardfit.verification import read_verified, save
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.eda.saved_pads import Footprints
from eda_persona_layout.placement.autorouter import reroute_selected, verify_copper_paths
from eda_persona_layout.placement.copper_clearance import mounting_frame, require_clearance
from eda_persona_layout.placement.enclosure_handoff import EnclosureSpec
from eda_persona_layout.placement.local_revision import moved_parts, pose


def paired(folder, run, *, measure=False):
    baseline = run["baseline"]
    full = run["candidates"]["full"]
    original, previous = read_verified(baseline["project"])
    after, disk = read_verified(full["project"])
    spec = EnclosureSpec.model_validate_json(local_path(Path(baseline["spec"])).read_bytes())
    if (
        run["plan"]["protected_nets"]
        or run["plan"]["zones"]
        or after.board.origin.x
        or after.board.origin.y
    ):
        raise ValueError("只对本地生成的原点为零、无额外限制的孔柱试件计时")
    board, posts = mounting_frame(after, rules_for(after, spec, []))
    if not posts:
        raise ValueError("需要对照孔柱禁区")
    moved = set(moved_parts(original, after))
    nets = {n.net_name for n in after.nets if any(ref in moved for ref, _ in n.nodes)}
    if sorted(moved) != sorted(full["moved"]) or set(posts) & moved:
        raise ValueError("位姿对照不符")
    footprints = Footprints.read(original)
    pads = footprints(board)
    path = folder / "routing-pair.json"
    key = digest(
        [
            baseline["hash"],
            baseline["spec_hash"],
            full["hash"],
            posts,
            {c.designator: pose(c) for c in board.components},
        ]
    )
    if measure:
        if path.exists():
            raise ValueError("计时证据已存在")
        raw = {"inputs": key, "trials": {}}
        for mode in ("box_first", "circle_first"):
            history = {}
            start = perf_counter()
            result = reroute_selected(
                board,
                pads,
                previous,
                nets,
                moved | posts.keys(),
                redraw=True,
                evidence=history,
                corner_radius_mm=footprints.corner_radius_mm,
                round_keepouts=tuple(posts) if mode == "circle_first" else (),
            )
            elapsed = round(perf_counter() - start, 6)
            raw["trials"][mode] = {
                "seconds": elapsed,
                "passes": history["passes"],
                "copper": asdict(result),
            }
        save(path, raw)
    raw = json.loads(local_path(path).read_bytes())
    if raw["inputs"] != key or set(raw["trials"]) != {"box_first", "circle_first"}:
        raise ValueError("整板布线计时的来源不符")
    summary = {}
    for mode, trial in raw["trials"].items():
        copper = trial["copper"]
        steps = trial["passes"]
        failures = copper["unrouted_pairs"]
        if not steps or trial["seconds"] <= 0:
            raise ValueError("缺少计时记录")
        row = {"seconds": trial["seconds"], "passes": len(steps), "unrouted": failures}
        if failures:
            if mode != "box_first" or not any(p["unrouted_pairs"] == failures for p in steps):
                raise ValueError("失败分支和重试记录不符")
        else:
            verify_copper_paths(board, pads, copper)
            require_clearance(board, pads, copper, corner_radius_mm=footprints.corner_radius_mm)
            changed = compare_copper(previous, copper)["changed_nets"]
            row.update(
                length_mm=round(sum(dist(t["start"], t["end"]) for t in copper["tracks"]), 6),
                vias=len(copper["vias"]),
                other=sorted(set(changed) - nets),
            )
            if mode == "circle_first" and (
                compare_copper(copper, disk)["changed_nets"] != []
                or full["other_nets"] != row["other"]
                or len(full["routing_trace"]["passes"]) != len(steps)
            ):
                raise ValueError("独立计时的结果与交付候选不同")
        summary[mode] = row
    return {"inputs": key, "moved": sorted(moved), "digest": digest(raw), **summary}
