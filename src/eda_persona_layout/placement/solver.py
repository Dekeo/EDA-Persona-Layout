"""Constructive packing followed by feasible neighbourhood descent.

The search considers exact obstacle contact coordinates as well as a board grid.
A search failure is reported separately from a proven preflight conflict.
"""

from collections import defaultdict
from itertools import combinations, pairwise, product
from math import ceil, hypot, pi, sqrt
from random import Random
from typing import Any

from pydantic import Field

from ..core.models import BBox, CircuitDesign, Model, Point2D
from ..core.units import rotated_size
from .breath555 import RING_COURTYARD_GAP_MM, preferred_poses, ring_poses
from .constraints import (
    NATIVE_COURTYARD_MM,
    SOLDER_CLEARANCE_MM,
    EnclosureProfile,
    PlacementConstraintSet,
    ring_offsets,
)
from .extractor import ConstraintExtractor
from .metrics import (
    EPS,
    LayoutMetricsReport,
    box_gap,
    circle_gap,
    corner_position,
    evaluate_layout,
    pin_offset,
    plug_envelope,
    plug_fits,
    wire_cost,
)


class PlacementResult(Model):
    feasible: bool
    design: CircuitDesign | None = None
    constraints: PlacementConstraintSet
    metrics: LayoutMetricsReport | None = None
    infeasibility_reasons: list[str] = Field(default_factory=list)
    recommended_min_board_mm: tuple[float, float] | None = None
    dual_side_suggested: bool = False
    solver_stats: dict[str, Any] = Field(default_factory=dict)


def generate_baseline_layout(design: CircuitDesign, seed: int = 42) -> CircuitDesign:
    """Uniform cell centres, seeded shuffle, original board and netlist."""
    copy = design.model_copy(deep=True)
    board = copy.board.bbox()
    n = len(copy.components)
    if not n:
        return copy
    cols = min(n, max(1, ceil(sqrt(n * board.width / board.height))))
    rows = ceil(n / cols)
    cells = [
        (
            board.min_x + (i + 0.5) * board.width / cols,
            board.min_y + (j + 0.5) * board.height / rows,
        )
        for j in range(rows)
        for i in range(cols)
    ]
    Random(seed).shuffle(cells)
    for c, (x, y) in zip(copy.components, cells):
        c.pcb_pos = Point2D(x=x, y=y)
        c.pcb_rotation = 0
        c.layer = "top"
    return copy


class _NoFit(ValueError):
    pass


def _bottom_eligible(c, rules):
    return (
        c.role in {"passive", "decoupling"}
        and c.height_mm <= 1.2
        and (
            not rules.enclosure.fixed_cavity
            or c.height_mm + rules.enclosure.cutout_tolerance_mm / 2
            <= rules.enclosure.standoff_height_mm
        )
        and not c.is_user_facing
        and all(c.designator not in g.designators for g in rules.user_facing_groups)
        and all(c.designator != e.designator for e in rules.edge_constraints)
        and all(c.designator != h.designator for h in rules.mounting_keepouts)
    )


