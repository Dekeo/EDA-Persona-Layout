"""Coordinates in the domain are millimetres; positive rotations are CCW."""

from math import cos, floor, radians, sin

SCH_UNIT_MM = 0.254
PCB_MIL_MM = 0.0254
A4_SCH_WIDTH_UNITS = 1170.0
A4_SCH_HEIGHT_UNITS = 825.0
# Sheet-template rectangle (left, top, right, bottom), measured from the page top.
A4_TITLE_BLOCK_FORBIDDEN = (465.0, 635.0, 1165.0, 820.0)


def mm_to_sch_unit(mm: float) -> float:
    units = mm / SCH_UNIT_MM
    # Keep integer grid coordinates exact through round trips via decimal millimetres.
    return float(round(units)) if abs(units - round(units)) < 1e-10 else units


def sch_unit_to_mm(units: float) -> float:
    return float(format(units * SCH_UNIT_MM, ".15g"))


def mm_to_pcb_mil(mm: float) -> float:
    return mm / PCB_MIL_MM


def pcb_mil_to_mm(mil: float) -> float:
    return float(format(mil * PCB_MIL_MM, ".15g"))


def normalize_angle_deg(angle: float) -> float:
    """Snap to the nearest quarter turn, rounding ties counterclockwise."""
    return float(floor((angle % 360 + 45) / 90) * 90 % 360)


def api_angle_to_file_angle(angle: float) -> float:
    return (360 - angle) % 360


def oriented_offset(dx: float, dy: float, rotation: float, layer: str) -> tuple[float, float]:
    """Rotate a footprint-relative offset after mirroring a bottom-side component."""
    if layer == "bottom":
        dx = -dx
    if rotation % 90 == 0:
        return ((dx, dy), (-dy, dx), (-dx, -dy), (dy, -dx))[int(rotation // 90) % 4]
    a = radians(rotation)
    c, s = cos(a), sin(a)
    return dx * c - dy * s, dx * s + dy * c


def rotated_size(width: float, height: float, angle: float) -> tuple[float, float]:
    """Axis-aligned clearance envelope of a rotated rectangle, in the input units."""
    if angle % 90 == 0:
        return (height, width) if angle % 180 else (width, height)
    a = radians(angle)
    c, s = abs(cos(a)), abs(sin(a))
    return width * c + height * s, width * s + height * c
