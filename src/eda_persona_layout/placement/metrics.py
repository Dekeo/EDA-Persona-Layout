"""Evaluate layout in millimetres. Each net is a centroid star over its unique
component centres. Count proper interior intersections between different nets.
This is a placement estimate; pad fan-out and routed copper are outside the model.
"""

from itertools import combinations, product
from math import hypot
from typing import Literal

from ..core.models import BBox, CircuitDesign, Model, Point2D
from ..core.units import oriented_offset, pcb_mil_to_mm
from .constraints import PlacementConstraintSet, ring_offsets
from .extractor import ConstraintExtractor

EPS = 1e-7
# Native files round the board edge and each centre independently to 0.0001 mil.
POSITION_TOLERANCE_MM = pcb_mil_to_mm(0.0001) + EPS


class LayoutViolation(Model):
    code: str
    severity: Literal["P0", "P1", "P2"]
    designators: list[str]
    message: str
    measured_value: float | None = None
    limit_value: float | None = None


class LayoutMetricsReport(Model):
    feasible: bool
    total_ratline_length_mm: float
    estimated_ratline_crossings: int
    overlap_pairs: list[tuple[str, str]]
    out_of_board_components: list[str]
    edge_interface_compliance_rate: float
    decoupling_compliance_rate: float
    max_decoupling_distance_mm: float
    cluster_compliance_rate: float
    mounting_keepout_violations: list[str]
    height_zone_violations: list[str]
    used_io_edges: list[str]
    overall_score: float
    violations: list[LayoutViolation]


class LayoutComparisonReport(Model):
    baseline: LayoutMetricsReport
    optimized: LayoutMetricsReport
    ratline_reduction_pct: float
    crossing_reduction_pct: float
    edge_interface_compliance_delta: float
    decoupling_compliance_delta: float
    cluster_compliance_delta: float
    score_improvement: float


def ratlines(design):
    coords = {c.designator: (c.pcb_pos.x, c.pcb_pos.y) for c in design.components}
    segments = []
    for net in design.nets:
        points = [coords[r] for r in sorted({r for r, _ in net.nodes}) if r in coords]
        if len(points) < 2:
            continue
        if len(points) == 2:
            segments.append((net.net_name, *points))
            continue
        center = tuple(sum(axis) / len(points) for axis in zip(*points))
        segments.extend((net.net_name, p, center) for p in points if p != center)
    return segments


def wire_cost(design):
    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    segments = ratlines(design)
    length = sum(hypot(a[0] - b[0], a[1] - b[1]) for _, a, b in segments)
    crossings = sum(
        1
        for (n, a, b), (m, c, d) in combinations(segments, 2)
        if n != m
        and orient(a, b, c) * orient(a, b, d) < -EPS
        and orient(c, d, a) * orient(c, d, b) < -EPS
    )
    return length, crossings


def pin_offset(component, number):
    pin = next((p for p in component.pins if p.number == number), None)
    if not pin:
        return 0, 0
    return oriented_offset(pin.offset.x, pin.offset.y, component.pcb_rotation, component.layer)


def box_gap(a: BBox, b: BBox) -> float:
    return hypot(
        max(0, a.min_x - b.max_x, b.min_x - a.max_x), max(0, a.min_y - b.max_y, b.min_y - a.max_y)
    )


def circle_gap(box: BBox, p: Point2D) -> float:
    return hypot(max(0, box.min_x - p.x, p.x - box.max_x), max(0, box.min_y - p.y, p.y - box.max_y))


def corner_position(board, component, radius, margin, hint):
    dx = max(radius, component.width_mm / 2 + margin)
    dy = max(radius, component.footprint_depth_mm / 2 + margin)
    return Point2D(
        x=board.min_x + dx if "l" in hint else board.max_x - dx,
        y=board.min_y + dy if "b" in hint else board.max_y - dy,
    )


def edge_gaps(box, board):
    return {
        "left": box.min_x - board.min_x,
        "right": board.max_x - box.max_x,
        "top": board.max_y - box.max_y,
        "bottom": box.min_y - board.min_y,
    }


def along(box, edge):
    return (box.min_y, box.max_y) if edge in ("left", "right") else (box.min_x, box.max_x)


def plug_envelope(box, rule):
    """Reserve tangential plug clearance over the connector's footprint depth."""
    dx, dy = (
        (0, rule.plug_clearance_mm)
        if rule.edge in ("left", "right")
        else (rule.plug_clearance_mm, 0)
    )
    return BBox(
        min_x=box.min_x - dx, max_x=box.max_x + dx, min_y=box.min_y - dy, max_y=box.max_y + dy
    )