def _preflight(design, rules):
    board = design.board.bbox()
    width, height = board.width, board.height
    margin = max(rules.min_edge_margin_mm, rules.enclosure.rail_keepout_mm)
    space = rules.min_component_clearance_mm
    edges = {e.designator: e for e in rules.edge_constraints}
    holes = {h.designator: h.keepout_radius_mm for h in rules.mounting_keepouts}
    spans = defaultdict(list)
    reasons = design.validate_integrity()
    if rules.enclosure.fixed_cavity:
        for dimension, size in (("width", width), ("height", height)):
            limit = getattr(rules.enclosure, f"board_{dimension}_mm")
            if limit and size > limit + EPS:
                reasons.append(
                    f"Board {dimension} {size:g} mm exceeds fixed allowance {limit:g} mm"
                )
    needed_w, needed_h = max(1, width), max(1, height)
    area = movable = 0.0
    for c in design.components:
        r = c.designator
        edge = edges.get(r)
        diameter = 2 * holes.get(r, 0)
        if diameter > min(width, height) + EPS:
            reasons.append(f"{r}: mounting keepout diameter {diameter:g} mm exceeds board")
        needed_w, needed_h = max(needed_w, diameter), max(needed_h, diameter)
        rotation = edge.expected_rotation if edge else 0
        w, h = c.width_mm, c.footprint_depth_mm
        if rotation in (90, 270):
            w, h = h, w
        m = 0 if edge else margin
        if (
            not edge
            and r not in holes
            and (w + 2 * m > width or h + 2 * m > height)
            and h + 2 * m <= width
            and w + 2 * m <= height
        ):
            w, h = h, w
        if w + 2 * m > width + EPS or h + 2 * m > height + EPS:
            reasons.append(f"{r}: footprint {w:g} x {h:g} mm plus margin exceeds board")
        needed_w, needed_h = max(needed_w, w + 2 * m), max(needed_h, h + 2 * m)
        if rules.include_enclosure and c.height_mm > rules.enclosure.max_internal_height_mm:
            reasons.append(
                f"{r}: height {c.height_mm:g} mm exceeds cavity limit {rules.enclosure.max_internal_height_mm:g} mm; increase lid clearance"
            )
        if edge:
            span = h if edge.edge in ("left", "right") else w
            spans[edge.edge].append((span, edge.plug_clearance_mm))
        effective = max((w + space) * (h + space), pi * holes.get(r, 0) ** 2)
        area += effective
        if _bottom_eligible(c, rules):
            movable += effective
    for edge, items in spans.items():
        # Lower bound independent of order: end allowances plus pairwise clearance.
        span = sum(s for s, _ in items) + max(
            2 * sum(p for _, p in items), space * (len(items) - 1)
        )
        vertical = edge in ("left", "right")
        if span > (height if vertical else width) + EPS:
            reasons.append(f"{edge} edge: plugs require at least {span:g} mm of frontage")
        if vertical:
            needed_h = max(needed_h, span)
        else:
            needed_w = max(needed_w, span)
    # Inflated boxes may project half a clearance beyond the usable area.
    inset = 0 if edges else margin
    available = max(0, width - 2 * inset + space) * max(0, height - 2 * inset + space)
    if available and area > available:
        factor = sqrt(area / available)
        needed_w = max(needed_w, (width - 2 * inset + space) * factor + 2 * inset - space)
        needed_h = max(needed_h, (height - 2 * inset + space) * factor + 2 * inset - space)
    return reasons, area, available, movable, (ceil(needed_w), ceil(needed_h))


def minimum_board_conflict(design, include_enclosure, locked_poses=None):
    """Use the same lower bounds as placement, before spending a model call."""
    rules = ConstraintExtractor.extract(design, include_enclosure=include_enclosure)
    reasons, area, available, movable, size = _preflight(design, rules)
    if (
        not reasons
        and area - (movable if rules.enclosure.allow_bottom_placement else 0) <= available + EPS
        and available > 0
    ):
        return None
    # Area and frontage are only lower bounds. Test the suggested size against
    # the actual geometry before identifying it as a feasible alternative.
    probe = design.model_copy(deep=True)
    verified = False
    for _ in range(6):
        probe.board.width_mm, probe.board.height_mm = size
        fit = PhysicsEnclosurePlacer.solve(probe, rules, locked_poses=locked_poses)
        if fit.feasible:
            verified = True
            break
        size = fit.recommended_min_board_mm
    suggestion = (
        f"可尝试已验证的 {size[0]:g} × {size[1]:g} mm 板框。"
        if verified
        else f"请放宽锁定并从 {size[0]:g} × {size[1]:g} mm 起重新求解。"
    )
    return {
        "kind": "infeasible_board",
        "target": "board",
        "message": "板框无法容纳器件。" + suggestion,
        "placement_verified": verified,
        "recommended_min_board_mm": list(size),
        "reasons": reasons or ["可用面积不足"],
    }


