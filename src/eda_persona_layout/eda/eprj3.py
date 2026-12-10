"""Folder projects with one sheet and one PCB, the extent of CircuitDesign."""

from __future__ import annotations

import json
import os
from collections import defaultdict
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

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
    pcb_mil_to_mm,
    sch_unit_to_mm,
)
from .eprj3_stream import (
    DocumentBlock,
    Eprj3FormatError,
    StreamRecord,
    compact,
    parse_document_blocks,
    serialize_document_blocks,
)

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


def _new_id() -> str:
    return uuid4().hex[:16]


def _document(kind: str) -> DocumentBlock:
    uid = _new_id()
    return DocumentBlock(
        kind,
        uid,
        [
            StreamRecord(
                {"type": "DOCHEAD", "ticket": 1},
                {"docType": kind, "uuid": uid, "editVersion": "4.1.93"},
            )
        ],
    )


class _Editor:
    def __init__(self, block: DocumentBlock) -> None:
        self.block = block
        self.ticket = max(int(r.header.get("ticket", 0)) for r in block.records)

    def add(self, kind: str, body: Body, uid: str | None = None) -> str:
        self.ticket += 1
        uid = uid or _new_id()
        header = {"type": kind, "ticket": self.ticket, "id": uid}
        self.block.records.append(StreamRecord(header, body))
        return uid

    def remove(self, predicate: Callable[[str, str, Body], bool]) -> None:
        self.block.records[:] = [
            r
            for r in self.block.records
            if r.body is None
            or not predicate(r.header["type"], str(r.header.get("id", "")), r.body)
        ]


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
    source = _Project(index, {})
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
        if not ref and attrs.get("Global Net Name"):
            ports[uid] = body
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
                    rotation=api_angle_to_file_angle(attr.get("rotation") or 0),
                )
            )
    wires = []
    for _, body in block.active("LINE"):
        group = body.get("lineGroup")
        if group is None:
            continue
        if group not in groups:
            source.errors.append(f"LINE references missing WIRE {group}")
        wires.append(
            WireSegment(
                net_name=names.get(group, ""),
                start=_point(body, sch_unit_to_mm, "startX", "startY"),
                end=_point(body, sch_unit_to_mm, "endX", "endY"),
            )
        )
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
    refs: dict[str, str] = {}
    components = []
    for uid, body, attrs in _parts(pcb):
        ref = attrs.get("Designator")
        if not ref:
            source.errors.append(f"PCB component {uid} missing Designator")
            ref = uid
        refs[uid] = ref
        placed = sch.get(ref)
        if placed is None:
            source.errors.append(f"PCB designator {ref} missing from schematic")
        if "WidthMm" not in attrs or "HeightMm" not in attrs:
            source.warnings.append(f"{ref}: missing footprint dimensions, using 1 mm fallback")
        data = attrs.get(EXT, {})
        components.append(
            ComponentSpec(
                **data,
                designator=ref,
                name=attrs.get("DeviceName") or ref,
                package=attrs.get("Footprint") or "",
                value=attrs.get("Value") or "",
                lcsc_part=attrs.get("LCSC") or attrs.get("Supplier Part") or None,
                pcb_pos=_point(body, pcb_mil_to_mm),
                pcb_rotation=body.get("angle", 0),
                layer="bottom" if body.get("layerId") == 2 else "top",
                width_mm=attrs.get("WidthMm", 1),
                height_mm=attrs.get("HeightMm", 1),
                sch_pos=_point(placed, sch_unit_to_mm) if placed else Point2D(x=0, y=0),
                sch_rotation=api_angle_to_file_angle(placed.get("rotation") or 0) if placed else 0,
            )
        )
    for ref in sorted(sch.keys() - set(refs.values())):
        source.errors.append(f"Schematic designator {ref} missing from PCB")
    settings = source.index.get("metadata", {}).get(EXT, {})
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


