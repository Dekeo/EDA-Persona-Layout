"""Standalone vector previews. Geometry is projected from a Y-up millimetre plane."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from io import BytesIO
from math import dist, hypot
from pathlib import Path
from typing import TypeVar
from xml.etree import ElementTree as ET

from ..core.models import BBox, CircuitDesign, ComponentSpec, Point2D
from ..core.units import (
    A4_SCH_HEIGHT_UNITS,
    A4_SCH_WIDTH_UNITS,
    A4_TITLE_BLOCK_FORBIDDEN,
    mm_to_sch_unit,
    oriented_offset,
    pcb_mil_to_mm,
    sch_unit_to_mm,
)
from ..placement.constraints import PlacementConstraintSet
from ..placement.enclosure_handoff import EnclosureSpec
from ..placement.metrics import evaluate_layout, ratlines
from .library_synth import offline_routing_pads
from .package_geometry import header_length
from .schematic_symbols import (
    label_font_size,
    pin_text,
    power_marks,
    symbol_captions,
    symbol_drawing,
)

COLORS = {
    "analog": "#537980",
    "sensor": "#736d9e",
    "mcu": "#6154ad",
    "ic": "#655da5",
    "power": "#b45532",
    "connector": "#3077a1",
    "passive": "#507c67",
    "decoupling": "#976b24",
    "led": "#a94e72",
    "button": "#546773",
    "crystal": "#6d5c92",
    "mounting_hole": "#596674",
    "protection": "#916751",
    "other": "#536c72",
}


def _node(parent: ET.Element, tag: str, **attrs: str | float) -> ET.Element:
    return ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attrs.items()})


def _text(
    parent: ET.Element, x: float, y: float, value: str, size: float = 13, **attrs: str | float
) -> None:
    _node(parent, "text", x=x, y=y, font_size=size, **attrs).text = value


def _page(name: str, title: str) -> ET.Element:
    root = ET.Element(
        "svg",
        {
            "xmlns": "http://www.w3.org/2000/svg",
            "viewBox": "0 0 1040 730",
            "font-family": "Segoe UI, sans-serif",
            "fill": "#18323b",
        },
    )
    _node(root, "title").text = f"{name} · {title}"
    _node(root, "rect", width=1040, height=730, fill="#f5f7f6")
    _text(root, 36, 40, name, 24, font_weight="600")
    _text(root, 1004, 38, title, 15, text_anchor="end")
    return root


@dataclass
class _View:
    box: BBox

    @property
    def scale(self) -> float:
        if self.box.width <= 0 or self.box.height <= 0:
            raise ValueError("Preview requires positive outline dimensions")
        return min(944 / self.box.width, 550 / self.box.height)

    def xy(self, point: Point2D) -> tuple[float, float]:
        return (
            520 + (point.x - self.box.center.x) * self.scale,
            355 - (point.y - self.box.center.y) * self.scale,
        )

    def rect(self, parent: ET.Element, box: BBox, **attrs: str | float) -> ET.Element:
        x, y = self.xy(Point2D(x=box.min_x, y=box.max_y))
        return _node(
            parent,
            "rect",
            x=x,
            y=y,
            width=box.width * self.scale,
            height=box.height * self.scale,
            **attrs,
        )


def _offset(component: ComponentSpec, dx: float, dy: float) -> Point2D:
    dx, dy = oriented_offset(dx, dy, component.pcb_rotation, component.layer)
    return Point2D(x=component.pcb_pos.x + dx, y=component.pcb_pos.y + dy)


_Output = TypeVar("_Output", Path, BytesIO)


def _save(root: ET.Element, path: _Output) -> _Output:
    if isinstance(path, Path):
        path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def _footprint_svg(group, c, pads, view):
    """Project the actual router pads, including footprint orientation and through holes."""
    x, y = view.xy(c.pcb_pos)
    w, h = c.width_mm * view.scale, c.footprint_depth_mm * view.scale
    if c.role == "mounting_hole":
        _node(
            group, "circle", cx=x, cy=y, r=w / 2, fill="#eff3f5", stroke="#acb5bc", stroke_width=2
        )
        return
    # Only the body uses local coordinates. Pad centres are already in board axes.
    body = _node(group, "g", transform=f"rotate({-c.pcb_rotation} {x} {y})")
    _node(
        body,
        "rect",
        x=x - w / 2,
        y=y - h / 2,
        width=w,
        height=h,
        rx=1.4,
        fill="#252831",
        stroke="#f5ce71",
        stroke_width=1.15,
    )
    if c.role in ("power", "ic", "mcu", "other"):
        _node(
            body,
            "rect",
            x=x - w * 0.31,
            y=y - h * 0.43,
            width=w * 0.62,
            height=h * 0.86,
            rx=3,
            fill="#101319",
            stroke="#484b55",
        )
    elif c.role == "led":
        color = "#ffb45e" if "charge" in c.name.lower() else "#fa6956"
        _node(
            body,
            "rect",
            x=x - w * 0.24,
            y=y - h * 0.24,
            width=w * 0.48,
            height=h * 0.48,
            rx=1,
            fill=color,
        )
    elif c.role == "button":
        _node(
            body,
            "rect",
            x=x - w * 0.22,
            y=y - h * 0.34,
            width=w * 0.34,
            height=h * 0.68,
            rx=2,
            fill="#8796a6",
        )
    elif c.role in ("passive", "decoupling"):
        fill = "#be966d" if c.designator.startswith("C") else "#303747"
        if c.polarity != "none" and c.designator.startswith("C"):
            _node(
                body,
                "circle",
                cx=x,
                cy=y,
                r=min(w, h) * 0.43,
                fill="#a4adb6",
                stroke="#303747",
                stroke_width=2,
            )
        else:
            _node(
                body,
                "rect",
                x=x - w * 0.27,
                y=y - h * 0.27,
                width=w * 0.54,
                height=h * 0.54,
                fill=fill,
            )
    elif c.role == "connector" and not header_length(c):
        _node(
            body,
            "rect",
            x=x - w * 0.24,
            y=y - h * 0.47,
            width=w * 0.48,
            height=h * 0.94,
            rx=3,
            fill="#9da9b5" if "usb" in c.name.lower() else "#e5ddc9",
        )
    for p in pads:
        cx, cy = view.xy(Point2D(x=p.center[0], y=p.center[1]))
        if p.drill_diameter:
            _node(
                group,
                "circle",
                cx=cx,
                cy=cy,
                r=p.drill_diameter * view.scale / 2,
                fill="#101319",
                stroke="#8796a6",
                stroke_width=0.7,
                data_drill=p.ref,
            )
            continue
        pw, ph = (v * view.scale for v in (p.local_size or (p.width, p.height)))
        pad = _node(
            group,
            "rect",
            x=cx - pw / 2,
            y=cy - ph / 2,
            width=pw,
            height=ph,
            rx=min(pw, ph) / 2 if len(p.layers) > 1 else 1,
            fill="#edd095" if 1 in p.layers else "#86a3c8",
            stroke="#191c21",
            stroke_width=0.5,
            data_pad=f"{p.ref}.{p.number}",
            data_net=p.net or "",
        )
        if p.local_size:
            pad.set("transform", f"rotate({-c.pcb_rotation} {cx} {cy})")
        _node(pad, "title").text = f"{p.ref}.{p.number}  {p.net or 'NC'}"
        if header_length(c) and len(p.layers) == 2:
            _node(group, "circle", cx=cx, cy=cy, r=0.5 * view.scale, fill="#101319")
    if first := next((p for p in pads if p.number == "1"), None):
        px, py = view.xy(Point2D(x=first.center[0], y=first.center[1]))
        _node(
            group,
            "circle",
            cx=px,
            cy=py,
            r=min(2, min(first.width, first.height) * view.scale * 0.24),
            fill="#633f23",
            **{"class": "pin-one"},
        )
    if c.role in ("ic", "power", "mcu") and 0 < len(c.name) <= 9 and min(w, h) > 35:
        _text(
            group,
            x,
            y + 3,
            c.name,
            min(9, w * 0.86 / len(c.name)),
            text_anchor="middle",
            fill="#ececec",
            stroke="#101319",
            stroke_width=2,
            paint_order="stroke",
        )


def _pcb_page(design: CircuitDesign, view: _View, title: str, labels: bool = True) -> ET.Element:
    root = _page(design.project_name, title)
    box = design.board.bbox()
    silk = design.metadata.get("silkscreen", [])
    detailed = labels and bool(silk)
    pads = defaultdict(list)
    if detailed:
        if design.metadata.get("routing_pads"):
            from ..placement.autorouter import Pad

            routing_pads = [Pad(**p) for p in design.metadata["routing_pads"]]
        else:
            routing_pads = offline_routing_pads(design)
        for pad in routing_pads:
            pads[pad.ref].append(pad)
        _text(
            root, 36, 62, f"{box.width:g} × {box.height:g} mm    /    TOP VIEW", 12, fill="#4e6672"
        )
        for x, colour, legend in (
            (697, "#d95547", "Top"),
            (770, "#4879be", "Bottom"),
            (865, "#b68937", "Pads"),
            (945, "#37404c", "Silk"),
        ):
            _node(root, "rect", x=x, y=53, width=15, height=5, rx=2, fill=colour)
            _text(root, x + 21, 60, legend, 12)
    view.rect(
        root,
        box,
        id="board-outline",
        rx=min(1, box.width / 4, box.height / 4) * view.scale
        if design.metadata.get("reference_layout") in ("breath555", "breath555_ring")
        else 3,
        fill="#191d25" if detailed else "#184b48",
        stroke="#373b47",
    )
    margin = design.dfm.min_component_to_edge_mm
    if min(box.width, box.height) > 2 * margin:
        safe = BBox(
            min_x=box.min_x + margin,
            min_y=box.min_y + margin,
            max_x=box.max_x - margin,
            max_y=box.max_y - margin,
        )
        view.rect(
            root,
            safe,
            id="edge-clearance",
            fill="none",
            stroke="#4b515c" if detailed else "#a6ceae",
            stroke_dasharray="6 4",
        )
    air = _node(root, "g", id="ratlines", stroke="#dcf3eb", opacity=0.55, stroke_dasharray="4 3")
    routing = design.metadata.get("routing", {})
    complete = set(routing.get("routed_nets", []))
    length = 0.0
    for net, a, b in ratlines(design):
        if net in complete or routing.get("ratline_count") == 0:
            continue
        length += hypot(a[0] - b[0], a[1] - b[1])
        x1, y1 = view.xy(Point2D(x=a[0], y=a[1]))
        x2, y2 = view.xy(Point2D(x=b[0], y=b[1]))
        _node(air, "line", x1=x1, y1=y1, x2=x2, y2=y2, data_net=net)
    for track in sorted(routing.get("tracks", []), key=lambda t: -t["layer"]):
        (x1, y1), (x2, y2) = [view.xy(Point2D(x=x, y=y)) for x, y in (track["start"], track["end"])]
        _node(
            root,
            "line",
            x1=x1,
            y1=y1,
            x2=x2,
            y2=y2,
            stroke="#d95547" if track["layer"] == 1 else "#4879be",
            stroke_width=track["width"] * view.scale,
            stroke_linecap="round",
            data_track=track["net"],
        )
    for via in routing.get("vias", []):
        x, y = via["center"]
        cx, cy = view.xy(Point2D(x=x, y=y))
        _node(
            root,
            "circle",
            cx=cx,
            cy=cy,
            r=via["diameter"] * view.scale / 2,
            fill="#deb579",
            data_via=via["net"],
        )
        _node(root, "circle", cx=cx, cy=cy, r=via["drill"] * view.scale / 2, fill="#10131b")
    overlaps = design.find_pcb_overlaps()
    flagged = {ref for pair in overlaps for ref in pair}
    for c in design.components:
        group = _node(root, "g", data_designator=c.designator, data_role=c.role, data_layer=c.layer)
        _node(group, "title").text = f"{c.designator} · {c.name} · {c.package} ({c.layer})"
        footprint = c.pcb_bbox()
        if detailed:
            _footprint_svg(group, c, pads[c.designator], view)
        else:
            view.rect(group, footprint, fill=COLORS[c.role], stroke="#d2e7db", rx=2)
            px, py = view.xy(_offset(c, -c.width_mm * 0.32, c.footprint_depth_mm * 0.32))
            _node(
                group,
                "circle",
                cx=px,
                cy=py,
                r=min(3, footprint.width * view.scale / 8),
                fill="#fff3c4",
                **{"class": "pin-one"},
            )
        x, y = view.xy(Point2D(x=c.pcb_pos.x, y=footprint.min_y))
        if labels and not detailed:
            _text(
                group,
                x,
                y + 15,
                c.designator,
                text_anchor="middle",
                fill="white",
                stroke="#184b48",
                stroke_width=3,
                paint_order="stroke",
            )
        if c.designator in flagged:
            view.rect(
                group,
                footprint,
                fill="none",
                stroke="#ff5454",
                stroke_width=3,
                **{"class": "overlap-warning"},
            )
    if detailed:
        layer = _node(
            root,
            "g",
            id="top-silkscreen",
            font_family="Consolas, monospace",
            font_weight="bold",
            stroke="#191d25",
            stroke_width=2,
            paint_order="stroke",
            text_anchor="middle",
        )
        for label in silk:
            x, y = view.xy(Point2D(x=pcb_mil_to_mm(label["x"]), y=pcb_mil_to_mm(label["y"])))
            size = pcb_mil_to_mm(label["size"]) * view.scale * 1.24
            kind = label["kind"]
            _text(
                layer,
                x,
                y + size * 0.32,
                label["text"],
                size,
                fill="#ffdb89" if kind == "function" else "#fbfaf4",
                data_silk=kind,
                data_ref=label["ref"] or "",
                transform=f"rotate({-label.get('angle', 0)} {x} {y})",
            )
    _node(root, "rect", x=0, y=661, width=1040, height=69, fill="#e6eeea")
    stats = (
        f"Components   {len(design.components)}",
        f"Nets   {len(design.nets)}",
        f"Overlaps   {len(overlaps)}",
        f"Copper length   {sum(dist(t['start'], t['end']) for t in routing['tracks']):.2f} mm"
        if routing.get("tracks")
        else f"Est. ratline length   {length:.2f} mm",
    )
    for x, value in zip((36, 270, 485, 690), stats):
        _text(root, x, 702, value, 16)
    return root


def render_pcb_svg(design: CircuitDesign, output_path: _Output) -> _Output:
    return _save(
        _pcb_page(design, _View(design.board.bbox()), f"{design.pcb_title} / PCB placement"),
        output_path,
    )


def render_comparison_svg(
    baseline: CircuitDesign, optimized: CircuitDesign, output_path: Path
) -> Path:
    root = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg", "viewBox": "0 0 2080 730"})
    for i, (d, title) in enumerate(
        ((baseline, "Uniform grid baseline"), (optimized, "Optimized placement"))
    ):
        page = _pcb_page(d, _View(d.board.bbox()), title)
        page.attrib.update(x=str(1040 * i), width="1040", height="730")
        for element in page.iter():
            if "id" in element.attrib:
                element.set("id", f"panel-{i}-{element.get('id')}")
        root.append(page)
    return _save(root, output_path)


def render_enclosure_overlay_svg(
    design: CircuitDesign,
    constraints: PlacementConstraintSet,
    spec: EnclosureSpec,
    output_path: _Output,
) -> _Output:
    board = design.board.bbox()
    delta = spec.wall_thickness_mm + spec.xy_fit_per_side_mm
    outer = BBox(
        min_x=board.min_x - delta,
        min_y=board.min_y - delta,
        max_x=board.max_x + delta,
        max_y=board.max_y + delta,
    )
    view = _View(outer)
    root = _pcb_page(design, view, spec.enclosure_name, labels=False)
    view.rect(root, outer, id="enclosure-outline", fill="none", stroke="#394c60", stroke_width=2)
    for slot in spec.side_cutouts:
        v = slot.center_along_edge_mm
        half = slot.width_mm / 2
        if slot.edge in ("left", "right"):
            x = outer.min_x if slot.edge == "left" else board.max_x
            box = BBox(
                min_x=x, max_x=x + delta, min_y=board.min_y + v - half, max_y=board.min_y + v + half
            )
        else:
            y = outer.min_y if slot.edge == "bottom" else board.max_y
            box = BBox(
                min_x=board.min_x + v - half, max_x=board.min_x + v + half, min_y=y, max_y=y + delta
            )
        view.rect(root, box, fill="#f59b35", data_cutout=slot.designator)
    for w in spec.top_windows:
        x, y = board.min_x + w.center_x_mm, board.min_y + w.center_y_mm
        view.rect(
            root,
            BBox(
                min_x=x - w.width_mm / 2,
                min_y=y - w.height_mm / 2,
                max_x=x + w.width_mm / 2,
                max_y=y + w.height_mm / 2,
            ),
            fill="none",
            stroke="#30e6e5",
            stroke_width=2,
            stroke_dasharray="5 3",
            data_window=w.designator,
        )
    for h in spec.mounting_bosses:
        x, y = view.xy(Point2D(x=board.min_x + h.x_mm, y=board.min_y + h.y_mm))
        _node(
            root,
            "circle",
            cx=x,
            cy=y,
            r=h.keepout_radius_mm * view.scale,
            fill="none",
            stroke="#ed5555",
            stroke_width=2,
            data_boss=h.designator,
        )
    report = evaluate_layout(design, constraints)
    _height_labels(root, view, design)
    _text(
        root,
        36,
        62,
        "Orange  ·  connector opening       Cyan  ·  lid window       Red  ·  boss keepout",
        12,
    )
    _text(
        root,
        36,
        653,
        f"Score {report.overall_score:.1f}/100    ·    I/O edges {', '.join(report.used_io_edges)}"
        f"    ·    Maximum height {spec.max_component_height_mm:g} mm    ·    Violations {len(report.violations)}",
    )
    return _save(root, output_path)


def _height_labels(root, view, design):
    """Place combined ref/Z callouts in screen space around dense microclusters."""
    occupied = []
    leaders = _node(root, "g", stroke="#a7c8bd", stroke_width=1)
    labels = _node(root, "g", fill="white", stroke="#184b48", stroke_width=3, paint_order="stroke")
    for c in design.components:
        b = c.pcb_bbox()
        x, y = view.xy(Point2D(x=b.min_x, y=b.max_y))
        occupied.append(
            BBox(min_x=x, min_y=y, max_x=x + b.width * view.scale, max_y=y + b.height * view.scale)
        )
    for c in design.components:
        x, y = view.xy(c.pcb_pos)
        label = f"{c.designator} · {c.height_mm:g} mm"
        half_width = 3.2 * len(label)
        # Keep callouts close, then expand the search ring if neighbours fill it.
        for distance in range(14, 701, 9):
            for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, 1), (1, -1), (-1, -1)):
                tx, ty = x + dx * distance, y + dy * distance
                box = BBox(min_x=tx - half_width, max_x=tx + half_width, min_y=ty - 7, max_y=ty + 7)
                if (
                    box.min_x >= 8
                    and box.max_x <= 1032
                    and box.min_y >= 70
                    and box.max_y <= 636
                    and not any(box.intersects(prev, 2) for prev in occupied)
                ):
                    break
            else:
                continue
            break
        else:
            tx, ty = x, y
        _node(leaders, "line", x1=x, y1=y, x2=tx, y2=ty)
        _text(labels, tx, ty + 4, label, 11, text_anchor="middle", data_height=c.designator)
        occupied.append(
            BBox(min_x=tx - half_width, max_x=tx + half_width, min_y=ty - 7, max_y=ty + 7)
        )


def _crosses(a: Point2D, b: Point2D, box: BBox) -> bool:
    """Clip the segment parameter interval against each pair of box edges."""
    low, high = 0.0, 1.0
    for start, delta, lower, upper in (
        (a.x, b.x - a.x, box.min_x, box.max_x),
        (a.y, b.y - a.y, box.min_y, box.max_y),
    ):
        if not delta:
            if not lower <= start <= upper:
                return False
            continue
        t1, t2 = sorted(((lower - start) / delta, (upper - start) / delta))
        low, high = max(low, t1), min(high, t2)
    return low <= high


def _symbol_svg(group, kind, c, layout, profile, scale, x, y):
    group.set("transform", f"translate({x} {y}) scale({scale}) rotate({-c.sch_rotation})")
    group.set("data-symbol", kind)
    strokes = _node(
        group, "g", stroke="#a43430", stroke_width=1.2, fill="none", stroke_linejoin="round"
    )

    def label(x, y, text, size, align, color="#343a49"):
        anchor = {"CENTER_MIDDLE": "middle", "LEFT_MIDDLE": "start", "RIGHT_MIDDLE": "end"}[align]
        _text(group, x, -y + size * 0.34, text, size, fill=color, text_anchor=anchor)

    _, paths, lettering = symbol_drawing(kind)
    for path in paths:
        _node(strokes, "polyline", points=" ".join(f"{a},{-b}" for a, b in path))
    for item in lettering:
        label(*item)
    for pin in c.pins:
        px, py, dx, dy = layout[pin.number]
        px, py = mm_to_sch_unit(px), mm_to_sch_unit(py)
        _node(
            strokes, "line", x1=px, y1=-py, x2=px - dx * 10, y2=-py + dy * 10, data_pin=pin.number
        )
        for item in pin_text(kind, pin.number, pin.name, px, py, dx, dy):
            label(*item)
    for caption, text, visible in zip(
        symbol_captions(kind),
        (c.designator, c.value),
        (profile.get("show_designator", True), profile.get("show_value", True)),
    ):
        if visible and text:
            a, b, align = caption
            label(a, b, text, 9, align, "#244f9b")


def render_schematic_svg(design: CircuitDesign, output_path: _Output) -> _Output:
    root = _page(design.project_name, f"{design.schematic_title}  /  {design.sheet_title}")
    page = BBox(
        min_x=0,
        min_y=0,
        max_x=sch_unit_to_mm(A4_SCH_WIDTH_UNITS),
        max_y=sch_unit_to_mm(A4_SCH_HEIGHT_UNITS),
    )
    view = _View(page)
    profile = design.metadata.get("style_profile", {})
    symbols = design.metadata.get("sch_symbols", {})
    factor = view.scale * sch_unit_to_mm(1)
    if symbols:
        root.set("viewBox", "128 78 784 554")
        root.set("font-family", "Arial, Microsoft YaHei, sans-serif")
    elif profile:
        _text(
            root,
            36,
            62,
            f"{profile['profile_name']}  /  {profile['wiring_style']}",
            13,
            id="schematic-style",
        )
    view.rect(root, page, id="a4-sheet", fill="#fffef9", stroke="#697e80")
    if symbols:
        pattern = _node(
            _node(root, "defs"),
            "pattern",
            id="grid",
            width=10 * factor,
            height=10 * factor,
            patternUnits="userSpaceOnUse",
        )
        _node(pattern, "circle", cx=0.5, cy=0.5, r=0.42, fill="#e2e0db")
        view.rect(root, page, fill="url(#grid)")
    left, top_offset, right, bottom_offset = map(sch_unit_to_mm, A4_TITLE_BLOCK_FORBIDDEN)
    top = page.max_y - top_offset
    forbidden = BBox(min_x=left, min_y=page.max_y - bottom_offset, max_x=right, max_y=top)
    view.rect(
        root,
        forbidden,
        id="title-block-forbidden",
        fill="#f3f6f8",
        stroke="#738295",
        stroke_width=0.65,
    )
    x, y = view.xy(Point2D(x=left, y=top))
    _text(root, x + 16, y + 25, design.project_name, 16, fill="#173d74", font_weight="bold")
    _text(root, x + 16, y + 44, f"{design.schematic_title}   /   {design.sheet_title}", 9)
    _node(
        root,
        "line",
        x1=x,
        y1=y + 58,
        x2=x + forbidden.width * view.scale,
        y2=y + 58,
        stroke="#a6b0bc",
        stroke_width=0.6,
    )
    for i, (key, value) in enumerate(
        (
            ("BOARD", f"{design.board.width_mm:g} × {design.board.height_mm:g} mm"),
            ("COMPONENTS", str(len(design.components))),
            ("NETS", str(len(design.nets))),
            ("SHEET", "A4   /   01"),
        )
    ):
        _text(root, x + 16 + i * 114, y + 78, key, 7, fill="#52647d")
        _text(root, x + 16 + i * 114, y + 98, value, 11, font_weight="600")
    intrusions = 0
    if profile.get("use_module_boxes", True):
        for module, coords in design.metadata.get("module_boxes", {}).items():
            box = BBox.model_validate(coords)
            view.rect(
                root,
                box,
                fill="none",
                stroke="#848991",
                stroke_width=0.8,
                stroke_dasharray="4 3",
                data_module_box=module,
            )
            x, y = view.xy(Point2D(x=box.min_x, y=box.max_y))
            _text(root, x + 5, y + 14, module, 8.4, fill="#173d74", font_weight="bold")
            if note := design.metadata.get("module_notes", {}).get(module):
                offset = box.height * view.scale - 7 if symbols else 22
                _text(root, x + 5, y + offset, note, 6, fill="#566276")
            intrusions += box.intersects(forbidden)
    ends = Counter()
    for wire in design.wires:
        x1, y1 = view.xy(wire.start)
        x2, y2 = view.xy(wire.end)
        hit = _crosses(wire.start, wire.end, forbidden)
        intrusions += hit
        _node(
            root,
            "line",
            x1=x1,
            y1=y1,
            x2=x2,
            y2=y2,
            data_net=wire.net_name,
            stroke="#bc392f" if hit else "#257a44",
            stroke_width=0.85,
        )
        ends.update([(x1, y1), (x2, y2)])
    for (x, y), degree in ends.items():
        if degree >= 3:
            _node(root, "circle", cx=x, cy=y, r=1.8, fill="#a43430", **{"class": "junction"})
    palette = ["#3c7081", "#a25e38", "#667947", "#805d87", "#6a638f"]
    modules = {
        name: palette[i % len(palette)]
        for i, name in enumerate(sorted({c.module for c in design.components}))
    }
    for c in design.components:
        x, y = view.xy(c.sch_pos)
        w, h = max(18, 2.5 * len(c.designator)), 9
        layout = design.metadata.get("sch_pin_layout", {}).get(c.designator)
        if (kind := symbols.get(c.designator)) and layout is not None:
            group = _node(root, "g", data_module=c.module, data_designator=c.designator)
            _node(group, "title").text = f"{c.designator} · {c.name} · {c.value}"
            _symbol_svg(group, kind, c, layout, profile, factor, x, y)
            w, h = symbol_drawing(kind)[0]
            w = max([sch_unit_to_mm(w)] + [abs(p[0]) for p in layout.values()])
            h = max([sch_unit_to_mm(h)] + [abs(p[1]) for p in layout.values()])
            intrusions += forbidden.intersects(
                BBox(
                    min_x=c.sch_pos.x - w,
                    min_y=c.sch_pos.y - h,
                    max_x=c.sch_pos.x + w,
                    max_y=c.sch_pos.y + h,
                )
            )
            continue
        if layout is not None:
            w = max([10.16] + [2 * abs(p[0]) - 5.08 for p in layout.values()])
            h = max([7.62] + [2 * abs(p[1]) + 2.54 for p in layout.values()])
            for px, py, dx, dy in layout.values():
                tip_x, tip_y = view.xy(Point2D(x=c.sch_pos.x + px, y=c.sch_pos.y + py))
                _node(
                    root,
                    "line",
                    x1=tip_x,
                    y1=tip_y,
                    x2=tip_x - dx * 2.54 * view.scale,
                    y2=tip_y + dy * 2.54 * view.scale,
                    stroke="#4f8580",
                )
        if c.sch_rotation in (90, 270):
            w, h = h, w
        box = BBox(
            min_x=c.sch_pos.x - w / 2,
            min_y=c.sch_pos.y - h / 2,
            max_x=c.sch_pos.x + w / 2,
            max_y=c.sch_pos.y + h / 2,
        )
        hit = forbidden.intersects(box)
        intrusions += hit
        group = _node(root, "g", data_module=c.module, data_designator=c.designator)
        _node(group, "title").text = f"{c.name} · {c.module}"
        view.rect(
            group,
            box,
            rx=3,
            fill=modules[c.module],
            stroke="#c23d34" if hit else "white",
            stroke_width=3 if hit else 1,
        )
        if profile.get("show_designator", True):
            _text(group, x, y + 4, c.designator, text_anchor="middle", fill="white")
        if profile.get("show_value") and c.value:
            _text(group, x, y + h * view.scale / 2 + 10, c.value, 10, text_anchor="middle")
    for label in design.net_labels:
        x, y = view.xy(label.pos)
        hit = _crosses(label.pos, label.pos, forbidden)
        intrusions += hit
        if symbols:
            for path in power_marks(label.net_name, design):
                _node(
                    root,
                    "polyline",
                    points=" ".join(f"{x + dx * factor},{y - dy * factor}" for dx, dy in path),
                    stroke="#a43430",
                    stroke_width=0.9,
                    fill="none",
                )
            if label.net_name == "GND" and power_marks(label.net_name, design):
                continue
        _text(
            root,
            x,
            y - 3,
            label.net_name,
            label_font_size(label.net_name, design) * 2 / 3 if symbols else 6.5 if profile else 10,
            text_anchor="middle"
            if symbols and power_marks(label.net_name, design)
            else "end"
            if label.align_right
            else "start",
            fill="#bc392f" if hit else "#244f9b",
            data_net=label.net_name,
            transform=f"rotate({-label.rotation} {x} {y})",
        )
    if not symbols:
        _text(root, 36, 689, "Modules   " + "  /  ".join(modules))
    _text(
        root,
        890 if symbols else 1004,
        545 if symbols else 689,
        f"Title block intrusions   {intrusions}",
        8 if symbols else 13,
        text_anchor="end",
        id="title-block-warnings",
        fill="#ab352c" if intrusions else "#425651",
    )
    return _save(root, output_path)
