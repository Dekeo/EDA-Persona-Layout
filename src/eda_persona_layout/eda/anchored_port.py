"""Bounded USB power receptacles with four individually mapped, top-side tabs.

Guard the authored test footprint explicitly. A real supplier device, a shared
part number or merely having ten PAD records never unlocks this writer.
"""

import json
from collections import Counter
from math import isclose, isfinite

from ..core.units import mm_to_pcb_mil, pcb_mil_to_mm
from .board_shape import require_unique_records
from .eprj3 import _compound_id, _parts
from .library_synth import library_signature
from .package_geometry import package_pads

PACKAGE = "BF-SYNTH-6+4"
CONTACTS = {"A5": "CC1", "B5": "CC2", "A9": "VBUS", "B9": "VBUS", "A12": "GND", "B12": "GND"}
TABS = ("7", "8", "9", "10")
FUNCTIONS = {**CONTACTS, **dict.fromkeys(TABS, "SHIELD")}
_VENDOR_FIELDS = {
    "Supplier",
    "Supplier Part",
    "Supplier Footprint",
    "Manufacturer",
    "3D Model",
    "3D Model Title",
    "3D Model Transform",
    "LCSC",
    "LCSC Part Name",
}
_DEFAULT_PAD_SETTINGS = (
    "connectMode",
    "spokeSpace",
    "spokeWidth",
    "spokeAngle",
    "topSolderExpansion",
    "bottomSolderExpansion",
    "topPasteExpansion",
    "bottomPasteExpansion",
)


def _number(value):
    # False is not a measurement, even though False == 0 in Python.
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def _matches(value, expected):
    return _number(value) and isclose(value, expected, rel_tol=0, abs_tol=1e-7)


def check_project_links(source, ref):
    """Resolve the cross-file references skipped by standalone format checks.

    Only the single board / single sheet arrangement used by the 6+4 fixture
    can pass here. Do not impose this convention on general project readers.
    """

    def fail(where, reason):
        raise ValueError(f"{ref} 工程引用待核对 · {where} {reason}")

    index = source.index
    profile = index.get("profile")
    if not isinstance(profile, dict):
        fail("profile", "缺少工程索引")

    def only(table):
        rows = profile.get(table)
        if not isinstance(rows, dict) or len(rows) != 1:
            fail(table, "需要唯一的索引记录")
        uid, data = next(iter(rows.items()))
        if (
            not isinstance(uid, str)
            or not uid.strip()
            or not isinstance(data, dict)
            or data.get("uuid") != uid
        ):
            fail(table, "UUID 缺失或不一致")
        return uid, data

    board, _ = only("boards")
    cfg, sch = only("schematics")
    page, sheet = only("sheets")
    pcb, layout = only("pcbs")
    if len({board, cfg, page, pcb}) != 4:
        fail("profile", "板、原理图、页和 PCB 的 UUID 重复")
    if index.get("default_sheet") != page or sheet.get("schematic_uuid") != cfg:
        fail("SCH_PAGE", "默认页或上级原理图不一致")
    if sch.get("board") != board or layout.get("board") != board:
        fail("SCH / PCB", "应引用同一块板")
    for kind, uid, title, key, parent in (
        ("SCH", cfg, sch.get("name"), "board", board),
        ("SCH_PAGE", page, sheet.get("title"), "schematic", cfg),
        ("PCB", pcb, layout.get("title"), "board", board),
    ):
        docs = source.docs.get(kind)
        if (
            not docs
            or docs[-1].doc_type != kind
            or docs[-1].uuid != uid
            or any(
                block.doc_type in {"SCH", "SCH_PAGE", "PCB"} or block.uuid == uid
                for block in docs[:-1]
            )
        ):
            fail(kind, "DOCHEAD 缺失、重复或与工程索引不符")
        meta = list(docs[-1].active("META"))
        if len(meta) != 1 or meta[0][1].get(key) != parent:
            fail(kind, f"META.{key} 缺失、重复或指向错误")
        if not isinstance(title, str) or not title.strip() or meta[0][1].get("title") != title:
            fail(kind, "文档标题与工程索引不同")
        if kind == "SCH":
            continue
        canvases = list(docs[-1].active("CANVAS"))
        # A valid nonzero display origin must survive. Do not use it as
        # a translation of any saved primitive (TCanvas.originX/originY).
        if len(canvases) != 1 or not all(
            _number(canvases[0][1].get(k)) for k in ("originX", "originY")
        ):
            fail(kind, "画布缺失、重复或原点非数值")
        canvas = canvases[0][1]
        if kind == "PCB" and canvas.get("unit") != "mil":
            fail(kind, "画布单位未明确为 mil")
        if kind == "SCH_PAGE" and canvas.get("yAxisDirection") != "up":
            fail(kind, "原理图画布 Y 轴方向未能核实")


