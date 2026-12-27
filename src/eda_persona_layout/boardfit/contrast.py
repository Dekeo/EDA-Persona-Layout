"""Read-only, pairwise engineering trade-offs on immutable reuse candidates."""

import json
from collections import Counter
from math import dist
from pathlib import Path

from ..core.revision_diff import compare_revisions
from ..eda.board_copy import copper_records
from ..eda.saved_pads import Footprints
from ..persona.schematic_restyler import verify_netlist_equivalence
from ..placement.contact_balance import landing_measurements
from ..placement.continuity import retained_contacts
from ..placement.enclosure_handoff import EnclosureSpec
from ..placement.local_revision import enforce_protected
from ..placement.wire_sizes import require_gauges
from .panel import rules_for, validate_zone
from .store import StalePlan, evidence_bytes, verify_readback, verify_review
from .verification import geometry, height_margins, mounting_clearance, read_verified, revision


def _require(ok, message):
    if not ok:
        raise StalePlan("方案复核未通过 · " + message)


def _read(artifact, manifest, spec, rev, measurements=None):
    design, copper = read_verified(artifact["project"], measurements=measurements)
    verify_readback(design, manifest)
    design.require_integrity()
    return revision(rev, design, spec, artifact["hash"], copper)


def _difference(a, b):
    change = compare_revisions(a, b, pos_tol_mm=1e-5, angle_tol_deg=1e-5)
    _require(
        not (change.added or change.removed or change.endpoints_added or change.endpoints_removed)
        and verify_netlist_equivalence(a.design, b.design, {}).is_equivalent,
        "器件或电气端点发生变化",
    )
    _require(change.routing["status"] == "compared", "缺少逐网铜线证据")
    return change


def _quantities(route):
    lengths = Counter()
    for t in route["tracks"]:
        lengths[t["net"]] += dist(t["start"], t["end"])
    return lengths, Counter(v["net"] for v in route["vias"])


def _candidate(kind, artifact, manifest, before, rules, plan, poses, rev):
    folder = Path(artifact["project"]).parent
    checks = json.loads(evidence_bytes(folder / "checks.json", artifact["evidence"]["checks.json"]))
    _require(
        artifact["kind"] == kind
        and checks == artifact["checks"]
        and checks["netlist_equal"]
        and checks["offline_copper"] == "passed"
        and checks["offline_clearance"]["status"] == "passed"
        and not (
            checks["violations"]
            or checks["lock_drift"]
            or checks["overlaps"]
            or checks["unrouted_pairs"]
        ),
        "候选检查不完整或有硬约束冲突",
    )
    obj = _read(artifact, manifest, before.enclosure, rev)
    design = obj.design
    for ref, p in poses.items():
        part = design.get_component(ref)
        _require(
            part
            and part.layer == p["layer"]
            and dist((part.pcb_pos.x, part.pcb_pos.y), (p["x"], p["y"])) <= 1e-5
            and abs((part.pcb_rotation - p["pcb_rotation"] + 180) % 360 - 180) <= 1e-5,
            "锁定位姿变化 " + ref,
        )
    errors, offsets, assembly = geometry(design, before.enclosure, rules, plan["tolerance_mm"])
    _require(not errors and not design.find_pcb_overlaps(), " / ".join(errors) or "发现器件重叠")
    route = obj.saved_copper
    _require(mounting_clearance(design, route, rules)["status"] == "passed", "净距不通过")
    require_gauges(route, plan["gauge_locks"])
    diff = _difference(before, obj)
    enforce_protected(diff.routing, plan["protected_nets"])
    lengths, vias = _quantities(route)
    moved = {r["ref"]: r for r in diff.layout["moved"]}
    fields = {
        "changed_nets": diff.routing["changed_nets"],
        "other_nets": diff.routing["other_nets"],
        "track_length_mm": round(sum(lengths.values()), 6),
        "via_count": len(route["vias"]),
        "displacement_mm": round(sum(r["dist_mm"] for r in moved.values()), 6),
    }
    margins = height_margins(design, rules)
    pads = Footprints.read(design)(design)
    contacts = retained_contacts(
        design, pads, before.saved_copper["tracks"], moved, set(diff.routing["preserved_nets"])
    )
    landings = {
        ref: row for ref in moved if (row := landing_measurements(ref, pads, route["tracks"]))
    }
    _require(
        checks["contact_review"] == [c for c in contacts if c.get("edge_review", True)]
        and artifact["routing_impact"]["retained_contacts"] == contacts,
        "留线搭接记录与盘上焊盘不符",
    )
    if kind == "balance":
        proof = json.loads(
            evidence_bytes(folder / "landing.json", artifact["evidence"]["landing.json"])
        )
        _require(
            plan.get("balance_contacts") is True
            and proof == artifact["landing"]
            and proof["same_copper"] is True
            and landings[proof["ref"]] == proof["after"]
            and proof["after"]["minimum_mm"] > 0,
            "微调位姿缺少双焊盘复验依据",
        )
    _require(
        all(artifact[k] == v for k, v in fields.items())
        and list(moved) == artifact["moved"]
        and checks["height_margins"] == margins
        and checks["center_offsets_mm"] == offsets,
        "盘上位姿、开孔、限高或布线与评审指标不符",
    )
    column = {
        **fields,
        "kind": kind,
        "hash": artifact["hash"],
        "moved": moved,
        "contacts": contacts,
        "landings": landings,
        "margins": margins,
        "manual": [
            issue["reason"]
            for issue in assembly["issues"]
            if issue["status"] == "needs_manual_review"
        ],
        "size_review": checks.get("size_review", []),
        "pad_count": route["saved_pad_count"],
        "schematic": route["schematic"]["status"],
    }
    return obj, column, (lengths, vias)


