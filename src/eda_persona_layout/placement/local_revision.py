"""Bounded local search with progressively larger placement and routing scopes."""

from bisect import bisect_left, bisect_right
from dataclasses import asdict, replace
from itertools import chain, product
from math import ceil, copysign, dist, floor, hypot

from ..core.copper_diff import compare_copper
from ..core.models import CircuitDesign, Point2D
from ..eda.library_synth import offline_routing_pads
from .autorouter import ProtectedConflict, reroute_selected, route_board, verify_copper_paths
from .contact_search import ContactSearch
from .copper_clearance import inspect_copper, mounting_frame, nearby_copper, require_clearance
from .metrics import LayoutViolation, circle_gap, evaluate_layout, pin_offset, plug_envelope
from .silkscreen import plan_silkscreen
from .solver import PhysicsEnclosurePlacer
from .wire_sizes import WireSizes, require_gauges


def pose(c):
    return {"x": c.pcb_pos.x, "y": c.pcb_pos.y, "pcb_rotation": c.pcb_rotation, "layer": c.layer}


def moved_parts(before, after):
    previous = {c.designator: c for c in before.components}
    moved = {}
    for c in after.components:
        p = previous.get(c.designator)
        if p is None:
            continue
        distance = hypot(c.pcb_pos.x - p.pcb_pos.x, c.pcb_pos.y - p.pcb_pos.y)
        rotation = abs((c.pcb_rotation - p.pcb_rotation + 180) % 360 - 180)
        if round(distance, 12) > 1e-5 or round(rotation, 12) > 1e-5 or p.layer != c.layer:
            moved[c.designator] = distance
    return moved


def apply_target_poses(design, locks):
    """Fixed user targets can differ from old poses. Keep the original for ranking."""
    result = design.model_copy(deep=True)
    for ref, target in locks.items():
        part = result.get_component(ref)
        part.pcb_pos = Point2D(x=target["x"], y=target["y"])
        part.pcb_rotation = target["pcb_rotation"]
        part.layer = target["layer"]
    return result


def _cluster_limits(part, rules, fixed):
    """Allowed centre circles relative to the other, already fixed end of a cluster."""
    ref = part.designator
    for group in rules.micro_clusters:
        for member in group.member_designators:
            if ref == member and (anchor := fixed.get(group.anchor_designator)):
                dx, dy = pin_offset(anchor, group.anchor_pin)
                yield anchor.pcb_pos.x + dx, anchor.pcb_pos.y + dy, group.max_distance_mm
            elif ref == group.anchor_designator and (mate := fixed.get(member)):
                dx, dy = pin_offset(part, group.anchor_pin)
                yield mate.pcb_pos.x - dx, mate.pcb_pos.y - dy, group.max_distance_mm


class MountingPadViolation(LayoutViolation):
    normal: list[float] | None = None


def mounting_pad_conflicts(design, rules, pads_for):
    """Capture copper conflicts outside the component body, before routing."""
    physical, expanded = mounting_frame(design, rules)
    if not expanded:
        return []
    pads = pads_for(design)
    owners = {f"{pad.ref}.{pad.number}": pad.ref for pad in pads}
    report = inspect_copper(
        physical,
        pads,
        {"tracks": [], "vias": []},
        corner_radius_mm=getattr(pads_for, "corner_radius_mm", 0),
    )
    conflicts = []
    for issue in report["issues"]:
        if issue["code"] not in ("mounting_keepout", "hole_edge"):
            continue
        objects = issue["objects"]
        mount = next((key for key in objects if key in expanded), None)
        if mount is None:
            continue
        refs = [mount] + [owners[name] for name in objects if name in owners]
        obstacle = next((name for name in objects if name != mount), "板边")
        conflicts.append(
            MountingPadViolation(
                code="mounting_pad",
                normal=issue.get("normal"),
                severity="P0",
                designators=refs,
                message=f"{mount} 安装禁区到 {obstacle} 的净距 {issue['actual_mm']:g} mm，要求至少 {issue['required_mm']:g} mm",
                measured_value=issue["actual_mm"],
                limit_value=issue["required_mm"],
            )
        )
    return conflicts


