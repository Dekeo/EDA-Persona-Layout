"""Two-layer negotiated congestion routing for fine-pitch SMD fanout.

Pads, drill clearances and the board edge are hard obstacles throughout. Copper
conflicts are temporary search costs. Only a conflict-free pass can be exported.
"""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from heapq import heappop, heappush
from itertools import pairwise
from math import ceil, dist, floor, inf


@dataclass
class _Tree:
    paths: list = field(default_factory=list)
    cells: set = field(default_factory=set)
    vias: set = field(default_factory=set)
    clearance: set = field(default_factory=set)


class _Grid:
    """Flatten two copper layers and a via mask into three contiguous planes."""

    def __init__(self, design, pads, step, width, spacing, diameter):
        self.step = step
        b = design.board.bbox()
        self.x0, self.y0 = b.min_x, b.min_y
        self.stride = w = floor(b.width / step) + 1
        h = floor(b.height / step) + 1
        self.area = n = w * h
        self.fixed = [None] * (3 * n)
        self.usage = [0] * (3 * n)
        self.history = [0] * (3 * n)
        self.pad_cells = {}
        self.nets = defaultdict(list)
        self.radii = width / 2, diameter / 2
        self.spacing = spacing
        self.margin = design.dfm.min_copper_to_edge_mm

        def rect(x, y, rx, ry, planes, owner):
            x, y = x - self.x0, y - self.y0
            for p in planes:
                margin = spacing + self.radii[int(p == 2)]
                for j in range(
                    max(0, ceil((y - ry - margin) / step)),
                    min(h, floor((y + ry + margin) / step) + 1),
                ):
                    for i in range(
                        max(0, ceil((x - rx - margin) / step)),
                        min(w, floor((x + rx + margin) / step) + 1),
                    ):
                        cell = p * n + j * w + i
                        old = self.fixed[cell]
                        self.fixed[cell] = (
                            owner if p != 2 and owner and old in (None, owner) else False
                        )

        for p in range(3):
            margin = self.margin + self.radii[int(p == 2)]
            for j in range(h):
                for i in range(w):
                    if min(
                        i * step, j * step, b.width - i * step, b.height - j * step
                    ) < margin or not (0 < i < w - 1 and 0 < j < h - 1):
                        self.fixed[p * n + j * w + i] = False
        for pad in pads:
            planes = [k - 1 for k in pad.layers]
            rect(*pad.center, pad.width / 2, pad.height / 2, [*planes, 2], pad.net)
            if pad.net:
                self.nets[pad.net].append(pad)
                x, y = pad.center
                base = round((y - self.y0) / step) * w + round((x - self.x0) / step)
                self.pad_cells[id(pad)] = [base + k * n for k in planes]
        for c in design.components:
            if c.role == "mounting_hole":
                r = max(c.keepout_radius_mm, c.width_mm / 2, c.footprint_depth_mm / 2)
                rect(c.pcb_pos.x, c.pcb_pos.y, r, r, range(3), None)
            if c.role == "connector" and design.metadata.get("mcu_breakout"):
                # Leave a strip free of vias for each header's pin markings.
                for pad in pads:
                    if pad.ref != c.designator or len(pad.layers) != 2 or not pad.net:
                        continue
                    x, y = pad.center
                    length = 1.65 + 0.82 * len(pad.net.lstrip("+"))
                    if c.edge_preference in {"bottom", "top"}:
                        rect(
                            x,
                            y + (1 if c.edge_preference == "bottom" else -1) * length / 2,
                            0.55,
                            length / 2,
                            [2],
                            None,
                        )
                    elif c.edge_preference in {"right", "left"}:
                        rect(
                            x + (1 if c.edge_preference == "left" else -1) * length / 2,
                            y,
                            length / 2,
                            0.55,
                            [2],
                            None,
                        )
        # A square expansion is conservative for all orthogonal segments and vias.
        self.offsets = []
        for a, b in ((0, 0), (0, 1), (1, 1)):
            radius = ceil((self.radii[a] + self.radii[b] + spacing) / step - 1e-9) - 1
            self.offsets.append(
                [j * w + i for j in range(-radius, radius + 1) for i in range(-radius, radius + 1)]
            )

    def point(self, cell):
        y, x = divmod(cell % self.area, self.stride)
        return self.x0 + x * self.step, self.y0 + y * self.step

    def update(self, tree, delta):
        for cell in tree.clearance:
            self.usage[cell] += delta

    def expand(self, tree):
        n = self.area
        trace, mixed, via = self.offsets
        keep = tree.clearance
        for cell in tree.cells:
            keep.update(cell + i for i in trace)
            keep.update(2 * n + cell % n + i for i in mixed)
        for cell in tree.vias:
            keep.update(cell + i for i in via)
            for layer in range(2):
                keep.update(layer * n + cell % n + i for i in mixed)
        tree.clearance = {i for i in keep if 0 <= i < 3 * n}

    def search(self, net, starts, targets, goal, tree, penalty):
        n, w = self.area, self.stride
        fixed, usage, history = self.fixed, self.usage, self.history
        gy, gx = divmod(goal % n, w)
        prev, costs, queue = {}, {}, []
        drilled = {v + i for v in tree.vias for i in self.offsets[2] if i}
        for pos in starts:
            if fixed[pos] in (None, net):
                costs[pos] = 0
                heappush(queue, (0, 0, pos))
        while queue:
            _, cost, pos = heappop(queue)
            if cost != costs[pos]:
                continue
            if pos in targets:
                path = [pos]
                while pos in prev:
                    pos = prev[pos]
                    path.append(pos)
                return path
            back = prev.get(pos)
            via = pos % n + 2 * n
            for nxt in (pos - 1, pos + 1, pos - w, pos + w, pos + n if pos < n else pos - n):
                if fixed[nxt] is not None and fixed[nxt] != net:
                    continue
                new = cost + 10 + history[nxt] + penalty * usage[nxt]
                if abs(pos - nxt) == n:
                    if fixed[via] is not None or via in drilled:
                        continue
                    new += 135 + history[via] + penalty * usage[via]
                elif back is not None and pos - back != nxt - pos:
                    new += 6
                if new >= costs.get(nxt, inf):
                    continue
                prev[nxt] = pos
                costs[nxt] = new
                y, x = divmod(nxt % n, w)
                heappush(queue, (new + 13 * (abs(x - gx) + abs(y - gy)), new, nxt))
        return None

    def connect(self, net, penalty):
        pads = self.nets[net]
        remaining = sorted(pads, key=lambda p: -len(p.layers))
        joined = [remaining.pop(0)]
        tree = _Tree()
        targets = set(self.pad_cells[id(joined[0])])
        while remaining:
            a, b = min(
                ((a, b) for a in joined for b in remaining),
                key=lambda pair: dist(pair[0].center, pair[1].center),
            )
            nodes = self.pad_cells[id(b)]
            path = self.search(net, nodes, targets, self.pad_cells[id(a)][0], tree, penalty)
            if path is None:
                return None
            tree.paths.append(path)
            tree.cells.update(path)
            targets.update(path)
            targets.update(nodes)
            for p, q in pairwise(path):
                if abs(p - q) == self.area:
                    tree.vias.add(2 * self.area + p % self.area)
            joined.append(b)
            remaining.remove(b)
        self.expand(tree)
        return tree

    def solve(self, order):
        trees = {}
        for iteration in range(80):
            for net in order:
                previous = trees.get(net)
                if previous:
                    self.update(previous, -1)
                    if not any(self.usage[i] for i in previous.cells | previous.vias):
                        self.update(previous, 1)
                        continue
                tree = self.connect(net, 15 + iteration * 8)
                if tree is None:
                    return None
                trees[net] = tree
                self.update(tree, 1)
            conflicts = {
                i for tree in trees.values() for i in tree.cells | tree.vias if self.usage[i] > 1
            }
            if not conflicts:
                return trees
            for cell in conflicts:
                self.history[cell] += 24
        return None


