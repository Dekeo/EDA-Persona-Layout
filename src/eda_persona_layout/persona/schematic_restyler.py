"""Schematic placement and orthogonal wiring in the Y-up, millimetre domain."""

from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from ..core.models import BBox, CircuitDesign, ComponentSpec, NetLabel, Point2D, WireSegment
from ..core.units import (
    A4_SCH_HEIGHT_UNITS,
    A4_SCH_WIDTH_UNITS,
    A4_TITLE_BLOCK_FORBIDDEN,
    sch_unit_to_mm,
)
from ..eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from ..eda.eprj3 import Eprj3IO, schematic_library_geometry
from ..eda.library_synth import abstract_pins
from ..eda.schematic_symbols import symbol_captions, symbol_pins
from ..eda.svg_preview import render_schematic_svg
from .audit import NetlistAuditReport, bind_automatic_names, verify_restyle_independent
from .breath555 import draw_reference
from .mcu import draw_mcu, prepare_symbols
from .profile import StyleProfile, get_profile

Node = tuple[str, str]
XY = tuple[float, float]
Pin = tuple[float, float, int, int]
Signature = dict[str, list[Node]]


VOLTAGE = re.compile(r"(?P<prefix>VCC_|\+)?(?P<voltage>\d+(?:V\d*|\.\d+V))$", re.IGNORECASE)
GROUND = re.compile(r"(?:GND|GROUND|VSS|0V)$", re.IGNORECASE)


def stage(c: ComponentSpec) -> int:
    label = f"{c.name} {c.module}".lower()
    if c.role == "connector":
        return 2 if any(s in label for s in ("output", "swd", "uart", "debug")) else 0
    if c.role == "power" or any(s in label for s in ("regulator", "ldo", "usb")):
        return 0
    if c.role in ("mcu", "ic", "crystal") or c.designator.startswith(("U", "Y")):
        return 1
    return 2


def is_passive(c: ComponentSpec) -> bool:
    return c.role in ("passive", "decoupling") or (
        c.role == "other" and bool(re.fullmatch(r"[RC]\d+", c.designator, re.IGNORECASE))
    )


class NetlistEquivalenceReport(BaseModel):
    is_equivalent: bool
    before_signature: Signature
    after_signature: Signature
    renamed_nets: dict[str, str]
    diff_errors: list[str]


def verify_netlist_equivalence(
    before: CircuitDesign, after: CircuitDesign, net_rename_map: dict[str, str]
) -> NetlistEquivalenceReport:
    errors: list[str] = []

    def signature(design: CircuitDesign, mapping: dict[str, str]) -> Signature:
        result = {}
        for net in design.nets:
            name = mapping.get(net.net_name, net.net_name)
            if name in result:
                errors.append(f"Duplicate or colliding net: {name}")
            result[name] = sorted(set(net.nodes))
        return result

    refs = Counter(c.designator for c in before.components)
    if refs != Counter(c.designator for c in after.components) or any(
        n != 1 for n in refs.values()
    ):
        errors.append("Component designators changed or are ambiguous")
    first, second = signature(before, {}), signature(after, {})
    expected = signature(before, net_rename_map)
    for name in sorted(expected.keys() | second.keys()):
        if expected.get(name) != second.get(name):
            errors.append(f"{name}: expected {expected.get(name)}, found {second.get(name)}")
    return NetlistEquivalenceReport(
        is_equivalent=not errors,
        before_signature=first,
        after_signature=second,
        renamed_nets=net_rename_map,
        diff_errors=errors,
    )


class RestyleResult(BaseModel):
    design: CircuitDesign
    profile: StyleProfile
    net_rename_map: dict[str, str]
    equivalence: NetlistEquivalenceReport
    module_boxes: dict[str, BBox]
    title_block_intrusions: list[str]
    warnings: list[str]


