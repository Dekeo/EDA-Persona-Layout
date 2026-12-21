"""Euclidean obstacle masks for narrow PCB routes.

The fast router uses inflated bounding boxes. A diagonal segment or the
corner of a via's box can close a physically open channel. Use a distance
test locally before sacrificing another net, with the same DFM clearances.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import product
from math import ceil, dist, floor, hypot

Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class Obstacle:
    net: str | None
    layers: tuple[int, ...]
    a: Point
    b: Point
    radius: float
    # A zero radius describes a rectangular pad envelope. Other obstacles
    # are a swept line segment or a disk (when the two points coincide).

    def cells(self, grid, clearance, bounds, *, via=False):
        xmin, xmax, ymin, ymax = bounds
        ax, ay = self.a
        bx, by = self.b
        dx, dy = bx - ax, by - ay
        segment = self.radius > 0
        length2 = dx * dx + dy * dy if segment else 0
        # If the closest point is inside an orthogonal grid step, one endpoint
        # is at most half a step away along its tangent. Pythagoras gives a
        # sufficient endpoint margin; a stationary via needs no such padding.
        margin = hypot(clearance + self.radius, 0 if via else grid / 2)
        limit = margin * margin
        first = max(xmin, ceil((min(ax, bx) - margin) / grid))
        last = min(xmax, floor((max(ax, bx) + margin) / grid))
        for ix in range(first, last + 1):
            x = ix * grid
            low, high = min(ay, by), max(ay, by)
            if length2 and dx and dy:
                # Intersect the centreline with this column's expanded slab
                # so long diagonals cost O(length) rather than O(board area).
                t0, t1 = sorted(((x - margin - ax) / dx, (x + margin - ax) / dx))
                low, high = sorted((ay + dy * max(0, t0), ay + dy * min(1, t1)))
            bottom = max(ymin, ceil((low - margin) / grid))
            top = min(ymax, floor((high + margin) / grid))
            vx = x - ax
            gap = max(min(ax, bx) - x, 0, x - max(ax, bx))
            for iy in range(bottom, top + 1):
                y = iy * grid
                if length2 and dx and dy:
                    vy = y - ay
                    t = max(0, min(1, (vx * dx + vy * dy) / length2))
                    gx, gy = vx - t * dx, vy - t * dy
                else:
                    gx, gy = gap, max(low - y, 0, y - high)
                if gx * gx + gy * gy < limit:
                    yield ix, iy


@dataclass
class _Mask:
    consumed: int = 0
    owners: dict = field(default_factory=lambda: defaultdict(set))


class RoutingMasks:
    """Rasterize append-only obstacles once per grid, clearance and board edge.

    Each instance belongs to a single routing pass. A trace may occupy cells
    belonging only to its net. Keep overlapping owner masks separate so that
    ignoring one pad never creates an opening in another net's clearance.
    Through vias cannot be drilled into any existing copper.
    """

    def __init__(self, grid, selected=None):
        self.grid = grid
        self.selected = selected
        self._masks = {}

    def _add(self, owners, shape, clearance, bounds, via):
        exact = isinstance(shape, Obstacle)
        owner = shape.net if exact else shape[0]
        if via or (self.selected is not None and owner not in self.selected):
            owner = None
        blocked = owners[owner]
        if exact:
            cells = shape.cells(self.grid, clearance, bounds, via=via)
            if via:
                blocked.update(cells)
            else:
                for ix, iy in cells:
                    for layer in shape.layers:
                        blocked.add((ix, iy, layer))
            return
        _, layers, left, bottom, right, top = shape
        xmin, xmax, ymin, ymax = bounds
        # Inflate bounding boxes by half a step so adjacent free grid points
        # imply a clear connecting segment, including off-grid fanout.
        margin = clearance + self.grid / 2
        xs = range(
            max(xmin, ceil((left - margin) / self.grid)),
            min(xmax, floor((right + margin) / self.grid)) + 1,
        )
        ys = range(
            max(ymin, ceil((bottom - margin) / self.grid)),
            min(ymax, floor((top + margin) / self.grid)) + 1,
        )
        if not via:
            blocked.update(product(xs, ys, layers))
        elif 1 in layers or 2 in layers:
            blocked.update(product(xs, ys))

    def blocked(self, obstacles, clearance, bounds, net, *, via, permanent=None):
        """Optional reservations after the permanent prefix expire per net."""
        key = (clearance, bounds, via)
        if key not in self._masks:
            self._masks[key] = _Mask()
        mask = self._masks[key]
        last = len(obstacles) if permanent is None else permanent
        if not mask.consumed <= last <= len(obstacles):
            raise ValueError("Routing obstacles must be append-only within one pass")
        for index in range(mask.consumed, last):
            self._add(mask.owners, obstacles[index], clearance, bounds, via)
        mask.consumed = last
        if via and len(obstacles) == last:
            return mask.owners[None]
        cells = set()
        for owner, points in mask.owners.items():
            if via or owner != net:
                cells.update(points)
        if last != len(obstacles):
            transient = defaultdict(set)
            for index in range(last, len(obstacles)):
                self._add(transient, obstacles[index], clearance, bounds, via)
            for owner, points in transient.items():
                if via or owner != net:
                    cells.update(points)
        return cells


def blocked_by_distance(obstacles, grid, clearance, bounds, net, *, via):
    return RoutingMasks(grid).blocked(obstacles, clearance, bounds, net, via=via)


def drill_exclusion(center, grid, drill, bounds):
    """Reserve the web between two holes but allow exact reuse of one via."""
    xmin, xmax, ymin, ymax = bounds
    x, y = center
    gap = drill + 0.3
    for i in range(max(xmin, floor((x - gap) / grid)), min(xmax, ceil((x + gap) / grid)) + 1):
        for j in range(max(ymin, floor((y - gap) / grid)), min(ymax, ceil((y + gap) / grid)) + 1):
            if 1e-8 < dist(center, (i * grid, j * grid)) < gap:
                yield i, j
