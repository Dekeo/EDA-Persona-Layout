"""Sufficient witnesses that particular nets must change throughout a window.

The landing moves on one board axis. Its union over a closed interval is one
rectangle. Every interior contact in any position is inside that rectangle.
For spacing, the distance between translated convex sets is convex: interpolate
a closest pair at each end. The interpolated pair is feasible at the same
fraction of travel, and the triangle inequality bounds their distance. Only
the *same* old primitive with the *same* pad can supply both end distances.
Neither test establishes routability or permits an edit.
"""

from dataclasses import replace
from math import isfinite

from ..placement.copper_clearance import EPS, Shape
from .b5_impact import _inset


def _valid(*values):
    return all(type(v) in (int, float) and isfinite(v) for v in values)


def _shift(pad, axis, by, extension=0):
    center = list(pad.center)
    center[axis] += by
    dimension = "height" if axis else "width"
    return replace(pad, center=tuple(center), **{dimension: getattr(pad, dimension) + extension})


def _shape(pad):
    x, y = pad.center
    w, h = pad.width / 2, pad.height / 2
    corners = ((x - w, y - h), (x + w, y - h), (x + w, y + h), (x - w, y + h), (x - w, y - h))
    return Shape(f"{pad.ref}.{pad.number}", pad.net, (1,), corners, 0)


def _copper(old):
    for row in old["tracks"]:
        if row["layer"] != 1:
            continue
        a, b = sorted((tuple(row["start"]), tuple(row["end"])))
        yield Shape("track", row["net"], (1,), (a, b), row["width"] / 2)
    for via in old["vias"]:
        p = tuple(via["center"])
        yield Shape("via", via["net"], (1, 2), (p, p), via["diameter"] / 2)


def _rounded(value):
    return round(value, 10) + 0.0


def _feature(item):
    return {
        "kind": item.key,
        "start_mm": list(item.points[0]),
        "end_mm": list(item.points[1]),
        "radius_mm": _rounded(item.radius),
    }


def _witnesses(pad, lo, hi, axis, copper, limit):
    positions = [_shift(pad, axis, at) for at in (lo, hi)]
    ends = list(map(_shape, positions))
    swept = _shift(pad, axis, (lo + hi) / 2, hi - lo)
    x0, y0, x1, y1 = _shape(swept).bounds()
    base = {
        "pad": f"{pad.ref}.{pad.number}",
        "pad_net": pad.net,
        "centers_mm": [list(map(_rounded, p.center)) for p in positions],
        "size_mm": [_rounded(pad.width), _rounded(pad.height)],
        "swept_mm": [list(map(_rounded, p)) for p in ((x0, y0), (x1, y1))],
    }
    conflicts = {}
    contacts = []
    for item in copper:
        if item.net == pad.net:
            if item.key == "track":
                a, b = item.points
                depth, _ = _inset(swept, {"start": a, "end": b})
                contacts.append((depth, item))
            continue
        u, v, w, h = item.bounds()
        if u > x1 + limit or w < x0 - limit or v > y1 + limit or h < y0 - limit:
            continue
        gaps = [item.gap(end) for end in ends]
        # Use the same conservative comparison as nearby_copper. Near-equality
        # cannot justify a strictly unavoidable conflict.
        if max(gaps) >= limit - EPS:
            continue
        rank = (max(gaps), item.key, item.points, item.radius)
        if item.net not in conflicts or rank < conflicts[item.net][0]:
            conflicts[item.net] = (
                rank,
                {
                    **base,
                    **_feature(item),
                    "net": item.net,
                    "reason": "spacing",
                    "gaps_mm": list(map(_rounded, gaps)),
                    "gap_upper_bound_mm": _rounded(max(gaps)),
                },
            )
    best, segment = max(
        contacts,
        key=lambda pair: (pair[0], pair[1].points, -pair[1].radius),
        default=(None, None),
    )
    if best is None or best <= 0:
        draw = {}
        if segment:
            a, b = segment.points
            draw = {
                **_feature(segment),
                "insets_mm": [_inset(p, {"start": a, "end": b})[0] for p in positions],
            }
        yield {
            **base,
            **draw,
            "net": pad.net,
            "reason": "contact",
            "tested": len(contacts),
            "max_swept_inset_mm": best,
        }
    for net in sorted(conflicts):
        yield conflicts[net][1]


def axis_lower_bound(pads, old, window, *, ref, spacing_mm, protected=()):
    """Analytic lower bound on changes for strict centreline entry and spacing."""
    lo, hi = window["low_mm"], window["high_mm"]
    if (
        window["axis"] not in ("X", "Y")
        or not _valid(lo, hi, spacing_mm)
        or lo > hi
        or spacing_mm <= 0
    ):
        raise ValueError("区间下界需要有限有序的沿轴区间和正间距")
    axis = ("X", "Y").index(window["axis"])
    lands = [p for p in pads if p.ref == ref]
    if not lands or any(
        not p.net
        or tuple(p.layers) != (1,)
        or p.shape != "RECT"
        or p.local_size
        or p.drill_diameter
        or not _valid(p.width, p.height, *p.center)
        or min(p.width, p.height) <= 0
        for p in lands
    ):
        raise ValueError("区间下界仅核对有网络的顶贴正交矩形焊盘")
    items = list(_copper(old))
    if any(
        not i.net or not _valid(i.radius, *i.points[0], *i.points[1]) or i.radius <= 0
        for i in items
    ):
        raise ValueError("区间下界缺少旧线或过孔的完整尺寸")
    witnesses = [
        w
        for pad in sorted(lands, key=lambda p: (p.number, p.center, p.net))
        for w in _witnesses(pad, lo, hi, axis, items, spacing_mm)
    ]
    required = sorted({w["net"] for w in witnesses})
    return {
        "axis": window["axis"],
        "low_mm": lo,
        "high_mm": hi,
        "spacing_mm": spacing_mm,
        "witnesses": witnesses,
        "required_nets": required,
        "lower_bound": len(required),
        "protected_conflicts": sorted(set(protected).intersection(required)),
        "writable": False,
    }


def verify_bound(bound, point):
    """Never credit a grid result that contradicts the continuous witnesses."""
    if point["status"] == "checked" and set(bound["required_nets"]) - set(point["changed_nets"]):
        raise ValueError("采样结果与沿边区间的改网数下界冲突")
