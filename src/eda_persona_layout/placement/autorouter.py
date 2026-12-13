"""Deterministic two-layer rectilinear router. All geometry is in millimetres."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from heapq import heappop, heappush
from itertools import pairwise, product
from math import ceil, dist, floor, inf

from ..core.units import oriented_offset

XY = tuple[float, float]
Cell = tuple[int, int, int]


@dataclass(frozen=True)
class Pad:
    ref: str
    number: str
    net: str | None
    center: XY
    width: float
    height: float
    layers: tuple[int, ...]


@dataclass(frozen=True)
class TrackSegment:
    net: str
    layer: int
    start: XY
    end: XY
    width: float


@dataclass(frozen=True)
class ViaSpec:
    net: str
    center: XY
    drill: float
    diameter: float


@dataclass
class RoutingResult:
    tracks: list[TrackSegment] = field(default_factory=list)
    vias: list[ViaSpec] = field(default_factory=list)
    routed_nets: list[str] = field(default_factory=list)
    unrouted_pairs: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def total_track_length_mm(self):
        return sum(dist(t.start, t.end) for t in self.tracks)

    @property
    def via_count(self):
        return len(self.vias)


def _search(start, goal, allowed, via_allowed, tree, via_cost=24, bottom_cost=1.3, limit=60000):
    def estimate(node):
        return abs(node[0] - goal[0]) + abs(node[1] - goal[1]) + via_cost * (node[2] != goal[2])

    # Preserve the neighbour order for deterministic tie breaks. Horizontal runs
    # are cheaper on top, vertical runs on the bottom.
    def moves(layer, horizontal, vertical):
        return (
            (1, 0, layer, horizontal),
            (-1, 0, layer, horizontal),
            (0, 1, layer, vertical),
            (0, -1, layer, vertical),
            (0, 0, 3 - layer, via_cost),
        )

    steps = {1: moves(1, 1.0, 1.18), 2: moves(2, bottom_cost + 0.18, bottom_cost)}
    queue = [(estimate(start), 0, start)]
    costs = {start: 0}
    parent = {}
    while queue and len(costs) <= limit:
        _, cost, node = heappop(queue)
        if costs[node] != cost:
            continue
        if node == goal or node in tree:
            path = [node]
            while node in parent:
                node = parent[node]
                path.append(node)
            return path[::-1]
        x, y, layer = node
        prev = parent.get(node)
        on_trace = prev is not None and prev[2] == layer
        for dx, dy, next_layer, step in steps[layer]:
            nxt = (x + dx, y + dy, next_layer)
            if on_trace and next_layer == layer and (prev[0] != x - dx or prev[1] != y - dy):
                step += 0.04
            new = cost + step
            if new >= costs.get(nxt, inf) or not allowed(nxt):
                continue
            if next_layer != layer and not via_allowed(x, y):
                continue
            costs[nxt] = new
            parent[nxt] = node
            heappush(queue, (new + estimate(nxt), new, nxt))
    return None


def _routing_pads(design, pads):
    if pads is None and "routing_pads" in design.metadata:
        pads = [Pad(**p) for p in design.metadata["routing_pads"]]
    if pads is None:
        pads = []
        for c in design.components:
            for p in c.pins:
                dx, dy = oriented_offset(p.offset.x, p.offset.y, c.pcb_rotation, c.layer)
                pads.append(
                    Pad(
                        c.designator,
                        p.number,
                        p.net,
                        (c.pcb_pos.x + dx, c.pcb_pos.y + dy),
                        0,
                        0,
                        (1 if c.layer == "top" else 2,),
                    )
                )
    return list(pads)


def _score(route):
    return len(route.unrouted_pairs), route.via_count, route.total_track_length_mm


def _main_plane(board, obstacles, ground, spacing, grid):
    """Largest connected region on the bottom after signal routing (conservative raster)."""
    xmin, xmax = ceil(board.min_x / grid) + 1, floor(board.max_x / grid)
    ymin, ymax = ceil(board.min_y / grid) + 1, floor(board.max_y / grid)
    available = {(x, y) for x in range(xmin, xmax) for y in range(ymin, ymax)}
    for owner, layers, left, bottom, right, top in obstacles:
        if owner == ground or 2 not in layers:
            continue
        for x in range(ceil((left - spacing) / grid), floor((right + spacing) / grid) + 1):
            for y in range(ceil((bottom - spacing) / grid), floor((top + spacing) / grid) + 1):
                available.discard((x, y))
    largest = set()
    while len(available) > len(largest):
        todo = [available.pop()]
        region = set(todo)
        while todo:
            x, y = todo.pop()
            for point in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if point in available:
                    available.remove(point)
                    region.add(point)
                    todo.append(point)
        if len(region) > len(largest):
            largest = region
    return largest


def _check_stitches(design, pads, route, targets=()):
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND"}
    # Check actual vias after the signal pass. An isolated stitch can often reach the
    # main pour with just a short top-side bridge, avoiding another full ground tree.
    suspect = [
        Pad("via", str(i), v.net, v.center, 0, 0, (1,))
        for i, v in enumerate(route.vias)
        if v.net in grounds
    ]
    if not suspect and not targets:
        return route
    patched = _route(
        design,
        pads,
        0.25,
        True,
        seed=_without_nets(route, set()),
        retry=True,
        selected=grounds,
        patches=(suspect, targets),
    )
    if len(patched.unrouted_pairs) == len(route.unrouted_pairs):
        return patched
    # If top copper cages the via, open the bottom plane instead. Rip up only the
    # signal traces bordering the island, then re-evaluate the resulting pour.
    failed = {ref for _, ref, _ in patched.unrouted_pairs if ref.startswith("via.")}
    points = [p.center for p in suspect if f"via.{p.number}" in failed]
    points.extend(p.center for p in targets)
    if not points:
        return patched
    power = {r.net_name for r in design.power_rails}
    blockers = {
        t.net
        for t in route.tracks
        if t.layer == 2
        and t.net not in grounds
        and any(
            all(min(a, b) - 1.5 <= q <= max(a, b) + 1.5 for a, b, q in zip(t.start, t.end, p))
            for p in points
        )
    }
    if not blockers:
        return patched
    order = sorted(blockers, key=lambda n: (n not in power, n))
    for priority in (order, order[::-1]):
        seed = _without_nets(route, blockers)
        candidate = _route(
            design, pads, 0.125, True, seed=seed, retry=True, selected=blockers, priority=priority
        )
        if candidate.unrouted_pairs:
            continue
        checked = _route(
            design,
            pads,
            0.25,
            True,
            seed=candidate,
            retry=True,
            selected=grounds,
            patches=(suspect, []),
        )
        if not checked.unrouted_pairs:
            return checked
    return patched


def repair_connections(design, pads, route, targets, attempt=0):
    """Rebuild disconnected signal trees and bridge reported ground islands to the plane."""
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND"}
    priority = [p.net for p in targets if p.net not in grounds]
    priority.extend(n for n, _, _ in route.unrouted_pairs)
    if attempt:
        # A persistent split needs a physical ground tree even if the pour cannot join it.
        return _route(
            design, pads, 0.125, False, retry=True, priority=[*priority, *sorted(grounds)]
        )
    if priority:
        route = _retry(design, pads, route, 0.25, True, priority)
    return _check_stitches(design, pads, route, [p for p in targets if p.net in grounds])


def _without_nets(route, removed):
    return RoutingResult(
        [t for t in route.tracks if t.net not in removed],
        [v for v in route.vias if v.net not in removed],
        [n for n in route.routed_nets if n not in removed],
        [p for p in route.unrouted_pairs if p[0] not in removed],
    )


def _retry(design, pads, route, grid, ground_plane, priority):
    """Try the failed nets in place, then remove neighbouring blockers, finally reorder all."""
    best = None
    priority = list(dict.fromkeys(priority))
    full_passes = set()
    for attempt in range(6):
        dense = attempt % 2 == 1
        if attempt == 0:
            removed = set(priority)
        elif attempt == 1:
            # Tracks immediately beside a terminal can seal the only escape corridor.
            points = [pad.center for pad in pads if pad.net in priority]
            removed = set(priority)
            for t in route.tracks:
                if any(
                    all(min(a, b) - 2 <= q <= max(a, b) + 2 for a, b, q in zip(t.start, t.end, p))
                    for p in points
                ):
                    removed.add(t.net)
        else:
            # A full rebuild is deterministic for a given order and density.
            key = (dense, tuple(priority))
            if key in full_passes:
                break
            full_passes.add(key)
            removed = {p.net for p in pads if p.net}
        seed = _without_nets(route, removed)
        candidate = _route(
            design,
            pads,
            min(grid, 0.125),
            ground_plane,
            retry=True,
            seed=seed,
            selected=removed,
            priority=priority,
            dense=dense,
            reserve=attempt >= 2,
        )
        if not candidate.unrouted_pairs:
            return candidate
        if best is None or _score(candidate) < _score(best):
            best = candidate
        priority = list(dict.fromkeys([p[0] for p in candidate.unrouted_pairs] + priority))
    return best


def _routing_rules(rules):
    drill = max(0.3, rules.min_via_drill_mm)
    diameter = max(0.65, drill + 2 * rules.min_annular_ring_mm)
    return drill, diameter, max(0.18, rules.min_trace_spacing_mm)


def _smd_groups(pads):
    by_ref = defaultdict(list)
    for pad in pads:
        by_ref[pad.ref].append(pad)
    for group in by_ref.values():
        if len(group) >= 6 and all(len(p.layers) == 1 for p in group):
            yield group


def _tight_pitch_groups(pads, failed, rules):
    """Find failed SMD rows whose adjacent exits cannot fit two vias side by side."""
    _, diameter, spacing = _routing_rules(rules)
    failed_nets = {net for net, _, _ in failed}
    return [
        group
        for group in _smd_groups(pads)
        if any(
            (a.net in failed_nets or b.net in failed_nets)
            and dist(a.center, b.center) < diameter + spacing
            for a, b in pairwise(group)
        )
    ]


def route_board(design, pads=None, grid=0.25, *, ground_plane=True):
    if grid not in (0.25, 0.5):
        raise ValueError("Unsupported routing grid")
    pads = _routing_pads(design, pads)
    route = _route(design, pads, grid, ground_plane)
    fanout = None
    if route.unrouted_pairs and not ground_plane:
        tight = _tight_pitch_groups(pads, route.unrouted_pairs, design.dfm)
        if tight:
            # Give adjacent leads opposite exits before earlier nets close off the row.
            fanout = _route(design, pads, 0.125, False, retry=True, staggered=tight)
            if not fanout.unrouted_pairs:
                return fanout
    # Retain the low-via strategy on boards where just changing the net order suffices.
    priority = []
    trial = route
    for _ in range(2):
        if not trial.unrouted_pairs:
            break
        next_priority = list(dict.fromkeys([n for n, _, _ in trial.unrouted_pairs] + priority))
        if next_priority == priority:
            break
        priority = next_priority
        trial = _route(design, pads, grid, ground_plane, priority=priority)
        route = min(route, trial, key=_score)
    if route.unrouted_pairs:
        retry = _retry(
            design, pads, route, grid, ground_plane, [p[0] for p in route.unrouted_pairs]
        )
        route = min(route, retry, key=_score)
        if fanout is not None:
            route = min(route, fanout, key=_score)
    elif ground_plane and route.via_count * 100 > design.board.width_mm * design.board.height_mm:
        # Keep the alternative low-via ordering for dense but fully routed boards.
        route = min(route, _route(design, pads, grid, ground_plane, dense=True), key=_score)
    if ground_plane:
        route = _check_stitches(design, pads, route)
    return route


def _route(
    design,
    pads,
    grid,
    ground_plane,
    *,
    dense=False,
    retry=False,
    seed=None,
    selected=None,
    priority=(),
    patches=None,
    reserve=False,
    staggered=(),
):
    stitch_radius = 5.8 if dense else 4.8
    board = design.board.bbox()
    rules = design.dfm
    result = seed or RoutingResult()
    nets = defaultdict(list)
    # Rectangular conservative copper envelopes include duplicate/NC and through-hole pads.
    obstacles = []

    def obstacle(net, layers, a, b, rx, ry):
        obstacles.append(
            (
                net,
                layers,
                min(a[0], b[0]) - rx,
                min(a[1], b[1]) - ry,
                max(a[0], b[0]) + rx,
                max(a[1], b[1]) + ry,
            )
        )

    for pad in pads:
        if pad.net:
            nets[pad.net].append(pad)
        obstacle(pad.net, pad.layers, pad.center, pad.center, pad.width / 2, pad.height / 2)
    for c in design.components:
        if c.role == "mounting_hole":
            radius = max(c.width_mm / 2, c.footprint_depth_mm / 2, c.keepout_radius_mm or 0)
            point = (c.pcb_pos.x, c.pcb_pos.y)
            obstacle(None, (1, 2), point, point, radius, radius)
    for t in result.tracks:
        obstacle(t.net, (t.layer,), t.start, t.end, t.width / 2, t.width / 2)
    for v in result.vias:
        obstacle(v.net, (1, 2), v.center, v.center, v.diameter / 2, v.diameter / 2)
    power = {r.net_name for r in design.power_rails}
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND"}
    if not ground_plane:
        grounds.clear()
    drill, diameter, spacing = _routing_rules(rules)
    # Reserve escape lanes at fine-pitch rows. Reservations are not copper:
    # the owning net can leave on either layer without paying for an unused via.
    reservations = []
    if reserve or staggered:
        for group in staggered or _smd_groups(pads):
            # Count unconnected leads too so a changed signal preserves row parity.
            for index, pad in enumerate(group):
                if not pad.net or len(pad.layers) != 1 or pad.net in grounds:
                    continue
                axis = int(pad.height > pad.width)
                if min(pad.width, pad.height) > 0.9 or max(pad.width, pad.height) < 1:
                    continue
                center = sum(p.center[axis] for p in group) / len(group)
                end = list(pad.center)
                direction = 1 if end[axis] > center else -1
                if staggered and index % 2:
                    direction *= -1
                end[axis] += direction * (
                    max(pad.width, pad.height) / 2 + diameter / 2 + spacing + grid
                )
                radius = max(0.125, rules.min_trace_width_mm / 2)
                obstacle(pad.net, pad.layers, pad.center, end, radius, radius)
                reservations.append(obstacles.pop())
                if staggered:
                    obstacle(pad.net, (1, 2), end, end, diameter / 2, diameter / 2)
                    reservations.append(obstacles.pop())

    def route_net(net):
        if len(nets[net]) < 2 and net not in grounds:
            return
        width = max(0.5 if net in power else 0.25, rules.min_trace_width_mm)

        fixed = len(obstacles)
        obstacles.extend(r for r in reservations if r[0] != net)
        if retry and net in grounds:
            width = max(0.25, rules.min_trace_width_mm)

        # Inflate by half a grid as well: adjacent clear cells imply a clear
        # connecting segment, including the off-grid endpoint fanout.
        edge = rules.min_copper_to_edge_mm + width / 2
        xmin, xmax = ceil((board.min_x + edge) / grid), floor((board.max_x - edge) / grid)
        ymin, ymax = ceil((board.min_y + edge) / grid), floor((board.max_y - edge) / grid)

        def blocked_cells(radius, *, for_vias=False):
            blocked = set()
            margin = spacing + radius + grid / 2
            for owner, layers, left, bottom, right, top in obstacles:
                if owner == net and not for_vias:
                    continue
                xs = range(
                    max(xmin, ceil((left - margin) / grid)),
                    min(xmax, floor((right + margin) / grid)) + 1,
                )
                ys = range(
                    max(ymin, ceil((bottom - margin) / grid)),
                    min(ymax, floor((top + margin) / grid)) + 1,
                )
                if for_vias:
                    # A through via needs both layers clear, including same-net pads.
                    if 1 in layers or 2 in layers:
                        blocked.update(product(xs, ys))
                else:
                    blocked.update(product(xs, ys, layers))
            return blocked

        blocked = blocked_cells(width / 2)
        via_blocked = blocked_cells(diameter / 2, for_vias=True)
        del obstacles[fixed:]
        if staggered:
            # After the owning net is routed only its real tracks and vias need clearance.
            reservations[:] = [r for r in reservations if r[0] != net]

        def inside(x, y, radius):
            edge = rules.min_copper_to_edge_mm + radius
            return (
                board.min_x + edge <= x <= board.max_x - edge
                and board.min_y + edge <= y <= board.max_y - edge
            )

        def allowed(cell):
            return cell not in blocked and xmin <= cell[0] <= xmax and ymin <= cell[1] <= ymax

        own_vias = [v.center for v in result.vias if v.net == net]

        def via_allowed(x, y):
            if (x, y) in via_blocked:
                return False
            point = (x * grid, y * grid)
            # Reuse coincident same-net vias, and leave a drill web between distinct holes.
            if own_vias and any(1e-8 < dist(center, point) < drill + 0.3 for center in own_vias):
                return False
            return inside(*point, diameter / 2)

        def cell(pad):
            return round(pad.center[0] / grid), round(pad.center[1] / grid), pad.layers[0]

        def track(layer, p, q, trace_width=width):
            if dist(p, q) > 1e-9:
                result.tracks.append(TrackSegment(net, layer, p, q, trace_width))
                obstacle(net, (layer,), p, q, trace_width / 2, trace_width / 2)

        def _aabb_clear(layer, a, b, trace_width=width):
            margin = spacing + trace_width / 2
            al = min(a[0], b[0]) - margin
            ab = min(a[1], b[1]) - margin
            ar = max(a[0], b[0]) + margin
            at = max(a[1], b[1]) + margin
            if not (inside(*a, trace_width / 2) and inside(*b, trace_width / 2)):
                return False
            for owner, layers, left, bottom, right, top in obstacles:
                if owner == net or layer not in layers:
                    continue
                if al <= right and ar >= left and ab <= top and at >= bottom:
                    return False
            return True

        def emit_polyline(layer, points):
            """Emit a same-layer orthogonal chain with clearance-checked 45-degree corner chamfers."""
            pts = []
            for pt in points:
                if not pts or dist(pts[-1], pt) > 1e-9:
                    pts.append(pt)
            if len(pts) < 2:
                return
            if len(pts) == 2:
                track(layer, pts[0], pts[1])
                return

            # Merge collinear consecutive segments before chamfering corners.
            merged = [pts[0]]
            for i in range(1, len(pts) - 1):
                p0, p1, p2 = merged[-1], pts[i], pts[i + 1]
                dx1, dy1 = p1[0] - p0[0], p1[1] - p0[1]
                dx2, dy2 = p2[0] - p1[0], p2[1] - p1[1]
                if abs(dx1 * dy2 - dy1 * dx2) <= 1e-9 and (dx1 * dx2 + dy1 * dy2) >= 0:
                    continue
                merged.append(p1)
            merged.append(pts[-1])

            if len(merged) == 2:
                track(layer, merged[0], merged[1])
                return

            # Compute safe 45-degree chamfer distance at each 90-degree interior corner.
            n = len(merged)
            seg_lens = [dist(merged[i], merged[i + 1]) for i in range(n - 1)]
            chamfers = [0.0] * n
            for i in range(1, n - 1):
                p0, p1, p2 = merged[i - 1], merged[i], merged[i + 1]
                dx1, dy1 = p1[0] - p0[0], p1[1] - p0[1]
                dx2, dy2 = p2[0] - p1[0], p2[1] - p1[1]
                l1, l2 = seg_lens[i - 1], seg_lens[i]
                if l1 <= 1e-9 or l2 <= 1e-9:
                    continue
                # Only chamfer orthogonal (90-degree) turns into 45-degree bevels.
                if abs(dx1 * dx2 + dy1 * dy2) > 1e-6 * l1 * l2:
                    continue
                u1 = (dx1 / l1, dy1 / l1)
                u2 = (dx2 / l2, dy2 / l2)
                max_c = min(l1 * 0.45, l2 * 0.45, 1.25)
                candidates = [c for c in (1.25, 1.0, 0.75, 0.5, 0.35, 0.25) if c <= max_c + 1e-9]
                if not candidates and max_c >= 0.15:
                    candidates = [round(max_c, 3)]
                for c in candidates:
                    b1 = (p1[0] - u1[0] * c, p1[1] - u1[1] * c)
                    b2 = (p1[0] + u2[0] * c, p1[1] + u2[1] * c)
                    if _aabb_clear(layer, b1, b2):
                        chamfers[i] = c
                        break

            out_pts = [merged[0]]
            for i in range(1, n - 1):
                c = chamfers[i]
                if c > 0:
                    p0, p1, p2 = merged[i - 1], merged[i], merged[i + 1]
                    l1, l2 = seg_lens[i - 1], seg_lens[i]
                    b1 = (p1[0] - (p1[0] - p0[0]) / l1 * c, p1[1] - (p1[1] - p0[1]) / l1 * c)
                    b2 = (p1[0] + (p2[0] - p1[0]) / l2 * c, p1[1] + (p2[1] - p1[1]) / l2 * c)
                    out_pts.extend((b1, b2))
                else:
                    out_pts.append(merged[i])
            out_pts.append(merged[-1])
            for a, b in pairwise(out_pts):
                track(layer, a, b)

        def pos(n):
            return n[0] * grid, n[1] * grid

        def terminal(pad):
            # The grid point is already a valid terminal inside the pad. Tiny angled
            # tails to its exact centre can make the editor skew a long merged trace.
            point = pos(cell(pad))
            if dist(point, pad.center) < min(pad.width, pad.height) / 2:
                return point
            return pad.center

        escapes = {}

        def escape(pad):
            start = cell(pad)
            if allowed(start):
                return start
            if id(pad) in escapes:
                return escapes[id(pad)]
            # Leave a fine-pitch pad along its long axis before snapping to the
            # routing grid. The neck and its connection to the grid must both clear.
            axis = 0 if pad.width > pad.height else 1
            neck = max(rules.min_trace_width_mm, min(width, pad.width, pad.height, 0.25))
            axes = (axis, 1 - axis) if retry else (axis,)
            for steps in range(1, 1 + ceil((max(pad.width, pad.height) / 2 + 2) / grid)):
                for axis, sign in ((a, s) for a in axes for s in (1, -1)):
                    x, y, l = start
                    node = (x + sign * steps, y, l) if axis == 0 else (x, y + sign * steps, l)
                    point = pos(node)
                    bend = (point[0], pad.center[1]) if axis == 0 else (pad.center[0], point[1])
                    if (
                        allowed(node)
                        and _aabb_clear(l, pad.center, bend, neck)
                        and _aabb_clear(l, bend, point, neck)
                    ):
                        track(l, pad.center, bend, neck)
                        track(l, bend, point, neck)
                        escapes[id(pad)] = node
                        return node
            return start

        def add_via(node):
            point = pos(node)
            via = ViaSpec(net, point, drill, diameter)
            if via not in result.vias:
                result.vias.append(via)
                own_vias.append(point)
                obstacle(net, (1, 2), point, point, diameter / 2, diameter / 2)

        if net in grounds:
            stitches = {cell(pad) for pad in nets[net] if len(pad.layers) == 2}
            plane = None
            targets = nets[net]
            if patches:
                suspect, forced = patches
                plane = _main_plane(board, obstacles, net, spacing + grid / 2, grid)
                targets = [p for p in forced if p.net == net]
                targets.extend(p for p in suspect if p.net == net and cell(p)[:2] not in plane)
                stitches.clear()
            # Escape SMD ground pads to the opposite plane. PTH pads already stitch both faces.
            for pad in targets:
                if len(pad.layers) == 2 and plane is None:
                    continue
                start = escape(pad)
                queue = deque([start] if allowed(start) else [])
                parent = {start: None}
                nearby = {
                    s
                    for s in stitches
                    if s[2] == start[2] and dist(s[:2], start[:2]) * grid <= stitch_radius
                }
                fallback = None
                while queue:
                    node = queue.popleft()
                    if (
                        fallback is None
                        and via_allowed(*node[:2])
                        and (plane is None or node[:2] in plane)
                    ):
                        fallback = node
                    if node in nearby or (
                        fallback
                        and (not nearby or (retry and dist(node[:2], start[:2]) * grid >= 2.5))
                    ):
                        if node not in nearby:
                            node = fallback
                        break
                    for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                        nxt = (node[0] + dx, node[1] + dy, node[2])
                        if (
                            nxt not in parent
                            and dist(nxt[:2], start[:2]) * grid
                            <= (10 if patches else stitch_radius)
                            and allowed(nxt)
                        ):
                            queue.append(nxt)
                            parent[nxt] = node
                else:
                    node = fallback
                if node is None:
                    result.unrouted_pairs.append((net, f"{pad.ref}.{pad.number}", "plane"))
                    continue
                if node not in stitches:
                    add_via(node)
                    stitches.add(node)
                chain = []
                while node is not None:
                    chain.append(pos(node))
                    node = parent[node]
                if id(pad) not in escapes:
                    chain.append(terminal(pad))
                emit_polyline(start[2], chain[::-1])
            return
        tree = set()
        remaining = list(nets[net])
        joined = [remaining.pop(0)]
        failed = False
        while remaining:
            a, b = min(
                ((a, b) for a in joined for b in remaining),
                key=lambda pair: dist(pair[0].center, pair[1].center),
            )
            remaining.remove(b)
            start, goal = escape(a), escape(b)
            tree.add(start)
            if len(a.layers) == 2 and id(a) not in escapes:
                tree.add((*start[:2], 3 - start[2]))
            path = (
                _search(
                    goal,
                    start,
                    allowed,
                    via_allowed,
                    tree,
                    7 if retry else (26 if dense else 44),
                    1.05 if retry else (1.4 if dense else 1.5),
                    350000 if retry else 95000,
                )
                if allowed(start)
                and allowed(goal)
                and all(inside(*p.center, width / 2) for p in (a, b))
                else None
            )
            if path is None:
                result.unrouted_pairs.append((net, f"{a.ref}.{a.number}", f"{b.ref}.{b.number}"))
                failed = True
                continue
            joined.append(b)
            first_track = len(result.tracks)
            path.reverse()
            # Split the routed path into same-layer polylines and chamfer 90-degree corners to 45°.
            layer_chain = (
                [pos(path[0])]
                if id(a) in escapes or path[0] != start
                else [terminal(a), pos(path[0])]
            )
            layer_id = path[0][2]
            for cur, nxt in pairwise(path):
                if cur[2] != nxt[2]:
                    emit_polyline(layer_id, layer_chain)
                    add_via(cur)
                    layer_id = nxt[2]
                    layer_chain = [pos(nxt)]
                else:
                    layer_chain.append(pos(nxt))
            if id(b) not in escapes:
                layer_chain.append(terminal(b))
            emit_polyline(layer_id, layer_chain)
            # A chamfer removes its original grid corner. Only allow later branches
            # to terminate on copper actually emitted, including T junctions.
            for segment in result.tracks[first_track:]:
                x, y = segment.start
                u, v = segment.end
                if abs(x - u) < 1e-8:
                    for iy in range(ceil(min(y, v) / grid), floor(max(y, v) / grid) + 1):
                        tree.add((round(x / grid), iy, segment.layer))
                elif abs(y - v) < 1e-8:
                    for ix in range(ceil(min(x, u) / grid), floor(max(x, u) / grid) + 1):
                        tree.add((ix, round(y / grid), segment.layer))
        if not failed:
            result.routed_nets.append(net)

    order = sorted(nets, key=lambda n: (n not in power, -len(nets[n]), n))
    if not ground_plane:

        def span(name):
            return max(dist(a.center, b.center) for a in nets[name] for b in nets[name])

        order = sorted(nets, key=lambda name: (span(name), name))
    elif dense:
        order = sorted(nets, key=lambda n: (-len(nets[n]), n))
    for net in dict.fromkeys([*sorted(grounds & nets.keys()), *priority, *order]):
        if net in nets and (selected is None or net in selected):
            route_net(net)
    return result