def _descriptor(raw, uid, title):
    if not isinstance(raw, str):
        return False
    try:
        fields = json.loads(raw, object_pairs_hook=lambda items: tuple(items))
    except (ValueError, RecursionError):
        return False
    expected = {"uuid": uid, "name": title, "source": ""}
    return isinstance(fields, tuple) and len(fields) == len(expected) and dict(fields) == expected


def _check_instance(block, ref, uid, body, attrs, owned, sheet_id):
    """Compare inline values and ATTR rows before the merged view can hide a conflict."""
    section = block.doc_type
    inline = body.get("attrs") or {}
    names = Counter(r.get("key") for r in owned)
    if any(count > 1 for count in names.values()) or any(
        key in inline and inline[key] != attrs[key] for key in names
    ):
        raise ValueError(f"{ref} {section} 的属性重复或内嵌值与 ATTR 矛盾")
    if any(attrs.get(k) for k in _VENDOR_FIELDS):
        raise ValueError(f"{ref} {section} 绑定供应商或 3D 模型")
    unique = attrs.get("Unique ID")
    if (
        not uid
        or not isinstance(unique, str)
        or not unique.strip()
        or sum(
            1
            for _, row, other in _parts(block)
            if other.get("Unique ID") == unique
            or (row.get("attrs") or {}).get("Unique ID") == unique
        )
        != 1
        or any(
            row.get("key") == "Unique ID"
            and row.get("value") == unique
            and row.get("parentId") != uid
            for _, row in block.active("ATTR")
        )
    ):
        raise ValueError(f"{ref} {section} 的 Unique ID 缺失或被其他器件复用")
    if not all(
        _number(body.get(k)) for k in ("x", "y", "angle" if section == "PCB" else "rotation")
    ):
        raise ValueError(f"{ref} {section} 的原点或角度缺失或非数值")
    if section == "PCB":
        # The authored fixture is single-sheet. Its Channel ID references
        # the sheet instance, independently from the component's Unique ID.
        channel = attrs.get("Channel ID")
        if (
            channel != "$1" + sheet_id
            or sum(a.get("Channel ID") == channel for _, _, a in _parts(block)) != 1
            or body.get("footprintPrimitives") is not True
            or type(body.get("layerId")) is not int
            or body["layerId"] != 1
        ):
            raise ValueError(f"{ref} PCB 通道、封装图元或安装面未能与合成夹具对应")
    elif body.get("isMirror") is not False or body.get("yAxisDirection") != "up":
        raise ValueError(f"{ref} 原理图镜像或坐标方向不受支持")


def _check_outline(fp, ref, part):
    canvas = list(fp.active("CANVAS"))
    if (
        len(canvas) != 1
        or canvas[0][1].get("unit") != "mil"
        or not all(_matches(canvas[0][1].get(k), 0) for k in ("originX", "originY"))
    ):
        raise ValueError(f"{ref} 封装原点或单位与核定的本体基准不一致")
    # Only the two rectangles and the polarity mark of our authored
    # test package are supported. Neither layer alone identifies a body.
    x, y = mm_to_pcb_mil(part.width_mm) / 2, mm_to_pcb_mil(part.footprint_depth_mm) / 2
    rectangle = [-x, -y, "L", x, -y, x, y, -x, y, -x, -y]
    marker = ["CIRCLE", -x, y + 4, 2, 1]
    expected = Counter([(48, False), (3, False), (3, True)])
    for pid, row in fp.active("POLY"):
        path = row.get("path")
        dot = bool(path and isinstance(path, list) and path[0] == "CIRCLE")
        shape = marker if dot else rectangle
        key = (row.get("layerId"), dot)
        if (
            type(key[0]) is not int
            or expected[key] < 1
            or row.get("polyType") != "NORMAL"
            or row.get("netName") != ""
            or not _matches(row.get("width"), 2)
            or not isinstance(path, list)
            or len(path) != len(shape)
            or any(
                a != b if isinstance(b, str) else not _matches(a, b)
                for a, b in zip(path, shape, strict=True)
            )
        ):
            raise ValueError(f"{ref} 封装 POLY {pid} 的本体轮廓、丝印或图层与核定外形不符")
        expected[key] -= 1
    if any(expected.values()):
        raise ValueError(f"{ref} 封装缺少核定的本体轮廓或丝印")