def _mapping(
    design: CircuitDesign, profile: StyleProfile, *, preserve=False, warnings=None
) -> tuple[dict[str, str], set[str]]:
    rails = {r.net_name: r for r in design.power_rails}
    names = set(rails) | {n.net_name for n in design.nets}
    mapping = {}
    power = set()
    for name in sorted(names):
        rail = rails.get(name)
        voltage = VOLTAGE.fullmatch(name)
        if (rail and rail.is_ground) or GROUND.fullmatch(name):
            new = profile.gnd_name
            power.add(new)
        elif voltage:
            value = voltage["voltage"].upper()
            if "." in value:
                value = value.rstrip("V").replace(".", "V")
            prefix = {"plus_prefix": "+", "bare_voltage": "", "vcc_prefix": "VCC_"}[
                profile.power_rail_style
            ]
            new = (prefix if not value.startswith("-") or prefix != "+" else "") + value
            power.add(new)
        elif rail:
            # Preserve distinct semantic rail names (e.g., VBAT, VBUS, VCC_SW) so multiple
            # rails at the same nominal voltage never collide or lose their electrical meaning.
            new = name
            power.add(new)
        else:
            words = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
            tokens = [t for t in re.split(r"[\s_]+", words) if t]
            if profile.net_naming_case == "UPPER_SNAKE":
                new = "_".join(t.upper() for t in tokens)
            elif profile.net_naming_case == "PascalCase":
                new = "".join(t.capitalize() for t in tokens)
            else:
                new = name
        if preserve:
            if new in power:
                power.add(name)
            new = name
        if warnings is not None and new != name and (new in names or new in mapping.values()):
            warnings.append(f"Net rename collision: {name} → {new}，保留原网名")
            new = name
        if new in mapping.values():
            raise ValueError(
                f"Net rename collision at {new}: distinct electrical nets cannot merge"
            )
        mapping[name] = new
    return {a: b for a, b in mapping.items() if a != b}, power


def _pin_layout(
    design: CircuitDesign,
) -> tuple[dict[str, dict[str, Pin]], dict[str, tuple[float, float]]]:
    library, extents = schematic_library_geometry(design)
    nodes: dict[str, list[str]] = defaultdict(list)
    for n in design.nets:
        for ref, pin in n.nodes:
            if pin not in nodes[ref]:
                nodes[ref].append(pin)
    result = {}
    for c in design.components:
        numbers = list(dict.fromkeys([p.number for p in c.pins] + nodes[c.designator]))
        if c.designator in library:
            pins = library[c.designator]
            missing = set(nodes[c.designator]) - pins.keys()
            if missing:
                raise ValueError(f"{c.designator}: unresolved symbol pins {sorted(missing)}")
        elif kind := design.metadata.get("sch_symbols", {}).get(c.designator):
            pins = symbol_pins(kind, numbers)
            # Include the actual reference and value text in the packing envelope.
            # Pin tips alone omit both ends of a tall header or a quad package.
            if design.metadata.get("mcu_breakout"):
                caption_y = max(abs(y) for _, y, _ in symbol_captions(kind))
                extents[c.designator] = (7.62, sch_unit_to_mm(caption_y + 13))
        else:
            # A new abstract symbol has its own schematic geometry, independent of PCB pad offsets.
            pins = abstract_pins(numbers)
            if design.metadata.get("mcu_breakout") and pins:
                extents[c.designator] = (
                    7.62,
                    max(abs(p[1]) for p in pins.values()) + sch_unit_to_mm(35),
                )
        result[c.designator] = pins
    return result, extents


def _stub_length(name: str, profile: StyleProfile) -> float:
    """Allow space above a stub for its printed net name, snapped to the style grid."""
    required = max(profile.min_pin_stub_mm, 1.9 * len(name) + 0.5)
    return math.ceil(required / profile.grid_mm - 1e-10) * profile.grid_mm


