"""Resolve the actual single-sheet, generated library links on both sides.

These checks are intentionally restricted to the generated-kit gate. Imported
projects can use library structures outside our one-device / one-symbol subset.
"""

import re
from collections import defaultdict
from dataclasses import dataclass

from .anchored_port import _check_outline, _descriptor, check_project_links
from .board_shape import require_unique_records
from .eprj3 import _attributes, _parts
from .library_synth import library_signature
from .teaching_footprints import teaching_footprint


@dataclass(frozen=True)
class GeneratedLink:
    ref: str
    sheet_id: str
    component_id: str
    symbol_id: str
    footprint_id: str
    device_id: str
    signature: str
    # Tuple entries are (native record ID, physical or logical number, label).
    pins: tuple[tuple[str, str, str], ...]
    pads: tuple[tuple[str, str], ...]


def _instances(main):
    require_unique_records(main, {"ATTR", "COMPONENT"})
    records = defaultdict(list)
    for _, attr in main.active("ATTR"):
        records[attr.get("parentId")].append(attr.get("key"))
    instances = {}
    ids = set()
    for uid, body, attrs in _parts(main):
        if not (ref := attrs.get("Designator")):
            continue
        unique = attrs.get("Unique ID")
        if ref in instances or not unique or unique in ids:
            raise ValueError(f"{ref} {main.doc_type} 器件位号或 Unique ID 缺失、重复")
        ids.add(unique)
        inline = body.get("attrs") or {}
        keys = records[uid]
        if len(keys) != len(set(keys)) or any(
            key in inline and inline[key] != attrs.get(key) for key in keys
        ):
            raise ValueError(f"{ref} {main.doc_type} 器件属性重复或与内嵌值冲突")
        instances[ref] = (uid, body, attrs)
    return instances


def _pin_table(symbol, ref, part_id):
    require_unique_records(symbol, {"ATTR", "PART", "PIN"})
    if [uid for uid, _ in symbol.active("PART")] != [part_id]:
        raise ValueError(f"{ref} 原理图符号分部不一致")
    keys = set()
    for _, row in symbol.active("ATTR"):
        key = row.get("parentId"), row.get("key")
        if key[1] in {"Pin Name", "Pin Number"} and key in keys:
            raise ValueError(f"{ref} 符号引脚 {key[0]} 的 {key[1]} 重复")
        keys.add(key)
    attrs = _attributes(symbol)
    pins = []
    for uid, row in symbol.active("PIN"):
        number, name = attrs[uid].get("Pin Number"), attrs[uid].get("Pin Name")
        if not number or not isinstance(name, str) or row.get("partId") != part_id:
            raise ValueError(f"{ref} 缺少明确的符号端子 {uid}")
        pins.append((uid, number, name))
    return tuple(pins)


def _active(block):
    # Tombstones have no geometry. A valid old entry can have the very same
    # ID as its replacement. The writer still preserves the original bytes.
    return [
        (r.header["type"], r.header.get("id"), r.body)
        for r in block.records
        if r.body is not None and not r.is_tombstone
    ]


def _library(ref, kind, uid, title, documents):
    first, second = (doc.get(uid) for doc in documents)
    if not first or not second or first.doc_type != kind or _active(first) != _active(second):
        raise ValueError(f"{ref} 原理图与 PCB 嵌入的 {kind} 缺失或不一致")
    meta = list(first.active("META"))
    if (
        len(meta) != 1
        or meta[0][1].get("title") != title
        or first.records[0].body.get("client") != "eda-persona-layout"
    ):
        raise ValueError(f"{ref} 本地生成库 {kind} 名称或来源不一致")
    return first, meta[0][1]


def _supplier_key(key):
    field = "".join(c for c in str(key).casefold() if c.isalnum())
    return field.startswith(
        ("manufacturer", "supplier", "lcsc", "3dmodel", "供应商", "制造商")
    ) or field in {
        "mpn",
        "mfr",
        "厂商型号",
        "厂家型号",
    }


