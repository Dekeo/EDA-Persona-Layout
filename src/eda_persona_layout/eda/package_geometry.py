"""Local pad geometry in mm. Use the same numbers for placement, routing and export."""

import re

from ..core.mcu import F030, F103, pinout
from ..core.models import Point2D


def header_length(c):
    match = re.fullmatch(r"HDR-1[X×](\d+)", c.package, re.IGNORECASE)
    return int(match[1]) if match and c.role == "connector" else None


def package_pads(c):
    """Map pad number to (X, Y, width, height, drill). Zero degrees, top side."""
    if c.package == "BF-SYNTH-6+4" and c.role == "connector":
        # Fictional side-entry test article. Four separately numbered tabs go
        # to an isolated shield net. No commercial footprint is inferred.
        return {
            "B12": (2.45, 2.75, 1.2, 0.8, 0),
            "B9": (2.45, 1.50, 1.2, 0.7, 0),
            "A5": (2.45, 0.50, 1.2, 0.6, 0),
            "B5": (2.45, -0.50, 1.2, 0.6, 0),
            "A9": (2.45, -1.50, 1.2, 0.7, 0),
            "A12": (2.45, -2.75, 1.2, 0.8, 0),
            "7": (-1.7, 4.45, 1.55, 1.2, 0),
            "8": (1.5, 4.45, 1.55, 1.2, 0),
            "9": (1.5, -4.45, 1.55, 1.2, 0),
            "10": (-1.7, -4.45, 1.55, 1.2, 0),
        }
    part = pinout(c)
    if part == F103 and re.match(r"LQFP[- _]?48(?:$|_)", c.package, re.IGNORECASE):
        # LQFP48, 7 x 7 mm body, 0.50 pitch, pin 1 on the bottom left.
        pads = {}
        for i in range(48):
            x, y, w, h = (i % 12 - 5.5) * 0.5, -4.25, 0.27, 1.5
            for _ in range(i // 12):
                x, y, w, h = -y, x, h, w
            pads[str(i + 1)] = (x, y, w, h, 0)
        return pads
    if part == F030 and re.match(r"TSSOP[- _]?20(?:$|_)", c.package, re.IGNORECASE):
        return {
            str(i + 1): (sign * 2.9, sign * (i % 10 - 4.5) * 0.65, 1.45, 0.35, 0)
            for i in range(20)
            for sign in [-1 if i < 10 else 1]
        }
    if n := header_length(c):
        return {str(i + 1): ((i - (n - 1) / 2) * 2.54, 0, 1.8, 1.8, 1) for i in range(n)}
    if c.package == "TYPE-C-SMD_TYPE-C-6P_1":
        # Power-only receptacle. The four shield tabs are additional mechanical pads.
        return {
            k: (x, 3.25, 0.8 if abs(x) > 2 else 0.7, 1.2, 0)
            for k, x in zip(
                ("B12", "B9", "A5", "B5", "A9", "A12"), (-2.7, -1.5, -0.5, 0.5, 1.5, 2.7)
            )
        }
    if c.package == "SOT-223" and "AMS1117" in c.name.upper() and len(c.pins) == 4:
        return {
            "1": (2.87, -2.3, 2.34, 0.98, 0),
            "2": (2.87, 0, 2.34, 0.98, 0),
            "3": (2.87, 2.3, 2.34, 0.98, 0),
            "4": (-2.87, 0, 2.34, 3.6, 0),
        }
    if c.package == "CRYSTAL-SMD-4P-5032":
        return {
            str(i + 1): (x * 1.95, y * 1.1, 1.7, 1.5, 0)
            for i, (x, y) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1)))
        }
    if c.package == "SW-SMD-2P-3x4":
        return {"1": (-1.9, 0, 1.2, 1.5, 0), "2": (1.9, 0, 1.2, 1.5, 0)}
    if c.role not in {"passive", "decoupling", "led"}:
        return {}
    if c.package == "0805" and c.width_mm >= 3.5:
        return {"1": (-1, 0, 1.41, 1.35, 0), "2": (1, 0, 1.41, 1.35, 0)}
    if c.package == "0603" and c.width_mm >= 2.4:
        return {"1": (-0.75, 0, 0.8, 0.9, 0), "2": (0.75, 0, 0.8, 0.9, 0)}
    return {}


def prepare_package_geometry(design):
    """Apply only to new designs. Imported native parts use client pad readback."""
    if design.metadata.get("mcu_breakout"):
        # Leave margin above the editor's 0.30 mm board-to-copper clearance.
        design.dfm.min_copper_to_edge_mm = max(0.35, design.dfm.min_copper_to_edge_mm)
    for c in design.components:
        pads = package_pads(c)
        if not pads:
            continue
        if pads.keys() != {p.number for p in c.pins}:
            raise ValueError(f"{c.designator}: expected {c.package} pads {', '.join(pads)}")
        c.width_mm = max(c.width_mm, max(2 * abs(x) + w for x, _, w, _, _ in pads.values()))
        c.footprint_depth_mm = max(
            c.footprint_depth_mm, max(2 * abs(y) + h for _, y, _, h, _ in pads.values())
        )
        if n := header_length(c):
            c.width_mm, c.footprint_depth_mm = 2.54 * n, 2.54
        for p in c.pins:
            x, y = pads[p.number][:2]
            p.offset = Point2D(x=x, y=y)