def _library(design, ref, identity):
    from .port_exchange import instance

    source = design._eprj3_source
    part = design.get_component(ref)
    sch = identity["SCH_PAGE"]
    if (
        part.package != PACKAGE
        or part.role != "connector"
        or part.layer != "top"
        or part.name != "USB-C / 6+4 (synthetic)"
        or design.metadata.get("sch_symbols", {}).get(ref) != "usb_shield"
    ):
        raise ValueError(f"{ref} 缺少可写的六触点加四固定脚合成封装")
    if part.lcsc_part or ref in source.index.get("metadata", {}).get("nativeParts", {}):
        raise ValueError(f"{ref} 原生供应商器件不能使用合成夹具授权")
    selected = {}
    for kind in ("SYMBOL", "FOOTPRINT", "DEVICE"):
        linked = []
        for page in ("SCH_PAGE", "PCB"):
            matches = [b for b in source.docs[page] if b.uuid == sch[kind.lower()]]
            if len(matches) != 1 or matches[0].doc_type != kind:
                raise ValueError(f"{ref} {page} 的 {kind} 关联未能唯一确定")
            block = matches[0]
            if block.records[0].body.get("client") != "eda-persona-layout":
                raise ValueError(f"{ref} {kind} 非本地生成的测试库")
            linked.append(block)
        if linked[0] != linked[1]:
            raise ValueError(f"{ref} 原理图与 PCB 嵌入的 {kind} 内容不一致")
        selected[kind] = linked[0]

    device = selected["DEVICE"]
    footprint = selected["FOOTPRINT"]
    symbol = selected["SYMBOL"]
    require_unique_records(footprint, {"ATTR", "PAD", "POLY"})
    require_unique_records(symbol, {"ATTR", "PART", "PIN"})
    for section in ("SCH_PAGE", "PCB"):
        require_unique_records(source.main(section), {"ATTR", "COMPONENT"})
    for block, title in ((device, part.name), (symbol, part.name), (footprint, PACKAGE)):
        meta = list(block.active("META"))
        if len(meta) != 1 or meta[0][1].get("title") != title or meta[0][1].get("source") != "":
            raise ValueError(f"{ref} 测试库 {block.doc_type} 名称或身份不符")
    meta = next(device.active("META"))[1]
    keys = meta.get("attributes", {})
    edge = design.dfm.min_copper_to_edge_mm
    fingerprint = library_signature(
        part, {p.number: p.name for p in part.pins}, "J?", "usb_shield", edge
    )
    if not (
        meta.get("metadata", {}).get("edaPersonaSignature") == fingerprint
        and meta["metadata"].get("edaPersonaPadInsetMm") == edge
        and keys.get("Designator") == "J?"
        and keys.get("Name") == part.name
        and keys.get("Footprint") == footprint.uuid
        and keys.get("Symbol") == symbol.uuid
        and _descriptor(keys.get("FootprintName"), footprint.uuid, PACKAGE)
        and _descriptor(keys.get("SymbolName"), symbol.uuid, part.name)
        and set(keys)
        == {"Name", "Designator", "Footprint", "Symbol", "FootprintName", "SymbolName"}
    ):
        raise ValueError(f"{ref} 嵌入 DEVICE 与符号、封装或供应商关联不符")
    sheet_id = instance(source.main("SCH_PAGE"), ref)[0]
    for section in ("SCH_PAGE", "PCB"):
        uid, body, attrs, owned = instance(source.main(section), ref)
        _check_instance(source.main(section), ref, uid, body, attrs, owned, sheet_id)
        if not _descriptor(attrs.get("DeviceName"), device.uuid, part.name):
            raise ValueError(f"{ref} {section} 的 DeviceName 关联不一致")
        if section == "PCB":
            pads = [pid for pid, _ in footprint.active("PAD")]
            expected = {uid + pid: {"pinClass": "", "differentialPairClass": ""} for pid in pads}
            if (
                body.get("pinSwap") is not False
                or body.get("pinSwapInfo") != expected
                or len(pads) != len(expected)
                or "" in pads
                or attrs.get("Symbol") not in (None, symbol.uuid)
            ):
                raise ValueError(f"{ref} PCB 符号、实体 ID 或换脚映射不受支持")
        elif (
            [pid for pid, _ in symbol.active("PART")] != [body.get("partId")]
            or any(attrs.get(k) != "[]" for k in ("Devices", "Symbols", "Footprints"))
            or any(attrs.get(k) != "null" for k in ("SymbolName", "FootprintName"))
        ):
            raise ValueError(f"{ref} 原理图分部或关联清单与合成符号不符")
    if any(
        rec.header["type"] not in {"DOCHEAD", "META", "CANVAS", "ATTR", "POLY", "PAD"}
        for rec in footprint.records
        if not rec.is_tombstone
    ):
        raise ValueError(f"{ref} 封装存在未核定的孔、槽或其他图元")
    _check_outline(footprint, ref, part)
    return footprint


