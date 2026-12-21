"""Extra poses derived from the actual copper of a protected terminal.

Used only after ordinary obstacle exits failed for a single movable package.
These are candidate centres, never a substitute for full clearance, continuity
and saved project checks.
"""

from dataclasses import replace
from math import ceil, floor, hypot

from .continuity import crosses_pad
from .copper_clearance import nearby_copper

PITCH_MM = 0.25
REACH_MM = 24.0
EPS = 1e-7


def _cells(a, b, offset, half, origin, center):
    """Sweep a segment through a translated land envelope column by column.

    A segment can enter a pad between two vertices. Scan only the vertical
    interval touched in a column, including the extent of the translated pad.
    The grid is relative to the board, not the editor's canvas origin.
    """
    u, v = a[0] - offset[0], a[1] - offset[1]
    x, y = b[0] - offset[0], b[1] - offset[1]
    left, right = min(u, x) - half[0], max(u, x) + half[0]

    def samples(lo, hi, axis):
        first = max(lo, center[axis] - REACH_MM)
        last = min(hi, center[axis] + REACH_MM)
        start = ceil((first - origin[axis] - EPS) / PITCH_MM)
        stop = floor((last - origin[axis] + EPS) / PITCH_MM)
        for i in range(start, stop + 1):
            yield origin[axis] + i * PITCH_MM

    for cx in samples(left, right, 0):
        lower, upper = min(v, y), max(v, y)
        if abs(x - u) > EPS:
            t0, t1 = sorted(((cx - half[0] - u) / (x - u), (cx + half[0] - u) / (x - u)))
            lower, upper = sorted((v + max(0, t0) * (y - v), v + min(1, t1) * (y - v)))
        for cy in samples(lower - half[1], upper + half[1], 1):
            yield cx, cy


def _segments(pad, route):
    return [
        (wire["start"], wire["end"])
        for wire in route["tracks"]
        if wire["net"] == pad.net and wire["layer"] in pad.layers
    ] + [(via["center"], via["center"]) for via in route["vias"] if via["net"] == pad.net]


class ContactSearch:
    """Bounded translation of one package with all its protected pads attached."""

    def __init__(self, design, ref, pads, route, protected):
        self.design = design
        self.part = design.get_component(ref)
        self.center = (self.part.pcb_pos.x, self.part.pcb_pos.y)
        self.pads = [p for p in pads if p.ref == ref]
        self.fixed = {
            key: [v for v in route[key] if v["net"] in protected] for key in ("tracks", "vias")
        }
        self.contacts = {
            i: segments
            for i, p in enumerate(self.pads)
            if p.net in protected and (segments := _segments(p, self.fixed))
        }
        self.info = {
            "ref": ref,
            "protected_pads": {
                p.number: p.net for i, p in enumerate(self.pads) if i in self.contacts
            },
            "pitch_mm": PITCH_MM,
            "reach_mm": REACH_MM,
            "samples": 0,
            "off_copper": 0,
            "blocked": 0,
            "clear": 0,
        }

    def positions(self):
        if not self.contacts:
            return []
        # The least populated net is usually more selective than a ground
        # tree. Check every other protected terminal in allows() as well.
        index = min(self.contacts, key=lambda i: (len(self.contacts[i]), self.pads[i].number))
        guide = self.pads[index]
        x, y = self.center
        offset = (guide.center[0] - x, guide.center[1] - y)
        half = (guide.width / 2, guide.height / 2)
        origin = self.design.board.origin
        board = self.design.board.bbox()
        points = {
            (cx, cy)
            for a, b in self.contacts[index]
            for cx, cy in _cells(a, b, offset, half, (origin.x, origin.y), self.center)
            if (cx, cy) != self.center
            and board.min_x < cx < board.max_x
            and board.min_y < cy < board.max_y
        }
        self.info["samples"] = len(points)
        return sorted(points, key=lambda p: (round(hypot(p[0] - x, p[1] - y), 9), p))

    def allows(self, x, y):
        dx, dy = x - self.center[0], y - self.center[1]
        shifted = [replace(p, center=(p.center[0] + dx, p.center[1] + dy)) for p in self.pads]
        for i, segments in self.contacts.items():
            if not any(crosses_pad(a, b, shifted[i], self.part.pcb_rotation) for a, b in segments):
                self.info["off_copper"] += 1
                return False
        # The other pad of the same component may short the very line
        # being retained. Reject this before limiting the placement beam.
        if nearby_copper(
            self.design,
            shifted,
            self.fixed,
            moved={self.part.designator},
            reach=self.design.dfm.min_trace_spacing_mm,
        ):
            self.info["blocked"] += 1
            return False
        self.info["clear"] += 1
        return True
