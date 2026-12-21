"""Preferred poses for the two reference boards, relative to the board origin (mm)."""

from math import atan2, degrees

from .constraints import ring_offsets

RING_LEDS = ("D1", "D3", "D4", "D5", "D6", "D7", "D8", "D9")
RING_RESISTORS = tuple(f"R{i + 8}" for i in range(len(RING_LEDS)))
RING_RADIUS_MM = 15.5
RESISTOR_RADIUS_MM = 11.5
# The imported full bounding boxes include pads and silk. Reserve a clear gap
# between these boxes in addition to any larger project-specific requirement.
RING_COURTYARD_GAP_MM = 0.8


def ring_poses(design, cx, cy):
    """Aim cathodes out and resistor VIN pads in, even for reversed library footprints."""
    poses = {}
    inner_radius = 10.1 if design.metadata.get("lcsc_resolution") else RESISTOR_RADIUS_MM
    for refs, radius in (
        (RING_LEDS, RING_RADIUS_MM),
        (RING_RESISTORS, inner_radius),
    ):
        for ref, (dx, dy) in zip(refs, ring_offsets(len(refs), radius), strict=True):
            part = design.get_component(ref)
            if not part:
                return {}
            angle = round(degrees(atan2(dy, dx)), 10)
            # Synthesized two-pad footprints already run from the inside to the outside.
            # Catalogue pins carry real offsets around the imported bounding box centre.
            if len(part.pins) == 2:
                inner, outer = part.pins
                if inner.net == "LEDK" or outer.net == "VIN":
                    inner, outer = outer, inner
                vx = outer.offset.x - inner.offset.x
                vy = outer.offset.y - inner.offset.y
                if vx or vy:
                    angle -= degrees(atan2(vy, vx))
            poses[ref] = (cx + dx, cy + dy, angle % 360)
    return poses


def preferred_poses(design, rules):
    layout = design.metadata.get("reference_layout")
    if layout not in ("breath555", "breath555_ring"):
        return {}
    board = design.board.bbox()
    usb = design.get_component("J1")
    edge = next((e for e in rules.edge_constraints if e.designator == "J1"), None)
    if not usb or not edge or edge.edge != "left" or board.width < 70 or board.height < 36:
        return {}
    depth = usb.footprint_depth_mm if edge.expected_rotation in (90, 270) else usb.width_mm
    cy, cx = board.height / 2, board.width - 20
    panel = board.height - 3
    # Space for the battery plug below the charger and an uninterrupted panel above it.
    poses = {
        "J1": (depth / 2 + edge.setback_mm, cy + 3, edge.expected_rotation),
        "R1": (12, cy + 2, 0),
        "R2": (12, cy - 1.5, 0),
        "C1": (12, cy + 6, 0),
        "U1": (18.5, cy + 5, 0),
        "R3": (18.5, cy - 1, 0),
        "C2": (25, cy + 5, 180),
        "J2": (14, cy - 10, 0),
        "R4": (14, panel, 0),
        "D2": (18.5, panel, 0),
        "S1": (30, panel, 0),
        "U2": (cx, cy, 0),
        "C3": (cx - 8, cy, 180),
        "C4": (cx, cy - 6, 180),
        "C5": (cx, cy + 6, 180),
        "R5": (cx + 5.5, cy + 1.75, 90),
        "R6": (cx + 5.5, cy - 1.75, 90),
        "Q1": (cx - 18, cy, 0),
        "R7": (cx - 18, cy - 4.5, 0),
    }
    if layout == "breath555_ring":
        if design.metadata.get("lcsc_resolution"):
            # Separate the larger switch, SMD can and transistor from the two annuli.
            # The ESOP-8 input faces C1. C5 sits beside the SOIC-8 VCC pad.
            switch = design.get_component("S1")
            if not switch:
                return {}
            panel = board.height - max(4, switch.footprint_depth_mm / 2 + 1)
            poses.update(
                {
                    "R1": (11.6, cy + 1, 0),
                    "R2": (11.6, cy - 2.5, 0),
                    "C1": (12, cy + 7.5, 0),
                    "U1": (18.5, cy + 5, 180),
                    "R4": (13, panel, 0),
                    "D2": (18.5, panel, 180),
                    "S1": (29, panel, 180),
                    "Q1": (cx - 24, cy - 1, 0),
                    "R7": (cx - 24, cy - 6, 0),
                    "C3": (cx - 18, cy, 0),
                    "C5": (cx, cy + 5.75, 0),
                    "C4": (cx, cy - 5.75, 0),
                    "R5": (cx + 5.5, cy + 2, 90),
                    "R6": (cx + 5.5, cy - 2, 90),
                }
            )
        ring = ring_poses(design, cx, cy)
        if not ring:
            return {}
        poses.update(ring)
    else:
        poses["D1"] = (cx, panel, 0)
    if not poses.keys() <= {c.designator for c in design.components}:
        return {}
    return {
        ref: {"x": board.min_x + x, "y": board.min_y + y, "pcb_rotation": angle, "layer": "top"}
        for ref, (x, y, angle) in poses.items()
    }