class _Packing:
    def __init__(self, design, rules, rng, attempt, dual, locked_poses):
        self.design = design
        self.rules = rules
        self.board = design.board.bbox()
        self.parts = {c.designator: c for c in design.components}
        self.boxes = {}
        self.edges = {e.designator: e for e in rules.edge_constraints}
        self.holes = {h.designator: h for h in rules.mounting_keepouts}
        self.ui = {r for g in rules.user_facing_groups for r in g.designators}
        self.neighbors = defaultdict(list)
        for n in design.nets:
            refs = sorted({r for r, _ in n.nodes})
            for r in refs:
                self.neighbors[r].extend(s for s in refs if s != r)
        self.groups = defaultdict(list)
        for g in rules.micro_clusters:
            for r in g.member_designators:
                self.groups[r].append((g.anchor_designator, g.max_distance_mm, None, g.anchor_pin))
                self.groups[g.anchor_designator].append((r, g.max_distance_mm, g.anchor_pin, None))
        self.isolate = defaultdict(list)
        for g in rules.isolations:
            for a, b in product(g.group_a, g.group_b):
                self.isolate[a].append((b, g.min_separation_mm))
                self.isolate[b].append((a, g.min_separation_mm))
        self.space = rules.min_component_clearance_mm
        self.margin = max(rules.min_edge_margin_mm, rules.enclosure.rail_keepout_mm)
        self.rng = rng
        self.attempt = attempt
        self.moves = 0
        self.dual = dual
        self.locks = locked_poses
        eligible = sorted(
            (
                c
                for c in self.parts.values()
                if c.designator not in self.locks and _bottom_eligible(c, rules)
            ),
            key=lambda c: (-c.width_mm * c.footprint_depth_mm, c.designator),
        )
        top_load = sum(c.width_mm * c.footprint_depth_mm for c in self.parts.values())
        bottom_load = 0.0
        bottom = set()
        if dual:
            for c in eligible:
                area = c.width_mm * c.footprint_depth_mm
                if bottom_load and bottom_load + area > top_load:
                    continue
                bottom.add(c.designator)
                bottom_load += area
                top_load -= area
        for c in self.parts.values():
            if c.designator in self.locks:
                continue
            c.layer = "bottom" if c.designator in bottom else "top"
            c.pcb_rotation = (
                self.edges[c.designator].expected_rotation if c.designator in self.edges else 0
            )
            if (
                c.designator not in self.edges
                and c.designator not in self.holes
                and (
                    c.width_mm + 2 * self.margin > self.board.width
                    or c.footprint_depth_mm + 2 * self.margin > self.board.height
                )
            ):
                c.pcb_rotation = 90

    def fits(self, r, box, x, y):
        c = self.parts[r]
        margin = 0 if r in self.edges else self.margin
        if not self.board.contains_box(box, margin - EPS):
            return False
        if r in self.holes:
            radius = self.holes[r].keepout_radius_mm
            board = self.board
            if (
                min(x - board.min_x, board.max_x - x, y - board.min_y, board.max_y - y)
                < radius - EPS
            ):
                return False
            for s, hole in self.holes.items():
                if s != r and s in self.boxes:
                    p = self.parts[s].pcb_pos
                    if hypot(x - p.x, y - p.y) < radius + hole.keepout_radius_mm - EPS:
                        return False
        if any(
            c.height_mm > z.max_height_mm + EPS and box.intersects(z.bbox, -EPS)
            for z in self.rules.enclosure.height_keepout_zones
        ):
            return False
        for s, b in self.boxes.items():
            if s == r:
                continue
            d = self.parts[s]
            if c.layer == d.layer and box.intersects(b, self.space - EPS):
                return False
            if c.layer == d.layer:
                if (
                    s in self.edges
                    and self.edges[s].plug_clearance_mm
                    and plug_envelope(b, self.edges[s]).intersects(box, -EPS)
                ):
                    return False
                if (
                    r in self.edges
                    and self.edges[r].plug_clearance_mm
                    and plug_envelope(box, self.edges[r]).intersects(b, -EPS)
                ):
                    return False
            if (
                s in self.holes
                and circle_gap(box, d.pcb_pos) < self.holes[s].keepout_radius_mm - EPS
            ):
                return False
            if (
                r in self.holes
                and circle_gap(b, Point2D(x=x, y=y)) < self.holes[r].keepout_radius_mm - EPS
            ):
                return False
        return all(
            box_gap(box, self.boxes[s]) >= limit - EPS
            for s, limit in self.isolate[r]
            if s in self.boxes
        ) and all(
            hypot(self.parts[s].pcb_pos.x + ox - x - dx, self.parts[s].pcb_pos.y + oy - y - dy)
            <= limit + EPS
            for s, limit, pin, other_pin in self.groups[r]
            if s in self.boxes
            for dx, dy in [pin_offset(c, pin)]
            for ox, oy in [pin_offset(self.parts[s], other_pin)]
        )

    def candidates(self, r, target):
        c = self.parts[r]
        w, h = c.pcb_bbox().width / 2, c.pcb_bbox().height / 2
        b = self.board
        m = 0 if r in self.edges else self.margin

        def axis(lo, hi, t, obstacles):
            if hi < lo - EPS:
                return []
            coords = {lo, hi, min(hi, max(t, lo))}
            count = max(1, min(36, ceil((hi - lo) / 2)))
            coords.update(lo + (hi - lo) * i / count for i in range(1, count))
            coords.update(p for p in obstacles if lo <= p <= hi)
            return sorted(coords)

        obstacles = list(self.boxes.values()) + [
            z.bbox for z in self.rules.enclosure.height_keepout_zones
        ]
        xs = axis(
            b.min_x + w + m,
            b.max_x - w - m,
            target[0],
            (v for a in obstacles for v in (a.min_x - w - self.space, a.max_x + w + self.space)),
        )
        ys = axis(
            b.min_y + h + m,
            b.max_y - h - m,
            target[1],
            (v for a in obstacles for v in (a.min_y - h - self.space, a.max_y + h + self.space)),
        )
        if r in self.edges:
            edge = self.edges[r].edge
            inset = self.edges[r].setback_mm
            if edge in ("left", "right"):
                xs = [b.min_x + w + inset if edge == "left" else b.max_x - w - inset]
            else:
                ys = [b.min_y + h + inset if edge == "bottom" else b.max_y - h - inset]
        return sorted(product(xs, ys), key=lambda p: (hypot(p[0] - target[0], p[1] - target[1]), p))

    def try_point(self, r, x, y):
        c = self.parts[r]
        w, h = rotated_size(c.width_mm / 2, c.footprint_depth_mm / 2, c.pcb_rotation)
        box = BBox(min_x=x - w, max_x=x + w, min_y=y - h, max_y=y + h)
        if not self.fits(r, box, x, y):
            return False
        if r in self.edges and not plug_fits(
            box,
            self.edges[r],
            self.board,
            ((b, self.edges[s]) for s, b in self.boxes.items() if s in self.edges and s != r),
            self.space,
        ):
            return False
        c.pcb_pos = Point2D(x=x, y=y)
        self.boxes[r] = box
        return True

    def place(self, r, target):
        c = self.parts[r]
        layers = [c.layer]
        if self.dual and _bottom_eligible(c, self.rules):
            layers.append("top" if c.layer == "bottom" else "bottom")
        for layer in layers:
            c.layer = layer
            rotations = [c.pcb_rotation]
            if r not in self.edges and r not in self.holes and c.width_mm != c.footprint_depth_mm:
                rotations.append((c.pcb_rotation + 90) % 180)
            for rotation in rotations:
                c.pcb_rotation = rotation
                for x, y in self.candidates(r, target):
                    if self.try_point(r, x, y):
                        return
        raise _NoFit(
            f"{r}: no legal site respecting clearance, height, isolation and cluster limits"
        )

    def panel(self, g):
        refs = g.designators
        if not refs:
            return
        if g.align_axis == "radial":
            if g.center_designator not in self.boxes:
                self.place(g.center_designator, (self.board.center.x, self.board.center.y))
            center = self.parts[g.center_designator].pcb_pos
            # A fixed timer or a different connector edge can preclude the full reference
            # layout. Keep its resistor array paired with the LEDs around the actual timer.
            if g.name == "breath555_ring" and (ring := ring_poses(self.design, center.x, center.y)):
                for ref, (x, y, angle) in ring.items():
                    if ref not in self.boxes:
                        self.parts[ref].pcb_rotation = angle
                        if not self.try_point(ref, x, y):
                            raise _NoFit(f"{ref}: insufficient space for LED ring")
                self.ui.update(ring)
                return
            for ref, (dx, dy) in zip(refs, ring_offsets(len(refs), g.radius_mm), strict=True):
                if ref not in self.boxes and not self.try_point(ref, center.x + dx, center.y + dy):
                    raise _NoFit(f"{ref}: insufficient space for LED ring")
            return
        if all(ref in self.boxes for ref in refs):
            # Locked spacings need only meet the pitch floor; evaluate_layout checks them.
            return
        horizontal = g.align_axis == "horizontal"
        sizes = [self.parts[r].pcb_bbox() for r in refs]
        dims = [b.width if horizontal else b.height for b in sizes]
        offsets = [0.0]
        for a, b in pairwise(dims):
            offsets.append(offsets[-1] + max(g.min_pitch_mm, (a + b) / 2 + self.space))
        b = self.board
        half_h = max(box.height for box in sizes) / 2
        cy = {
            "top_edge": b.max_y - self.margin - half_h,
            "bottom_edge": b.min_y + self.margin + half_h,
            "front_center": b.center.y,
        }[g.preferred_zone]
        target = (
            (b.center.x - offsets[-1] / 2, cy)
            if horizontal
            else (
                b.center.x,
                min(
                    b.max_y - self.margin - half_h - offsets[-1],
                    max(b.min_y + self.margin + half_h, cy - offsets[-1] / 2),
                ),
            )
        )
        fixed = next(((r, o) for r, o in zip(refs, offsets) if r in self.boxes), None)
        starts = self.candidates(refs[0], target)
        if fixed:
            pos = self.parts[fixed[0]].pcb_pos
            starts = [
                (pos.x - (fixed[1] if horizontal else 0), pos.y - (0 if horizontal else fixed[1]))
            ]
        for x, y in starts:
            added = []
            for r, o in zip(refs, offsets):
                px, py = (x + o, y) if horizontal else (x, y + o)
                if r in self.boxes:
                    p = self.parts[r].pcb_pos
                    if hypot(p.x - px, p.y - py) > EPS:
                        break
                elif self.try_point(r, px, py):
                    added.append(r)
                else:
                    break
            else:
                return
            for r in added:
                del self.boxes[r]
        raise _NoFit(f"{g.name}: no aligned strip with pitch {g.min_pitch_mm:g} mm")

    def run(self):
        b = self.board
        cx, cy = b.center.x, b.center.y
        for r, lock in self.locks.items():
            c = self.parts[r]
            pos = lock.get("pcb_pos", lock)
            x = pos.get("x_mm", pos.get("x", c.pcb_pos.x))
            y = pos.get("y_mm", pos.get("y", c.pcb_pos.y))
            angle = lock.get("rotation_deg", lock.get("pcb_rotation", c.pcb_rotation)) % 360
            c.pcb_rotation = angle
            c.layer = lock.get("layer", c.layer)
            if c.pcb_rotation != angle or not self.try_point(r, x, y):
                raise _NoFit(f"{r} 锁定位姿与板框、间距或其他器件冲突，请放宽锁定或增大板框")
        for i, (r, hole) in enumerate(self.holes.items()):
            if r in self.locks:
                continue
            if hole.center:
                if not self.try_point(r, hole.center.x, hole.center.y):
                    raise _NoFit(f"{r}: fixed mounting position conflicts with board or keepout")
                continue
            hint = (
                hole.corner_hint if hole.corner_hint != "auto" else ("bl", "br", "tl", "tr")[i % 4]
            )
            c = self.parts[r]
            point = corner_position(b, c, hole.keepout_radius_mm, self.margin, hint)
            target = (point.x, point.y)
            if hole.corner_hint == "auto":
                self.place(r, target)
            elif not self.try_point(r, *target):
                raise _NoFit(f"{r}: mounting corner {hint} obstructed")
        for edge in ("left", "right", "top", "bottom"):
            refs = [r for r, e in self.edges.items() if e.edge == edge and r not in self.locks]
            if not refs:
                continue
            vertical = edge in ("left", "right")
            sizes = [self.parts[r].pcb_bbox() for r in refs]
            spans = [box.height if vertical else box.width for box in sizes]
            plugs = [self.edges[r].plug_clearance_mm for r in refs]
            gaps = [max(self.space, a + b) for a, b in pairwise(plugs)]
            frontage = plugs[0] + sum(spans) + sum(gaps) + plugs[-1]
            slack = ((b.height if vertical else b.width) - frontage) / (len(refs) + 1)
            cursor = (b.min_y if vertical else b.min_x) + plugs[0] + slack
            for r, span, gap in zip(refs, spans, [*gaps, 0]):
                center = cursor + span / 2
                self.place(r, (cx, center) if vertical else (center, cy))
                cursor += span + gap + slack
        anchors = {g.anchor_designator for g in self.rules.micro_clusters}
        primary = self.rules.enclosure.primary_io_edge
        vx, vy = {"left": (-1, 0), "right": (1, 0), "top": (0, 1), "bottom": (0, -1)}[primary]
        for r, c in self.parts.items():
            if (
                r in self.boxes
                or r in self.ui
                or (c.role not in {"mcu", "ic", "power"} and r not in anchors)
            ):
                continue
            t = (
                0.22
                if c.role == "power"
                else (-0.20 if self.design.metadata.get("lcsc_resolution") else -0.04)
            )
            jitter = self.rng.uniform(-0.12, 0.12) if self.attempt else 0
            self.place(
                r, (cx + (t * vx + jitter * vy) * b.width, cy + (t * vy + jitter * vx) * b.height)
            )
        for cluster in sorted(self.rules.micro_clusters, key=lambda g: g.max_distance_mm):
            if cluster.anchor_designator not in self.boxes:
                continue
            chip = self.parts[cluster.anchor_designator]
            anchor = chip.pcb_pos
            dx, dy = pin_offset(chip, cluster.anchor_pin)
            for r in cluster.member_designators:
                if r not in self.boxes and r not in self.ui:
                    self.place(r, (anchor.x + dx, anchor.y + dy))
        for g in self.rules.user_facing_groups:
            self.panel(g)
        for c in sorted(self.parts.values(), key=lambda c: -c.width_mm * c.footprint_depth_mm):
            r = c.designator
            if r not in self.boxes:
                linked = [self.parts[s].pcb_pos for s in self.neighbors[r] if s in self.boxes]
                target = (
                    (sum(p.x for p in linked) / len(linked), sum(p.y for p in linked) / len(linked))
                    if linked and not self.attempt
                    else (b.min_x, b.min_y)
                )
                self.place(r, target)
        # Refinement must not move a center independently of its panel ring.
        self.ui.update(
            g.center_designator for g in self.rules.user_facing_groups if g.align_axis == "radial"
        )
        self.refine()

    def refine(self):
        def cost():
            length, crossings = wire_cost(self.design)
            tightness = sum(
                hypot(
                    self.parts[a].pcb_pos.x + dx - self.parts[b].pcb_pos.x - ox,
                    self.parts[a].pcb_pos.y + dy - self.parts[b].pcb_pos.y - oy,
                )
                / limit
                for a, neighbors in self.groups.items()
                for b, limit, pin, other in neighbors
                for dx, dy in [pin_offset(self.parts[a], pin)]
                for ox, oy in [pin_offset(self.parts[b], other)]
            )
            crowding = (
                sum(
                    max(0.0, 1.5 - box_gap(self.boxes[a], self.boxes[b])) ** 2
                    for a, b in combinations(self.boxes, 2)
                    if self.parts[a].layer == self.parts[b].layer
                )
                if self.space < 1.5
                else 0.0
            )
            return length + 1.5 * crossings + tightness + 12 * crowding

        score = cost()
        movable = sorted(
            self.parts.keys() - self.holes.keys() - self.edges.keys() - self.ui - self.locks.keys()
        )
        for step in (2.0, 1.0, 0.5):
            self.rng.shuffle(movable)
            for r in movable:
                p = self.parts[r].pcb_pos
                for dx, dy in ((step, 0), (-step, 0), (0, step), (0, -step)):
                    if self.try_point(r, p.x + dx, p.y + dy):
                        new = cost()
                        if new < score - EPS:
                            score = new
                            self.moves += 1
                            break
                        self.try_point(r, p.x, p.y)
            # Exchange two nearby footprints atomically; compare only complete layouts.
            for a, b in combinations(movable, 2):
                ca, cb = self.parts[a], self.parts[b]
                pa, pb = ca.pcb_pos, cb.pcb_pos
                if ca.layer != cb.layer or hypot(pa.x - pb.x, pa.y - pb.y) > 8:
                    continue
                ba, bb = self.boxes.pop(a), self.boxes.pop(b)
                if self.try_point(a, pb.x, pb.y) and self.try_point(b, pa.x, pa.y):
                    new = cost()
                    if new < score - EPS:
                        score = new
                        self.moves += 1
                        continue
                self.boxes[a], self.boxes[b] = ba, bb
                ca.pcb_pos, cb.pcb_pos = pa, pb


