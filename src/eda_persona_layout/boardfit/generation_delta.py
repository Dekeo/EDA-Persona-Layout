"""Read-only attribution across two separately checked new-board deliveries."""

from collections import Counter
from math import dist, fsum

from ..core.copper_diff import compare_copper
from ..core.revision_inputs import ENCLOSURE
from ..core.revision_meta import sha256
from ..eda.eprj3 import Eprj3IO
from .generation_check import VerifiedGeneration, inspect_generation


def _fields(assembly):
    # The role hint in R4.1_first_... can change when the order is reversed.
    # Its stable identity is the actual designator and terminal number.
    terminals = assembly.get("selected_terminals", {})
    fields = {}
    for raw, value in assembly["choices"].items():
        key = raw.split("_", 1)[0]
        if key not in terminals:
            key = raw
        if key in fields:
            raise ValueError("选择名称不唯一")
        fields[key] = (raw, value, assembly["links"][raw])
    return fields


def _choices(left, right):
    a, b = _fields(left), _fields(right)
    keys = sorted(a.keys() & b.keys())
    return {
        "common_choices": len(keys),
        "before_only_keys": sorted(a.keys() - b.keys()),
        "after_only_keys": sorted(b.keys() - a.keys()),
        "choices": [
            {
                "key": key,
                "before_field": a[key][0],
                "after_field": b[key][0],
                "before": a[key][1],
                "after": b[key][1],
                "refs": sorted(set(a[key][2]) | set(b[key][2])),
            }
            for key in keys
            if a[key][1] != b[key][1]
        ],
    }


def _posed(design):
    origin = design.board.origin
    return {
        c.designator: {
            "xy_mm": [c.pcb_pos.x - origin.x, c.pcb_pos.y - origin.y],
            "angle_deg": c.pcb_rotation % 360,
            "side": c.layer,
        }
        for c in design.components
    }


def _layout(a, b):
    before, after = _posed(a), _posed(b)
    changed = []
    for ref in sorted(before.keys() & after.keys()):
        p, q = before[ref], after[ref]
        distance = dist(p["xy_mm"], q["xy_mm"])
        angle = (q["angle_deg"] - p["angle_deg"] + 180) % 360 - 180
        if distance > 1e-5 or abs(angle) > 1e-5 or p["side"] != q["side"]:
            changed.append({"ref": ref, "distance_mm": round(distance, 6), "before": p, "after": q})
    return changed


def _measure(copper):
    lengths = Counter()
    for track in copper["tracks"]:
        lengths[track["net"]] += dist(track["start"], track["end"])
    return lengths, Counter(v["net"] for v in copper["vias"])


def _routing(a, b):
    routes = [Eprj3IO.read_copper(board) for board in (a, b)]
    compared = compare_copper(
        *routes,
        origins=[(board.board.origin.x, board.board.origin.y) for board in (a, b)],
        expected=[{n.net_name for n in board.nets if len(n.nodes) > 1} for board in (a, b)],
    )
    if compared["status"] != "compared":
        raise ValueError("缺少逐网铜连接证据")
    (old, old_vias), (new, new_vias) = map(_measure, routes)

    def change(x, y, v, w):
        return {
            "length_before_mm": round(x, 6),
            "length_after_mm": round(y, 6),
            "length_delta_mm": round(y - x, 6),
            "vias_before": v,
            "vias_after": w,
            "via_delta": w - v,
        }

    return {
        "source": "pcb",
        **change(fsum(old.values()), fsum(new.values()), old_vias.total(), new_vias.total()),
        "changed_nets": compared["changed_nets"],
        "preserved_nets": compared["preserved_nets"],
        "tolerance_mm": compared["tolerance_mm"],
        "by_net": {
            k: change(old[k], new[k], old_vias[k], new_vias[k]) for k in compared["changed_nets"]
        },
    }


def _terminals(parts):
    return {
        f"{ref}.{pin}": value for ref, part in parts.items() for pin, value in part["pins"].items()
    }


def _difference(a: VerifiedGeneration, b: VerifiedGeneration):
    left, right = a.parts, b.parts
    old, new = _terminals(left), _terminals(right)
    return {
        **_choices(a.assembly, b.assembly),
        "added": {r: right[r] for r in sorted(right.keys() - left.keys())},
        "removed": {r: left[r] for r in sorted(left.keys() - right.keys())},
        "bom": [
            {"ref": r, "field": k, "before": left[r][k], "after": right[r][k]}
            for r in sorted(left.keys() & right.keys())
            for k in ("name", "value", "package")
            if left[r][k] != right[r][k]
        ],
        "terminals": [
            {"terminal": k, "before": old.get(k), "after": new.get(k)}
            for k in sorted(old.keys() | new.keys())
            if k not in old or k not in new or old[k] != new[k]
        ],
        "board_changed": a.pcb.board != b.pcb.board,
        "enclosure_record_changed": a.files.hashes.get(ENCLOSURE) != b.files.hashes.get(ENCLOSURE),
        "layout": _layout(a.pcb, b.pcb),
        "copper": _routing(a.pcb, b.pcb),
    }


def _summary(report, text):
    physical = report.get("requirement_check", {}).get("physical") or {}
    return {
        "wish_sha256": sha256(text.encode()),
        "physical_summary": {
            key: physical[key]
            for key in ("status", "counts", "pending", "physical_verified")
            if key in physical
        },
        **{
            k: report[k]
            for k in (
                "passed",
                "error",
                "method",
                "source",
                "local_evidence",
                "response_verified",
                "weight_sha256",
                "response_hashes",
                "request_seconds",
                "parts",
                "terminals",
                "logical_nets",
                "topology_sha256",
                "selection_sha256",
                "terminal_review",
                "requested",
                "program",
                "checks",
                "geometry",
            )
            if k in report
        },
    }


def compare_generations(folder, wish, other, other_wish, *, require_local=False):
    """Both proofs must hold over the same inspection interval. No saving or inference."""
    before, a = inspect_generation(folder, wish, require_local=require_local)
    after, b = inspect_generation(other, other_wish, require_local=require_local)
    result = {
        "passed": False,
        "both_local": False,
        "before": _summary(before, wish),
        "after": _summary(after, other_wish),
        "scope": "后项减前项。只比较两次新板生成的共同选择和盘上结果。材料一致性不能证明独立推理、改版兼容性或生产可用性。",
    }
    if a is None or b is None:
        result["error"] = "至少一份生成结果未通过独立核验，停止对比。"
        return result
    try:
        if a.folder.samefile(b.folder):
            result["error"] = "请提供两个不同的生成目录。"
            return result
        delta = _difference(a, b)
        if not (a.unchanged() and b.unchanged()):
            result["error"] = "复算期间交付文件发生变化，停止对比。"
            return result
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError):
        result["error"] = "生成记录有变化或缺少可比的铜线和器件证据，停止对比。"
        return result
    result.update(
        passed=True,
        both_local=before["local_evidence"] and after["local_evidence"],
        same_wish=wish == other_wish,
        same_method=before["method"] == after["method"],
        same_weight=bool(before["weight_sha256"])
        and before["weight_sha256"] == after["weight_sha256"],
        same_responses=bool(before["response_hashes"])
        and before["response_hashes"] == after["response_hashes"],
        same_artifacts=a.files.hashes == b.files.hashes,
        difference=delta,
    )
    return result
