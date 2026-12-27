"""A second placement on unchanged copper for a single two-pad part.

For a straight track on a rectangular land we measure the signed distance
from the nearest centreline point to the land boundary minus half the trace
width. This is a routing comparison, not an electrical or fabrication rule.
"""

from dataclasses import replace
from itertools import product

from ..core.models import Point2D
from .autorouter import ViaSpec, verify_copper_paths
from .continuity import EPS, retained_contacts
from .copper_clearance import mounting_frame, require_clearance
from .metrics import evaluate_layout
from .silkscreen import plan_silkscreen


def _distance(value, a, b):
    return max(min(a, b) - value, value - max(a, b), 0.0)


def _options(ref, pads, tracks):
    lands = [p for p in pads if p.ref == ref]
    if len(lands) != 2 or len({p.number for p in lands}) != 2:
        return []
    options = []
    for pad in sorted(lands, key=lambda p: p.number):
        if not pad.net or pad.shape != "RECT" or pad.local_size or len(pad.layers) != 1:
            return []
        candidates = []
        for t in tracks:
            if t["net"] != pad.net or t["layer"] not in pad.layers:
                continue
            a, b = t["start"], t["end"]
            if a[0] != b[0] and a[1] != b[1]:
                continue
            inset = min(
                pad.width / 2 - _distance(pad.center[0], a[0], b[0]),
                pad.height / 2 - _distance(pad.center[1], a[1], b[1]),
            )
            if inset >= -EPS:
                candidates.append((inset - t["width"] / 2, pad, t))
        if not candidates or len(candidates) > 16:
            return []
        options.append(candidates)
    return options


def landing_measurements(ref, pads, tracks):
    """Best existing track contact per land, then the smaller of the two reserves."""
    options = _options(ref, pads, tracks)
    if not options:
        return None
    rows = []
    for candidates in options:
        reserve, pad, t = max(candidates, key=lambda v: v[0])
        rows.append(
            {
                "pad": f"{ref}.{pad.number}",
                "net": pad.net,
                "layer": t["layer"],
                "width_mm": t["width"],
                "inset_mm": round(reserve + t["width"] / 2, 7),
                "reserve_mm": round(reserve, 7),
            }
        )
    return {"ref": ref, "pads": rows, "minimum_mm": min(r["reserve_mm"] for r in rows)}


def _interval(pad, track, axis):
    # Along a single axis the available reserve is min(x-lo, hi-x, cap).
    # cap includes the orthogonal distance to the finite segment, not its extension.
    i, j = axis, 1 - axis
    c = pad.center
    a, b = track["start"], track["end"]
    half = (pad.width / 2, pad.height / 2)
    r = track["width"] / 2
    lo = min(a[i], b[i]) - c[i] - half[i] + r
    hi = max(a[i], b[i]) - c[i] + half[i] - r
    cap = min(half[i], half[j] - _distance(c[j], a[j], b[j])) - r
    return lo, hi, cap


def _shifts(options, axis):
    shifts = set()
    for pair in product(*options):
        ranges = [_interval(pad, track, axis) for _, pad, track in pair]
        lo = max(x for x, _, _ in ranges)
        hi = min(x for _, x, _ in ranges)
        best = min((hi - lo) / 2, *(cap for _, _, cap in ranges))
        if best <= EPS:
            continue
        # The unconstrained best can be at a wall. Also try shorter shifts
        # with a positive reserve, without moving any other part.
        for fraction in (1, 0.75, 0.5, 0.25, 0.125):
            margin = best * fraction
            dx = min(max(lo + margin, 0), hi - margin)
            if abs(dx) > 1e-5:
                shifts.add(round(dx, 7))
    return shifts


def balance_placement(design, copper, contact, footprints, rules, geometry_errors):
    """Try both axes independently. Keep every wire and via of the reference candidate."""
    ref = contact["ref"]
    part = design.get_component(ref)
    pads = footprints(design)
    tracks = copper["tracks"]
    options = _options(ref, pads, tracks)
    if not options or part.is_user_facing or part.role in {"connector", "mounting_hole"}:
        raise ValueError("微调只核对两只矩形表贴焊盘与同层直线相接的内部器件")
    before = landing_measurements(ref, pads, tracks)
    # Rank translations on the two lands alone. Building a complete layout for
    # every pair of possible contacts would multiply the peak memory footprint.
    lands = [p for p in pads if p.ref == ref]
    moves = []
    for axis in (0, 1):
        for delta in _shifts(options, axis):
            dx, dy = (delta, 0.0) if axis == 0 else (0.0, delta)
            actual = [replace(p, center=(p.center[0] + dx, p.center[1] + dy)) for p in lands]
            after = landing_measurements(ref, actual, tracks)
            if not after or after["minimum_mm"] <= max(EPS, before["minimum_mm"]):
                continue
            touches = retained_contacts(design, actual, tracks, {ref}, {contact["net"]})
            if not any(
                all(t[k] == contact[k] for k in ("pad", "layer", "start", "end", "width_mm"))
                and t.get("edge_review") is False
                for t in touches
            ):
                continue
            moves.append((-after["minimum_mm"], abs(delta), dx, dy))
    reasons = []
    for _, _, dx, dy in sorted(moves)[:24]:
        candidate = design.layout_copy()
        changed = candidate.get_component(ref)
        changed.pcb_pos = Point2D(x=part.pcb_pos.x + dx, y=part.pcb_pos.y + dy)
        actual = footprints(candidate)
        after = landing_measurements(ref, actual, tracks)
        if not after or after["minimum_mm"] <= max(EPS, before["minimum_mm"]):
            continue
        if not evaluate_layout(candidate, rules).feasible or geometry_errors(candidate):
            reasons.append("原壳、限高或布局冲突")
            continue
        try:
            physical, _ = mounting_frame(candidate, rules)
            require_clearance(
                physical, actual, copper, corner_radius_mm=footprints.corner_radius_mm
            )
            verify_copper_paths(candidate, actual, copper)
        except ValueError as exc:
            reasons.append(str(exc))
            continue
        candidate.metadata["silkscreen"] = plan_silkscreen(
            candidate, actual, [ViaSpec(**v) for v in copper["vias"]]
        )
        return candidate, {
            "ref": ref,
            "net": contact["net"],
            "shift_mm": [dx, dy],
            "before": before,
            "after": after,
        }
    reason = reasons[0] if reasons else "两脚无法同时增加到正余量"
    raise ValueError(f"{ref} 保持全部走线和过孔的微调未找到可行位姿。{reason}")
