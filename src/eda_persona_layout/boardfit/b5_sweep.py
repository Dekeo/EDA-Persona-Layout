"""One-axis sensitivity study for the synthetic BoardFit 6+4 fixture.

The analytic interval concerns the aperture and the plug envelope only. Each
micrometre sample is a separate routing trial from the same frozen board.
This module never issues a plan or calls a project writer.
"""

from collections import Counter
from dataclasses import dataclass, replace
from itertools import groupby
from math import ceil, floor

from ..core.revision_meta import digest
from ..eda.eprj3 import Eprj3IO
from ..eda.saved_pads import Footprints
from ..mechanical.port import Mouth, Placement
from ..placement.local_revision import apply_target_poses
from .b5_axis_bound import axis_lower_bound, verify_bound
from .b5_impact import contact_review, copper_witnesses, pending_evidence
from .b5_installation import draft_gaps, installation
from .b5_review import fixture_pair
from .panel import rules_for
from .port_records import inspect_record, port_conditions
from .replacement import _lock_poses, _project, _slot, route_exchange
from .store import StalePlan
from .verification import geometry, verify_saved_design

KEYS = ("direct", "negative", "shift")
SCOPE = (
    "合成原板。只改变 J1 沿开孔边的一个坐标，保持法向距离、角度、安装面及其他器件不动。"
    "解析区间仅含尺寸、公差与插头包络。逐点独立复核装配几何、重新试布和离线连通。"
    "不代表两采样点之间全部可行、全局最优、原生检查或实物可装。试算永不授权写入。"
)


def _mm(number):
    return round(number, 8) + 0.0


def lateral_window(value):
    """Intersect signed half spaces at the existing position, positive along the board axis."""
    margins = value["margins"]
    center = value["center_limit_mm"] - margins["center"]["uncertainty_mm"]
    error = value["along_error_mm"]
    lows = {"center": -center - error}
    highs = {"center": center - error}
    for prefix in ("", "plug_"):
        left, right = prefix + "left", prefix + "right"
        if left in margins and right in margins:
            lows[left] = -margins[left]["remaining_mm"]
            highs[right] = margins[right]["remaining_mm"]
    low = _mm(max(lows.values()))
    high = _mm(min(highs.values()))
    fixed = [
        k
        for k, row in margins.items()
        if k not in lows and k not in highs and row["remaining_mm"] < 0
    ]
    return {
        "axis": "Y" if value["edge"] in {"left", "right"} else "X",
        "center_mm": _mm(-error),
        "low_mm": low,
        "high_mm": high,
        "low_constraints": {key: _mm(v) for key, v in lows.items()},
        "high_constraints": {key: _mm(v) for key, v in highs.items()},
        "independent_conflicts": fixed,
        "possible": not fixed and low <= high,
    }


def _limit(value, *, lower):
    micrometres = round(value * 1000, 5)
    return ceil(micrometres) if lower else floor(micrometres)


