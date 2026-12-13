"""Folder projects with one sheet and one PCB, the extent of CircuitDesign."""

from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Any

from pydantic import BaseModel

from ..core.models import (
    BoardOutline,
    CircuitDesign,
    ComponentSpec,
    NetConnection,
    NetLabel,
    Point2D,
    WireSegment,
)
from ..core.units import (
    api_angle_to_file_angle,
    mm_to_pcb_mil,
    mm_to_sch_unit,
    oriented_offset,
    pcb_mil_to_mm,
    sch_unit_to_mm,
)
from .cli_bridge import require_closed_in_editors
from .eprj3_stream import (
    DocumentBlock,
    Eprj3FormatError,
    _document,
    _Editor,
    _new_id,
    compact,
    parse_document_blocks,
    serialize_document_blocks,
)
from .library_synth import embed_libraries, global_port
from .record_defaults import complete_record, mark_schematic_coordinates
from .sch_connectivity import global_name, resolve_part, trace_sheet

Body = dict[str, Any]
EXT = "edaPersonaLayout"


class ValidationReport(BaseModel):
    is_valid: bool
    errors: list[str]
    warnings: list[str]
    stats: dict[str, int]


def _name(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value.rstrip(" .") != value
        or PureWindowsPath(value).is_reserved()
        or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in value)
    ):
        raise Eprj3FormatError(f"Invalid project or document name: {value!r}")
    return value


def _coordinates(body: Body, convert: Callable[[float], float], **values: float) -> Body:
    """Retain only mm values that would lose precision on the return conversion."""
    inverse = pcb_mil_to_mm if convert is mm_to_pcb_mil else sch_unit_to_mm
    saved = body.get("metadata", {}).get("edaPersonaMm", {})
    for key, mm in values.items():
        body[key] = convert(mm)
        saved.pop(key, None)
        if inverse(body[key]) != mm:
            saved[key] = mm
    if saved:
        body.setdefault("metadata", {})["edaPersonaMm"] = saved
    return body


def _xy(p: Point2D, convert: Callable[[float], float]) -> Body:
    return _coordinates({}, convert, x=p.x, y=p.y)


def _point(body: Body, convert: Callable[[float], float], x: str = "x", y: str = "y") -> Point2D:
    encode = mm_to_pcb_mil if convert is pcb_mil_to_mm else mm_to_sch_unit
    saved = body.get("metadata", {}).get("edaPersonaMm", {})

    def value(key: str) -> float:
        native = float(body[key])
        if key in saved and encode(saved[key]) == native:
            return saved[key]
        return convert(native)

    return Point2D(x=value(x), y=value(y))


def _compound_id(uid: str) -> list[Any]:
    if uid.startswith("["):
        parts = json.loads(uid)
        if isinstance(parts, list):
            return parts
    return []


def _attributes(block: DocumentBlock) -> dict[str, Body]:
    result: dict[str, Body] = defaultdict(dict)
    for _, body in block.active("ATTR"):
        if "key" in body and "parentId" in body:
            result[body["parentId"]][body["key"]] = body.get("value")
    return result


def _parts(block: DocumentBlock) -> Iterator[tuple[str, Body, Body]]:
    attrs = _attributes(block)
    for uid, body in block.active("COMPONENT"):
        yield uid, body, {**(body.get("attrs") or {}), **attrs[uid]}


@dataclass
class _Project:
    index: Body
    docs: dict[str, list[DocumentBlock]]
    extras: dict[Path, bytes] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    baseline: CircuitDesign | None = None
    sheet_path: Path | None = None
    root: Path | None = None
    ports: set[str] = field(default_factory=set)
    anonymous: set[str] = field(default_factory=set)

    def main(self, kind: str) -> DocumentBlock:
        return self.docs[kind][-1]


def _entry(index: Body, category: str) -> tuple[str, Body]:
    entries = index["profile"][category]
    if not isinstance(entries, dict) or len(entries) != 1:
        raise Eprj3FormatError(f"Expected exactly one profile.{category} entry")
    uid, data = next(iter(entries.items()))
    if not isinstance(data, dict) or data.get("uuid", uid) != uid:
        raise Eprj3FormatError(f"Invalid profile.{category} UUID")
    return uid, data


def _paths(schematic: str, sheet: str, pcb: str) -> dict[str, Path]:
    folder = Path("sch") / _name(schematic)
    return {
        "SCH": folder / f"{schematic}.ecfg",
        "SCH_PAGE": folder / f"{_name(sheet)}.esch2",
        "PCB": Path("pcb") / f"{_name(pcb)}.epcb2",
    }


def _load(root: Path) -> tuple[_Project, tuple[str, str, str]]:
    index = json.loads((root / f"{root.name}.eprj3").read_text(encoding="utf-8-sig"))
    if not isinstance(index, dict) or index.get("format") != "folder":
        raise Eprj3FormatError('Project index requires format="folder"')
    if index.get("name", root.name) != root.name:
        raise Eprj3FormatError("Index name differs from project directory")
    cfg_id, cfg = _entry(index, "schematics")
    sheet_id, sheet = _entry(index, "sheets")
    pcb_id, pcb = _entry(index, "pcbs")
    if sheet.get("schematic_uuid", cfg_id) != cfg_id:
        raise Eprj3FormatError("Sheet references unknown schematic UUID")
    titles = (_name(cfg["name"]), _name(sheet["title"]), _name(pcb["title"]))
    source = _Project(index, {}, root=root)
    expected = {"SCH": cfg_id, "SCH_PAGE": sheet_id, "PCB": pcb_id}
    for kind, rel in _paths(*titles).items():
        try:
            blocks = parse_document_blocks((root / rel).read_bytes().decode("utf-8"))
            if blocks[-1].doc_type != kind or blocks[-1].uuid != expected[kind]:
                raise Eprj3FormatError(f"Expected final DOCHEAD {kind} with UUID {expected[kind]}")
            source.docs[kind] = blocks
        except (OSError, ValueError) as exc:
            raise Eprj3FormatError(f"{rel}: {exc}") from exc
    for pattern in ("panel/*.epan2", "sch/*/*.evar"):
        for path in root.glob(pattern):
            source.extras[path.relative_to(root)] = path.read_bytes()
    return source, titles