def _narrow_centers(walls, origin, position):
    """Find slots skipped by the 0.25 mm grid, with their usable transverse spans.

    Walls describe forbidden intervals for the body center. A pair must
    face each other, share a span and participate in the original conflict.
    """
    order = sorted(set(walls))
    edges = [r[0] for r in order]
    spans = {}
    for _, low, a, b, active in order:
        grid = origin + ceil((low - origin) * 4 - 1e-8) / 4
        if grid - low <= 1e-7:
            continue
        start = bisect_left(edges, low - 1e-8)
        stop = bisect_right(edges, grid - 1e-7)
        for i in range(start, stop):
            high, _, c, d, opposite = order[i]
            left, right = max(a, c), min(b, d)
            if (active or opposite) and right > left + 1e-7:
                mid = round((low + high) / 2, 10)
                spans.setdefault(mid, set()).add((left, right))
    # Bound the number of extra positions in a heavily partitioned enclosure.
    nearest = sorted(spans, key=lambda v: (abs(v - position), v))[:16]
    return {v: spans[v] for v in nearest}


def _slots(walls, board, box, margin, xs, ys):
    """Test off-grid centers on one or both axes, including four-sided pockets."""
    mx, my = box.width / 2, box.height / 2
    expanded = [
        (b.min_x - mx - gap, b.max_x + mx + gap, b.min_y - my - gap, b.max_y + my + gap, active)
        for b, gap, active in walls
    ]
    # The usable area of the PCB can itself form the opposite face.
    x0, x1, y0, y1 = board.min_x, board.max_x, board.min_y, board.max_y
    expanded.extend(
        [
            (x0, x0 + mx + margin, y0, y1, False),
            (x1 - mx - margin, x1, y0, y1, False),
            (x0, x1, y0, y0 + my + margin, False),
            (x0, x1, y1 - my - margin, y1, False),
        ]
    )
    sx = _narrow_centers(expanded, x0, (box.min_x + box.max_x) / 2)
    sy = _narrow_centers(
        [(c, d, a, b, v) for a, b, c, d, v in expanded], y0, (box.min_y + box.max_y) / 2
    )

    def within(v, intervals):
        return any(lo < v < hi for lo, hi in intervals)

    for x, spans in sx.items():
        for y in ys:
            if within(y, spans):
                yield x, y
        for y, other in sy.items():
            if within(y, spans) and within(x, other):
                yield x, y
    for y, spans in sy.items():
        for x in xs:
            if within(x, spans):
                yield x, y