@dataclass
class Sweep:
    draft: object
    rules: object
    footprint: object
    slot: object
    old: dict
    new: dict
    conditions: dict
    scope: dict
    old_copper: dict
    info: dict
    base: Placement

    @classmethod
    def prepare(cls, draft, ranking, key):
        if key not in KEYS or ranking.get("synthetic") is not True:
            raise ValueError("只支持已核验的三种十焊盘合成件试算")
        frozen = {k: v for k, v in ranking.items() if k not in ("review_digest", "advice")}
        if (
            digest(frozen) != ranking.get("review_digest")
            or draft.generation != ranking["generation"]
        ):
            raise StalePlan("位移试算需要同一版比选记录")
        scope = ranking["scope"]
        if pending := draft_gaps(draft):
            raise ValueError("位移试算缺完整原壳 · " + " / ".join(pending))
        item = next(row for row in ranking["candidates"] if row["key"] == key)
        if (
            draft.design.project_name != "BoardFit-Synthetic-10"
            or scope["ref"] != "J1"
            or scope["locked"]
            or (scope["requested_models"] and item["model"] not in scope["requested_models"])
            or item["model"] in scope["excluded_models"]
            or not item["states"]
            or any(
                scope[k] != getattr(draft, k) for k in ("source_hash", "shell_hash", "base_hash")
            )
        ):
            raise StalePlan("请使用同一合成原板和允许位移的比选结果")
        data = fixture_pair(key)
        old, new = (inspect_record(data[which]) for which in ("old", "new"))
        if item["records_digest"] != digest([old["record"], new["record"]]):
            raise StalePlan("合成候选或原件尺寸与比选记录不一致")
        conditions = port_conditions(draft.original_fields).get("J1", {})
        if conditions != ranking["source"]["conditions"]:
            raise StalePlan("原壳公差与比选记录不一致")
        design, spec = draft.design, draft.spec
        ref = "J1"
        verify_saved_design(design)
        slot = _slot(spec, ref)
        base = Placement.on_board(design.get_component(ref), design.board)
        bound = scope["threshold_mm"]
        prior = _project(old, base, spec, slot, bound, old["mm"]["projection"], conditions)
        fit = installation(
            design, spec, ref, measured=prior, conditions=conditions, threshold_mm=bound
        )
        if fit["issues"] or fit["pending"]:
            raise ValueError("原板安装限制未通过 · " + " / ".join(fit["issues"] + fit["pending"]))
        direct = _project(new, base, spec, slot, bound, prior["projection_mm"], conditions)
        window = lateral_window(direct)
        if not prior["ok"] or not window["possible"]:
            raise ValueError("原装不满足，或只靠沿边平移无法解决固定方向冲突")
        start = _limit(window["low_mm"], lower=True) - 1
        stop = _limit(window["high_mm"], lower=False) + 1
        footprint = Footprints.read(design)
        copper = Eprj3IO.read_copper(design)
        lower_bound = axis_lower_bound(
            footprint(design),
            copper,
            window,
            ref=ref,
            spacing_mm=design.dfm.min_trace_spacing_mm,
            protected=scope["protected_nets"],
        )
        info = {
            "key": key,
            "model": item["model"],
            "ref": ref,
            "axis": window["axis"],
            "window": window,
            "axis_bound": lower_bound,
            "from_um": start,
            "to_um": stop,
            "step_um": 1,
            "center_um": round(window["center_mm"] * 1000),
            "picked_um": (
                round(item["delta_mm"][int(window["axis"] == "Y")] * 1000)
                if item.get("delta_mm") is not None
                else None
            ),
            "review_digest": ranking["review_digest"],
            "origin_mm": [_mm(base.x), _mm(base.y)],
            "projection_mm": prior["projection_mm"],
            "old_hash": draft.base_hash,
            "shell_hash": draft.shell_hash,
            "records_digest": item["records_digest"],
            "locked_nets": scope["protected_nets"],
            "max_shift_mm": scope.get("max_shift_mm"),
            "net_count": len(design.nets),
            "fixed_components": len(design.components) - 1,
            "threshold_mm": bound,
            "scope": SCOPE,
            "writable": False,
        }
        return cls(
            draft,
            rules_for(design, spec, draft.zones),
            footprint,
            slot,
            old,
            new,
            conditions,
            scope,
            copper,
            info,
            base,
        )

    def sample(self, um):
        """Run one fresh, read-only trial without consuming a previous point's A* result."""
        if type(um) is not int or not self.info["from_um"] <= um <= self.info["to_um"]:
            raise ValueError("请按 0.001 mm 步长选择开孔区间或紧邻边界的一个点")
        delta = um / 1000
        axis = self.info["axis"].lower()
        pose = replace(self.base, **{axis: getattr(self.base, axis) + delta})
        ref = self.info["ref"]
        design, spec = self.draft.design, self.draft.spec
        measured = _project(
            self.new,
            pose,
            spec,
            self.slot,
            self.info["threshold_mm"],
            self.info["projection_mm"],
            self.conditions,
        )
        margins = measured["margins"]
        tight = min(margins, key=lambda k: margins[k]["remaining_mm"])
        row = {
            "um": um,
            "delta_mm": delta,
            "placement_mm": measured["origin_mm"],
            "along_error_mm": measured["along_error_mm"],
            "remaining_mm": margins[tight]["remaining_mm"],
            "tightest": tight,
            "label": margins[tight]["label"],
            "center": margins["center"],
            "status": "blocked",
            "reasons": [p["message"] for p in measured["conflicts"]],
            "routed": False,
            "writable": False,
        }
        cap = self.info.get("max_shift_mm")
        if cap is not None and abs(delta) > cap:
            row["reasons"].append(f"超出文字限定的 {cap:g} mm 位移上限")
        if row["reasons"] or row["remaining_mm"] < 0:
            return row
        trial = apply_target_poses(design, _lock_poses(design, ref, pose))
        mouth = Mouth.from_mm(self.new["mm"])
        trial.get_component(ref).height_mm = mouth.body_height
        errors, _, assembly = geometry(
            trial,
            spec,
            self.rules,
            self.info["threshold_mm"],
            mouths={ref: mouth},
            plug_overrides={ref: self.conditions["plug"]},
        )
        plug = next((a for a in assembly["interfaces"] if a["ref"] == ref), {})
        if not plug.get("plug_clearance_verified"):
            errors.append("接口插头扫掠未通过")
        if errors:
            row["reasons"].extend(dict.fromkeys(errors))
            return row
        try:
            result = route_exchange(
                design,
                trial,
                anchored=True,
                pads_for=self.footprint,
                protected=self.scope["protected_nets"],
                rules=self.rules,
            )
        except ValueError as exc:
            row["reasons"].append(str(exc))
            return row
        changed = result["changed_nets"]
        if set(changed) - set(self.scope["allowed_nets"]) or result["other_nets"]:
            raise ValueError("试算改动了未授权的网络")
        copper = trial.metadata["routing"]
        proof = copper_witnesses(trial, self.old_copper, copper, ref, changed)
        row["reasons"].extend(pending_evidence(proof))
        row.update(
            status="review" if row["reasons"] else "checked",
            routed=True,
            moved=result["moved"],
            changed_nets=changed,
            other_nets=result["other_nets"],
            preserved_nets=sorted({n.net_name for n in design.nets} - set(changed)),
            track_length_mm=result["track_length_mm"],
            via_count=result["via_count"],
            unrouted_pairs=len(copper["unrouted_pairs"]),
            required_nets=proof["required_nets"],
            contact_review=contact_review(proof),
            contacts=proof["contacts"],
            spacing_mm=proof["limit_mm"],
            plug_verified=True,
        )
        verify_bound(self.info["axis_bound"], row)
        return row

    def collect(self):
        """Sweep the opening bounds, and one failing grid point beyond each bound."""
        start, end = self.info["from_um"], self.info["to_um"]
        rows = [self.sample(i) for i in range(start, end + 1)]
        return {"info": self.info, "summary": summarize(rows), "samples": rows}


