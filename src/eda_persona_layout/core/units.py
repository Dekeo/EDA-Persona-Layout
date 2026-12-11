"""Coordinates in the domain are millimetres; positive rotations are CCW."""

from math import floor

SCH_UNIT_MM = 0.254
PCB_MIL_MM = 0.0254
A4_SCH_WIDTH_UNITS = 1170.0
A4_SCH_HEIGHT_UNITS = 825.0
# Sheet-template rectangle (left, top, right, bottom), measured from the page top.
A4_TITLE_BLOCK_FORBIDDEN = (465.0, 635.0, 1165.0, 820.0)


def mm_to_sch_unit(mm: float) -> float:
    return mm / SCH_UNIT_MM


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
    return ((dx, dy), (-dy, dx), (-dx, -dy), (dy, -dx))[int(rotation // 90) % 4]