def _positions(part, rules, board, fixed, limits, pad_conflicts=()):
    # Try projected exits from each obstacle first, snapped *outward* on the
    # routing grid. Cross the projections to clear intersecting height zones.
    x, y = part.pcb_pos.x, part.pcb_pos.y
    box = part.pcb_bbox()
    xs, ys = {x}, {y}
    projected = set()

    def radial(dx, dy, shortfall):
        # Snap each component outward to a micron. Add the pair as one move,
        # not a Cartesian product of two unrelated obstacle projections.
        length = hypot(dx, dy)
        if length <= 1e-7:
            return

        def delta(d):
            return copysign(ceil(abs(d) * shortfall * 1000 / length - 1e-9) / 1000, d)

        projected.add((x + delta(dx), y + delta(dy)))

    def exits(b, clearance):
        for low, high, size, values, origin in (
            (b.min_x, b.max_x, box.width, xs, board.min_x),
            (b.min_y, b.max_y, box.height, ys, board.min_y),
        ):
            for extra in (0, 0.25, 0.5, 1, 2, 3):
                gap = clearance + extra
                values.update(
                    (
                        origin + floor((low - origin - size / 2 - gap) * 4) / 4,
                        origin + ceil((high - origin + size / 2 + gap) * 4) / 4,
                    )
                )

    zones = [
        z.bbox
        for z in rules.enclosure.height_keepout_zones
        if part.height_mm > z.max_height_mm + 1e-7
    ]
    heights = []
    for area in zones:
        active = box.intersects(area, -1e-7)
        if active:
            exits(area, 0)
        heights.append((area, 0, active))
    # A user-set target can displace a neighbour even when there is no height
    # restriction. Try all faces of the conflicting object before packing any
    # other part. Treat the mating envelope as a fixed obstacle too.
    edges = {rule.designator: rule for rule in rules.edge_constraints}
    spacing = rules.min_component_clearance_mm
    walls = list(heights) if any(active for _, _, active in heights) else []
    for ref, other in fixed.items():
        if other.layer != part.layer:
            continue
        obstacle = other.pcb_bbox()
        if walls:
            walls.append((obstacle, spacing, False))
        if box.intersects(obstacle, spacing - 1e-7):
            exits(obstacle, spacing)
        if ref in edges and edges[ref].plug_clearance_mm:
            envelope = plug_envelope(obstacle, edges[ref])
            if walls:
                walls.append((envelope, 0, False))
            if box.intersects(envelope, -1e-7):
                exits(envelope, 0)
    for hole in rules.mounting_keepouts:
        if hole.designator in fixed:
            center = fixed[hole.designator].pcb_pos
            radius = hole.keepout_radius_mm
            if circle_gap(box, center) < radius - 1e-7:
                dx = min(max(center.x, box.min_x), box.max_x) - center.x
                dy = min(max(center.y, box.min_y), box.max_y) - center.y
                radial(dx, dy, radius - hypot(dx, dy))
                xs.update((center.x - radius - box.width / 2, center.x + radius + box.width / 2))
                ys.update((center.y - radius - box.height / 2, center.y + radius + box.height / 2))
    for conflict in pad_conflicts:
        mount, *others = conflict.designators
        if part.designator not in others or mount not in fixed:
            continue
        center = fixed[mount].pcb_pos
        # Step away from the post by the measured shortfall. Check actual
        # pads again after movement, including rotated and offset packages.
        need = ceil((conflict.limit_value - conflict.measured_value) * 1000) / 1000
        if conflict.normal:
            radial(*conflict.normal, conflict.limit_value - conflict.measured_value)
        for axis, origin, values in ((x, center.x, xs), (y, center.y, ys)):
            for delta in (need, need + 0.125, need + 0.25, need + 0.5, need + 1):
                if axis >= origin:
                    values.add(axis + delta)
                if axis <= origin:
                    values.add(axis - delta)
    for cx, cy, radius in limits:
        length = hypot(x - cx, y - cy)
        if length > radius + 1e-7:
            for axis, center, start, values in ((x, cx, board.min_x, xs), (y, cy, board.min_y, ys)):
                projection = center + (axis - center) * radius / length
                for step in (-4, -2, -1, 0, 1, 2, 4):
                    values.add(start + (round((projection - start) * 4) + step) / 4)

    # Clipping the axes by distance prevents hundreds of overlapping height
    # zones from creating an unbounded Cartesian product.
    xs = sorted(xs, key=lambda v: (abs(v - x), v))[:72]
    ys = sorted(ys, key=lambda v: (abs(v - y), v))[:72]
    if walls:
        margin = max(rules.min_edge_margin_mm, rules.enclosure.rail_keepout_mm)
        projected.update(_slots(walls, board, box, margin, xs, ys))
    valid = (
        (a, b)
        for a, b in chain(
            product(xs, ys), ((i, j) for i, j in projected if i not in xs or j not in ys)
        )
        if (a, b) != (x, y)
        and board.min_x < a < board.max_x
        and board.min_y < b < board.max_y
        and all(hypot(a - cx, b - cy) <= radius + 1e-7 for cx, cy, radius in limits)
    )
    return sorted(valid, key=lambda p: (dist((x, y), p), p))