def _bevel(grid, net, tree):
    """Clip only inside a free rectangle. Keep all pad, via and branch junctions."""
    grid.update(tree, -1)
    junctions = {p for path in tree.paths for p in (path[0], path[-1])}
    paths = []
    for path in tree.paths:
        out = [path[0]]
        i = 1
        while i < len(path) - 1:
            cell = path[i]
            a, b = path[i - 1] - cell, path[i + 1] - cell
            cut = 0
            if cell not in junctions and {abs(a), abs(b)} == {1, grid.stride}:
                # Walk outwards from the corner, up to 1 mm on either side.
                for n in range(1, min(5, len(out) + 1, len(path) - i)):
                    if out[-n] != cell + n * a or path[i + n] != cell + n * b:
                        break
                    if n > 1 and (out[1 - n] in junctions or path[i + n - 1] in junctions):
                        break
                    box = [cell + j * a + k * b for j in range(n + 1) for k in range(n + 1)]
                    if any(grid.fixed[p] not in (None, net) or grid.usage[p] for p in box):
                        break
                    cut = n
                    tree.cells.update(box)
            if cut:
                del out[len(out) + 1 - cut :]
                # Use unit diagonal steps so the same compressor handles all slopes.
                out.extend(cell + (cut - j) * a + j * b for j in range(1, cut + 1))
                i += cut + 1
            else:
                out.append(cell)
                i += 1
        if i < len(path):
            out.append(path[-1])
        paths.append(out)
    grid.expand(tree)
    grid.update(tree, 1)
    return paths