def _stm32_poses(design):
    """Reference placement in mm. Edge parts still follow the mechanical rules."""
    board = design.board.bbox()
    if board.width < 70 or board.height < 48 or design.metadata.get("lcsc_resolution"):
        return {}
    # Group the two CC resistors at the receptacle and face the regulator input left.
    # Y1 sits below PD0/PD1. Each 100 nF capacitor faces a different supply pair.
    positions = {
        "R1": (11.5, 25.75, 0),
        "R2": (11.5, 22.25, 0),
        "U1": (19, 24, 180),
        "C1": (15.75, 17.75, 0),
        "C2": (17, 30.25, 0),
        "R3": (18, 37, 0),
        "D1": (23, 37, 0),
        "SW1": (48, 37, 0),
        "U2": (38, 24, 0),
        "C3": (43, 16.25, 180),
        "C4": (46.75, 26.75, 180),
        "C5": (35.5, 31.75, 0),
        "C6": (29.25, 21.5, 180),
        "C7": (30, 17.5, 180),
        "C8": (43, 12.75, 180),
        "C9": (46, 31, 180),
        "Y1": (37, 15.5, 0),
        "C10": (31, 13.75, 180),
        "C11": (37.5, 10.9, 180),
        "R4": (48, 23, 180),
        "C12": (48, 19, 0),
        "R5": (30, 25, 180),
    }
    if any(not design.get_component(ref) for ref in positions):
        return {}
    return {
        ref: {"x": board.min_x + x, "y": board.min_y + y, "pcb_rotation": angle}
        for ref, (x, y, angle) in positions.items()
    }


