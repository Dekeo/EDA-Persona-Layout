"""Axis-aligned solids in mm. Broad phase is conservative, narrow phase is Euclidean."""

import math
from dataclasses import dataclass
from pathlib import Path

Point = tuple[float, float, float]


@dataclass(frozen=True)
class Box:
    name: str
    low: Point
    high: Point

    def __post_init__(self):
        if (
            not self.name
            or len(self.low) != 3
            or len(self.high) != 3
            or not all(
                math.isfinite(a) and math.isfinite(b) and a < b for a, b in zip(self.low, self.high)
            )
        ):
            raise ValueError("Expected a named, positive, finite XYZ box")

    def swept(self, delta: Point) -> "Box":
        """An axial translation sweeps exactly one cuboid, including both endpoints."""
        if len(delta) != 3 or sum(v != 0 for v in delta) != 1:
            raise ValueError("Sweep requires one axial insertion direction")
        return Box(
            self.name,
            tuple(a + min(0, d) for a, d in zip(self.low, delta)),
            tuple(b + max(0, d) for b, d in zip(self.high, delta)),
        )

    def subtract(self, other: "Box") -> list["Box"]:
        """Non-overlapping slabs left by a rectangular cutout."""
        low, high = list(self.low), list(self.high)
        start, end = _bounds(self, other)
        if any(a >= b for a, b in zip(start, end)):
            return [self]
        pieces = []
        for axis in range(3):
            if low[axis] < start[axis]:
                cap = high.copy()
                cap[axis] = start[axis]
                pieces.append(Box(self.name, tuple(low), tuple(cap)))
                low[axis] = start[axis]
            if high[axis] > end[axis]:
                cap = low.copy()
                cap[axis] = end[axis]
                pieces.append(Box(self.name, tuple(cap), tuple(high)))
                high[axis] = end[axis]
        return pieces


def _bounds(a, b):
    return tuple(map(max, a.low, b.low)), tuple(map(min, a.high, b.high))


def intersection_volume_mm3(a: Box, b: Box) -> float:
    start, end = _bounds(a, b)
    return math.prod(max(0.0, hi - lo) for lo, hi in zip(start, end))


def min_clearance_mm(a: Box, b: Box) -> float:
    start, end = _bounds(a, b)
    return math.hypot(*(max(0.0, lo - hi) for lo, hi in zip(start, end)))


def _status(volume, distance, required, mating):
    if volume > 0:
        return "penetration"
    if distance == 0:
        if mating:
            return "exempt_contact"
        return "insufficient_clearance" if required > 0 else "passed"
    if abs(distance - required) <= 0.001:
        return "needs_manual_review"
    return "insufficient_clearance" if distance < required else "passed"


def check_pair(a: Box, b: Box, required_mm: float = 0.2, *, mating_faces=()) -> dict:
    """Mating registry entries are (lower object, upper object) on a horizontal face."""
    if not math.isfinite(required_mm) or required_mm < 0:
        raise ValueError("Invalid clearance")
    start, end = _bounds(a, b)
    near = all(lo <= hi + required_mm + 0.001 for lo, hi in zip(start, end))
    volume = intersection_volume_mm3(a, b) if near else 0.0
    gap = min_clearance_mm(a, b)
    mating = all(start[i] < end[i] for i in (0, 1)) and any(
        (lower.name, upper.name) in mating_faces and lower.high[2] == upper.low[2]
        for lower, upper in ((a, b), (b, a))
    )
    return {
        "objects": [a.name, b.name],
        "near": near,
        "position_mm": [(x + y) / 2 for x, y in zip(start, end)],
        "intersection_volume_mm3": volume,
        "min_clearance_mm": gap,
        "required_mm": required_mm,
        "status": _status(volume, gap, required_mm, mating),
    }


def check_step_pair(first: Path, second: Path, required_mm: float = 0.2) -> dict:
    """Optional narrow phase for two STEP solids already in the closed assembly frame."""
    try:
        import cadquery as cq

        a, b = (cq.importers.importStep(str(path)).val() for path in (first, second))
        if not all(s.isValid() and s.Solids() for s in (a, b)):
            raise ValueError("STEP 无有效实体")
        common = a.intersect(b)
        volume = common.Volume() if common.Solids() else 0.0
        gap = a.distance(b)
        return {
            "objects": [first.name, second.name],
            "intersection_volume_mm3": volume,
            "min_clearance_mm": gap,
            "required_mm": required_mm,
            "position_mm": list(common.Center().toTuple()) if volume > 0 else None,
            "status": _status(volume, gap, required_mm, False),
        }
    except Exception as exc:  # noqa: BLE001 -- optional native geometry errors must fail closed
        return {
            "status": "needs_manual_review",
            "reason": f"STEP 精查不可用 ({type(exc).__name__})",
        }
