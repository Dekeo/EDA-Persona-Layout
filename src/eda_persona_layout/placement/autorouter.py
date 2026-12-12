"""Deterministic two-layer rectilinear router. All geometry is in millimetres."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from heapq import heappop, heappush
from itertools import pairwise
from math import ceil, dist, floor
from random import Random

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


def _search(start, goal, allowed, via_allowed, tree, via_cost=24, bottom_cost=1.3):
    def estimate(node):
        return abs(node[0] - goal[0]) + abs(node[1] - goal[1]) + via_cost * (node[2] != goal[2])

    queue = [(estimate(start), 0, start)]
    costs = {start: 0}
    parent = {}
    while queue:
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
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (0, 0)):
            via = dx == dy == 0
            nxt = (x + dx, y + dy, 3 - layer if via else layer)
            step = (
                via_cost
                if via
                else (1 + 0.18 * bool(dy) if layer == 1 else bottom_cost + 0.18 * bool(dx))
            )
            if node in parent and not via and parent[node][2] == layer:
                step += 0.04 * (parent[node][0] != x - dx or parent[node][1] != y - dy)
            new = cost + step
            if new >= costs.get(nxt, float("inf")) or not allowed(nxt):
                continue
            if via and not via_allowed(x, y):
                continue
            costs[nxt] = new
            parent[nxt] = node
            heappush(queue, (new + estimate(nxt), new, nxt))
    return None


def route_board(design, pads=None, grid=0.25, *, ground_plane=True):
    route = _route(design, pads, grid, ground_plane, dense=False)
    if ground_plane and (
        route.unrouted_pairs
        or route.via_count * 100 > design.board.width_mm * design.board.height_mm
    ):
        # Dense boards: try fanout order with a wider ground sharing radius.
        alternate = _route(design, pads, grid, ground_plane, dense=True)

        def score(candidate):
            return (
                len(candidate.unrouted_pairs),
                candidate.via_count,
                candidate.total_track_length_mm,
            )

        return min(route, alternate, key=score)
    return route


def _route(design, pads, grid, ground_plane, *, dense):
    stitch_radius = 5.8 if dense else 4.8
    if grid not in (0.25, 0.5):
        raise ValueError("Unsupported routing grid")
    board = design.board.bbox()
    rules = design.dfm
    result = RoutingResult()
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
    power = {r.net_name for r in design.power_rails}
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND"}
    if not ground_plane:
        grounds.clear()
    drill = max(0.3, rules.min_via_drill_mm)
    diameter = max(0.65, drill + 2 * rules.min_annular_ring_mm)
    spacing = max(0.18, rules.min_trace_spacing_mm)

    def route_net(net):
        if len(nets[net]) < 2:
            return
        width = max(0.5 if net in power else 0.25, rules.min_trace_width_mm)

        # Inflate by half a grid as well: adjacent clear cells imply a clear
        # connecting segment, including the off-grid endpoint fanout.
        def blocked_cells(radius, include_pads=False):
            blocked = set()
            margin = spacing + radius + grid / 2
            for owner, layers, left, bottom, right, top in obstacles:
                if owner == net and not include_pads:
                    continue
                for x in range(ceil((left - margin) / grid), floor((right + margin) / grid) + 1):
                    for y in range(
                        ceil((bottom - margin) / grid), floor((top + margin) / grid) + 1
                    ):
                        blocked.update((x, y, l) for l in layers)
            return blocked

        blocked = blocked_cells(width / 2)
        via_blocked = blocked_cells(diameter / 2, True)

        def inside(x, y, radius):
            edge = rules.min_copper_to_edge_mm + radius
            return (
                board.min_x + edge <= x <= board.max_x - edge
                and board.min_y + edge <= y <= board.max_y - edge
            )

        edge = rules.min_copper_to_edge_mm + width / 2
        xmin, xmax = ceil((board.min_x + edge) / grid), floor((board.max_x - edge) / grid)
        ymin, ymax = ceil((board.min_y + edge) / grid), floor((board.max_y - edge) / grid)

        def allowed(cell):
            return cell not in blocked and xmin <= cell[0] <= xmax and ymin <= cell[1] <= ymax

        own_vias = []

        def via_allowed(x, y):
            point = (x * grid, y * grid)
            # Reuse coincident same-net vias, and leave a drill web between distinct holes.
            if any(1e-8 < dist(center, point) < drill + 0.3 for center in own_vias):
                return False
            return inside(*point, diameter / 2) and all(
                (x, y, l) not in via_blocked for l in (1, 2)
            )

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
            for steps in range(1, 1 + ceil((max(pad.width, pad.height) / 2 + 2) / grid)):
                for sign in (1, -1):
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
            # Escape SMD ground pads to the opposite plane. PTH pads already stitch both faces.
            for pad in nets[net]:
                if len(pad.layers) == 2:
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
                    if fallback is None and via_allowed(*node[:2]):
                        fallback = node
                    if node in nearby or (not nearby and fallback):
                        break
                    for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                        nxt = (node[0] + dx, node[1] + dy, node[2])
                        if (
                            nxt not in parent
                            and dist(nxt[:2], start[:2]) * grid <= stitch_radius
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
                    chain.append(pad.center)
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
                    26 if dense else 24,
                    1.4 if dense else 1.3,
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
                [pos(path[0])] if id(a) in escapes or path[0] != start else [a.center, pos(path[0])]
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
                layer_chain.append(b.center)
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

    # Rip up and retry in a different order when earlier branches have enclosed a pad.
    fixed = len(obstacles)
    order = sorted(nets, key=lambda n: (n not in power, -len(nets[n]), n))
    if not ground_plane:
        # Without a plane the ground tree itself spans most of the board.
        # Leave that long tree until the short local connections are in place.
        def span(name):
            return max(dist(a.center, b.center) for a in nets[name] for b in nets[name])

        order = sorted(nets, key=lambda name: (span(name), name))
    elif dense:
        order = sorted(nets, key=lambda n: (-len(nets[n]), n))
    best = None
    failed_orders = {}
    for attempt in range(12 if dense else 16):
        failed = failed_orders.get(tuple(order))
        if failed is None:
            result = RoutingResult()
            del obstacles[fixed:]
            # Reserve a short plane escape for tight SMD pads before signal routing.
            for net in sorted(grounds & nets.keys()):
                route_net(net)
            for net in order:
                if net not in grounds:
                    route_net(net)
            if not result.unrouted_pairs and (
                not dense or result.via_count * 100 <= board.width * board.height
            ):
                return result
            if best is None or (len(result.unrouted_pairs), result.via_count) < (
                len(best.unrouted_pairs),
                best.via_count,
            ):
                best = result
            failed = list(dict.fromkeys(pair[0] for pair in result.unrouted_pairs))
            failed_orders[tuple(order)] = failed
        if attempt % 3 == 2:
            Random(attempt).shuffle(order)
        else:
            order = failed + [net for net in order if net not in failed]
    return best