def verify_position(data, audit):
    """Bind the selected grid point to the independently read-back saved board."""
    info = data["info"]
    point = next((r for r in data["samples"] if r["um"] == info["picked_um"]), None)
    if not point or point["status"] != "checked" or not audit["passed"]:
        raise ValueError("比选位置缺少通过的试布与磁盘复核")
    verify_bound(info["axis_bound"], point)
    if (
        info["old_hash"] != audit["base_hash"]
        or info["shell_hash"] != audit["shell_hash"]
        or any(info[k] != audit[k] for k in ("records_digest", "net_count", "fixed_components"))
        or abs(point["delta_mm"]) != audit["displacement_mm"]
        or point["placement_mm"] != audit["measured"]["origin_mm"]
        or point["along_error_mm"] != audit["measured"]["along_error_mm"]
        or point["remaining_mm"] != audit["worst_remaining_mm"]
        or point["contacts"] != audit["necessary_changes"]["contacts"]
        or point["required_nets"] != audit["necessary_changes"]["required_nets"]
        or point["contact_review"] != audit["connector_trace_review"]
        or any(
            point[k] != audit[k]
            for k in (
                "moved",
                "changed_nets",
                "other_nets",
                "preserved_nets",
                "track_length_mm",
                "via_count",
                "unrouted_pairs",
            )
        )
    ):
        raise ValueError("比选位置与保存后的焊盘、铜线、装配或基准读数不一致")
    return audit["observed_hash"]


def summarize(rows):
    def key(row):
        return row["status"], row.get("changed_nets")

    def best(eligible):
        return min(
            eligible,
            key=lambda p: (
                len(p["changed_nets"]),
                abs(p["um"]),
                p["track_length_mm"],
                p["via_count"],
            ),
            default={},
        ).get("um")

    intervals = []
    for (status, changes), segment in groupby(rows, key):
        points = list(segment)
        intervals.append(
            {
                "start_um": points[0]["um"],
                "end_um": points[-1]["um"],
                "status": status,
                "changed_nets": changes,
            }
        )
    checked = [row for row in rows if row["status"] == "checked"]
    routed = [row for row in rows if row["routed"]]
    return {
        "total": len(rows),
        "routed": len(routed),
        "lower_bound_equal": sum(row["changed_nets"] == row["required_nets"] for row in routed),
        "counts": dict(Counter(row["status"] for row in rows)),
        "intervals": intervals,
        "fewest_changes_um": best(checked),
        "closest_checked_um": min(checked, key=lambda p: abs(p["um"]), default={}).get("um"),
    }