def _supplier_identity(rows, libraries):
    return any(value and _supplier_key(key) for data in rows for key, value in data.items()) or any(
        row.get("value") and _supplier_key(row.get("key"))
        for block in libraries
        for _, row in block.active("ATTR")
    )


def generated_links(design):
    source = design._eprj3_source
    check_project_links(source, "生成板")
    pages = ("SCH_PAGE", "PCB")
    sheet, pcb = (_instances(source.main(section)) for section in pages)
    documents = []
    for section in pages:
        blocks = source.docs[section]
        doc = {b.uuid: b for b in blocks}
        if len(doc) != len(blocks):
            raise ValueError(f"{section} 嵌入库 UUID 重复")
        documents.append(doc)
    result = []
    for part in design.components:
        ref = part.designator
        if ref not in sheet or ref not in pcb:
            raise ValueError(f"{ref} 缺少原理图或 PCB 器件记录")
        sid, drawing, sch = sheet[ref]
        pid, instance, layout = pcb[ref]
        if any(
            not sch.get(key) or sch[key] != layout.get(key)
            for key in ("Unique ID", "Device", "Footprint")
        ):
            raise ValueError(f"{ref} 原理图与 PCB 的器件或封装引用不一致")
        symbol, sm = _library(ref, "SYMBOL", sch.get("Symbol"), part.name, documents)
        fp, fm = _library(ref, "FOOTPRINT", sch["Footprint"], part.package, documents)
        device, dm = _library(ref, "DEVICE", sch["Device"], part.name, documents)
        attrs = dm.get("attributes", {})
        if (
            attrs.get("Symbol") != symbol.uuid
            or attrs.get("Footprint") != fp.uuid
            or not _descriptor(attrs.get("FootprintName"), fp.uuid, part.package)
            or not _descriptor(attrs.get("SymbolName"), symbol.uuid, part.name)
            or not all(
                _descriptor(row.get("DeviceName"), device.uuid, part.name) for row in (sch, layout)
            )
        ):
            raise ValueError(f"{ref} DEVICE、SYMBOL 与 FOOTPRINT 引用不一致")
        pins = _pin_table(symbol, ref, drawing.get("partId"))
        names = {pin.number: pin.name for pin in part.pins}
        if len(pins) != len(names) or {num: name for _, num, name in pins} != names:
            raise ValueError(f"{ref} 符号脚号或功能名与逻辑表不一致")
        pads = tuple((uid, row["num"]) for uid, row in fp.active("PAD"))
        if (
            instance.get("pinSwap") is not False
            or instance.get("footprintPrimitives") is not True
            or instance.get("partitionId") is not None
            or instance.get("layerIdReplacements", {}) != {}
            or "angle" not in instance
            or instance.get("pinSwapInfo")
            != {pid + uid: {"pinClass": "", "differentialPairClass": ""} for uid, _ in pads}
        ):
            raise ValueError(f"{ref} PCB 换脚、分区、图层变换或封装图元与库记录不一致")
        signature = dm.get("metadata", {}).get("edaPersonaSignature")
        if teaching_footprint(part):
            _check_outline(fp, ref, part, marker_required=part.role != "mounting_hole")
            if _supplier_identity((attrs, sch, layout), (symbol, fp, device)) or any(
                meta.get("source") for meta in (sm, fm, dm)
            ):
                raise ValueError(f"{ref} 教学封装不能绑定供应商或真实模型")
            expected = library_signature(
                part, names, re.sub(r"\d+$", "", ref) + "?", None, design.dfm.min_copper_to_edge_mm
            )
            if signature != expected:
                raise ValueError(f"{ref} 教学 DEVICE 的定义摘要与版本不符")
        result.append(
            GeneratedLink(ref, sid, pid, symbol.uuid, fp.uuid, device.uuid, signature, pins, pads)
        )
    return tuple(result)
