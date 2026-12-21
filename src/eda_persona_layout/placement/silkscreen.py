"""Keep top silk outside pad, body, drill, via and board edge envelopes (mm)."""

from ..core.models import BBox
from ..core.units import mm_to_pcb_mil, oriented_offset, rotated_size
from .breath555 import RING_LEDS, RING_RESISTORS


def _function(component):
    name = component.name.lower()
    if component.role == "button":
        return "SW"
    if component.role == "led":
        if "done" in name or "complete" in name or "standby" in name:
            return "DONE"
        if "charg" in name:
            return "CHG"
        return "LED"
    if component.role == "connector":
        if "usb" in name and ("type-c" in name or "usb-c" in name):
            return "USB-C"
        if "batt" in name:
            return "BAT"
        if "boost" in name:
            return "BOOST"
        if "output" in name:
            return "OUT"
        if "input" in name:
            return "IN"
    return None


def _box(x, y, w, h):
    return BBox(min_x=x - w / 2, min_y=y - h / 2, max_x=x + w / 2, max_y=y + h / 2)


def plan_silkscreen(design, pads, vias):
    board = design.board.bbox()
    parts = [c for c in design.components if c.role != "mounting_hole" and c.layer == "top"]
    blocked = [
        _box(c.pcb_pos.x, c.pcb_pos.y, 2 * c.keepout_radius_mm, 2 * c.keepout_radius_mm)
        if c.role == "mounting_hole" and c.keepout_radius_mm
        else c.pcb_bbox()
        for c in design.components
        if c.layer == "top" or c.role == "mounting_hole"
    ]
    blocked.extend(_box(*p.center, p.width, p.height) for p in pads if 1 in p.layers)
    blocked.extend(_box(*v.center, v.diameter, v.diameter) for v in vias)
    labels = []

    def place(text, ref, kind, locations, size, angle=0):
        h = size * 0.0254
        # Reserve a full em per glyph plus stroke and registration clearance.
        w, h = rotated_size(h * len(text) + 0.52, h + 0.52, angle)
        for x, y in locations:
            box = _box(x, y, w, h)
            if (
                box.min_x < board.min_x + 0.55
                or box.min_y < board.min_y + 0.55
                or box.max_x > board.max_x - 0.55
                or box.max_y > board.max_y - 0.55
                or any(box.intersects(obstacle) for obstacle in blocked)
            ):
                continue
            blocked.append(box)
            labels.append(
                {
                    "text": text,
                    "ref": ref,
                    "kind": kind,
                    "x": mm_to_pcb_mil(x),
                    "y": mm_to_pcb_mil(y),
                    "size": size,
                    "angle": angle,
                }
            )
            return True
        return False

    def nearby(c, text, size):
        box = c.pcb_bbox()
        x, y = c.pcb_pos.x, c.pcb_pos.y
        h = size * 0.0254
        for step in range(13):
            dy = h / 2 + 0.36 + step * 0.36
            dx = dy + (len(text) - 1) * h / 2
            for shift in (0, 0.65, -0.65, 1.3, -1.3):
                yield x + shift, box.max_y + dy
                yield x + shift, box.min_y - dy
                yield box.max_x + dx, y + shift
                yield box.min_x - dx, y + shift

    def beside_spoke(c, angle):
        for distance in (1.6, 1.9, 2.2, 2.5, 2.8, 3.1):
            for side in (1, -1):
                dx, dy = oriented_offset(0, distance * side, angle, "top")
                yield c.pcb_pos.x + dx, c.pcb_pos.y + dy

    layout = design.metadata.get("reference_layout")
    reference = layout in ("breath555", "breath555_ring")
    spokes = set(RING_LEDS + RING_RESISTORS) if layout == "breath555_ring" else set()
    if design.metadata.get("mcu_breakout"):
        for c in parts:
            if c.role != "connector" or c.edge_preference not in {"top", "bottom", "left", "right"}:
                continue
            row = [p for p in pads if p.ref == c.designator and len(p.layers) == 2 and p.net]
            if len(row) < 2:
                continue
            horizontal = c.edge_preference in {"top", "bottom"}
            if len({round(p.center[int(horizontal)], 2) for p in row}) != 1:
                continue
            box = c.pcb_bbox()
            for pad in row:
                x, y = pad.center
                text = pad.net.lstrip("+")
                for size in (32, 28):
                    start = size * 0.0254 * len(text) / 2 + 0.34
                    locations = [
                        {
                            "bottom": (x, box.max_y + d),
                            "top": (x, box.min_y - d),
                            "right": (box.min_x - d, y),
                            "left": (box.max_x + d, y),
                        }[c.edge_preference]
                        for d in (start, start + 0.35, start + 0.7, start + 1.05)
                    ]
                    if place(text, c.designator, "pin", locations, size, 90 if horizontal else 0):
                        labels[-1]["pin"] = pad.number
                        break
    for kind in ("designator", "function"):
        for c in parts:
            text = c.designator if kind == "designator" else _function(c)
            if reference and kind == "function":
                text = {"USB-C": "USB-C 5V", "SW": "POWER", "BAT": "BAT 1S", "LED": None}.get(
                    text, text
                )
            if text:
                size = 32 if kind == "designator" else 36
                if kind == "designator" and c.designator in spokes:
                    angle = (c.pcb_rotation + 90) % 180 - 90
                    if place(text, c.designator, kind, beside_spoke(c, angle), size, angle):
                        continue
                place(text, c.designator, kind, nearby(c, text, size), size)
    title = design.project_name
    if reference:
        if title == "555-Breathing-Light":
            title = "BREATH-555"
        if place(title, None, "title", [(board.min_x + 29, board.min_y + 5)], 64):
            return labels
    for size in (40, 32):
        positions = (
            (board.min_x + 1 + len(title) * size * 0.0254 / 2 + i, board.max_y - 1.5 - j)
            for j in range(int(board.height))
            for i in range(int(board.width))
        )
        if place(title, None, "title", positions, size):
            break
    return labels