def plug_fits(box, rule, board, neighbors, clearance):
    lo, hi = along(box, rule.edge)
    start, end = along(board, rule.edge)
    p = rule.plug_clearance_mm
    if lo - p < start - EPS or hi + p > end + EPS:
        return False
    for b, other in neighbors:
        if other.edge == rule.edge:
            low, high = along(b, rule.edge)
            gap = max(clearance, p + other.plug_clearance_mm)
            if max(lo - high, low - hi) < gap - EPS:
                return False
    return True


def evaluate_layout(
    design: CircuitDesign, constraints: PlacementConstraintSet, *, mouths=None
) -> LayoutMetricsReport:
    parts = {c.designator: c for c in design.components}
    boxes = {r: c.pcb_bbox() for r, c in parts.items()}
    board = design.board.bbox()
    profile = constraints.enclosure
    violations = []

    def flag(code, level, refs, msg, measured=None, limit=None):
        violations.append(
            LayoutViolation(
                code=code,
                severity=level,
                designators=list(refs),
                message=msg,
                measured_value=measured,
                limit_value=limit,
            )
        )

    edges = {e.designator: e for e in constraints.edge_constraints}
    holes = {h.designator: h for h in constraints.mounting_keepouts}
    referenced = set(edges) | set(holes)
    for cluster in constraints.micro_clusters:
        referenced.update([cluster.anchor_designator, *cluster.member_designators])
    for group in constraints.user_facing_groups:
        referenced.update(group.designators)
    for iso in constraints.isolations:
        referenced.update(iso.group_a + iso.group_b)
    for r in sorted(referenced - parts.keys()):
        flag("unknown_designator", "P0", [r], "Constraint references a missing component")
    if not parts:
        flag("empty_board", "P0", [], "Board has no components")
    if profile.fixed_cavity:
        for axis, actual, maximum in (
            ("width", board.width, profile.board_width_mm),
            ("height", board.height, profile.board_height_mm),
        ):
            if maximum and actual > maximum + POSITION_TOLERANCE_MM:
                flag(
                    "fixed_board_size",
                    "P1",
                    [],
                    f"Board {axis} exceeds fixed cavity",
                    actual,
                    maximum,
                )
    overlaps, outside, boss_hits, high = [], [], set(), set()
    clearance = constraints.min_component_clearance_mm
    for a, b in combinations(parts, 2):
        if parts[a].layer != parts[b].layer:
            continue
        if boxes[a].intersects(boxes[b], -EPS):
            overlaps.append((a, b))
            flag("overlap", "P0", [a, b], "Same-layer footprints overlap")
        elif boxes[a].intersects(boxes[b], clearance - POSITION_TOLERANCE_MM):
            flag(
                "component_clearance",
                "P1",
                [a, b],
                "Insufficient component spacing",
                box_gap(boxes[a], boxes[b]),
                clearance,
            )
    for r, c in parts.items():
        box = boxes[r]
        if not board.contains_box(box, -EPS):
            outside.append(r)
            flag("out_of_board", "P0", [r], "Footprint extends beyond board")
        elif r not in edges and not board.contains_box(
            box,
            max(constraints.min_edge_margin_mm, profile.rail_keepout_mm) - POSITION_TOLERANCE_MM,
        ):
            flag("edge_margin", "P1", [r], "Footprint enters the edge margin or enclosure rail")
        if c.layer == "bottom" and not profile.allow_bottom_placement:
            flag("bottom_placement", "P0", [r], "Enclosure requires top placement")
        limits = [
            (z.name, z.max_height_mm)
            for z in profile.height_keepout_zones
            if z.bbox.intersects(box, -EPS)
        ]
        if constraints.include_enclosure:
            limits.append(("cavity", profile.max_internal_height_mm))
        if c.layer == "bottom" and profile.fixed_cavity:
            limits.append(
                ("under-board space", profile.standoff_height_mm - profile.cutout_tolerance_mm / 2)
            )
        for name, limit in limits:
            if c.height_mm > limit + EPS:
                high.add(r)
                flag("height_keepout", "P0", [r], f"Height exceeds {name}", c.height_mm, limit)
        for h in holes.values():
            if h.designator not in parts:
                continue
            hole_pos = parts[h.designator].pcb_pos
            if r == h.designator:
                target = h.center
                if target is None and h.corner_hint != "auto":
                    target = corner_position(
                        board,
                        c,
                        h.keepout_radius_mm,
                        max(constraints.min_edge_margin_mm, profile.rail_keepout_mm),
                        h.corner_hint,
                    )
                if (
                    target
                    and max(abs(hole_pos.x - target.x), abs(hole_pos.y - target.y))
                    > POSITION_TOLERANCE_MM
                ):
                    flag("mounting_position", "P0", [r], "Mounting hole moved from fixed centre")
                rim = min(
                    hole_pos.x - board.min_x,
                    board.max_x - hole_pos.x,
                    hole_pos.y - board.min_y,
                    board.max_y - hole_pos.y,
                )
                if rim < h.keepout_radius_mm - POSITION_TOLERANCE_MM:
                    boss_hits.add(r)
                    flag(
                        "mounting_keepout",
                        "P0",
                        [r],
                        "Boss extends past board edge",
                        rim,
                        h.keepout_radius_mm,
                    )
                continue
            gap = circle_gap(box, hole_pos)
            if r in holes:
                gap = min(
                    gap,
                    hypot(c.pcb_pos.x - hole_pos.x, c.pcb_pos.y - hole_pos.y)
                    - holes[r].keepout_radius_mm,
                )
            if gap < h.keepout_radius_mm - POSITION_TOLERANCE_MM:
                boss_hits.add(r)
                flag(
                    "mounting_keepout",
                    "P0",
                    [r, h.designator],
                    "Footprint inside boss keepout",
                    gap,
                    h.keepout_radius_mm,
                )
    used = set()
    edge_ok = 0
    plug_boxes = boxes.copy()
    for ref, mouth in (mouths or {}).items():
        if ref not in edges or ref not in parts:
            continue
        part, box = parts[ref], boxes[ref]
        dx, dy = oriented_offset(-mouth.reach, mouth.offset, part.pcb_rotation, part.layer)
        half = mouth.width / 2
        if edges[ref].edge in ("left", "right"):
            along_center = part.pcb_pos.y + dy
            plug_boxes[ref] = box.model_copy(
                update={"min_y": along_center - half, "max_y": along_center + half}
            )
        else:
            along_center = part.pcb_pos.x + dx
            plug_boxes[ref] = box.model_copy(
                update={"min_x": along_center - half, "max_x": along_center + half}
            )
    for r, rule in edges.items():
        if r not in parts:
            continue
        gaps = edge_gaps(boxes[r], board)
        touching = [
            edge
            for edge, gap in gaps.items()
            if abs(gap - rule.setback_mm) <= POSITION_TOLERANCE_MM
        ]
        if touching:
            used.add(rule.edge if rule.edge in touching else touching[0])
        positioned = (
            abs(gaps[rule.edge] - rule.setback_mm) <= POSITION_TOLERANCE_MM
            if rule.align_flush
            else gaps[rule.edge] <= min(gaps.values()) + EPS
        )
        oriented = abs((parts[r].pcb_rotation - rule.expected_rotation + 180) % 360 - 180) <= EPS
        neighbors = [(plug_boxes[s], e) for s, e in edges.items() if s != r and s in parts]
        fits = plug_fits(plug_boxes[r], rule, board, neighbors, clearance)
        if fits and rule.plug_clearance_mm:
            envelope = plug_envelope(plug_boxes[r], rule)
            fits = not any(
                envelope.intersects(b, -EPS)
                for s, b in boxes.items()
                if s != r and parts[s].layer == parts[r].layer
            )
        if positioned and oriented and fits and parts[r].layer == "top":
            edge_ok += 1
        else:
            flag(
                "edge_interface",
                "P1",
                [r],
                f"{rule.edge} gap {gaps[rule.edge]:.2f} mm; rotation "
                f"{parts[r].pcb_rotation:g}/{rule.expected_rotation:g} deg; "
                f"plug clearance {'OK' if fits else 'obstructed'}; layer {parts[r].layer}",
            )
    decoupling, cluster_distances = [], []
    for cluster in constraints.micro_clusters:
        for r in cluster.member_designators:
            if r not in parts or cluster.anchor_designator not in parts:
                continue
            a, b = parts[r].pcb_pos, parts[cluster.anchor_designator].pcb_pos
            dx, dy = pin_offset(parts[cluster.anchor_designator], cluster.anchor_pin)
            distance = hypot(a.x - b.x - dx, a.y - b.y - dy)
            ok = distance <= cluster.max_distance_mm + EPS
            cluster_distances.append(ok)
            if cluster.cluster_type == "decoupling":
                decoupling.append((ok, distance))
            if not ok:
                flag(
                    cluster.cluster_type + "_distance",
                    "P2",
                    [r, cluster.anchor_designator],
                    cluster.name,
                    distance,
                    cluster.max_distance_mm,
                )
    for iso in constraints.isolations:
        for a, b in product(iso.group_a, iso.group_b):
            if (
                a in parts
                and b in parts
                and box_gap(boxes[a], boxes[b]) < iso.min_separation_mm - EPS
            ):
                flag(
                    "isolation",
                    "P1",
                    [a, b],
                    iso.name,
                    box_gap(boxes[a], boxes[b]),
                    iso.min_separation_mm,
                )
    for group in constraints.user_facing_groups:
        ui = [parts[r] for r in group.designators if r in parts]
        if any(c.layer != "top" for c in ui):
            flag("ui_layer", "P1", group.designators, "Panel controls must face the lid")
        if group.align_axis == "radial":
            center = parts.get(group.center_designator)
            if (
                not center
                or len(ui) != len(group.designators)
                or any(
                    hypot(a.pcb_pos.x - b.pcb_pos.x, a.pcb_pos.y - b.pcb_pos.y)
                    < group.min_pitch_mm - EPS
                    for a, b in combinations(ui, 2)
                )
                or any(
                    max(
                        abs(c.pcb_pos.x - center.pcb_pos.x - dx),
                        abs(c.pcb_pos.y - center.pcb_pos.y - dy),
                    )
                    > POSITION_TOLERANCE_MM
                    for c, (dx, dy) in zip(ui, ring_offsets(len(ui), group.radius_mm))
                )
            ):
                flag("ui_alignment", "P1", group.designators, "Radial alignment/pitch")
            continue
        for a, b in combinations(ui, 2):
            dx, dy = abs(a.pcb_pos.x - b.pcb_pos.x), abs(a.pcb_pos.y - b.pcb_pos.y)
            pitch, offset = (dx, dy) if group.align_axis == "horizontal" else (dy, dx)
            if offset > EPS or pitch < group.min_pitch_mm - EPS:
                flag("ui_alignment", "P1", [a.designator, b.designator], "Panel alignment/pitch")
    length, crossings = wire_cost(design)

    def rate(ok, total):
        return ok / total if total else 1.0

    # Normalize wire length by board diagonal and incidence count for comparable scores.
    norm = max(1, hypot(board.width, board.height) * sum(len(n.nodes) for n in design.nets))
    penalty = sum({"P0": 12, "P1": 6, "P2": 3}[v.severity] for v in violations)
    return LayoutMetricsReport(
        feasible=not violations,
        total_ratline_length_mm=length,
        estimated_ratline_crossings=crossings,
        overlap_pairs=overlaps,
        out_of_board_components=outside,
        mounting_keepout_violations=sorted(boss_hits),
        height_zone_violations=sorted(high),
        edge_interface_compliance_rate=rate(edge_ok, len(edges)),
        used_io_edges=sorted(used),
        decoupling_compliance_rate=rate(sum(ok for ok, _ in decoupling), len(decoupling)),
        max_decoupling_distance_mm=max((d for _, d in decoupling), default=0),
        cluster_compliance_rate=rate(sum(cluster_distances), len(cluster_distances)),
        overall_score=max(
            0, 100 - penalty - min(15, 30 * length / norm) - min(10, 0.2 * crossings)
        ),
        violations=violations,
    )