def _impact(column, net):
    if net in column["other_nets"]:
        return "other"
    return "direct" if net in column["changed_nets"] else "kept"


def _check_landing(run, manifests, spec, obj, loaded):
    """Independently replay the adjustment even when the other column is a third board."""
    candidate = run["candidates"]["balance"]
    proof = candidate["landing"]
    kind = candidate["reference_kind"]
    _require(kind in {"local", "keep"}, "微调参考方案无效")
    ref = proof["ref"]
    reference = loaded.get(kind) or _read(run["candidates"][kind], manifests[kind], spec, 4)
    base, actual = reference.design, obj.design
    diff = _difference(reference, obj)
    moves = diff.layout["moved"]
    _require(
        len(moves) == 1
        and moves[0]["ref"] == ref
        and ref not in run["plan"]["locks"]
        and not diff.routing["changed_nets"]
        and landing_measurements(ref, Footprints.read(base)(base), reference.saved_copper["tracks"])
        == proof["before"]
        and proof["after"]["minimum_mm"] > proof["before"]["minimum_mm"]
        and copper_records(base, actual, {n.net_name for n in base.nets}) == proof["records"],
        "微调必须保留全部铜线和过孔，且只改善同一未锁定器件的搭接",
    )
    a, b = base.get_component(ref), actual.get_component(ref)
    _require(
        (a.layer, a.pcb_rotation) == (b.layer, b.pcb_rotation)
        and [round(b.pcb_pos.x - a.pcb_pos.x, 7), round(b.pcb_pos.y - a.pcb_pos.y, 7)]
        == proof["shift_mm"],
        "微调位姿与盘上差异不符",
    )