def _pack_sheet(
    design: CircuitDesign,
    profile: StyleProfile,
    geometry: dict[str, dict[str, Pin]],
    extents: dict[str, tuple[float, float]],
    *,
    native_stubs=False,
    margin_mm=0,
) -> dict[str, BBox]:
    grid = profile.grid_mm

    def units(mm: float) -> int:
        return math.ceil(mm / grid - 1e-10)

    margin = units(margin_mm)
    width = math.floor(sch_unit_to_mm(A4_SCH_WIDTH_UNITS) / grid) - margin * 2
    height = math.floor(sch_unit_to_mm(A4_SCH_HEIGHT_UNITS) / grid) - margin * 2
    floor = (
        units(sch_unit_to_mm(A4_SCH_HEIGHT_UNITS - A4_TITLE_BLOCK_FORBIDDEN[1]))
        if profile.avoid_a4_title_block or margin
        else 0
    )
    groups: dict[str, list[ComponentSpec]] = defaultdict(list)
    for c in sorted(
        design.components, key=lambda c: (stage(c), c.module, c.role == "led", c.designator)
    ):
        groups[c.module].append(c)
    vertical = profile.signal_flow == "top_to_bottom"
    stub_lengths: dict[str, float] = defaultdict(float)
    for net in design.nets:
        length = profile.min_pin_stub_mm if native_stubs else _stub_length(net.net_name, profile)
        for ref, _ in net.nodes:
            stub_lengths[ref] = max(stub_lengths[ref], length)
    gap = units(profile.module_gap_mm)
    # Work in grid cells relative to the top-left. Try shelf shapes before declaring A4 full.
    for column_limit in (2, 1, 3, 4, 6, 8):
        along = across = shelf = 0
        boxes = {}
        placements = []
        for module, components in groups.items():
            pins = [p for c in components for p in geometry[c.designator].values()]
            sizes = [extents.get(c.designator, (9, 4.5)) for c in components]
            sx = max([s[0] for s in sizes] + [abs(p[0]) for p in pins])
            sy = max([s[1] for s in sizes] + [abs(p[1]) for p in pins])
            stub = max(stub_lengths[c.designator] for c in components)
            half_x = units(sx + stub + 1.27)
            half_y = units(sy + max((abs(p[3]) * stub for p in pins), default=0) + 1.27)
            pitch_x = max(2 * half_x + 1, units(profile.component_pitch_x_mm))
            pitch_y = max(2 * half_y + 1, units(profile.component_pitch_y_mm))
            cols = min(len(components), column_limit)
            rows = math.ceil(len(components) / cols)
            w, h = 2 * half_x + (cols - 1) * pitch_x + 2, 2 * half_y + (rows - 1) * pitch_y + 5
            advance, depth = (h, w) if vertical else (w, h)
            limit, cross_limit = (height - floor, width) if vertical else (width, height - floor)
            if along and along + advance + 2 > limit:
                along, across, shelf = 0, across + shelf + gap, 0
            if across + depth + 2 > cross_limit or along + advance + 2 > limit:
                break
            left, top = (
                (across + 1, height - along - 1) if vertical else (along + 1, height - across - 1)
            )
            left += margin
            top += margin
            boxes[module] = BBox(
                min_x=left * grid, max_x=(left + w) * grid, min_y=(top - h) * grid, max_y=top * grid
            )
            for i, c in enumerate(components):
                col, row = divmod(i, rows) if vertical else (i % cols, i // cols)
                placements.append(
                    (
                        c,
                        (left + half_x + 1 + col * pitch_x) * grid,
                        (top - half_y - 4 - row * pitch_y) * grid,
                    )
                )
            along += advance + gap
            shelf = max(shelf, depth)
        else:
            for c, x, y in placements:
                c.sch_pos = Point2D(x=x, y=y)
                c.sch_rotation = 0
            return boxes
    # Mixed-size modules rarely share the same optimal column count. Try independent
    # row shapes, keeping the lower-left region beside the title block available.
    shapes = {}
    for module, components in groups.items():
        cells = []
        for c in components:
            pins = geometry[c.designator].values()
            sx, sy = extents.get(c.designator, (7.62, 4.5))
            stub = stub_lengths[c.designator]
            half_w = units(max([sx] + [abs(x) + abs(dx) * stub for x, _, dx, _ in pins]) + 1.27)
            half_h = units(max([sy] + [abs(y) + abs(dy) * stub for _, y, _, dy in pins]) + 1.27)
            cells.append((c, half_w, half_h))
        if native_stubs:
            cells.sort(key=lambda item: -item[2])
        variants = []
        for cols in range(1, min(len(cells), 10) + 1):
            points = []
            w = 0
            y = 4
            previous_row = None
            for i in range(0, len(cells), cols):
                row = cells[i : i + cols]
                row_h = max(h for _, _, h in row)
                y += (
                    row_h
                    if previous_row is None
                    else max(previous_row + row_h + 1, units(profile.component_pitch_y_mm))
                )
                x, previous_w = 1, None
                for c, half_w, _ in row:
                    x += (
                        half_w
                        if previous_w is None
                        else max(previous_w + half_w + 1, units(profile.component_pitch_x_mm))
                    )
                    points.append((c, x, y))
                    previous_w = half_w
                    w = max(w, x + half_w + 1)
                previous_row = row_h
            variants.append((w, y + previous_row + 1, points))
        shapes[module] = sorted(variants, key=lambda v: (v[0] * v[1], v[1] if vertical else v[0]))

    modules = list(groups)
    budget = 20000

    def pack(index, occupied):
        nonlocal budget
        if index == len(modules):
            return occupied
        if budget <= 0:
            return None
        budget -= 1
        xs = {1} | {x + w + gap for _, x, _, w, _, _ in occupied}
        ys = {1} | {y + h + gap for _, _, y, _, h, _ in occupied}
        for y in sorted(ys):
            for x in sorted(xs):
                for w, h, points in shapes[modules[index]]:
                    if x + w >= width or y + h >= height:
                        continue
                    if (
                        floor
                        and height - y - h <= floor
                        and (x + w + 2 * margin) * grid
                        >= sch_unit_to_mm(A4_TITLE_BLOCK_FORBIDDEN[0])
                    ):
                        continue
                    if any(
                        x < xx + ww + gap
                        and xx < x + w + gap
                        and y < yy + hh + gap
                        and yy < y + h + gap
                        for _, xx, yy, ww, hh, _ in occupied
                    ):
                        continue
                    if placed := pack(index + 1, [*occupied, (modules[index], x, y, w, h, points)]):
                        return placed
        return None

    if placed := pack(0, []):
        boxes = {}
        for module, x, y, w, h, points in placed:
            x += margin
            y -= margin
            boxes[module] = BBox(
                min_x=x * grid,
                max_x=(x + w) * grid,
                min_y=(height - y - h) * grid,
                max_y=(height - y) * grid,
            )
            for c, dx, dy in points:
                c.sch_pos = Point2D(x=(x + dx) * grid, y=(height - y - dy) * grid)
                c.sch_rotation = 0
        return boxes
    return None


def _group_general(design):
    parts = [c for c in design.components if c.module.casefold() == "general"]
    if len(parts) <= 6:
        return
    labels = ("电源与接口输入", "充电与电源管理", "主控与定时核心", "驱动与状态指示", "机械安装孔")
    roles = {
        "connector": 0,
        "power": 1,
        "ic": 2,
        "mcu": 2,
        "crystal": 2,
        "led": 3,
        "button": 3,
        "mounting_hole": 4,
    }
    groups = {c.designator: roles[c.role] for c in parts if c.role in roles}
    rails = {r.net_name for r in design.power_rails}
    neighbors = defaultdict(Counter)
    for net in design.nets:
        refs = {r for r, _ in net.nodes}
        for r in refs:
            for peer in refs - {r}:
                if peer in groups:
                    neighbors[r][groups[peer]] += 1 if net.net_name in rails else 5
    for c in parts:
        if c.designator not in groups:
            scores = neighbors[c.designator]
            groups[c.designator] = max(sorted(scores), key=scores.get) if scores else 2
    # Homogeneous circuits can still be partitioned by shared signal, in stable order.
    for c in parts:
        c.module = labels[groups[c.designator]]
    while len({c.module for c in parts}) < 3:
        counts = Counter(c.module for c in parts)
        name = counts.most_common(1)[0][0]
        block = [c for c in parts if c.module == name]
        seed = block[0]
        signals = {p.net for p in seed.pins if p.net and p.net not in rails}
        block.sort(key=lambda c: -sum(p.net in signals for p in c.pins))
        for c in block[: len(block) // 2]:
            c.module = f"{name}（{seed.designator} 支路）"


def _effective_profile(profile, factor):
    fields = ("module_gap_mm", "component_pitch_x_mm", "component_pitch_y_mm", "min_pin_stub_mm")
    return profile.model_copy(
        update={k: max(profile.grid_mm, getattr(profile, k) * factor) for k in fields}
    )


def _place(design, profile, geometry, extents, *, native_stubs=False, margin_mm=0):
    _group_general(design)
    design.metadata.pop("compact_stubs", None)
    design.metadata.pop("compact_stub_mm", None)
    for factor in (1.0, 0.8, 0.6, 0.4):
        effective = _effective_profile(profile, factor)
        boxes = _pack_sheet(
            design, effective, geometry, extents, native_stubs=native_stubs, margin_mm=margin_mm
        )
        if boxes is not None:
            design.metadata["schematic_spacing_factor"] = factor
            return boxes
    if not native_stubs and (
        design.metadata.get("sch_symbols")
        or getattr(getattr(design, "_eprj3_source", None), "sheet_path", None)
    ):
        for factor in (0.6, 0.45, 0.3, 0.2):
            dense = profile.model_copy(update={"grid_mm": min(profile.grid_mm, 1.27)})
            effective = _effective_profile(dense, factor)
            if design.metadata.get("mcu_breakout"):
                # Align packed labels to the same five-unit grid as symbol pins.
                # Reserve the actual length used later by the wire builder.
                effective.min_pin_stub_mm = sch_unit_to_mm(
                    {0.6: 40, 0.45: 35, 0.3: 25, 0.2: 20}[factor]
                )
            boxes = _pack_sheet(design, effective, geometry, extents, native_stubs=True)
            if boxes:
                design.metadata.update(schematic_spacing_factor=factor, compact_stubs=True)
                if design.metadata.get("mcu_breakout"):
                    design.metadata["compact_stub_mm"] = effective.min_pin_stub_mm
                return boxes
    raise ValueError("Layout does not fit A4 at the requested grid, pitch and clearances")


def _point(x: float, y: float) -> XY:
    return round(x, 9), round(y, 9)


def _touch(a: XY, b: XY, c: XY, d: XY) -> bool:
    # All segments are axis-aligned, so interval overlap on both axes is exact.
    return all(
        max(min(a[i], b[i]), min(c[i], d[i])) <= min(max(a[i], b[i]), max(c[i], d[i]))
        for i in (0, 1)
    )


def _direct_link(
    tip: XY,
    other: XY,
    name: str,
    profile: StyleProfile,
    obstacles: list[tuple[XY, XY]],
    segments: list[tuple[str, XY, XY]],
) -> list[tuple[XY, XY]] | None:
    """Try a straight line, doglegs, then nearby parallel routing channels."""
    mid_x, mid_y = (tip[0] + other[0]) / 2, (tip[1] + other[1]) / 2
    paths = [
        [(tip[0], other[1])],
        [(other[0], tip[1])],
        [(mid_x, tip[1]), (mid_x, other[1])],
        [(tip[0], mid_y), (other[0], mid_y)],
    ]
    for step in (2, -2, 4, -4):
        y = mid_y + step * profile.grid_mm
        x = mid_x + step * profile.grid_mm
        paths.extend([[(tip[0], y), (other[0], y)], [(x, tip[1]), (x, other[1])]])
    for bends in paths:
        bends = [_point(x, y) for x, y in bends]
        if any(
            not (
                0 <= x <= sch_unit_to_mm(A4_SCH_WIDTH_UNITS)
                and 0 <= y <= sch_unit_to_mm(A4_SCH_HEIGHT_UNITS)
            )
            for x, y in bends
        ):
            continue
        if profile.avoid_a4_title_block and any(
            y <= sch_unit_to_mm(A4_SCH_HEIGHT_UNITS - A4_TITLE_BLOCK_FORBIDDEN[1]) for _, y in bends
        ):
            continue
        lines = [(a, b) for a, b in pairwise([tip, *bends, other]) if a != b]
        if any(_touch(a, b, c, d) for a, b in lines for c, d in obstacles):
            continue
        if any(_touch(a, b, c, d) for a, b in lines for n, c, d in segments if n != name):
            continue
        return lines
    return None


def _wire(
    design: CircuitDesign,
    profile: StyleProfile,
    geometry: dict[str, dict[str, Pin]],
    power: set[str],
    extents: dict[str, tuple[float, float]],
) -> None:
    segments: list[tuple[str, XY, XY]] = []
    labels: list[NetLabel] = []
    refs = {c.designator: c for c in design.components}
    terminals: dict[str, list[XY]] = defaultdict(list)
    right_aligned: set[XY] = set()
    obstacles = []
    for c in design.components:
        pins = geometry[c.designator].values()
        w, h = extents.get(c.designator, (7.62, 4.5))
        width = max([w] + [abs(p[0]) for p in pins])
        height = max([h] + [abs(p[1]) for p in pins])
        obstacles.append(
            (
                _point(c.sch_pos.x - width, c.sch_pos.y - height),
                _point(c.sch_pos.x + width, c.sch_pos.y + height),
            )
        )
    for net in design.nets:
        for ref, number in dict.fromkeys(net.nodes):
            c = refs[ref]
            x, y, dx, dy = geometry[ref][number]
            start = _point(c.sch_pos.x + x, c.sch_pos.y + y)
            length = (
                design.metadata.get("compact_stub_mm", profile.min_pin_stub_mm)
                if design.metadata.get("compact_stubs")
                else _stub_length(net.net_name, profile)
            )
            end = _point(start[0] + dx * length, start[1] + dy * length)
            if dx > 0:
                right_aligned.add(end)
            if any(n != net.net_name and _touch(start, end, a, b) for n, a, b in segments):
                raise ValueError(f"{ref}.{number}: pin stub touches another net")
            segments.append((net.net_name, start, end))
            terminals[net.net_name].append(end)

    def label(name: str, xy: XY) -> None:
        labels.append(
            NetLabel(net_name=name, pos=Point2D(x=xy[0], y=xy[1]), align_right=xy in right_aligned)
        )

    for name, tips in terminals.items():
        if profile.wiring_style == "net_label_modular" or name in power:
            for tip in tips:
                label(name, tip)
            continue
        # Connect short branches to the nearest reachable terminal; label each separate island.
        islands: list[list[XY]] = []
        for tip in tips:
            choices = sorted(
                (math.dist(tip, p), p, i) for i, group in enumerate(islands) for p in group
            )
            for distance, other, i in choices:
                reach = max(profile.component_pitch_x_mm, profile.component_pitch_y_mm)
                if distance > reach * (2 if profile.wiring_style == "hybrid" else 4):
                    break
                link = _direct_link(tip, other, name, profile, obstacles, segments)
                if link is not None:
                    segments.extend((name, a, b) for a, b in link)
                    islands[i].append(tip)
                    break
            if not any(tip in group for group in islands):
                islands.append([tip])
        if len(islands) > 1 or len(tips) == 1:
            for group in islands:
                label(name, group[0])
    design.wires = [
        WireSegment(net_name=n, start=Point2D(x=a[0], y=a[1]), end=Point2D(x=b[0], y=b[1]))
        for n, a, b in segments
    ]
    design.net_labels = labels


def verify_pin_connections(design: CircuitDesign) -> list[str]:
    """Trace the styled sheet from actual symbol hotspots, independent of PCB pad assignments."""
    geometry, _ = _pin_layout(design)
    expected = {node: n.net_name for n in design.nets for node in n.nodes}
    errors = []
    occupied: dict[XY, Node] = {}
    segments = [
        (w.net_name, _point(w.start.x, w.start.y), _point(w.end.x, w.end.y)) for w in design.wires
    ]
    for c in design.components:
        for number, (x, y, _, _) in geometry[c.designator].items():
            tip = _point(c.sch_pos.x + x, c.sch_pos.y + y)
            if tip in occupied:
                errors.append(f"{c.designator}.{number}: pin coincides with {occupied[tip]}")
            occupied[tip] = (c.designator, number)
            found = {n for n, a, b in segments if _touch(tip, tip, a, b)}
            net = expected.get((c.designator, number))
            if found != ({net} if net is not None else set()):
                errors.append(
                    f"{c.designator}.{number}: expected {net}, sheet touches {sorted(found)}"
                )
    visible: dict[str, set[XY]] = defaultdict(set)
    for label in design.net_labels:
        xy = _point(label.pos.x, label.pos.y)
        touched = [(n, a) for n, a, b in segments if _touch(xy, xy, a, b)]
        if {n for n, _ in touched} != {label.net_name}:
            errors.append(f"{label.net_name}: misplaced network label at {xy}")
        else:
            # Native wire labels often sit halfway along their segment.
            visible[label.net_name].update(a for _, a in touched)
    # A net may have multiple disjoint wire groups only when every group is named.
    by_net: dict[str, dict[XY, set[XY]]] = defaultdict(lambda: defaultdict(set))
    for n, a, b in segments:
        by_net[n][a].add(b)
        by_net[n][b].add(a)
    for name, graph in by_net.items():
        remaining = set(graph)
        while remaining:
            pending = [next(iter(remaining))]
            island = set()
            while pending:
                node = pending.pop()
                if node not in island:
                    island.add(node)
                    pending.extend(graph[node] - island)
            remaining -= island
            if len(island) < len(graph) and not island.intersection(visible[name]):
                errors.append(f"{name}: disconnected wire group has no network label")
    return errors


class SchematicRestyler:
    @staticmethod
    def apply(
        design: CircuitDesign, profile: StyleProfile, *, preserve_net_names: bool | None = None
    ) -> RestyleResult:
        issues = design.validate_integrity()
        source = getattr(design, "_eprj3_source", None)
        if source:
            issues.extend(source.errors)
        if issues:
            raise ValueError("Invalid input: " + "; ".join(issues))
        copy = design.model_copy(deep=True)
        external = bool(source and source.sheet_path)
        warnings = []
        mapping, power = _mapping(
            copy,
            profile,
            preserve=external if preserve_net_names is None else preserve_net_names,
            warnings=warnings if external else None,
        )
        previous = getattr(design, "_eprj3_net_renames", {})
        if source and source.baseline:
            copy._eprj3_net_renames = {
                n.net_name: mapping.get(name, name)
                for n in source.baseline.nets
                if (name := previous.get(n.net_name, n.net_name))
            }
        reference = draw_reference(copy, profile) if not mapping else None
        prepare_symbols(copy)
        for n in copy.nets:
            n.net_name = mapping.get(n.net_name, n.net_name)
        for rail in copy.power_rails:
            rail.net_name = mapping.get(rail.net_name, rail.net_name)
        if "intentional_inverted_rails" in copy.metadata:
            copy.metadata["intentional_inverted_rails"] = [
                mapping.get(n, n) for n in copy.metadata["intentional_inverted_rails"]
            ]
        bom = {}
        for c in copy.components:
            for pin in c.pins:
                if pin.net:
                    pin.net = mapping.get(pin.net, pin.net)
            if is_passive(c) and not c.lcsc_part:
                package = profile.preferred_passive_package
                bom[c.designator] = {
                    "package": package,
                    "lcsc_part": profile.preferred_lcsc_parts.get(f"{c.value}:{package}"),
                }
        if not reference:
            reference = draw_mcu(copy, profile)
        geometry, extents = _pin_layout(copy)
        if reference:
            boxes, notes = reference
        else:
            boxes = _place(copy, profile, geometry, extents)
            _wire(
                copy,
                _effective_profile(profile, copy.metadata["schematic_spacing_factor"]),
                geometry,
                power,
                extents,
            )
            notes = {}
        if errors := verify_pin_connections(copy):
            raise ValueError("; ".join(errors))
        left, top, right, bottom = A4_TITLE_BLOCK_FORBIDDEN
        forbidden = BBox(
            min_x=sch_unit_to_mm(left),
            max_x=sch_unit_to_mm(right),
            min_y=sch_unit_to_mm(A4_SCH_HEIGHT_UNITS - bottom),
            max_y=sch_unit_to_mm(A4_SCH_HEIGHT_UNITS - top),
        )
        intrusions = [m for m, b in boxes.items() if b.intersects(forbidden)]
        for w in copy.wires:
            if _touch(
                (w.start.x, w.start.y),
                (w.end.x, w.end.y),
                (forbidden.min_x, forbidden.min_y),
                (forbidden.max_x, forbidden.max_y),
            ):
                intrusions.append(w.net_name)
        if profile.avoid_a4_title_block and intrusions:
            raise ValueError(f"Title block intrusion: {intrusions}")
        report = verify_netlist_equivalence(design, copy, mapping)
        if not report.is_equivalent:
            raise ValueError("; ".join(report.diff_errors))
        if profile.add_module_notes and not reference:
            for module in boxes:
                components = [c for c in copy.components if c.module == module]
                notes[module] = ", ".join(dict.fromkeys(c.role for c in components))
                if profile.profile_name == "teaching_standard":
                    rails = sorted({p.net for c in components for p in c.pins if p.net in power})
                    if rails:
                        notes[module] += " · " + " / ".join(rails)
        metadata: dict[str, Any] = {
            "style_profile": profile.model_dump(),
            "module_notes": notes,
            "module_boxes": {name: b.model_dump() for name, b in boxes.items()}
            if profile.use_module_boxes
            else {},
            "bom_recommendations": bom,
            "sch_pin_layout": {
                r: {n: list(p) for n, p in pins.items()} for r, pins in geometry.items()
            },
        }
        copy.metadata.update(metadata)
        return RestyleResult(
            design=copy,
            profile=profile,
            net_rename_map=mapping,
            equivalence=report,
            module_boxes=boxes if profile.use_module_boxes else {},
            title_block_intrusions=intrusions,
            warnings=warnings,
        )


def layout_project_copy(
    source_path,
    output_dir,
    template="modular_netlabel",
    *,
    preserve_net_names=True,
    bridge=None,
    stages=None,
):
    """Publish only a verified fresh copy. Preserve the source directory, even on failure."""
    profile = get_profile(template)
    profile.avoid_a4_title_block = True
    stages = {} if stages is None else stages
    original = Eprj3IO.read_schematic(source_path)
    stages["read"] = True
    root = original._eprj3_source.root
    out = Path(output_dir).resolve()
    target = out / original.project_name
    if out.is_relative_to(root) or root.is_relative_to(target.resolve()):
        raise ValueError("Choose an output directory separate from the source project")
    if target.exists():
        target = out / uuid4().hex[:12] / original.project_name
    if bridge is None:
        if os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1":
            bridge = LcedaCliBridge(dry_run=True)
        elif exe := discover_lceda_executable():
            bridge = LcedaCliBridge(exe, dry_run=False)
    if not original.components:
        raise ValueError("单页原理图无可重排器件，无法进行逐脚复核")
    if original._eprj3_source.anonymous:
        out.mkdir(parents=True, exist_ok=True)
        bind_automatic_names(original, bridge, out)
    result = SchematicRestyler.apply(original, profile, preserve_net_names=preserve_net_names)
    stages["layout"] = True
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as temp:
        project = Eprj3IO.write(result.design, Path(temp))
        stages["write"] = True
        written = Eprj3IO.read_schematic(project)
        errors = verify_netlist_equivalence(original, written, result.net_rename_map).diff_errors
        errors.extend(verify_pin_connections(written))
        if errors:
            raise ValueError("; ".join(errors))
        stages["readback"] = True
        validation = None
        if bridge and not bridge.dry_run:
            path = next(project.rglob("*.esch2"))
            validation = bridge.validate_file_official(path)
            stages["format_errors"] = validation.format_summary.get("error")
            if not validation.ok:
                stages["format_problems"] = [
                    item for item in validation.format_problems if item.get("severity") == "error"
                ]
        audit: NetlistAuditReport = verify_restyle_independent(
            root, project, bridge, net_rename_map=result.net_rename_map
        )
        stages["audit"] = audit.model_dump()
        if not audit.passed:
            raise ValueError(f"Independent audit failed: {audit.model_dump_json()}")
        if validation is not None and not validation.ok:
            problems = stages["format_problems"] or validation.stderr or validation.stdout
            raise ValueError(f"format validate: {str(problems)[:1200]}")
        for name, d in (("before", original), ("after", result.design)):
            render_schematic_svg(d, Path(temp) / f"sch_{name}.svg")
        target.parent.mkdir(parents=True, exist_ok=True)
        project.rename(target)
        for name in ("sch_before.svg", "sch_after.svg"):
            (Path(temp) / name).replace(out / name)
    return {
        "project_path": str(next(target.glob("*.eprj3"))),
        "before_svg": str(out / "sch_before.svg"),
        "after_svg": str(out / "sch_after.svg"),
        "audit": audit.model_dump(),
        "pcb_hash_unchanged": audit.pcb_hash_unchanged,
        "warnings": result.warnings,
        "title_block_intrusions": result.title_block_intrusions,
        "net_rename_map": result.net_rename_map,
        "profile": profile.model_dump(),
    }
