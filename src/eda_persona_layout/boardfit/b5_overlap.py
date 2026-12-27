"""A visual cross-check for one finite trace. It never changes the routing gate."""

from math import fsum, hypot, isfinite


def _clip(vertices, axis, side, limit):
    """Keep the portion in side * coordinate <= limit, in cyclic order."""
    if not vertices:
        return []
    result = []
    a = vertices[-1]
    for b in vertices:
        da = limit - side * a[axis]
        db = limit - side * b[axis]
        if (da < 0) != (db < 0):
            other = 1 - axis
            point = [0, 0]
            point[axis] = side * limit
            point[other] = a[other] + da / (da - db) * (b[other] - a[other])
            result.append(tuple(point))
        if db >= 0:
            result.append(b)
        a = b
    return result


def strip_overlap(center, size, start, end, width):
    """Clip the straight band between endpoint normals to a rectangular pad.

    The band excludes both endcaps and every neighbouring segment. This is
    nominal, planar geometry for the displayed witness, not joint surface
    area or an electrical criterion. All input positions share one frame.
    """
    if (
        not all(isinstance(p, (tuple, list)) and len(p) == 2 for p in (center, size, start, end))
        or any(
            type(n) not in (float, int) or not isfinite(n)
            for n in (*center, *size, *start, *end, width)
        )
        or min(*size, width) <= 0
    ):
        raise ValueError("走线与焊盘投影需要明确的坐标和正尺寸")
    # Canonical order makes reversing a trace a no-op. Work in the pad
    # frame to avoid cancellation when the PCB origin is far from the joint.
    (ax, ay), (bx, by) = sorted((tuple(start), tuple(end)))
    dx, dy = bx - ax, by - ay
    length = hypot(dx, dy)
    if not length or not isfinite(length):
        raise ValueError("走线两端必须是可分辨的不同坐标")
    u, v = -dy / length * width / 2, dx / length * width / 2
    a, b = ax - center[0], ay - center[1]
    c, d = bx - center[0], by - center[1]
    polygon = [(a - u, b - v), (c - u, d - v), (c + u, d + v), (a + u, b + v)]
    for axis, span in enumerate(size):
        for side in (-1, 1):
            polygon = _clip(polygon, axis, side, span / 2)
    twice = fsum(polygon[i - 1][0] * y - polygon[i - 1][1] * x for i, (x, y) in enumerate(polygon))
    area = round(abs(twice) / 2, 10)
    points = dict.fromkeys(
        (round(x + center[0], 10) + 0.0, round(y + center[1], 10) + 0.0) for x, y in polygon
    )
    return {"area_mm2": area, "polygon_mm": [list(pair) for pair in points] if area else []}