def _schematic(
    block: DocumentBlock, source: _Project
) -> tuple[dict[str, Body], list[WireSegment], list[NetLabel]]:
    components: dict[str, Body] = {}
    ports: dict[str, Body] = {}
    for uid, body, attrs in _parts(block):
        ref = attrs.get("Designator")
        if attrs.get("Global Net Name"):
            ports[uid] = body
            continue
        if not ref:  # Sheet frames and global net ports are schematic-only primitives.
            continue
        if ref in components:
            source.errors.append(f"Duplicate schematic designator: {ref}")
        components[ref] = body
    groups = dict(block.active("WIRE"))
    names: dict[str, str] = {}
    labels = []
    for _, attr in block.active("ATTR"):
        parent = attr.get("parentId")
        if attr.get("key") == "Global Net Name" and parent in ports:
            port = ports[parent]
            labels.append(
                NetLabel(
                    net_name=attr["value"],
                    pos=_point(port, sch_unit_to_mm),
                    rotation=api_angle_to_file_angle(port.get("rotation") or 0),
                    is_global=True,
                )
            )
            continue
        if attr.get("key") != "NET":
            continue
        if parent not in groups:
            source.errors.append(f"NET attribute references missing WIRE {parent}")
            continue
        net = str(attr.get("value") or "")
        names[parent] = net
        if attr.get("valueVisible") and attr.get("x") is not None and attr.get("y") is not None:
            labels.append(
                NetLabel(
                    net_name=net,
                    pos=_point(attr, sch_unit_to_mm),
                    align_right=attr.get("align") == "RIGHT_BOTTOM",
                    rotation=api_angle_to_file_angle(attr.get("rotation") or 0),
                )
            )
    # Native power flags can name a whole WIRE even when its NET attribute is empty.
    # Infer only from coincident endpoints, never from PCB assignments or nearby text.
    flags = defaultdict(set)
    for label in labels:
        if label.is_global:
            flags[label.pos.x, label.pos.y].add(label.net_name)
    implicit = defaultdict(set)
    unnamed = defaultdict(list)
    wires = []
    for _, body in block.active("LINE"):
        group = body.get("lineGroup")
        if group is None:
            continue
        if group not in groups:
            source.errors.append(f"LINE references missing WIRE {group}")
        wire = WireSegment(
            net_name=names.get(group, ""),
            start=_point(body, sch_unit_to_mm, "startX", "startY"),
            end=_point(body, sch_unit_to_mm, "endX", "endY"),
        )
        wires.append(wire)
        if flags and not wire.net_name:
            unnamed[group].append(wire)
            for point in (wire.start, wire.end):
                implicit[group].update(flags.get((point.x, point.y), ()))
    for group, candidates in implicit.items():
        if len(candidates) == 1:
            for wire in unnamed[group]:
                wire.net_name = next(iter(candidates))
        elif candidates:
            source.errors.append(f"Conflicting global net names on WIRE {group}")
    return components, wires, labels


def _board(block: DocumentBlock) -> BoardOutline:
    for _, poly in block.active("POLY"):
        path = poly.get("path", [])
        if poly.get("layerId") == 11 and len(path) >= 5 and path[0] == "R":
            # Native R is top-left, width, height, rotation, corner radius.
            x, top, w, h = [pcb_mil_to_mm(float(v)) for v in path[1:5]]
            if len(path) > 5 and path[5] % 360:
                raise Eprj3FormatError("Rotated board outline is unsupported")
            saved = poly.get("metadata", {}).get("edaPersonaBoardMm")
            if saved:
                original = BoardOutline.model_validate(saved)
                if _outline_path(original) == path:
                    return original
            return BoardOutline(width_mm=w, height_mm=h, origin=Point2D(x=x, y=top - h))
    raise Eprj3FormatError("Missing rectangular POLY board outline on layer 11")


def _read_nets(block: DocumentBlock, refs: dict[str, str], source: _Project) -> list[NetConnection]:
    nets: dict[str, list[tuple[str, str]]] = {}
    for uid, body in block.active("NET"):
        parts = _compound_id(uid)
        name = parts[1] if len(parts) >= 2 else body.get("netName", body.get("name", uid))
        if name:
            if name in nets:
                source.errors.append(f"Duplicate NET {name}")
            nets.setdefault(name, [])
    for uid, body in block.active("PAD_NET"):
        net = body["padNet"]
        if not net:
            continue
        parts = _compound_id(uid)
        if len(parts) < 3:
            raise Eprj3FormatError(f"Invalid PAD_NET id: {uid}")
        if net not in nets:
            source.errors.append(f"PAD_NET {uid} references undeclared NET {net}")
        if parts[1] not in refs:
            source.errors.append(f"PAD_NET {uid} references missing component ID {parts[1]}")
        ref = refs.get(parts[1], parts[1])
        nets.setdefault(net, []).append((ref, str(parts[2])))
    return [NetConnection(net_name=name, nodes=nodes) for name, nodes in nets.items()]


def _design(root: Path, source: _Project, titles: tuple[str, str, str]) -> CircuitDesign:
    sch, wires, labels = _schematic(source.main("SCH_PAGE"), source)
    pcb = source.main("PCB")
    canvases = list(pcb.active("CANVAS"))
    if not canvases:
        source.errors.append("PCB missing CANVAS")
    if any(b.get("unit", "mil") != "mil" for _, b in canvases):
        raise Eprj3FormatError("Unsupported PCB canvas unit")
    library = {
        b.uuid: next((body for _, body in b.active("META")), {})
        for blocks in source.docs.values()
        for b in blocks
        if b.doc_type in ("DEVICE", "FOOTPRINT")
    }
    sheet_attrs = {
        attrs.get("Designator"): attrs for _, _, attrs in _parts(source.main("SCH_PAGE"))
    }
    refs: dict[str, str] = {}
    components = []
    native_parts = source.index.get("metadata", {}).get("nativeParts", {})
    offsets = source.index.get("metadata", {}).get("nativeCenterOffsetsMil", {})
    for uid, body, attrs in _parts(pcb):
        ref = attrs.get("Designator")
        if not ref:
            source.errors.append(f"PCB component {uid} missing Designator")
            ref = uid
        refs[uid] = ref
        placed = sch.get(ref)
        if placed is None:
            source.errors.append(f"PCB designator {ref} missing from schematic")
        if ref in native_parts:
            c = ComponentSpec.model_validate(native_parts[ref])
            c.layer = "bottom" if body.get("layerId") == 2 else "top"
            c.pcb_rotation = body.get("angle", 0)
            dx, dy = oriented_offset(*offsets.get(ref, (0, 0)), c.pcb_rotation, c.layer)
            c.pcb_pos = Point2D(x=pcb_mil_to_mm(body["x"] + dx), y=pcb_mil_to_mm(body["y"] + dy))
            if placed:
                c.sch_pos = _point(placed, sch_unit_to_mm)
                c.sch_rotation = api_angle_to_file_angle(placed.get("rotation") or 0)
            components.append(c)
            continue
        if "WidthMm" not in attrs or "HeightMm" not in attrs:
            source.warnings.append(f"{ref}: missing footprint dimensions, using 1 mm fallback")
        data = attrs.get(EXT, {})
        if isinstance(data, str):
            data = json.loads(data)
        sch_attrs = sheet_attrs.get(ref, {})
        device_name = attrs.get("DeviceName") or sch_attrs.get("DeviceName") or ref
        device_id = sch_attrs.get("Device", "")
        if isinstance(device_name, str) and device_name.startswith("{"):
            descriptor = json.loads(device_name)
            device_id = descriptor.get("uuid", device_id)
            device_name = descriptor.get("name") or ref
        vendor = library.get(device_id, {}).get("attributes", {})
        package = attrs.get("Footprint") or vendor.get("Footprint") or ""
        package = library.get(package, {}).get("title", package)
        components.append(
            ComponentSpec(
                **data,
                designator=ref,
                name=device_name,
                package=package,
                value=attrs.get("Value") or sch_attrs.get("Value") or vendor.get("Value") or "",
                lcsc_part=attrs.get("LCSC")
                or attrs.get("Supplier Part")
                or vendor.get("Supplier Part")
                or None,
                pcb_pos=_point(body, pcb_mil_to_mm),
                pcb_rotation=body.get("angle", 0),
                layer="bottom" if body.get("layerId") == 2 else "top",
                width_mm=attrs.get("WidthMm", 1),
                footprint_depth_mm=attrs.get("HeightMm", 1),
                sch_pos=_point(placed, sch_unit_to_mm) if placed else Point2D(x=0, y=0),
                sch_rotation=api_angle_to_file_angle(placed.get("rotation") or 0) if placed else 0,
            )
        )
    for ref in sorted(sch.keys() - set(refs.values())):
        source.errors.append(f"Schematic designator {ref} missing from PCB")
    settings = source.index.get("metadata", {}).get(EXT, {})
    for _, pad in pcb.active("PAD"):
        hole = native_parts.get(pad.get("num"), {})
        if hole.get("role") == "mounting_hole" and pad.get("plated") is False:
            c = ComponentSpec.model_validate(hole)
            c.pcb_pos = _point(pad, pcb_mil_to_mm, "centerX", "centerY")
            components.append(c)
    return CircuitDesign(
        project_name=root.name,
        schematic_title=titles[0],
        sheet_title=titles[1],
        pcb_title=titles[2],
        board=_board(pcb),
        components=components,
        nets=_read_nets(pcb, refs, source),
        wires=wires,
        net_labels=labels,
        **settings,
    )


