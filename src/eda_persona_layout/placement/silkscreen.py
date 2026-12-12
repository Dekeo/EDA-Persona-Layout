"""Keep top silk outside pad, body, drill, via and board edge envelopes (mm)."""

from ..core.models import BBox
from ..core.units import mm_to_pcb_mil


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
        c.pcb_bbox() for c in design.components if c.layer == "top" or c.role == "mounting_hole"
    ]
    blocked.extend(_box(*p.center, p.width, p.height) for p in pads if 1 in p.layers)
    blocked.extend(_box(*v.center, v.diameter, v.diameter) for v in vias)
    labels = []

    def place(text, ref, kind, locations, size):
        h = size * 0.0254
        # Reserve a full em per glyph plus stroke and registration clearance.
        w = h * len(text)
        for x, y in locations:
            box = _box(x, y, w + 0.52, h + 0.52)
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

    for kind in ("designator", "function"):
        for c in parts:
            text = c.designator if kind == "designator" else _function(c)
            if text:
                size = 32 if kind == "designator" else 36
                place(text, c.designator, kind, nearby(c, text, size), size)
    title = design.project_name
    for size in (40, 32):
        positions = (
            (board.min_x + 1 + len(title) * size * 0.0254 / 2 + i, board.max_y - 1.5 - j)
            for j in range(int(board.height))
            for i in range(int(board.width))
        )
        if place(title, None, "title", positions, size):
            break
    return labels