class PhysicsEnclosurePlacer:
    @staticmethod
    def solve(
        design: CircuitDesign,
        constraints: PlacementConstraintSet | None = None,
        enclosure: EnclosureProfile | None = None,
        seed: int = 42,
        allow_dual_side_fallback: bool = False,
        locked_poses: dict[str, dict] | None = None,
    ) -> PlacementResult:
        rules = (
            constraints.model_copy(deep=True)
            if constraints
            else ConstraintExtractor.extract(design, enclosure)
        )
        if enclosure is not None and constraints is not None:
            rules.enclosure = enclosure.model_copy(deep=True)
        floor = max(rules.min_component_clearance_mm, design.dfm.min_component_clearance_mm)
        if design.metadata.get("lcsc_resolution"):
            gap = (
                RING_COURTYARD_GAP_MM
                if design.metadata.get("reference_layout") == "breath555_ring"
                else 2 * NATIVE_COURTYARD_MM
            )
            floor = max(floor, gap)
        # Keep the DFM floor for constrained enclosures, prefer hand-solderable spacing.
        explicit = (
            constraints is not None and "min_component_clearance_mm" in constraints.model_fields_set
        )
        explicit = explicit or design.dfm.min_component_clearance_mm != 0.25
        target = floor if explicit and floor < 1.5 else SOLDER_CLEARANCE_MM
        levels = [floor] if target == floor else [max(floor, n) for n in (target, 1.2, 0.8, floor)]
        attempts = 0
        for gap in dict.fromkeys(levels):
            rules.min_component_clearance_mm = gap
            result = PhysicsEnclosurePlacer._solve_at_clearance(
                design, rules, seed, allow_dual_side_fallback, locked_poses or {}
            )
            attempts += result.solver_stats["attempts"]
            result.solver_stats.update(effective_clearance_mm=gap, attempts=attempts)
            if result.feasible:
                break
        return result

    @staticmethod
    def _solve_at_clearance(design, rules, seed, allow_dual_side_fallback, locked_poses):
        rules = rules.model_copy(deep=True)
        reasons, area, available, movable, size = _preflight(design, rules)
        stats = {
            "seed": seed,
            "attempts": 0,
            "effective_area_mm2": area,
            "usable_area_mm2": available,
        }
        can_split = bool(
            movable
            and available
            and area - movable <= available + EPS
            and area <= 2 * available + EPS
        )

        def failure(messages, suggest=False):
            if locked_poses:
                messages = [
                    *messages,
                    "请检查锁定位置（" + "、".join(locked_poses) + "），放宽相应锁定或调整板框。",
                ]
            return PlacementResult(
                feasible=False,
                constraints=rules,
                infeasibility_reasons=messages,
                recommended_min_board_mm=size,
                dual_side_suggested=suggest,
                solver_stats=stats,
            )

        if reasons:
            return failure(reasons)
        failures = []
        tried_dual = False
        for dual in (False, True):
            if dual and not (
                can_split and (allow_dual_side_fallback or rules.enclosure.allow_bottom_placement)
            ):
                break
            if not dual and area > available + EPS:
                failures.append(
                    f"Single-side area {area:.2f} mm2 exceeds available {available:.2f} mm2"
                )
                continue
            if dual:
                tried_dual = True
                rules.enclosure.allow_bottom_placement = True
            reference = preferred_poses(design, rules) if not dual and not locked_poses else {}
            if (
                not dual
                and not locked_poses
                and design.metadata.get("reference_layout") == "stm32f103"
            ):
                reference = _stm32_poses(design)
            for attempt in range(-1 if reference else 0, 3):
                copy = design.model_copy(deep=True)
                poses = reference if attempt == -1 else locked_poses
                packing = _Packing(copy, rules, Random(seed + attempt), attempt, dual, poses)
                stats["attempts"] += 1
                try:
                    packing.run()
                except KeyError as exc:
                    return failure([f"Constraint references missing designator {exc}"])
                except _NoFit as exc:
                    failures.append(str(exc))
                    continue
                report = evaluate_layout(copy, rules)
                if report.feasible:
                    if attempt == -1:
                        stats["reference_layout"] = design.metadata["reference_layout"]
                    stats.update(accepted_moves=packing.moves, dual_side=dual)
                    return PlacementResult(
                        feasible=True,
                        design=copy,
                        metrics=report,
                        constraints=rules,
                        solver_stats=stats,
                    )
                failures.extend(
                    f"{v.code} {', '.join(v.designators)}: {v.message}" for v in report.violations
                )
        if size == (ceil(design.board.width_mm), ceil(design.board.height_mm)):
            # Search exhausted: give an expansion estimate, not a proof of optimal size.
            size = (ceil(size[0] * 1.15), ceil(size[1] * 1.15))
        if rules.enclosure.fixed_cavity:
            failures.append("Fixed cavity: revise component selection or enlarge the enclosure")
        return failure(list(dict.fromkeys(failures)), can_split and not tried_dual)