def _fresh(design: CircuitDesign) -> _Project:
    docs = {kind: [_document(kind)] for kind in ("SCH", "SCH_PAGE", "PCB")}
    cfg, sheet, pcb = (docs[k][-1].uuid for k in docs)
    board = _new_id()
    profile = {
        "boards": {board: {"uuid": board, "title": "Board1", "zIndex": 1}},
        "schematics": {cfg: {"uuid": cfg, "board": board, "name": design.schematic_title}},
        "sheets": {sheet: {"uuid": sheet, "schematic_uuid": cfg, "title": design.sheet_title}},
        "pcbs": {pcb: {"uuid": pcb, "title": design.pcb_title, "board": board}},
    }
    for kind, meta in (
        ("SCH", {"title": design.schematic_title, "board": board}),
        ("SCH_PAGE", {"title": design.sheet_title, "schematic": cfg}),
        ("PCB", {"title": design.pcb_title, "board": board}),
    ):
        _Editor(docs[kind][-1]).add("META", meta, "META")
    _Editor(docs["PCB"][-1]).add(
        "CANVAS",
        {"originX": 0, "originY": 0, "unit": "mil", "gridXSize": 5, "gridYSize": 5},
        "CANVAS",
    )
    _Editor(docs["SCH_PAGE"][-1]).add("CANVAS", {"originX": 0, "originY": 0}, "CANVAS")
    return _Project({"format": "folder", "profile": profile, "default_sheet": sheet}, docs)


def _outline_path(board: BoardOutline) -> list[str | float]:
    return [
        "R",
        mm_to_pcb_mil(board.origin.x),
        mm_to_pcb_mil(board.bbox().max_y),
        mm_to_pcb_mil(board.width_mm),
        mm_to_pcb_mil(board.height_mm),
        0,
        0,
    ]


def _write_wires(
    editor: _Editor, design: CircuitDesign, keep_ports: bool, docs: list[DocumentBlock]
) -> None:
    # A WIRE owns one connected set of LINEs. Separate stubs sharing a net
    # need distinct parents so every visible NET attribute stays on its own stub.
    roots: dict[tuple[str, float, float], tuple[str, float, float]] = {}

    def root(key: tuple[str, float, float]) -> tuple[str, float, float]:
        while key in roots and key != roots[key]:
            roots[key] = roots.get(roots[key], roots[key])
            key = roots[key]
        return key

    for wire in design.wires:
        a = root((wire.net_name, wire.start.x, wire.start.y))
        b = root((wire.net_name, wire.end.x, wire.end.y))
        if a != b:
            roots[b] = a
    groups: dict[tuple[str, float, float], str] = {}
    names: dict[str, str] = {}
    visible: set[str] = set()
    for wire in design.wires:
        key = root((wire.net_name, wire.start.x, wire.start.y))
        if key not in groups:
            groups[key] = editor.add("WIRE", {"zIndex": 6})
        group = groups[key]
        names[group] = wire.net_name
        editor.add(
            "LINE",
            _coordinates(
                {"lineGroup": group, "yAxisDirection": "up"},
                mm_to_sch_unit,
                startX=wire.start.x,
                startY=wire.start.y,
                endX=wire.end.x,
                endY=wire.end.y,
            ),
        )
    ports = {}
    for label in design.net_labels:
        if label.is_global:
            if not keep_ports:
                if label.net_name not in ports:
                    ports[label.net_name] = global_port(label.net_name, docs)
                part, symbol, device = ports[label.net_name]
                pos = _xy(label.pos, mm_to_sch_unit)
                uid = editor.add(
                    "COMPONENT",
                    {
                        "partId": part,
                        **pos,
                        "attrs": {},
                        "rotation": api_angle_to_file_angle(label.rotation),
                        "isMirror": False,
                        "yAxisDirection": "up",
                    },
                )
                for key, value in (("Symbol", symbol), ("Device", device)):
                    editor.add(
                        "ATTR", {"key": key, "value": value, "parentId": uid, "valueVisible": False}
                    )
                editor.add(
                    "ATTR",
                    {
                        "key": "Global Net Name",
                        "value": label.net_name,
                        "parentId": uid,
                        "valueVisible": True,
                        **pos,
                    },
                )
            continue
        key = root((label.net_name, label.pos.x, label.pos.y))
        if key not in groups:
            for w in design.wires:
                if w.net_name != label.net_name:
                    continue
                dx, dy = w.end.x - w.start.x, w.end.y - w.start.y
                px, py = label.pos.x - w.start.x, label.pos.y - w.start.y
                if (
                    abs(dx * py - dy * px) < 1e-8
                    and min(0, dx) <= px <= max(0, dx)
                    and min(0, dy) <= py <= max(0, dy)
                ):
                    key = root((w.net_name, w.start.x, w.start.y))
                    break
        if key not in groups:
            groups[key] = editor.add("WIRE", {"zIndex": 6})
        if groups[key] in visible:
            continue
        visible.add(groups[key])
        editor.add(
            "ATTR",
            {
                "key": "NET",
                "value": label.net_name,
                "valueVisible": True,
                "parentId": groups[key],
                "align": "RIGHT_BOTTOM" if label.align_right else "LEFT_BOTTOM",
                "fontSize": 12 if design.metadata.get("style_profile") else None,
                **_xy(label.pos, mm_to_sch_unit),
                "rotation": api_angle_to_file_angle(label.rotation),
            },
        )
    for group, name in names.items():
        if group in visible:
            continue
        editor.add("ATTR", {"key": "NET", "value": name, "parentId": group, "valueVisible": False})


