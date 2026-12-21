"""Small independent 2D check of straight traces, vias and pad envelopes.

A segment with round end caps is a line swept by a disk. The centreline of a
via is a single point. The rectangular envelopes of oblique pads rotate with
their footprints. This check does not cover pours, mask, impedance or fab rules.
"""

from dataclasses import dataclass
from itertools import pairwise
from math import dist, hypot

from ..core.units import oriented_offset

EPS = 1e-6


def _projection(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    if not length:
        return a
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    return a[0] + dx * t, a[1] + dy * t


def _distance(p, a, b):
    return dist(p, _projection(p, a, b))


def _cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _separation(a, b, c, d):
    if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
        return 0.0
    return min(_distance(c, a, b), _distance(d, a, b), _distance(a, c, d), _distance(b, c, d))


@dataclass(frozen=True)
class Shape:
    key: str
    net: str | None
    layers: tuple[int, ...]
    points: tuple
    radius: float
    cutout: bool = False

    def bounds(self):
        xs, ys = zip(*self.points, strict=True)
        r = self.radius
        return min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r

    def contains(self, p):
        # Polygons are CCW rectangles with the first point repeated.
        return len(self.points) > 2 and all(_cross(a, b, p) >= 0 for a, b in pairwise(self.points))

    def nearest(self, point):
        if self.contains(point):
            return point
        return min(
            (_projection(point, a, b) for a, b in pairwise(self.points)),
            key=lambda q: dist(point, q),
        )

    def witness(self, start, end):
        """Return a point on the land and its nearest point on the old centreline.

        Clip against all four half planes, including rotated lands. For a
        crossing, any point in the overlap has zero distance; choose its
        midpoint. Otherwise a minimum occurs at an endpoint or a corner.
        """
        a, b = sorted((start, end))
        if self.cutout:
            p = self.points[0]
            q = _projection(p, a, b)
            length = dist(p, q)
            if length:
                p = tuple(u + (v - u) * self.radius / length for u, v in zip(p, q, strict=True))
            return p, q
        if a == b:
            return self.nearest(a), a
        lower, upper = 0.0, 1.0
        for p, q in pairwise(self.points):
            u, v = _cross(p, q, a), _cross(p, q, b)
            if u < 0 and v < 0:
                break
            if u < 0:
                lower = max(lower, u / (u - v))
            if v < 0:
                upper = min(upper, u / (u - v))
        else:
            if lower <= upper:
                t = (lower + upper) / 2
                hit = tuple(u + t * (v - u) for u, v in zip(a, b, strict=True))
                return hit, hit
        center = tuple((p + q) / 2 for p, q in zip(self.points[0], self.points[2], strict=True))
        # On a parallel run prefer the closest point to the pad centre.
        points = (a, b, _projection(center, a, b))
        pairs = [(self.nearest(p), p) for p in points]
        pairs.extend((p, _projection(p, a, b)) for p in self.points[:-1])
        return min(pairs, key=lambda pair: (round(dist(*pair), 12), dist(pair[1], center)))

    def gap(self, other):
        if self.contains(other.points[0]) or other.contains(self.points[0]):
            return -self.radius - other.radius
        return (
            min(
                _separation(a, b, c, d)
                for a, b in pairwise(self.points)
                for c, d in pairwise(other.points)
            )
            - self.radius
            - other.radius
        )


def _shapes(design, pads, route):
    parts = {c.designator: c for c in design.components}
    for c in design.components:
        if c.role == "mounting_hole":
            center = (c.pcb_pos.x, c.pcb_pos.y)
            yield Shape(
                c.designator,
                None,
                (1, 2),
                (center, center),
                max(c.width_mm / 2, c.footprint_depth_mm / 2, c.keepout_radius_mm or 0),
                True,
            )
    for pad in pads:
        angle = parts[pad.ref].pcb_rotation if pad.local_size else 0
        width, height = pad.local_size or (pad.width, pad.height)
        x, y = width / 2, height / 2
        rect = []
        for dx, dy in ((-x, -y), (x, -y), (x, y), (-x, y), (-x, -y)):
            a, b = oriented_offset(dx, dy, angle, "top")
            rect.append((pad.center[0] + a, pad.center[1] + b))
        yield Shape(f"{pad.ref}.{pad.number}", pad.net, tuple(pad.layers), tuple(rect), 0)
    for i, track in enumerate(route["tracks"]):
        yield Shape(
            f"LINE {i}",
            track["net"],
            (track["layer"],),
            (track["start"], track["end"]),
            track["width"] / 2,
        )
    for i, via in enumerate(route["vias"]):
        yield Shape(
            f"VIA {i}", via["net"], (1, 2), (via["center"], via["center"]), via["diameter"] / 2
        )


def mounting_frame(design, rules):
    """Overlay the frozen shell's keepouts without editing any hole or component.

    A supplied post or no-copper zone can be wider than the source drilling.
    Only tighten the source radius. The board is a shallow view used for
    obstacle masks and distance checks, never for writing component records.
    """
    if rules is None:
        return design, {}
    sizes = {r.designator: r.keepout_radius_mm for r in rules.mounting_keepouts}
    expanded = {}
    parts = []
    for part in design.components:
        radius = sizes.get(part.designator)
        if radius and part.role == "mounting_hole":
            existing = max(
                part.width_mm / 2, part.footprint_depth_mm / 2, part.keepout_radius_mm or 0
            )
            if radius > existing + EPS:
                expanded[part.designator] = radius
                part = part.model_copy(update={"keepout_radius_mm": radius})
        parts.append(part)
    if not expanded:
        return design, {}
    return design.model_copy(update={"components": parts}), expanded


def nearby_copper(design, pads, route, *, moved=(), terminals=(), reach=0, by_pad=False):
    """Find old copper near moved lands or the terminals of failed branches.

    Use the same oriented envelopes as the clearance gate. In particular, a
    diagonal line may pass near a pad's corner without actually blocking it.
    Route a net once, but in review mode retain the closest encounter of
    each pad with that net (including several pads in a tied intersection).
    """
    moved, terminals = set(moved), set(terminals)
    pads = [p for p in pads if p.ref in moved or f"{p.ref}.{p.number}" in terminals]
    lands, copper = [], []
    for shape in _shapes(design, pads, route):
        if shape.cutout:
            if shape.key in moved:
                lands.append(shape)
        elif shape.key.startswith(("LINE ", "VIA ")):
            copper.append((shape, shape.bounds()))
        else:
            lands.append(shape)
    nearest = {}
    for pad in lands:
        left, low, right, high = pad.bounds()
        for shape, (x0, y0, x1, y1) in copper:
            if (
                x0 > right + reach
                or x1 < left - reach
                or y0 > high + reach
                or y1 < low - reach
                or not set(pad.layers).intersection(shape.layers)
                or pad.net == shape.net
            ):
                continue
            gap = shape.gap(pad)
            if gap >= reach - EPS:
                continue
            rank = (round(gap, 12), pad.key, shape.layers, sorted(shape.points), shape.radius)
            key = (shape.net, pad.key if by_pad else None)
            if key in nearest and nearest[key][0] <= rank:
                continue
            land_point, wire_point = pad.witness(*shape.points)
            nearest[key] = (
                rank,
                {
                    "net": shape.net,
                    "pad": pad.key,
                    **({"mount_radius_mm": pad.radius} if pad.cutout else {}),
                    "pad_xy_mm": [round((left + right) / 2, 6), round((low + high) / 2, 6)],
                    "kind": "track" if shape.key.startswith("LINE ") else "via",
                    "xy_mm": list(wire_point),
                    "land_xy_mm": list(land_point),
                    "copper_radius_mm": shape.radius,
                    "layers": list(shape.layers),
                    "gap_mm": round(gap, 6),
                },
            )
    return [
        item
        for _, item in sorted(nearest.values(), key=lambda p: (p[0][0], p[1]["net"], p[1]["pad"]))
    ]


def edge_distance(board, x, y, radius):
    """Signed clearance inside an axis-aligned round-corner rectangle."""
    dx = min(x - board.min_x, board.max_x - x)
    dy = min(y - board.min_y, board.max_y - y)
    if dx >= radius or dy >= radius:
        return min(dx, dy)
    return radius - hypot(radius - dx, radius - dy)


def drill_overlaps(pads, route):
    """Copper may touch on the same net, but two distinct bores must not overlap.

    Do not assume a particular fabricator's minimum hole-to-hole clearance.
    PTH bores are independent of the copper envelopes used for connectivity.
    """
    drills = [
        (f"VIA {i}", v["net"], v["center"], v["drill"] / 2, i) for i, v in enumerate(route["vias"])
    ]
    drills.extend(
        (f"{p.ref}.{p.number}", p.net, p.center, p.drill_diameter / 2, None)
        for p in pads
        if p.drill_diameter
    )
    active = []
    for key, net, center, radius, via in sorted(drills, key=lambda item: item[2][0] - item[3]):
        left = center[0] - radius
        active = [item for item in active if item[2][0] + item[3] > left + EPS]
        for old, owner, point, other, index in active:
            gap = dist(point, center) - radius - other
            if gap < -EPS:
                yield {
                    "code": "drill_overlap",
                    "objects": [old, key],
                    "nets": [owner, net],
                    "actual_mm": round(gap, 7),
                    "required_mm": 0,
                    "centers_mm": [list(point), list(center)],
                    "diameters_mm": [2 * other, 2 * radius],
                    "via_indices": [index, via],
                }
        active.append((key, net, center, radius, via))


def displaced_vias(pads, route, moved):
    """Find old vias physically occupied by a moved hole on the same net."""
    lands = [p for p in pads if p.drill_diameter and p.ref in moved and p.net]
    if not lands:
        return
    for clash in drill_overlaps(lands, route):
        indices = clash["via_indices"]
        if indices.count(None) != 1 or len(set(clash["nets"])) != 1:
            continue
        pad = indices.index(None)
        via = 1 - pad
        yield {
            "net": clash["nets"][pad],
            "pad": clash["objects"][pad],
            "pad_xy_mm": clash["centers_mm"][pad],
            "land_xy_mm": clash["centers_mm"][pad],
            "xy_mm": clash["centers_mm"][via],
            "pad_drill_mm": clash["diameters_mm"][pad],
            "via_drill_mm": clash["diameters_mm"][via],
            "kind": "via",
            "via_index": indices[via],
            "layers": [1, 2],
            "gap_mm": clash["actual_mm"],
            "required_mm": 0,
        }


def inspect_copper(design, pads, route, *, corner_radius_mm=0):
    rules = design.dfm
    spacing = rules.min_trace_spacing_mm
    board = design.board.bbox()
    issues = list(drill_overlaps(pads, route))
    checked = 0

    def issue(code, objects, nets, actual, required):
        issues.append(
            {
                "code": code,
                "objects": objects,
                "nets": nets,
                "actual_mm": round(actual, 7),
                "required_mm": required,
            }
        )

    for i, t in enumerate(route["tracks"]):
        if t["width"] < rules.min_trace_width_mm - EPS:
            issue("trace_width", [f"LINE {i}"], [t["net"]], t["width"], rules.min_trace_width_mm)
    for i, v in enumerate(route["vias"]):
        ring = (v["diameter"] - v["drill"]) / 2
        if v["drill"] < rules.min_via_drill_mm - EPS:
            issue("drill", [f"VIA {i}"], [v["net"]], v["drill"], rules.min_via_drill_mm)
        if ring < rules.min_annular_ring_mm - EPS:
            issue("annular_ring", [f"VIA {i}"], [v["net"]], ring, rules.min_annular_ring_mm)

    active = []
    shapes = sorted(((s.bounds(), s) for s in _shapes(design, pads, route)), key=lambda r: r[0][0])
    for bounds, shape in shapes:
        left, low, right, high = bounds
        edge = min(left - board.min_x, low - board.min_y, board.max_x - right, board.max_y - high)
        if corner_radius_mm and edge < corner_radius_mm:
            # Both line caps and the vertices of each oriented pad must lie
            # inside the inset contour. Convexity covers their entire hull.
            edge = (
                min(edge_distance(board, x, y, corner_radius_mm) for x, y in shape.points)
                - shape.radius
            )
        if shape.cutout and edge < -EPS:
            issue("hole_edge", [shape.key], [None], edge, 0)
        elif not shape.cutout and edge < rules.min_copper_to_edge_mm - EPS:
            issue("edge", [shape.key], [shape.net], edge, rules.min_copper_to_edge_mm)
        active = [(box, a) for box, a in active if box[2] + spacing + EPS >= left]
        for box, a in active:
            if shape.cutout and a.cutout:
                continue
            if (a.net and a.net == shape.net) or not set(a.layers).intersection(shape.layers):
                continue
            if box[1] - spacing - EPS > high or box[3] + spacing + EPS < low:
                continue
            checked += 1
            gap = a.gap(shape)
            if (shape.cutout or a.cutout) and gap < spacing - EPS:
                issue("mounting_keepout", [a.key, shape.key], [a.net, shape.net], gap, spacing)
                post, obstacle = (shape, a) if shape.cutout else (a, shape)
                center = post.points[0]
                p = obstacle.nearest(center)
                if (length := dist(center, p)) > EPS:
                    issues[-1]["normal"] = [
                        (u - v) / length for u, v in zip(p, center, strict=True)
                    ]
            elif gap <= EPS or gap < spacing - EPS:
                issue(
                    "contact" if gap <= EPS else "spacing",
                    [a.key, shape.key],
                    [a.net, shape.net],
                    gap,
                    spacing,
                )
        active.append((bounds, shape))
    return {
        "status": "failed" if issues else "passed",
        "checked_shapes": len(shapes),
        "near_pairs": checked,
        "issues": issues,
        "corner_radius_mm": corner_radius_mm,
        "scope": "双层线段、过孔与焊盘钻孔相交、焊盘矩形包络、安装孔禁区及矩形板框圆角，未包含原生 DRC、铺铜、阻焊与制造工艺检查",
    }


def require_clearance(design, pads, copper, *, corner_radius_mm=0):
    report = inspect_copper(design, pads, copper, corner_radius_mm=corner_radius_mm)
    if report["issues"]:
        example = report["issues"][0]
        names = {
            "edge": "铜到板边间距",
            "hole_edge": "安装孔禁区到板边间距",
            "contact": "不同网络接触",
            "spacing": "不同网络净距",
            "trace_width": "线宽",
            "drill": "钻孔直径",
            "drill_overlap": "钻孔重叠，孔边间距",
            "annular_ring": "孔环宽度",
            "mounting_keepout": "铜到安装孔禁区间距",
        }
        objects = " / ".join(
            f"{name} ({net or '未连接'})"
            for name, net in zip(example["objects"], example["nets"], strict=True)
        )
        raise ValueError(
            f"离线铜线检查发现 {len(report['issues'])} 项异常，"
            f"{objects} {names[example['code']]} {example['actual_mm']:g} mm，"
            f"要求至少 {example['required_mm']:g} mm"
        )
    return report
