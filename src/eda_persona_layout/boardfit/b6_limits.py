"""A one-dimensional, read-only study at a fixed PCB datum.

The B5 aligned pose may change two coordinates. This calculation never
borrows that pose, any sampled copper, or the right to write a project.
All interval decisions precede conversion to JSON numbers.
"""

import re
from decimal import Decimal, localcontext
from math import isfinite

from ..mechanical.port import ASSEMBLY_CLEARANCE_MM, Placement
from .b6_evidence import UNVERIFIED, evidence, field_group
from .b6_vertical import vertical_study
from .port_fit import lateral_bounds

_ZERO = Decimal(0)
_DECIMAL = re.compile(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
_SIGNED = re.compile(r"[+-]?" + _DECIMAL.pattern)
_LABELS = {
    "center": "对中误差",
    "left": "插口左侧",
    "right": "插口右侧",
    "plug_left": "插头左侧",
    "plug_right": "插头右侧",
    "board_low": "板边起点",
    "board_high": "板边终点",
}


def _d(value):
    return Decimal(str(value))


def _number(value):
    return None if value is None else float(value or 0)


def _numbers(values):
    return {k: _number(v) for k, v in values.items()}


def _millimetres(value, *, signed):
    if value is None:
        return None
    what = "选点位移" if signed else "位移上限"
    reason = (
        what + ("须为有限" if signed else "须为非负有限") + "的十进制毫米数，请勿附单位或其他字符"
    )
    if type(value) is str:
        pattern = _SIGNED if signed else _DECIMAL
        if not 0 < len(value) <= 64 or not pattern.fullmatch(value):
            raise ValueError(reason)
    elif type(value) not in (int, float) or (type(value) is int and value.bit_length() > 1024):
        raise ValueError(reason)
    amount = _d(value)
    if not amount.is_finite() or (not signed and amount.is_signed()):
        raise ValueError(reason)
    if not isfinite(float(amount)) or _d(float(amount)) != amount:
        raise ValueError(what + "的小数精度或范围超出支持，请保留可复核的毫米值")
    return amount or _ZERO


def shift_limit(value):
    """None, zero and positive millimetres have different meanings."""
    return _millimetres(value, signed=False)


def _balance(row):
    """Recombine disclosed terms before B5's display rounding.

    Without a deduction the result is an upper bound capable of vetoing a
    fit. A positive result with missing data cannot be used as clearance.
    """
    if any(x["mm"] is None for x in row["terms"]):
        return None

    def total(items):
        return sum(_d(x["mm"]) * _d(x["coefficient"]) for x in items if x["mm"] is not None)

    return total(row["terms"]) - total(row["deductions"])


def _axial(sheet, profiles):
    """Unchanged distance to an edge, including when another dimension is absent."""
    board, cond = sheet.board, sheet.conditions
    edge = sheet.opening.edge
    if not edge or not cond or board.layer != "top" or board.angle_deg is None:
        return
    try:
        Placement(0, 0, board.angle_deg, board.layer).check_edge(edge)
    except ValueError:
        return
    x_axis = edge in {"left", "right"}
    size = board.width_mm if x_axis else board.height_mm
    pos = board.x_mm if x_axis else board.y_mm
    if pos is None or size is None:
        return
    depth = _d(pos) if edge in {"left", "bottom"} else _d(size) - _d(pos)
    st = cond.tolerances_mm
    reference = None
    for side in ("original", "candidate"):
        profile = profiles[side]
        pattern = getattr(sheet, side).pattern
        if (pattern.mount, pattern.face, pattern.datum) != ("top-smt", "-X", "land-center"):
            continue
        rows = {
            r["key"]: r
            for r in profile["rows"]
            if r["confirmed"]
            and r["method"] != "mock"
            and (r["annotation"] or r["region"])
            and r["mm"] is not None
        }
        if "reach" not in rows:
            continue
        projection = _d(rows["reach"]["mm"]) - depth
        if side == "original":
            reference = projection
        # Omit an unknown non-negative cost only when testing for a known
        # impossibility. Missing values are also reported by evidence().
        costs = (rows["reach"]["tolerance_mm"], st.get("edge"))
        err = sum((_d(v) for v in costs if v is not None), _ZERO)
        if cond.projection_limit_mm is not None:
            free = _d(cond.projection_limit_mm) - err
            if reference is not None and side == "candidate":
                delta = projection - reference
                yield side, "recess", "插接面内缩", free + delta
                yield side, "protrusion", "插接面外凸", free - delta
            if "projection" in rows:
                drawn = rows["projection"]
                delta = abs(projection - _d(drawn["mm"]))
                allowance = free
                if drawn["tolerance_mm"] is not None:
                    allowance -= _d(drawn["tolerance_mm"])
                yield side, "datum", "插接面与图纸伸出基准", allowance - delta

        insertion = getattr(pattern, "insertion_mm", None)
        h = sheet.housing
        if None not in (
            insertion,
            h.wall_thickness_mm,
            h.xy_fit_per_side_mm,
            cond.min_tip_length_mm,
        ):
            costs = (pattern.insertion_tolerance_mm, st.get("wall"))
            exposure = _d(cond.min_tip_length_mm) - _d(insertion)
            wall = _d(h.wall_thickness_mm) + _d(h.xy_fit_per_side_mm) - projection
            losses = sum((_d(v) for v in costs if v is not None), err)
            yield (
                side,
                "plug_shoulder",
                "包胶止挡到外壁",
                exposure - wall - losses - _d(ASSEMBLY_CLEARANCE_MM),
            )


def _along(sheet, profile, side):
    """Measure at the unmodified board location, with the declared local Y sign."""
    board, slot = sheet.board, sheet.opening
    pattern = getattr(sheet, side).pattern
    if (pattern.mount, pattern.face, pattern.datum) != ("top-smt", "-X", "land-center"):
        return None
    if not slot.edge or board.layer != "top" or board.angle_deg is None:
        return None
    y_axis = slot.edge in {"left", "right"}
    along = board.y_mm if y_axis else board.x_mm
    if along is None or slot.center_along_edge_mm is None:
        return None
    row = next(r for r in profile["rows"] if r["key"] == "offset")
    if (
        not row["confirmed"]
        or row["method"] == "mock"
        or not (row["annotation"] or row["region"])
        or row["mm"] is None
    ):
        return None
    try:
        pose = Placement(0, 0, board.angle_deg, board.layer)
        pose.check_edge(slot.edge)
    except ValueError:
        return None
    sign = pose.vector(0, 1)[1 if y_axis else 0]
    return _d(along) + _d(row["mm"]) * _d(sign) - _d(slot.center_along_edge_mm)


def _fixed_original(sheet, profiles, checks):
    """A known contradiction at the original part survives incomplete candidate data."""
    error = _along(sheet, profiles["original"], "original")
    if error is None:
        return
    center = _balance(checks["center"])
    yield "original", "center_position", "原位对中", center - abs(error)
    for key, prefix in (("mouth_width", ""), ("plug_width", "plug_")):
        span = _balance(checks[key])
        if span is not None:
            for edge, offset in (("left", error), ("right", -error)):
                yield "original", prefix + edge, _LABELS[prefix + edge], span / 2 + offset


def _conflicts(sheet, profiles, independent, blocked):
    def check(side, key, title, gap):
        if gap is not None and gap < 0:
            subject = "原件" if side == "original" else "候选"
            blocked[f"{side}.limits.{key}"] = (
                f"{subject} · {title}至少差 {(-gap).normalize():f} mm，沿板边平移不能消除。"
            )

    for side, part in independent.items():
        for key, row in part["checks"].items():
            check(side, key, row["label"], _balance(row))
    for entry in _axial(sheet, profiles):
        check(*entry)
    for entry in _fixed_original(sheet, profiles, independent["original"]["checks"]):
        check(*entry)


def _window(sheet, profiles, checks):
    board = sheet.board
    slot = sheet.opening
    y_axis = slot.edge in {"left", "right"}
    along = _d(board.y_mm if y_axis else board.x_mm)
    length = _d(board.height_mm if y_axis else board.width_mm)
    error = _along(sheet, profiles["candidate"], "candidate")
    if error is None:
        raise ValueError("缺少已确认的沿边基准与读数")
    margins = {}
    for key, prefix in (("mouth_width", ""), ("plug_width", "plug_")):
        room = _balance(checks[key]) / 2
        margins[prefix + "left"] = {"remaining_mm": room + error}
        margins[prefix + "right"] = {"remaining_mm": room - error}
    lows, highs = lateral_bounds(error, _balance(checks["center"]), margins)
    lows["board_low"], highs["board_high"] = -along, length - along
    return error, lows, highs


def _point(position, limit, error, lows, highs):
    clearance = {k: position - v for k, v in lows.items()}
    for key, bound in highs.items():
        remaining = bound - position
        clearance[key] = min(clearance.get(key, remaining), remaining)
    margin = min(clearance.values())
    left = None if limit is None else limit - abs(position)
    return {
        "shift_mm": _number(position),
        "residual_mm": _number(position + error),
        "remaining_mm": _number(margin),
        "limit_remaining_mm": _number(left),
        "within_limit": left is None or left >= 0,
        "clear": margin >= 0,
        "boundary": margin == 0,
        "active": [k for k, v in clearance.items() if v == margin],
        "clearance": _numbers(clearance),
    }


def _probe(position, limit, status, point=None, allowed=None):
    """Project the requested point on the unrounded intersection, not the centred optimum."""
    left = None if limit is None else limit - abs(position)
    probe = {
        "status": status,
        "writable": False,
        "shift_mm": _number(position),
        "limit_remaining_mm": _number(left),
        "within_limit": left is None or left >= 0,
        "over_limit_mm": None if left is None else _number(max(_ZERO, -left)),
        "clear": None,
        "feasible": False,
        "boundary": None,
        "active": [],
        "clearance": {},
        "remaining_mm": None,
        "residual_mm": None,
        "geometry_gap_mm": None,
        "nearest_mm": None,
        "correction_mm": None,
    }
    if point is None:
        return probe
    probe.update(point)
    if not point["within_limit"]:
        probe["status"] = "limit" if point["clear"] else "both"
    elif not point["clear"]:
        probe["status"] = "geometry"
    else:
        probe["status"] = "boundary" if point["boundary"] else "inside"
        probe["feasible"] = True
    probe["geometry_gap_mm"] = max(0.0, -point["remaining_mm"])
    if allowed is not None:
        low, high = allowed
        nearest = min(high, max(low, position))
        probe.update(nearest_mm=_number(nearest), correction_mm=_number(nearest - position))
    return probe


def _study(result, sheet, profiles, independent, limit, probe):
    error, lows, highs = _window(sheet, profiles, independent["candidate"]["checks"])
    low, high = max(lows.values()), min(highs.values())
    center = -error
    if low > high:
        result["blockers"].append(
            {
                "field": "opening.edge",
                "message": "插接面要求和板边范围没有交集，核对开孔位置与封装原点。",
            }
        )
        result["status"] = "blocked"
        return

    def point(position):
        return _point(position, limit, error, lows, highs)

    closest = max(low, min(_ZERO, high))
    allowed_low = low if limit is None else max(low, -limit)
    allowed_high = high if limit is None else min(high, limit)
    result.update(
        geometry={
            "low_mm": _number(low),
            "high_mm": _number(high),
            "center_mm": _number(center),
            "low_constraints": _numbers(lows),
            "high_constraints": _numbers(highs),
            "active_low": [k for k, v in lows.items() if v == low],
            "active_high": [k for k, v in highs.items() if v == high],
        },
        original=point(_ZERO),
        centered=point(center),
        min_mm=_number(abs(closest)),
        closest=point(closest),
        center_permitted=allowed_low <= center <= allowed_high,
        shortfall_mm=0.0,
    )
    if allowed_low > allowed_high:
        result.update(status="shortfall", shortfall_mm=_number(abs(closest) - limit))
    else:
        result.update(
            status="within",
            intersection=[_number(allowed_low), _number(allowed_high)],
            best=point(min(allowed_high, max(allowed_low, center))),
        )
    if probe is not None:
        allowed = None if allowed_low > allowed_high else (allowed_low, allowed_high)
        result["probe"] = _probe(probe, limit, result["status"], point(probe), allowed)


def travel_study(sheet, profiles, independent, findings, limit, *, probe_mm=None):
    """Limit is a validated unsigned Decimal, never an engineering approval."""
    probe = _millimetres(probe_mm, signed=True)
    missing, blocked = evidence(sheet, profiles, findings)
    edge = sheet.opening.edge
    axis = None if not edge else "Y" if edge in {"left", "right"} else "X"
    with localcontext() as context:
        # Cover the full span between finite JSON doubles without rounding
        # a tiny tolerance away when it is added to a much larger dimension.
        context.prec = 660
        vertical = vertical_study(sheet, independent)
        if vertical["conflict"]:
            blocked["housing.limits.shared_height"] = vertical["conflict"]
        _conflicts(sheet, profiles, independent, blocked)
        result = {
            "unit": "mm",
            "writable": False,
            "axis": axis,
            "edge": edge,
            "limit_mm": _number(limit),
            "status": "blocked" if blocked else "missing",
            "geometry": None,
            "vertical": vertical,
            "min_mm": None,
            "closest": None,
            "best": None,
            "original": None,
            "centered": None,
            "center_permitted": None,
            "intersection": None,
            "shortfall_mm": None,
            "blockers": [{"field": k, "message": v} for k, v in blocked.items()],
            "missing": [
                {"field": k, "message": v, "group": field_group(k)} for k, v in missing.items()
            ],
            "labels": dict(_LABELS),
            "unverified": list(UNVERIFIED),
            "method": "沿板边单轴平移，保持法向距离、安装面和角度。正值朝板坐标增大的方向。仅按当前表试算，不签发计划。",
        }
        if not missing and not blocked:
            _study(result, sheet, profiles, independent, limit, probe)
        if probe is not None and "probe" not in result:
            result["probe"] = _probe(probe, limit, result["status"])
    return result