def _update_components(
    editor: _Editor,
    design: CircuitDesign,
    old: CircuitDesign | None,
    pcb: bool,
    *,
    native_holes=(),
    offsets=None,
) -> dict[str, str]:
    # Keep native primitive IDs, library links, unrelated attributes and placement flags.
    existing = {
        a["Designator"]: (uid, body) for uid, body, a in _parts(editor.block) if a.get("Designator")
    }
    attrs: dict[str, list[Body]] = defaultdict(list)
    for _, attr in editor.block.active("ATTR"):
        attrs[attr.get("parentId", "")].append(attr)
    previous = {c.designator: c for c in old.components} if old else {}
    refs: dict[str, str] = {}
    for c in design.components:
        ref = c.designator
        if ref in native_holes:
            continue
        entry = existing.get(ref)
        before = previous.get(ref)
        if entry:
            uid, body = entry
        else:
            body = {}
            uid = editor.add("COMPONENT", body)
        refs[ref] = uid
        if before == c:
            continue
        if pcb:
            if not entry:
                editor.add("ATTR", {"parentId": uid, "key": "Designator", "value": ref})
            if offsets and ref in offsets:
                dx, dy = oriented_offset(*offsets[ref], c.pcb_rotation, c.layer)
                body.update(x=mm_to_pcb_mil(c.pcb_pos.x) - dx, y=mm_to_pcb_mil(c.pcb_pos.y) - dy)
            elif not before or before.pcb_pos != c.pcb_pos:
                _coordinates(body, mm_to_pcb_mil, x=c.pcb_pos.x, y=c.pcb_pos.y)
            if not before or c.pcb_rotation != before.pcb_rotation:
                body["angle"] = c.pcb_rotation
            if not before or c.layer != before.layer:
                body["layerId"] = 1 if c.layer == "top" else 2
            fields = {
                "Designator": "designator",
                "DeviceName": "name",
                "Footprint": "package",
                "LCSC": "lcsc_part",
                "WidthMm": "width_mm",
                "HeightMm": "footprint_depth_mm",
                "Value": "value",
            }
            native = {
                key: getattr(c, field)
                for key, field in fields.items()
                if before is None or getattr(before, field) != getattr(c, field)
            }
            extensions = {
                "role",
                "module",
                "pins",
                "rated_voltage",
                "polarity",
                "is_series_passive",
                "height_mm",
                "edge_preference",
                "is_user_facing",
                "keepout_radius_mm",
                "plug_clearance_mm",
            }
            extra = c.model_dump(include=extensions)
            if before is None or before.model_dump(include=extensions) != extra:
                native[EXT] = compact(extra)
            if "DeviceName" in native:
                native["DeviceName"] = compact({"name": c.name})
            if native:
                body.setdefault("attrs", {}).update(native)
            for attr in attrs[uid]:
                if attr["key"] in native:
                    attr["value"] = native[attr["key"]]
        else:
            if before and before.value != c.value:
                values = [a for a in attrs[uid] if a["key"] == "Value"]
                for attr in values:
                    attr["value"] = c.value
                if "Value" in (body.get("attrs") or {}):
                    body["attrs"]["Value"] = c.value
                elif not values:
                    editor.add(
                        "ATTR",
                        {"key": "Value", "parentId": uid, "value": c.value, "valueVisible": False},
                    )
            if before and c.sch_pos == before.sch_pos and c.sch_rotation == before.sch_rotation:
                continue
            pos = _xy(c.sch_pos, mm_to_sch_unit)
            dx, dy = pos["x"] - body.get("x", pos["x"]), pos["y"] - body.get("y", pos["y"])
            _coordinates(body, mm_to_sch_unit, x=c.sch_pos.x, y=c.sch_pos.y)
            body.update(rotation=api_angle_to_file_angle(c.sch_rotation), yAxisDirection="up")
            if not entry:
                body.update(
                    partId=c.name,
                    isMirror=False,
                    attrs={
                        "DeviceName": compact({"name": c.name}),
                        "Devices": "[]",
                        "Symbols": "[]",
                        "SymbolName": "null",
                        "Footprints": "[]",
                        "FootprintName": "null",
                    },
                )
                for key, value in (("Value", c.value), ("Supplier Part", c.lcsc_part)):
                    if value:
                        editor.add(
                            "ATTR",
                            {"key": key, "value": value, "parentId": uid, "valueVisible": False},
                        )
                editor.add(
                    "ATTR",
                    {
                        "key": "Designator",
                        "value": ref,
                        "valueVisible": True,
                        "parentId": uid,
                        **pos,
                    },
                )
            for attr in attrs[uid]:
                if attr.get("x") is not None and attr.get("y") is not None:
                    attr["x"] += dx
                    attr["y"] += dy
    removed = {uid for ref, (uid, _) in existing.items() if ref not in refs}
    if removed:
        editor.remove(lambda kind, uid, b: uid in removed or b.get("parentId") in removed)
    return refs