def tradeoff(left, right):
    """Direction is always right minus left. 'Other' is relative to the common original."""
    a, first, (la, va) = left
    b, last, (lb, vb) = right
    diff = _difference(a, b)
    changes = diff.routing["changes"]
    names = sorted(la.keys() | lb.keys() | va.keys() | vb.keys())
    rows = [
        {
            "net": net,
            "left": _impact(first, net),
            "right": _impact(last, net),
            "different": net in changes,
            "length_mm": round(lb[net] - la[net], 6),
            "left_mm": round(la[net], 6),
            "right_mm": round(lb[net], 6),
            "left_vias": va[net],
            "right_vias": vb[net],
            "vias": vb[net] - va[net],
        }
        for net in names
    ]
    was = set(first["changed_nets"])
    now = set(last["changed_nets"])
    delta = {
        "moved": len(last["moved"]) - len(first["moved"]),
        "displacement_mm": round(last["displacement_mm"] - first["displacement_mm"], 6),
        "changed": len(now) - len(was),
        "other": len(last["other_nets"]) - len(first["other_nets"]),
        "length_mm": round(last["track_length_mm"] - first["track_length_mm"], 6),
        "vias": last["via_count"] - first["via_count"],
    }
    return {
        "left": first,
        "right": last,
        "delta": delta,
        "same_poses": not diff.layout["moved"],
        "equivalent": not (diff.layout["moved"] or changes or diff.components["modified"]),
        "preserved_instead": sorted(was - now),
        "newly_changed": sorted(now - was),
        "net_rows": rows,
        "diff": {"routing": diff.routing, "layout": diff.layout},
    }


def _compare(run, keys):
    baseline, manifests = verify_review(run)
    base = run["baseline"]
    plan = run["plan"]
    spec = EnclosureSpec.model_validate_json(evidence_bytes(Path(base["spec"]), base["spec_hash"]))
    folder = Path(base["project"]).parent.parent
    constraints = json.loads(
        evidence_bytes(folder / "constraints.json", run["evidence"]["constraints.json"])
    )
    _require(
        set(plan["locks"]) <= constraints["poses"].keys()
        and all(
            plan[k] == constraints[k]
            for k in (
                "zones",
                "protected_nets",
                "preferred_nets",
                "gauge_locks",
                "component_measurements",
            )
        ),
        "原壳约束或保护范围不一致",
    )
    before = _read(base, baseline, spec, 1, plan["component_measurements"] or None)
    rules = rules_for(before.design, spec, [validate_zone(z) for z in plan["zones"]])
    results = []
    for rev, kind in enumerate(keys, 2):
        artifact = run["candidates"][kind]
        _require(artifact["spec_hash"] == base["spec_hash"], "候选与基准的外壳不同")
        results.append(
            _candidate(
                kind, artifact, manifests[kind], before, rules, plan, constraints["poses"], rev
            )
        )
    if "balance" in keys:
        loaded = {key: value[0] for key, value in zip(keys, results, strict=True)}
        _check_landing(run, manifests, spec, loaded["balance"], loaded)
    pair = tradeoff(*results)
    current = None
    if run["status"] == "accepted":
        selected = run["candidates"][run["choice"]]
        _require(
            selected["hash"] == run["current_hash"]
            and selected["project"] == run["current_project"],
            "已接受对象与评审记录不一致",
        )
        current = {"choice": run["choice"], "hash": selected["hash"], "verified": True}
    pair.update(
        id=run["id"],
        generation=run["generation"],
        current=current,
        baseline_hash=base["hash"],
        shell_hash=base["spec_hash"],
        protected=plan["protected_nets"],
        preferred=plan["preferred_nets"],
        checks={
            "pieces": len(before.design.components),
            "locks": len(plan["locks"]),
            "unrouted": 0,
            "rechecked": True,
            "native_verified": False,
        },
    )
    # A change to any sibling during the independent read invalidates the table too.
    verify_review(run)
    return pair, results[0][0].design, results[1][0].design


def compare_candidates(run, generation, left, right):
    if type(generation) is not int or generation < 0 or generation != run["generation"]:
        raise StalePlan("请重新读取评审版本。")
    if run["plan"]["mode"] != "reuse" or run["plan"].get("replacement"):
        raise ValueError("仅支持同一原壳改版评审中的方案")
    keys = left, right
    if left == right or not all(isinstance(k, str) and k in run["candidates"] for k in keys):
        raise ValueError("请在同一评审中选择两个不同方案")
    try:
        return _compare(run, keys)
    except StalePlan:
        raise
    except (KeyError, TypeError, ValueError, IndexError, OSError, AttributeError) as exc:
        raise StalePlan("逐网对比证据不完整或复核未通过，请检查评审文件。" + str(exc)) from exc