def _projected(design, rules, affected, *, priority=(), pad_conflicts=(), contact_search=None):
    """A narrow beam for multiple independent obstacles, with no free drift."""
    parts = {c.designator: c for c in design.components}
    board = design.board.bbox()
    frozen = {r: p for r, p in parts.items() if r not in affected}
    margin = max(rules.min_edge_margin_mm, rules.enclosure.rail_keepout_mm)
    queue = [({}, 0.0)]
    for ref in sorted(affected, key=lambda r: (r not in priority, r)):
        part = parts[ref].model_copy(deep=True)
        next_queue = []
        for chosen, length in queue:
            count = 0
            fixed = {**frozen, **chosen}
            boxes = [p.pcb_bbox() for p in fixed.values() if p.layer == part.layer]
            limits = list(_cluster_limits(part, rules, fixed))
            positions = (
                contact_search.positions()
                if contact_search is not None
                else _positions(part, rules, board, fixed, limits, pad_conflicts)
            )
            for x, y in positions:
                part.pcb_pos = Point2D(x=x, y=y)
                box = part.pcb_bbox()
                if not board.contains_box(box, margin):
                    continue
                if any(
                    part.height_mm > z.max_height_mm and box.intersects(z.bbox, -1e-7)
                    for z in rules.enclosure.height_keepout_zones
                ):
                    continue
                if any(box.intersects(b, rules.min_component_clearance_mm - 1e-7) for b in boxes):
                    continue
                if any(
                    h.designator in fixed
                    and circle_gap(box, fixed[h.designator].pcb_pos) < h.keepout_radius_mm - 1e-7
                    for h in rules.mounting_keepouts
                ):
                    continue
                if contact_search is not None and (
                    any(hypot(x - cx, y - cy) > radius + 1e-7 for cx, cy, radius in limits)
                    or not contact_search.allows(x, y)
                ):
                    continue
                p = parts[ref].pcb_pos
                next_queue.append(
                    ({**chosen, ref: part.model_copy(deep=True)}, length + hypot(x - p.x, y - p.y))
                )
                count += 1
                if count >= 12:
                    break
            part = parts[ref].model_copy(deep=True)
        queue = sorted(next_queue, key=lambda pair: pair[1])[:12]
        if not queue:
            return
    for chosen, _ in queue:
        copy = design.model_copy(deep=True)
        for ref, c in chosen.items():
            copy.get_component(ref).pcb_pos = c.pcb_pos
        if evaluate_layout(copy, rules).feasible:
            yield copy


def _conflict_scopes(design, rules, report, locks):
    """Enumerate small covers of conflicting pairs, without unlocking either end."""
    covers = {frozenset()}
    involved = set()
    edges = {e.designator: e for e in rules.edge_constraints}
    for violation in report.violations:
        refs = set(violation.designators)
        if violation.code == "edge_interface":
            ref = violation.designators[0]
            connector = design.get_component(ref)
            region = plug_envelope(connector.pcb_bbox(), edges[ref])
            refs.update(
                p.designator
                for p in design.components
                if p.layer == connector.layer
                and p.designator != ref
                and region.intersects(p.pcb_bbox(), -1e-7)
            )
        refs.difference_update(locks)
        involved.update(refs)
        if not refs:
            continue
        expanded = {c if refs & c else c | {r} for c in covers for r in refs}
        covers = set(sorted(expanded, key=lambda c: (len(c), sorted(c)))[:32])
    if involved:
        covers.add(frozenset(involved))
    return sorted(covers, key=lambda c: (len(c), sorted(c)))


def _expand(design, rules, affected, locks):
    """Try local packing, then nearest neighbours, always keeping explicit locks."""
    starts = [design.get_component(ref).pcb_pos for ref in affected]
    refs = sorted(
        (c for c in design.components if c.designator not in affected | locks.keys()),
        key=lambda c: min(hypot(c.pcb_pos.x - p.x, c.pcb_pos.y - p.y) for p in starts),
    )
    for count in sorted({0, 1, min(3, len(refs)), min(8, len(refs)), len(refs)}):
        frozen = {**locks, **{c.designator: pose(c) for c in refs[count:]}}
        fit = PhysicsEnclosurePlacer.solve(design, rules, locked_poses=frozen)
        if fit.feasible:
            yield fit.design, sorted(affected | {c.designator for c in refs[:count]})