def schematic_library_geometry(
    design: CircuitDesign,
) -> tuple[dict[str, dict[str, tuple[float, float, int, int]]], dict[str, tuple[float, float]]]:
    """Local pin hotspots and outward unit vectors at zero component rotation."""
    source = getattr(design, "_eprj3_source", None)
    if source is None:
        return {}, {}
    symbols = {b.uuid: b for b in source.docs["SCH_PAGE"] if b.doc_type == "SYMBOL"}
    result = {}
    extents = {}
    for instance, body, attrs in _parts(source.main("SCH_PAGE")):
        ref = attrs.get("Designator")
        if not ref or instance in source.ports:
            continue
        symbol_id = attrs.get("Symbol")
        symbol = symbols.get(symbol_id)
        if symbol is None and symbol_id:
            raise Eprj3FormatError(f"{ref}: missing symbol {symbol_id}")
        if symbol is None:
            continue
        selected = resolve_part(symbol, body.get("partId", ""), ref)
        for part_id, part in symbol.active("PART"):
            if part_id == selected and len(part.get("BBOX", [])) == 4:
                left, bottom, right, top = part["BBOX"]
                extents[ref] = (
                    sch_unit_to_mm(max(abs(left), abs(right))),
                    sch_unit_to_mm(max(abs(top), abs(bottom))),
                )
        pins = {}
        attributes = _attributes(symbol)
        for uid, pin in symbol.active("PIN"):
            if (pin.get("partId") or selected) != selected:
                continue
            number = attributes[uid].get("Pin Number")
            if number is None:
                continue
            angle = (pin.get("rotation") or 0) % 360
            directions = {0: (-1, 0), 90: (0, -1), 180: (1, 0), 270: (0, 1)}
            if angle not in directions:
                raise Eprj3FormatError(f"{ref}.{number}: non-orthogonal symbol pin")
            dx, dy = directions[angle]
            mirror = -1 if body.get("isMirror") else 1
            pins[str(number)] = (
                mirror * sch_unit_to_mm(pin["x"]),
                sch_unit_to_mm(pin["y"]),
                mirror * dx,
                dy,
            )
        if not pins and any(symbol.active("PIN")):
            raise Eprj3FormatError(f"{ref}: no numbered pins in partId {selected}")
        result[ref] = pins
    return result, extents


def _style_sheet(design: CircuitDesign, sch: _Editor) -> None:
    profile = design.metadata.get("style_profile")
    if not profile:
        return
    sch.remove(
        lambda kind, uid, body: kind in ("RECT", "TEXT") and body.get("personaModule") is True
    )
    for name, box in design.metadata.get("module_boxes", {}).items():
        coords = [mm_to_sch_unit(box[key]) for key in ("min_x", "min_y", "max_x", "max_y")]
        x, y, right, top = coords
        sch.add(
            "RECT",
            {
                "dotX1": x,
                "dotY1": y,
                "dotX2": right,
                "dotY2": top,
                "strokeStyle": "SHORT_DASH",
                "strokeColor": "#628783",
                "personaModule": True,
                "yAxisDirection": "up",
            },
        )
        sch.add(
            "TEXT",
            {
                "x": x + 5,
                "y": top - 12,
                "value": name,
                "personaModule": True,
                "fontSize": 9,
                "yAxisDirection": "up",
            },
        )
        if note := design.metadata.get("module_notes", {}).get(name):
            sch.add(
                "TEXT",
                {
                    "x": x + 5,
                    "y": top - 23,
                    "value": note,
                    "personaModule": True,
                    "fontSize": 6,
                    "yAxisDirection": "up",
                },
            )
    refs = {c.designator: c for c in design.components}
    attrs = defaultdict(dict)
    for _, a in sch.block.active("ATTR"):
        attrs[a["parentId"]][a["key"]] = a
    for uid, body, data in list(_parts(sch.block)):
        ref = data.get("Designator")
        if ref not in refs:
            continue
        for key, value, show in (
            ("Designator", ref, profile["show_designator"]),
            ("Value", refs[ref].value, profile["show_value"]),
        ):
            if key in attrs[uid]:
                attrs[uid][key]["valueVisible"] = show
            elif value:
                sch.add(
                    "ATTR",
                    {
                        "key": key,
                        "value": value,
                        "parentId": uid,
                        "valueVisible": show,
                        "x": body["x"],
                        "y": body["y"] - 10,
                    },
                )


def _routing_records(routing: Body) -> Iterator[tuple[str, Body]]:
    """Translate an offline route to PCB records, independently of primitive IDs."""
    for track in routing.get("tracks", []):
        x1, y1 = map(mm_to_pcb_mil, track["start"])
        x2, y2 = map(mm_to_pcb_mil, track["end"])
        yield (
            "LINE",
            {
                "groupId": 0,
                "locked": False,
                "zIndex": -1,
                "layerId": track["layer"],
                "netName": track["net"],
                "startX": x1,
                "startY": y1,
                "endX": x2,
                "endY": y2,
                "width": mm_to_pcb_mil(track["width"]),
            },
        )
    for via in routing.get("vias", []):
        x, y = map(mm_to_pcb_mil, via["center"])
        yield (
            "VIA",
            {
                "groupId": 0,
                "locked": False,
                "netName": via["net"],
                "ruleName": "",
                "centerX": x,
                "centerY": y,
                "holeDiameter": mm_to_pcb_mil(via["drill"]),
                "viaDiameter": mm_to_pcb_mil(via["diameter"]),
                "viaType": "NORMAL",
                "topSolderExpansion": None,
                "bottomSolderExpansion": None,
            },
        )


def _is_routing(kind: str, uid: str, body: Body) -> bool:
    return kind == "VIA" or (kind == "LINE" and body.get("layerId") in (1, 2))


def _pcb_routing(block: DocumentBlock) -> Iterator[tuple[str, Body]]:
    for kind in ("LINE", "VIA"):
        for uid, body in block.active(kind):
            if _is_routing(kind, uid, body):
                yield kind, body


def _check_routing(block: DocumentBlock, routing: Body) -> None:
    # An editor may reorder records. Preserve multiplicity and all fields, including locks.
    def signature(records):
        return Counter((kind, json.dumps(body, sort_keys=True)) for kind, body in records)

    try:
        expected = signature(_routing_records(routing))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise Eprj3FormatError("工程索引中的离线布线记录无效") from exc
    if signature(_pcb_routing(block)) != expected:
        raise Eprj3FormatError("PCB 走线或过孔与离线布线记录不一致，请核对源工程和手工修改")


def _write_routing(pcb: _Editor, old: CircuitDesign | None, routing: Body | None) -> None:
    if routing is None:
        return
    if old is not None:
        previous = old.metadata.get("routing", {})
        if previous == routing:
            return
        if pcb.block.records[0].body.get("client") != "eda-persona-layout":
            raise Eprj3FormatError("无法替换外部工程的原生布线")
        _check_routing(pcb.block, previous)
        if list(_routing_records(previous)) == list(_routing_records(routing)):
            return
        pcb.remove(_is_routing)
    for kind, body in _routing_records(routing):
        pcb.add(kind, body)