def _write_wires(editor: _Editor, design: CircuitDesign, keep_ports: bool) -> None:
    groups: dict[str, str] = {}
    visible = {label.net_name for label in design.net_labels if not label.is_global}
    for wire in design.wires:
        if wire.net_name not in groups:
            groups[wire.net_name] = editor.add("WIRE", {"zIndex": 6})
        group = groups[wire.net_name]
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
    for label in design.net_labels:
        if label.is_global:
            if not keep_ports:
                pos = _xy(label.pos, mm_to_sch_unit)
                uid = editor.add(
                    "COMPONENT",
                    {
                        "partId": label.net_name,
                        **pos,
                        "attrs": {},
                        "rotation": api_angle_to_file_angle(label.rotation),
                        "isMirror": False,
                        "yAxisDirection": "up",
                    },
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
        if label.net_name not in groups:
            groups[label.net_name] = editor.add("WIRE", {"zIndex": 6})
        editor.add(
            "ATTR",
            {
                "key": "NET",
                "value": label.net_name,
                "valueVisible": True,
                "parentId": groups[label.net_name],
                **_xy(label.pos, mm_to_sch_unit),
                "rotation": api_angle_to_file_angle(label.rotation),
            },
        )
    for name in groups.keys() - visible:
        editor.add(
            "ATTR", {"key": "NET", "value": name, "parentId": groups[name], "valueVisible": False}
        )


def _update_components(
    editor: _Editor, design: CircuitDesign, old: CircuitDesign | None, pcb: bool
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
            if not before or before.pcb_pos != c.pcb_pos:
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
                "HeightMm": "height_mm",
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
            }
            extra = c.model_dump(include=extensions)
            if before is None or before.model_dump(include=extensions) != extra:
                native[EXT] = extra
            if native:
                body.setdefault("attrs", {}).update(native)
            for attr in attrs[uid]:
                if attr["key"] in native:
                    attr["value"] = native[attr["key"]]
        else:
            if before and c.sch_pos == before.sch_pos and c.sch_rotation == before.sch_rotation:
                continue
            pos = _xy(c.sch_pos, mm_to_sch_unit)
            dx, dy = pos["x"] - body.get("x", pos["x"]), pos["y"] - body.get("y", pos["y"])
            _coordinates(body, mm_to_sch_unit, x=c.sch_pos.x, y=c.sch_pos.y)
            body.update(rotation=api_angle_to_file_angle(c.sch_rotation), yAxisDirection="up")
            if not entry:
                body.update(partId=c.name, isMirror=False, attrs={})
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


def _encode(design: CircuitDesign, project: _Project) -> dict[Path, bytes]:
    old = project.baseline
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
    _update_components(sch, design, old, False)
    refs = _update_components(pcb, design, old, True)
    if old is None or old.board != design.board:
        outlines = [
            b
            for _, b in pcb.block.active("POLY")
            if b.get("layerId") == 11 and b.get("path", [])[:1] == ["R"]
        ]
        outline = outlines[0] if outlines else {"layerId": 11, "width": 10, "polyType": "NORMAL"}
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
        _write_wires(sch, design, keep_ports)
    if old is None or old.nets != design.nets:
        native_nets = dict(pcb.block.active("NET"))
        pads: dict[tuple[str, str], list[tuple[str, Body]]] = defaultdict(list)
        for uid, body in pcb.block.active("PAD_NET"):
            parts = _compound_id(uid)
            if len(parts) >= 3:
                pads[parts[1], str(parts[2])].append((uid, body))
        pcb.remove(lambda k, uid, b: k in ("NET", "PAD_NET"))
        for net in design.nets:
            net_id = compact(["NET", net.net_name])
            pcb.add("NET", native_nets.get(net_id, {"netType": None, "retLine": True}), net_id)
            for ref, pin in net.nodes:
                comp_id = refs.get(ref, ref)
                previous = pads.get((comp_id, pin))
                if previous:
                    uid, body = previous.pop(0)
                else:
                    uid = compact(["PAD_NET", comp_id, pin, f"pad-{pin}"])
                    body = {}
                pcb.add("PAD_NET", {**body, "padNet": net.net_name}, uid)
    files = dict(project.extras)
    for kind, rel in paths.items():
        files[rel] = serialize_document_blocks(project.docs[kind]).encode("utf-8")
    files[Path(f"{design.project_name}.eprj3")] = json.dumps(
        project.index, ensure_ascii=False, indent=2, allow_nan=False
    ).encode("utf-8")
    return files


def _publish(root: Path, files: dict[Path, bytes]) -> None:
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


class Eprj3IO:
    @staticmethod
    def write(design: CircuitDesign, output_parent_dir: Path) -> Path:
        root = Path(output_parent_dir) / _name(design.project_name)
        source = getattr(design, "_eprj3_source", None)
        project = deepcopy(source) if source else _fresh(design)
        _publish(root, _encode(design, project))
        return root

    @staticmethod
    def read(project_dir: Path) -> CircuitDesign:
        root = Path(project_dir).resolve()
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