def _linked_scopes(rules, affected, locks):
    """Try a coupled neighbour alone before releasing unrelated nearby packages."""
    neighbours = set()
    for cluster in rules.micro_clusters:
        group = {cluster.anchor_designator, *cluster.member_designators}
        if group & affected:
            neighbours.update(group - affected - locks.keys())
    for ref in sorted(neighbours):
        yield affected | {ref}
    if len(neighbours) > 1:
        yield affected | neighbours


def _routing_frame(design, previous, origin):
    """Anchor grid, obstacle copper and reported trials at the board corner.

    File origins can be anywhere, including between grid lines. Work with a
    transient view, leaving both the saved project and its origin unchanged.
    """
    if origin == (0, 0):
        return design, previous

    def local(pt):
        return round(pt[0] - origin[0], 10), round(pt[1] - origin[1], 10)

    frame = design.model_copy(deep=True)
    frame.board.origin = Point2D(x=0, y=0)
    for c in frame.components:
        x, y = local((c.pcb_pos.x, c.pcb_pos.y))
        c.pcb_pos = Point2D(x=x, y=y)
    prior = {
        **previous,
        "tracks": [
            {**t, "start": local(t["start"]), "end": local(t["end"])} for t in previous["tracks"]
        ],
        "vias": [{**v, "center": local(v["center"])} for v in previous["vias"]],
    }
    return frame, prior


def _to_file_frame(route, origin):
    if origin == (0, 0):
        return route

    def absolute(pt):
        return pt[0] + origin[0], pt[1] + origin[1]

    return replace(
        route,
        tracks=[replace(t, start=absolute(t.start), end=absolute(t.end)) for t in route.tracks],
        vias=[replace(v, center=absolute(v.center)) for v in route.vias],
    )


class UnroutedBoard(ValueError):
    def __init__(self, reason, failures, history):
        super().__init__(reason)
        self.pairs = [
            (a.rsplit(".", 1)[0], b.rsplit(".", 1)[0])
            for batch in (failures, *(step["unrouted_pairs"] for step in history))
            for _, a, b in batch
        ]


def route_candidate(
    base,
    design,
    *,
    partial,
    pads_for=offline_routing_pads,
    protected=(),
    reconnect=(),
    rules=None,
    gauges=None,
):
    moved = moved_parts(base, design)
    nets = {n.net_name for n in design.nets if any(ref in moved for ref, _ in n.nodes)}
    pads = pads_for(design)
    # No route can fix overlapping lands or a pad inside the board-edge margin.
    # Discard such poses before any grid allocation or repeated path searches.
    radius = getattr(pads_for, "corner_radius_mm", 0)
    physical, expanded = mounting_frame(design, rules)
    require_clearance(physical, pads, {"tracks": [], "vias": []}, corner_radius_mm=radius)
    origin = (design.board.origin.x, design.board.origin.y)
    frame, prior = _routing_frame(physical, base.metadata["routing"], origin)
    lands = pads if frame is design else pads_for(frame)
    protected = set(protected)
    strategy = "selected" if partial else "protected_full" if protected else "full"
    trace = {"strategy": strategy, "file_origin_mm": origin, "expanded_mounts_mm": expanded}
    route = (
        reroute_selected(
            frame,
            lands,
            prior,
            nets,
            set(moved) | expanded.keys(),
            evidence=trace,
            protected=protected,
            redraw=not partial,
            reconnect=reconnect,
            round_keepouts=tuple(expanded),
            corner_radius_mm=radius,
        )
        if partial or protected or expanded
        else route_board(frame, lands, ground_plane=False, sizes=WireSizes.read(prior))
    )
    if route.unrouted_pairs:
        reason = "未布通网络 " + "、".join(sorted({n for n, _, _ in route.unrouted_pairs}))
        nearby = [v["net"] for v in trace.get("escape_candidates", []) if v["protected"]]
        if nearby:
            reason += "，受阻焊盘附近的保护网络 " + "、".join(nearby) + " 未放开"
        raise UnroutedBoard(reason, route.unrouted_pairs, trace.get("passes", []))
    route = _to_file_frame(route, origin)
    copper = asdict(route)
    require_gauges(copper, gauges)
    verify_copper_paths(design, pads, copper)
    require_clearance(physical, pads, copper, corner_radius_mm=radius)
    design.metadata["routing"] = copper
    design.metadata["silkscreen"] = plan_silkscreen(design, pads, route.vias)
    changes = compare_copper(base.metadata.get("routing"), copper)
    changed = changes["changed_nets"]
    if changed is None:
        raise ValueError("缺少原始铜线证据")
    if (partial or protected) and (unexpected := set(changed) - set(trace["released"])):
        raise ValueError("固定网络的铜线意外改变 " + "、".join(sorted(unexpected)))
    other = sorted(set(changed) - nets)
    return {
        "moved": sorted(moved),
        "changed_nets": changed,
        "other_nets": other,
        "routing_trace": trace,
        "displacement_mm": round(sum(moved.values()), 6),
        "track_length_mm": round(route.total_track_length_mm, 6),
        "via_count": route.via_count,
        "poses": {r: pose(frame.get_component(r)) for r in moved},
    }