def _encode(design: CircuitDesign, project: _Project) -> dict[Path, bytes]:
    old = project.baseline
    # Upgrade v0.1-authored main records only. Native library blocks are opaque.
    if EXT in project.index.get("metadata", {}):
        for blocks in project.docs.values():
            main = blocks[-1]
            if main.records[0].body.get("client") == "eda-persona-layout":
                for rec in main.records:
                    if rec.body is not None:
                        mark_schematic_coordinates(main.doc_type, rec.header["type"], rec.body)
            if "client" not in main.records[0].body:
                for rec in main.records:
                    if rec.body is not None:
                        complete_record(main.doc_type, rec.header["type"], rec.body)
                main.records[0].body["client"] = "eda-persona-layout"
    project.index["name"] = design.project_name
    project.index.setdefault("metadata", {})[EXT] = design.model_dump(
        include={"power_rails", "dfm", "metadata"}
    )
    paths = _paths(design.schematic_title, design.sheet_title, design.pcb_title)
    for kind, cat, key, title in (
        ("SCH", "schematics", "name", design.schematic_title),
        ("SCH_PAGE", "sheets", "title", design.sheet_title),
        ("PCB", "pcbs", "title", design.pcb_title),
    ):
        _entry(project.index, cat)[1][key] = title
        for _, meta in project.main(kind).active("META"):
            meta["title"] = title
    sch, pcb = _Editor(project.main("SCH_PAGE")), _Editor(project.main("PCB"))
    renames = {a: b for a, b in getattr(design, "_eprj3_net_renames", {}).items() if a != b}
    if old and renames:
        # A rename preserves native copper, rules, pad IDs, and unconnected pads.
        for rec in pcb.block.records:
            if rec.body is None:
                continue
            for field in ("netName", "padNet", "net", "positiveNet", "negativeNet"):
                value = rec.body.get(field)
                if isinstance(value, str) and value in renames:
                    rec.body[field] = renames[value]
            parts = _compound_id(str(rec.header.get("id", "")))
            keys = [parts] + [v for v in parts if isinstance(v, list)]
            for key in keys:
                if len(key) >= 2 and key[0] == "NET" and key[1] in renames:
                    key[1] = renames[key[1]]
                    rec.header["id"] = compact(parts)
        for n in old.nets:
            n.net_name = renames.get(n.net_name, n.net_name)
    generated = {
        b.uuid: m["metadata"]
        for b in project.docs["PCB"]
        if b.doc_type == "DEVICE"
        for _, m in b.active("META")
        if m.get("metadata", {}).get("edaPersonaSignature")
    }
    authored = {
        a["Designator"]: generated[a["Device"]]
        for _, _, a in _parts(pcb.block)
        if a.get("Designator") and a.get("Device") in generated
    }
    native = project.index.get("metadata", {}).get("nativeParts", {})
    native_holes = {r for r, spec in native.items() if spec["role"] == "mounting_hole"}
    offsets = project.index.get("metadata", {}).get("nativeCenterOffsetsMil", {})
    sch_refs = _update_components(sch, design, old, False, native_holes=native_holes)
    refs = _update_components(pcb, design, old, True, native_holes=native_holes, offsets=offsets)
    for _, pad in pcb.block.active("PAD"):
        ref = pad.get("num")
        if ref in native_holes and (c := design.get_component(ref)):
            _coordinates(pad, mm_to_pcb_mil, centerX=c.pcb_pos.x, centerY=c.pcb_pos.y)
    if native:
        project.index["metadata"]["nativeParts"] = {
            c.designator: c.model_dump() for c in design.components if c.designator in native
        }
    previous = {c.designator: c for c in old.components} if old else {}
    targets = refs.keys() - previous.keys()
    fields = {
        **dict.fromkeys(("name", "package", "role", "width_mm", "footprint_depth_mm"), True),
        "pins": {"__all__": {"number", "name"}},
    }
    # Only regenerate previously synthesized libraries when their geometry or identity changes.
    rerouted = (
        old is not None
        and "routing" in design.metadata
        and design.metadata["routing"] != old.metadata.get("routing")
    )
    for component in design.components:
        ref = component.designator
        if ref not in authored or ref not in previous:
            continue
        # Rebind legacy generated connectors on reroute. Keep the original
        # library blocks and leave existing value-only revisions untouched.
        new_inset = (
            rerouted
            and component.role == "connector"
            and authored[ref].get("edaPersonaPadInsetMm") != design.dfm.min_copper_to_edge_mm
        )
        if new_inset or component.model_dump(include=fields) != previous[ref].model_dump(
            include=fields
        ):
            targets.add(ref)
    # Upgrade legacy offline exports that predate embedded footprints. Preserve native libraries.
    legacy = (
        old is not None
        and not any(b.doc_type == "FOOTPRINT" for b in project.docs["PCB"])
        and pcb.block.records[0].body.get("client") == "eda-persona-layout"
    )
    if legacy:
        targets = set(refs)
    if targets or old is None:
        embed_libraries(
            design, project.docs, sch, pcb, sch_refs, refs, targets, old is None or legacy
        )
    if old is None or legacy or old.board != design.board:
        outlines = [
            b
            for _, b in pcb.block.active("POLY")
            if b.get("layerId") == 11 and b.get("path", [])[:1] == ["R"]
        ]
        outline = (
            outlines[0] if outlines else {"layerId": 11, "width": 10, "polyType": "BOARD_OUTLINE"}
        )
        if legacy:
            outline["polyType"] = "BOARD_OUTLINE"
        outline["path"] = _outline_path(design.board)
        outline.setdefault("metadata", {})["edaPersonaBoardMm"] = design.board.model_dump()
        if not outlines:
            pcb.add("POLY", outline)
    if old is None or old.wires != design.wires or old.net_labels != design.net_labels:
        groups = dict(sch.block.active("WIRE"))
        keep_ports = old is not None and (
            [p for p in old.net_labels if p.is_global]
            == [p for p in design.net_labels if p.is_global]
        )
        if not keep_ports:
            ports = {
                uid
                for uid, _, a in _parts(sch.block)
                if not a.get("Designator") and a.get("Global Net Name")
            }
            sch.remove(lambda k, uid, b: uid in ports or b.get("parentId") in ports)
        sch.remove(
            lambda k, uid, b: (
                k == "WIRE"
                or (k == "LINE" and b.get("lineGroup") in groups)
                or (k == "ATTR" and b.get("parentId") in groups and b.get("key") == "NET")
            )
        )
        _write_wires(sch, design, keep_ports, project.docs["SCH_PAGE"])
    # Value-only edits are already stamped by _update_components. Keep unrelated
    # style primitive IDs stable for placement and parameter-only revisions.
    style_fields = {
        "metadata": {"style_profile", "module_boxes", "module_notes", "sch_pin_layout"},
        "components": {"__all__": {"designator", "name", "sch_pos", "sch_rotation", "pins"}},
    }
    if design.metadata.get("style_profile") and (
        old is None
        or old.model_dump(include=style_fields) != design.model_dump(include=style_fields)
    ):
        _style_sheet(design, sch)
    if old is None or old.nets != design.nets or targets:
        native_nets = dict(pcb.block.active("NET"))
        pads: dict[tuple[str, str], list[tuple[str, Body]]] = defaultdict(list)
        for uid, body in pcb.block.active("PAD_NET"):
            parts = _compound_id(uid)
            if len(parts) >= 3:
                pads[parts[1], str(parts[2])].append((uid, body))
        pcb.remove(lambda k, uid, b: k in ("NET", "PAD_NET"))
        footprints = {
            b.uuid: {p["num"]: uid for uid, p in b.active("PAD")}
            for b in project.docs["PCB"]
            if b.doc_type == "FOOTPRINT"
        }
        pad_ids = {
            uid: footprints.get(attrs.get("Footprint"), {}) for uid, _, attrs in _parts(pcb.block)
        }
        pcb.add("NET", {"netType": None, "retLine": True}, compact(["NET", ""]))
        for net in design.nets:
            net_id = compact(["NET", net.net_name])
            pcb.add("NET", native_nets.get(net_id, {"netType": None, "retLine": True}), net_id)
        for net in design.nets:
            for ref, pin in net.nodes:
                comp_id = refs.get(ref, ref)
                previous = pads.get((comp_id, pin))
                if previous and ref not in targets:
                    uid, body = previous.pop(0)
                else:
                    uid = compact(["PAD_NET", comp_id, pin, pad_ids.get(comp_id, {}).get(pin, "")])
                    body = {}
                pcb.add("PAD_NET", {**body, "padNet": net.net_name}, uid)
    _write_routing(pcb, old, design.metadata.get("routing"))
    files = dict(project.extras)
    for kind, rel in paths.items():
        files[rel] = serialize_document_blocks(project.docs[kind]).encode("utf-8")
    files[Path(f"{design.project_name}.eprj3")] = json.dumps(
        project.index, ensure_ascii=False, indent=2, allow_nan=False
    ).encode("utf-8")
    return files