def read_anchor_pads(design, ref, identity):
    from .port_exchange import _symbol_pins, instance

    source = design._eprj3_source
    check_project_links(source, ref)
    fp = _library(design, ref, identity)
    symbols = _symbol_pins(design, ref, identity["SCH_PAGE"]["symbol"])
    part = design.get_component(ref)
    pins = {p.number: p for p in part.pins}
    if (
        len(pins) != len(part.pins)
        or symbols != FUNCTIONS
        or {n: p.name for n, p in pins.items()} != symbols
    ):
        raise ValueError(f"{ref} 六触点和四个固定脚与嵌入符号不一致")
    net_map = {}
    for net in design.nets:
        for designator, no in net.nodes:
            if designator == ref:
                if no in net_map or not net.net_name:
                    raise ValueError(f"{ref}.{no} 重复或空网络")
                net_map[no] = net.net_name
    if (
        set(net_map) != set(symbols)
        or any(net_map[n] != pin.net for n, pin in pins.items())
        or net_map != FUNCTIONS
    ):
        raise ValueError(f"{ref} 屏蔽网络必须独立，符号与工程端点需匹配")
    pcb = source.main("PCB")
    uid = instance(pcb, ref)[0]
    bindings = []
    for key, body in pcb.active("PAD_NET"):
        fields = _compound_id(key)
        if len(fields) >= 2 and fields[1] == uid:
            if len(fields) != 4 or fields[0] != "PAD_NET":
                raise ValueError(f"{ref} PAD_NET 关联不完整")
            bindings.append((fields[2], fields[3], body.get("padNet")))
    result = []
    authored = package_pads(part)
    for pad_id, row in fp.active("PAD"):
        number = row.get("num")
        shape = row.get("defaultPad")
        if (
            not isinstance(number, str)
            or number not in FUNCTIONS
            or row.get("netName") != ""
            or row.get("padType") != "NORMAL"
            or "hole" not in row
            or row["hole"] is not None
            or type(row.get("layerId")) is not int
            or row["layerId"] != 1
            or row.get("plated") is not True
            or row.get("specialPad") != []
            or any(
                not _number(row.get(k)) or row[k] != 0
                for k in ("padAngle", "padOffsetX", "padOffsetY", "relativeAngle", "padLen")
            )
            or any(k not in row or row[k] is not None for k in _DEFAULT_PAD_SETTINGS)
            or row.get("locked") is not False
            or not isinstance(shape, dict)
            or shape.get("padType") != "RECT"
            or not _number(shape.get("radius"))
            or shape["radius"] != 0
        ):
            raise ValueError(f"{ref}.{number} 实际焊盘层、形状、角度、孔槽、阻焊或镀层不支持")
        geometry = (row.get("centerX"), row.get("centerY"), shape.get("width"), shape.get("height"))
        x, y, w, h, _ = authored[number]
        offset = pins[number].offset
        if (
            not all(
                _matches(a, mm_to_pcb_mil(b)) for a, b in zip(geometry, (x, y, w, h), strict=True)
            )
            or not offset
            or not _matches(offset.x, x)
            or not _matches(offset.y, y)
        ):
            raise ValueError(f"{ref}.{number} 的实体焊盘中心或尺寸与本地夹具或引脚偏移不符")
        result.append((number, pad_id, row))
    if Counter(no for no, _, _ in result) != Counter(FUNCTIONS.keys()):
        raise ValueError(f"{ref} 实体焊盘未完整对应六个触点和四个固定脚")
    required = [(no, pid, net_map[no]) for no, pid, _ in result]
    if Counter(bindings) != Counter(required):
        raise ValueError(f"{ref} PAD_NET 需按实体 ID、脚号和实际网络一一对应")
    return [
        {
            "pad_id": pid,
            "number": n,
            "net": net_map[n],
            "function": symbols[n],
            "role": "anchor" if n in TABS else "contact",
            "x": pcb_mil_to_mm(row["centerX"]),
            "y": pcb_mil_to_mm(row["centerY"]),
            "width": pcb_mil_to_mm(row["defaultPad"]["width"]),
            "height": pcb_mil_to_mm(row["defaultPad"]["height"]),
            "layer": row["layerId"],
            "shape": row["defaultPad"]["padType"],
            "hole": "none",
            "drill_mm": None,
            "rotation_deg": row["padAngle"],
            "plated": row["plated"],
        }
        for n, pid, row in result
    ]