def rank(result):
    return (
        len(result["moved"]),
        len(result["other_nets"]),
        result["displacement_mm"],
        result["track_length_mm"],
        result["via_count"],
    )


class RepackFailure(ValueError):
    """Retain all retries on disk while showing the constraint that stopped packing."""

    def __init__(self, errors):
        super().__init__(" / ".join(dict.fromkeys(errors)))
        self.last = errors[-1]


def solve_whole(
    base, rules, locks, *, pads_for=offline_routing_pads, protected=(), verified=None, gauges=None
):
    """Repack without relaxing user poses or moving fixed copper.

    A protected trace constrains its endpoints and can intersect a newly
    placed unrelated pad. Only after the ordinary full placement fails,
    reuse a verified contact pose for displaced endpoints. Forcing all
    terminals home can put a capacitor back beneath the new height limit.
    """
    protected = set(protected)
    endpoints = {
        ref for n in base.nets if n.net_name in protected for ref, _ in n.nodes
    } - locks.keys()
    held = {}
    relocated = {}
    terminals = set()
    errors = []
    for _ in range(5):
        packed = PhysicsEnclosurePlacer.solve(base, rules, locked_poses={**held, **locks})
        if not packed.feasible:
            # The placer sees internal fallback poses as locks. Don't report
            # these as user-imposed constraints or suggest unlocking the panel.
            if held:
                trial = apply_target_poses(base, {**held, **locks})
                high = [
                    f"{'、'.join(v.designators)} 高 {v.measured_value:g} mm，超过限高 {v.limit_value:g} mm"
                    for v in evaluate_layout(trial, rules).violations
                    if v.code == "height_keepout" and held.keys() & set(v.designators)
                ]
                errors.append(
                    "保留受保护网络的端点位置时，"
                    + "；".join(high)
                    + "。请复核限高区或该网的保护要求"
                    if high
                    else "尝试保留原线附近器件的位置后，整体布局仍无法满足结构约束"
                )
                raise RepackFailure(errors)
            errors.append(" / ".join(packed.infeasibility_reasons))
            break
        board = packed.design
        contact = mounting_pad_conflicts(board, rules, pads_for)
        repair = {r for problem in contact for r in problem.designators[1:]} - locks.keys()
        if repair:
            for option in _projected(board, rules, repair, pad_conflicts=contact):
                if not mounting_pad_conflicts(option, rules, pads_for):
                    board = option
                    break
        trapped = []
        try:
            result = route_candidate(
                base,
                board,
                partial=False,
                pads_for=pads_for,
                protected=protected,
                rules=rules,
                gauges=gauges,
            )
        except ValueError as exc:
            errors.append(str(exc))
            if isinstance(exc, UnroutedBoard):
                trapped = exc.pairs
        else:
            result["routing_trace"].update(
                held_endpoints=sorted((held.keys() & endpoints) - relocated.keys()),
                relocated_endpoints=relocated,
                held_neighbours=sorted(held.keys() - endpoints - terminals),
                held_terminals=sorted(terminals),
                adjusted_for_mounts=sorted(repair),
                placement_retries=errors,
            )
            return board, result
        if not protected:
            break
        extra = endpoints - held.keys()
        if not extra:
            conflicts = nearby_copper(
                board,
                pads_for(board),
                base.metadata["routing"],
                moved=moved_parts(base, board),
                reach=board.dfm.min_trace_spacing_mm,
            )
            extra = {
                item["pad"].rsplit(".", 1)[0] for item in conflicts if item["net"] in protected
            } - (held.keys() | locks.keys())
        if not extra:
            # If one side cannot move, keeping the other in its original
            # pocket restores a known exit. Try only a failed branch, never
            # override an explicit target or a part that must clear a zone.
            fixed = held.keys() | locks.keys()
            if trapped and len(terminals) < 2:
                conflicts = evaluate_layout(apply_target_poses(base, locks), rules).violations
                excluded = fixed | {ref for v in conflicts for ref in v.designators}
                for a, b in trapped:
                    if (a in fixed) != (b in fixed):
                        ref = b if a in fixed else a
                        if ref not in excluded:
                            extra = {ref}
                            terminals.add(ref)
                            break
        if not extra:
            break
        for ref in sorted(extra):
            held[ref] = pose(base.get_component(ref))
            if ref in endpoints and verified and ref in verified and verified[ref] != held[ref]:
                held[ref] = verified[ref]
                relocated[ref] = held[ref]
    raise ValueError(" / ".join(dict.fromkeys(errors)))