def publish_files(root: Path, files: dict[Path, bytes]) -> None:
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root.parent) as temp:
        stage, backup = Path(temp) / "new", Path(temp) / "previous"
        for rel, data in files.items():
            path = stage / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        if not root.exists():
            stage.rename(root)
            return
        saved, installed = [], []
        try:
            for rel in files:
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    if not path.is_file():
                        raise IsADirectoryError(path)
                    (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                    os.replace(path, backup / rel)
                    saved.append(rel)
                os.replace(stage / rel, path)
                installed.append(path)
        except OSError:
            for path in installed:
                path.unlink()
            for rel in saved:
                os.replace(backup / rel, root / rel)
            raise


def _sheet_design(root: Path) -> CircuitDesign:
    (index_path,) = root.glob("*.eprj3")
    index = json.loads(index_path.read_bytes())
    sheets = index["profile"]["sheets"]
    paths = list(root.glob("sch/*/*.esch2"))
    if len(sheets) != 1 or len(paths) != 1:
        raise Eprj3FormatError("当前仅支持单页原理图重排 (single SCH_PAGE)")
    path = paths[0]
    blocks = parse_document_blocks(path.read_bytes().decode("utf-8"))
    sheet = blocks[-1]
    if (
        sum(b.doc_type == "SCH_PAGE" for b in blocks) != 1
        or sheet.doc_type != "SCH_PAGE"
        or sheet.uuid not in sheets
    ):
        raise Eprj3FormatError("要求单页原理图且 SCH_PAGE UUID 与工程索引一致")
    source = _Project(index, {"SCH_PAGE": blocks}, sheet_path=path.relative_to(root), root=root)
    for file in root.rglob("*"):
        if file.is_file() and file.suffix.lower() in {
            ".eprj3",
            ".ecfg",
            ".epcb2",
            ".epan2",
            ".evar",
        }:
            if not file.resolve().is_relative_to(root):
                raise Eprj3FormatError("Project file outside source directory")
            source.extras[file.relative_to(root)] = file.read_bytes()
    library = {b.uuid: next((m for _, m in b.active("META")), {}) for b in blocks}
    ports = []
    mirrored = set()
    parts = []
    for uid, b, a in _parts(sheet):
        ref = a.get("Designator")
        symbol = library.get(a.get("Symbol"), {})
        if name := global_name(a, symbol.get("title")):
            source.ports.add(uid)
            ports.append((b, name))
            continue
        if not ref:
            continue
        if b.get("isMirror"):
            mirrored.add(ref)
        device = library.get(a.get("Device"), {})
        vendor = device.get("attributes", {})
        fp = a.get("Footprint") or vendor.get("Footprint") or ""
        package = library.get(fp, {}).get("title", fp)
        parts.append(
            ComponentSpec(
                designator=ref,
                name=device.get("title") or a.get("Name") or ref,
                package=package or "",
                value=a.get("Value") or vendor.get("Value") or "",
                lcsc_part=a.get("Supplier Part") or a.get("LCSC") or vendor.get("Supplier Part"),
                sch_pos=_point(b, sch_unit_to_mm),
                sch_rotation=api_angle_to_file_angle(b.get("rotation") or 0),
                pcb_pos=Point2D(x=0, y=0),
                width_mm=1,
                footprint_depth_mm=1,
            )
        )
    # CircuitDesign requires a positive board; this placeholder never enters PCB I/O.
    settings = index.get("metadata", {}).get(EXT, {})
    design = CircuitDesign(
        project_name=root.name,
        schematic_title=path.parent.name,
        sheet_title=path.stem,
        board=BoardOutline(width_mm=1, height_mm=1),
        components=parts,
        nets=[],
        metadata=settings.get("metadata", {}),
        power_rails=settings.get("power_rails", []),
    )
    design._eprj3_source = source
    geometry, _ = schematic_library_geometry(design)
    for c in parts:
        if c.designator not in geometry:
            raise Eprj3FormatError(f"{c.designator}: missing symbol")
    design.nets, design.wires, design.net_labels = trace_sheet(
        sheet, design.components, geometry, ports, source.anonymous, mirrored=mirrored
    )
    design.metadata["sheet_module_boxes"] = sum(
        b.get("personaModule") or "DASH" in str(b.get("strokeStyle"))
        for _, b in sheet.active("RECT")
    )
    design.metadata["sheet_notes"] = sum(
        1 for _, b in sheet.active("TEXT") if b.get("personaModule")
    )
    del design._eprj3_source
    source.baseline = design.model_copy(deep=True)
    design._eprj3_source = source
    return design


def _encode_sheet(design, project):
    editor = _Editor(project.main("SCH_PAGE"))
    groups = set(dict(editor.block.active("WIRE")))
    obsolete = groups | project.ports
    editor.remove(
        lambda k, uid, b: (
            uid in obsolete
            or k == "JUNCTION"
            or (k == "LINE" and b.get("lineGroup") in groups)
            or (
                k == "ATTR"
                and (b.get("parentId") in obsolete or b.get("key") in {"_NETLABEL_", "NET"})
            )
        )
    )
    _update_components(editor, design, project.baseline, False)
    _write_wires(editor, design, False, project.docs["SCH_PAGE"])
    _style_sheet(design, editor)
    files = dict(project.extras)
    files[project.sheet_path] = serialize_document_blocks(project.docs["SCH_PAGE"]).encode()
    return files


class Eprj3IO:
    @staticmethod
    def project_root(path: Path) -> Path:
        """Resolve a complete folder project or its matching <folder>.eprj3 index."""
        path = Path(path).resolve()
        if path.is_file():
            if path != path.parent / f"{path.parent.name}.eprj3":
                raise Eprj3FormatError("Specify a project directory or its matching .eprj3 index")
            return path.parent
        return path

    @staticmethod
    def verify_offline_routing(written: CircuitDesign, routing: Body | None = None) -> None:
        """Compare saved copper with the generated route, or with its saved index by default."""
        if routing is None:
            if not Eprj3IO.has_offline_routing(written):
                return
            routing = written._eprj3_source.baseline.metadata["routing"]
        _check_routing(written._eprj3_source.main("PCB"), routing)

    @staticmethod
    def has_pcb_routing(design: CircuitDesign) -> bool:
        return any(_pcb_routing(design._eprj3_source.main("PCB")))

    @staticmethod
    def has_offline_routing(design: CircuitDesign) -> bool:
        """Only the local writer's two-layer routes can be rebuilt from synthesized pads."""
        source = getattr(design, "_eprj3_source", None)
        return bool(
            source
            and source.baseline
            and not source.sheet_path
            and not source.index.get("metadata", {}).get("nativeParts")
            and "routing" in source.baseline.metadata
            and source.main("PCB").records[0].body.get("client") == "eda-persona-layout"
        )

    @staticmethod
    def prepare_generated_revision(design: CircuitDesign) -> None:
        """Keep embedded libraries when switching a generated board's assembly mode."""
        source = getattr(design, "_eprj3_source", None)
        if not source or source.sheet_path or not source.baseline:
            return
        meta = source.index.get("metadata", {})
        changed = source.baseline.metadata.get("include_enclosure", True) != design.metadata.get(
            "include_enclosure", True
        )
        if EXT not in meta or not (changed or meta.get("nativeParts")):
            return
        Eprj3IO.verify_offline_routing(design)
        # Standalone NPTH pads, hole annotations, pours and wire attributes belong
        # to the old layout. A fallback needs new offline symbols and matching pins.
        revision = _fresh(design)
        for kind, blocks in source.docs.items():
            revision.docs[kind][:0] = blocks[:-1]
        design._eprj3_source = revision
        for key in ("lcsc_resolution", "routing_pads", "routing"):
            design.metadata.pop(key, None)

    @staticmethod
    def read_schematic(project_dir: Path) -> CircuitDesign:
        root = Path(project_dir).resolve()
        if root.is_file() and root.suffix.lower() == ".eprj3":
            root = root.parent
        try:
            return _sheet_design(root)
        except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
            raise Eprj3FormatError(f"{root.name}: {exc}") from exc

    @staticmethod
    def create_empty(design: CircuitDesign, parent: Path) -> Path:
        """Seed a linked folder project for CLI open (which requires an existing index)."""
        root = parent / _name(design.project_name)
        if root.exists():
            raise ValueError(f"Expected a fresh native project directory: {root}")
        blank = design.model_copy(
            update={
                "components": [],
                "nets": [],
                "wires": [],
                "net_labels": [],
                "metadata": {},
                "power_rails": [],
            }
        )
        project = _fresh(blank)
        files = _encode(blank, project)
        pcb = project.main("PCB")
        _Editor(pcb).remove(lambda kind, uid, body: kind == "POLY" and body.get("layerId") == 11)
        files[_paths(design.schematic_title, design.sheet_title, design.pcb_title)["PCB"]] = (
            serialize_document_blocks(project.docs["PCB"]).encode("utf-8")
        )
        publish_files(root, files)
        return root / f"{root.name}.eprj3"

    @staticmethod
    def write(design: CircuitDesign, output_parent_dir: Path) -> Path:
        root = Path(output_parent_dir) / _name(design.project_name)
        source = getattr(design, "_eprj3_source", None)
        project = deepcopy(source) if source else _fresh(design)
        if project.sheet_path:
            if root.resolve().is_relative_to(project.root) or project.root.is_relative_to(
                root.resolve()
            ):
                raise ValueError("Choose a separate destination for the copy")
            if root.exists():
                raise ValueError(f"Destination already exists: {root}")
            publish_files(root, _encode_sheet(design, project))
        else:
            files = _encode(design, project)
            if any(root.glob("*.eprj3")):
                require_closed_in_editors(root)
            publish_files(root, files)
        return root

    @staticmethod
    def read(project_dir: Path) -> CircuitDesign:
        root = Eprj3IO.project_root(project_dir)
        try:
            source, titles = _load(root)
            design = _design(root, source, titles)
        except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
            raise Eprj3FormatError(f"{root.name}: {exc}") from exc
        source.baseline = design.model_copy(deep=True)
        # I/O provenance is outside the domain fields and never enters serialized metadata.
        design._eprj3_source = source
        return design

    @staticmethod
    def validate(project_dir: Path) -> ValidationReport:
        stats = {"componentCount": 0, "netCount": 0, "overlapCount": 0}
        errors: list[str] = []
        warnings: list[str] = []
        try:
            design = Eprj3IO.read(project_dir)
        except (OSError, Eprj3FormatError) as exc:
            errors.append(f"Structure: {exc}")
        else:
            source = design._eprj3_source
            errors.extend(f"Integrity: {e}" for e in source.errors + design.validate_integrity())
            try:
                Eprj3IO.verify_offline_routing(design)
            except Eprj3FormatError as exc:
                errors.append(f"Integrity: {exc}")
            warnings.extend(source.warnings)
            overlaps = design.find_pcb_overlaps()
            stats.update(
                componentCount=len(design.components),
                netCount=len(design.nets),
                overlapCount=len(overlaps),
            )
            for a, b in overlaps:
                errors.append(f"DFM: overlap between {a} and {b}")
            spacing = set(design.find_pcb_overlaps(design.dfm.min_component_clearance_mm))
            for a, b in sorted(spacing - set(overlaps)):
                errors.append(f"DFM: insufficient clearance between {a} and {b}")
            for c in design.components:
                margin = 0 if c.role == "connector" else design.dfm.min_component_to_edge_mm
                if not design.board.bbox().contains_box(c.pcb_bbox(), margin):
                    errors.append(f"DFM: {c.designator} violates board edge or margin")
        return ValidationReport(is_valid=not errors, errors=errors, warnings=warnings, stats=stats)