def compare_anchors(design, ref, pattern, identity):
    """Match by pin and keep one comparison row per proposed or missing land."""
    problems = []
    if pattern.family != "power-6+4-smt" or pattern.name != PACKAGE:
        problems.append(f"{ref} 只有核定的 {PACKAGE} 可写，八焊盘仅供诊断")
    if pattern.shields is not None and Counter(pattern.shields) != Counter(TABS):
        problems.append(f"{ref} 固定脚编号与实际封装不一致")
    lands = read_anchor_pads(design, ref, identity)
    counts = Counter(p.number for p in pattern.pads)
    expected = {p["number"]: p for p in lands}
    checks = []
    proposed = [(p.number, p) for p in pattern.pads]
    proposed.extend((n, None) for n in sorted(expected.keys() - counts.keys()))
    labels = {
        "net": "实际网络",
        "function": "引脚功能",
        "role": "焊盘用途",
        "layer": "层",
        "shape": "形状",
        "rotation_deg": "旋转",
        "plated": "镀层标记",
        "drill_mm": "钻孔",
        "hole": "孔型",
        "x": "中心 X",
        "y": "中心 Y",
        "width": "宽",
        "height": "高",
        "count": "数量",
    }
    for n, pad in proposed:
        board = expected.get(n, {})
        raw = pad.model_dump() if pad else {}
        differences = []
        if counts[n] != 1 or not board:
            differences.append("count")
        if board and raw:
            for name in labels.keys() - {"count"}:
                actual = raw[name]
                if actual in (None, "", "?") and name != "drill_mm":
                    continue  # missing evidence is collected by inspect_record
                if name == "rotation_deg":
                    actual %= 360
                equal = (
                    isclose(board[name], actual, rel_tol=0, abs_tol=1e-5)
                    if name in ("x", "y", "width", "height")
                    else board[name] == actual
                )
                if not equal:
                    differences.append(name)
        for key in sorted(differences):
            a, b = (
                (int(bool(board)), counts[n]) if key == "count" else (board.get(key), raw.get(key))
            )
            unit = " mm" if key in ("x", "y", "width", "height", "drill_mm") else ""
            problems.append(f"{ref}.{n} 焊盘{labels[key]}冲突，原板 {a}{unit}，资料 {b}{unit}")
        checks.append(
            {
                "pin": n,
                "pad_id": board.get("pad_id"),
                "role": board.get("role"),
                "net": board.get("net"),
                "function": board.get("function"),
                "layer": board.get("layer"),
                "shape": board.get("shape"),
                "drill_mm": board.get("drill_mm"),
                "board_mm": {k: board[k] for k in ("x", "y", "width", "height")} if board else None,
                "board": board or None,
                "record": raw or None,
                "differences": sorted(differences),
            }
        )
    return checks, problems