def compare_layouts(
    baseline: LayoutMetricsReport | CircuitDesign,
    optimized: LayoutMetricsReport | CircuitDesign,
    constraints: PlacementConstraintSet | None = None,
) -> LayoutComparisonReport:
    if isinstance(optimized, CircuitDesign):
        constraints = constraints or ConstraintExtractor.extract(optimized)
        optimized = evaluate_layout(optimized, constraints)
    if isinstance(baseline, CircuitDesign):
        baseline = evaluate_layout(baseline, constraints or ConstraintExtractor.extract(baseline))

    def reduction(a, b):
        return 100 * (a - b) / a if a else 0.0

    return LayoutComparisonReport(
        baseline=baseline,
        optimized=optimized,
        ratline_reduction_pct=reduction(
            baseline.total_ratline_length_mm, optimized.total_ratline_length_mm
        ),
        crossing_reduction_pct=reduction(
            baseline.estimated_ratline_crossings, optimized.estimated_ratline_crossings
        ),
        edge_interface_compliance_delta=optimized.edge_interface_compliance_rate
        - baseline.edge_interface_compliance_rate,
        decoupling_compliance_delta=optimized.decoupling_compliance_rate
        - baseline.decoupling_compliance_rate,
        cluster_compliance_delta=optimized.cluster_compliance_rate
        - baseline.cluster_compliance_rate,
        score_improvement=optimized.overall_score - baseline.overall_score,
    )