def enforce_protected(result, protected):
    if broken := set(result["changed_nets"]) & set(protected):
        raise ValueError(
            "保护网络 "
            + "、".join(sorted(broken))
            + " 的原布线无法保留，请修改避让范围或明确取消该网络保护"
        )


def solve_local(
    base: CircuitDesign,
    rules,
    locks,
    *,
    geometry_errors=None,
    protected=(),
    pads_for=offline_routing_pads,
    companion=None,
    gauges=None,
):
    start = apply_target_poses(base, locks)
    specified = set(moved_parts(base, start))
    report = evaluate_layout(start, rules)
    contact = mounting_pad_conflicts(start, rules, pads_for)
    if contact:
        report.violations.extend(contact)
        report.feasible = False
    involved = {ref for v in report.violations for ref in v.designators}
    scopes = _conflict_scopes(start, rules, report, locks)
    affected = set().union(*scopes)
    if not report.feasible and not affected:
        raise ValueError("、".join(sorted(involved)) + " 已锁定，无法避让。请核对限高范围或净空")
    trials = []
    errors = []
    best = None
    attempted = set()
    pruned = 0
    contact_searches = []
    blocked = set()

    def attempt(candidate, scope):
        nonlocal best, pruned
        if any(pose(candidate.get_component(r)) != v for r, v in locks.items()):
            raise ValueError("局部搜索发生锁定漂移")
        signature = tuple(
            (c.designator, c.pcb_pos.x, c.pcb_pos.y, c.pcb_rotation, c.layer)
            for c in candidate.components
        )
        if signature in attempted:
            return
        attempted.add(signature)
        if best:
            moves = moved_parts(base, candidate)
            # Even with zero unrelated changes, a strictly worse prefix of
            # the ranking cannot win regardless of track length or via count.
            optimistic = (len(moves), 0, round(sum(moves.values()), 6))
            if optimistic > rank(best[0])[:3]:
                pruned += 1
                return
        if geometry_errors and (problems := geometry_errors(candidate)):
            errors.extend(problems)
            return
        try:
            result = route_candidate(
                base,
                candidate,
                partial=True,
                pads_for=pads_for,
                protected=protected,
                rules=rules,
                gauges=gauges,
            )
            enforce_protected(result, protected)
        except ValueError as exc:
            if isinstance(exc, ProtectedConflict):
                blocked.update(exc.nets)
            errors.append(str(exc))
            return
        options = [(result, candidate)]
        # A moved land may still cross an old trace. Keeping it minimises the
        # number of edits, but can be longer than reconnecting the direct net.
        # Trial both at exactly this pose, without freeing a single other net.
        trace = result["routing_trace"]
        retained = set(trace["still_connected"]) | {h["net"] for h in trace.get("retired_vias", ())}
        direct = retained - set(protected)
        if direct and result["changed_nets"]:
            alternative = candidate.model_copy(deep=True)
            preserve = set(protected) | (set(trace["fixed"]) - direct)
            try:
                refreshed = route_candidate(
                    base,
                    alternative,
                    partial=True,
                    pads_for=pads_for,
                    protected=preserve,
                    reconnect=direct,
                    rules=rules,
                    gauges=gauges,
                )
                enforce_protected(refreshed, preserve)
            except ValueError as exc:
                errors.append("重接直连网未采用。" + str(exc))
            else:
                delta = compare_copper(
                    candidate.metadata["routing"], alternative.metadata["routing"]
                )
                if delta["changed_nets"]:
                    options.append((refreshed, alternative))
        for trial, _ in options:
            trial["scope"] = scope
            trials.append(trial)
        options.sort(key=lambda pair: rank(pair[0]))
        if best is None or rank(options[0][0]) < rank(best[0]):
            best = (*options[0], options[1:])

    for scope in scopes:
        if best and len(scope | specified) > len(best[0]["moved"]):
            break
        initial = len(attempted)
        for candidate in _projected(start, rules, scope, pad_conflicts=contact):
            attempt(candidate, sorted(scope | specified))
        # Stay within the original single-part scope before trying to free
        # neighbours. A diagonal trace can be missed by every obstacle exit.
        if best is None and protected and len(scope) == 1:
            ref = next(iter(scope))
            search = ContactSearch(start, ref, pads_for(start), base.metadata["routing"], protected)
            if search.contacts:
                before = len(attempted)
                search.info["ordinary"] = before - initial
                prior_pruned = pruned
                for candidate in _projected(start, rules, scope, contact_search=search):
                    attempt(candidate, sorted(scope | specified))
                search.info["attempted"] = len(attempted) - before - (pruned - prior_pruned)
                search.info["succeeded"] = best is not None
                contact_searches.append(search.info)
    if not best and affected:
        for scope in _linked_scopes(rules, affected, locks):
            if best and len(scope | specified) > len(best[0]["moved"]):
                break
            scopes.append(scope)
            for candidate in _projected(
                start, rules, scope, priority=affected, pad_conflicts=contact
            ):
                attempt(candidate, sorted(scope | specified))
    if not best and affected:
        for candidate, scope in _expand(start, rules, affected, locks):
            attempt(candidate, sorted(set(scope) | specified))
            if best:
                break
    if not best:
        names = "、".join(sorted(affected | specified)) or "当前布局"
        reasons = [names + " 未找到可布通位置，请核对净空或调整允许移动的范围"]
        if blocked:
            reasons.append(
                "试布时保护网络 " + "、".join(sorted(blocked)) + " 曾与移动后的焊盘或净距要求冲突"
            )
        for search_info in contact_searches:
            contacts = "、".join(
                f"{search_info['ref']}.{pad} 接 {net}"
                for pad, net in search_info["protected_pads"].items()
            )
            reasons.append(
                f"{contacts}。沿原线按 {search_info['pitch_mm']:g} mm 采样，"
                f"单轴范围 ±{search_info['reach_mm']:g} mm，{search_info['samples']} 个采样位置，"
                f"{search_info['attempted']} 个补充试布位置"
            )
        if not blocked or not contact_searches:
            reasons.extend(list(dict.fromkeys(errors))[:2])
        raise ValueError(" / ".join(dict.fromkeys(reasons)))
    if companion is not None:
        companion.extend(best[2])
    return best[1], {
        "alternatives": sorted(trials, key=rank),
        "routing_trace": best[0]["routing_trace"],
        "routing_failures": list(dict.fromkeys(errors)),
        "attempts": len(attempted),
        "pruned": pruned,
        "contact_searches": contact_searches,
        "scopes": [sorted(s | specified) for s in scopes],
        "affected": sorted(affected | specified),
    }