def _widen_rails(design, pads, result, power, spacing):
    """Grow power copper when its entire bounding box clears the final neighbours."""
    board = design.board.bbox()
    margin = design.dfm.min_copper_to_edge_mm
    obstacles = defaultdict(list)

    def add(net, layers, x, y, w, h):
        for layer in layers:
            obstacles[layer].append((net, x - w / 2, y - h / 2, x + w / 2, y + h / 2))

    for p in pads:
        add(p.net, p.layers, *p.center, p.width, p.height)
    for v in result.vias:
        add(v.net, (1, 2), *v.center, v.diameter, v.diameter)
    for c in design.components:
        if c.role == "mounting_hole":
            size = max(2 * c.keepout_radius_mm, c.width_mm, c.footprint_depth_mm)
            add(None, (1, 2), c.pcb_pos.x, c.pcb_pos.y, size, size)

    def copper(t):
        (x, y), (u, v) = t.start, t.end
        add(t.net, (t.layer,), (x + u) / 2, (y + v) / 2, abs(x - u) + t.width, abs(y - v) + t.width)

    for t in result.tracks:
        copper(t)
    for i, t in enumerate(result.tracks):
        if t.net not in power:
            continue
        left, right = sorted((t.start[0], t.end[0]))
        low, high = sorted((t.start[1], t.end[1]))
        room = (
            min(left - board.min_x, board.max_x - right, low - board.min_y, board.max_y - high)
            - margin
        )
        for net, x, y, u, v in obstacles[t.layer]:
            if t.net != net:
                room = min(room, max(x - right, left - u, y - high, low - v) - spacing)
                if room <= t.width / 2:
                    break
        for width in (0.45, 0.35, 0.25):
            if t.width < width <= room * 2:
                result.tracks[i] = replace(t, width=width)
                copper(result.tracks[i])
                break


def route_dense(design, pads):
    from .autorouter import RoutingResult, TrackSegment, ViaSpec, _routing_rules

    drill, diameter, spacing = _routing_rules(design.dfm)
    width = max(0.18, design.dfm.min_trace_width_mm)
    step = 0.25
    bounds = design.board.bbox()
    if (floor(bounds.width / step) + 1) * (
        floor(bounds.height / step) + 1
    ) > 400000 or diameter + spacing > 3:
        return None
    for pad in pads:
        if not pad.layers or not set(pad.layers) <= {1, 2}:
            return None
        for delta, extent, limit in (
            (pad.center[0] - bounds.min_x, pad.width, bounds.width),
            (pad.center[1] - bounds.min_y, pad.height, bounds.height),
        ):
            if not 0 < delta < limit or abs(round(delta / step) * step - delta) > extent / 2:
                return None
    grid = _Grid(design, pads, step, width, spacing, diameter)
    power = {r.net_name for r in design.power_rails}
    clocks = {
        p.net
        for c in design.components
        if c.role == "crystal"
        for p in c.pins
        if p.net not in power
    }
    order = sorted(
        (net for net, group in grid.nets.items() if len(group) > 1),
        key=lambda n: (n not in clocks, n not in power, -len(grid.nets[n]), n),
    )
    trees = grid.solve(order)
    if not trees:
        return None
    result = RoutingResult()
    for net, tree in trees.items():
        result.routed_nets.append(net)
        for cell in sorted(tree.vias):
            result.vias.append(ViaSpec(net, grid.point(cell), drill, diameter))
        for path in _bevel(grid, net, tree):
            start = path[0]
            for i, (a, b) in enumerate(pairwise(path)):
                if a // grid.area != b // grid.area:
                    start = b
                elif i + 2 == len(path) or path[i + 2] - b != b - a:
                    result.tracks.append(
                        TrackSegment(
                            net, a // grid.area + 1, grid.point(start), grid.point(b), width
                        )
                    )
                    start = b
    _widen_rails(design, pads, result, power, spacing)
    return result
