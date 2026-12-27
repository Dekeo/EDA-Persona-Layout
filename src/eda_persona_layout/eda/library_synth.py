"""Embedded schematic and PCB library documents for locally authored designs."""

import hashlib
import re
from collections import defaultdict

from ..core.units import mm_to_pcb_mil
from .eprj3_stream import _document, _Editor, compact
from .package_geometry import header_length, package_pads
from .record_defaults import PAD_RULE_FIELDS
from .schematic_symbols import pin_text, symbol_drawing, symbol_pins
from .teaching_footprints import teaching_footprint, teaching_instances


def abstract_pins(numbers):
    """Schematic hotspots (mm) and outward vectors shared with the wire builder."""
    rows = (len(numbers) + 1) // 2
    pins = {}
    for i, number in enumerate(numbers):
        side = 1 if i % 2 else -1
        pins[number] = (side * 7.62, (rows - 1 - 2 * (i // 2)) * 2.54, side, 0)
    return pins


def _attr(editor, parent, key, value, **fields):
    return editor.add(
        "ATTR", {"parentId": parent, "key": key, "value": value, "valueVisible": False, **fields}
    )


def _symbol(title, names, prefix, frame=False, *, kind=None):
    block = _document("SYMBOL")
    ed = _Editor(block)
    ed.add(
        "META",
        {"title": title, "description": "", "tags": [], "docType": 20 if frame else 2},
        "META",
    )
    ed.add("CANVAS", {"originX": 0, "originY": 0, "yAxisDirection": "up"}, "CANVAS")
    pins = symbol_pins(kind, names) if kind else abstract_pins(names)
    height = max([15] + [round(abs(y) / 0.254) + 5 for _, y, _, _ in pins.values()])
    box = [0, 0, 1170, 825] if frame else [-20, -height, 20, height]
    if kind:
        (w, h), paths, lettering = symbol_drawing(kind)
        box = [-w, -h, w, h]
    part = ed.add("PART", {"title": title, "BBOX": box}, "pid8a0e77bacb214e")
    if kind:
        for path in paths:
            ed.add(
                "POLY",
                {
                    "partId": part,
                    "points": [{"x": x, "y": y} for x, y in path],
                    "locked": False,
                    "zIndex": 0,
                    "closed": False,
                    "startShape": None,
                    "endShape": None,
                    "strokeColor": "#A43430",
                    "strokeStyle": "SOLID",
                    "strokeWidth": 1.2,
                    "fillColor": None,
                    "fillStyle": "NONE",
                },
            )
        for x, y, value, size, align in lettering:
            ed.add(
                "TEXT",
                {
                    "partId": part,
                    "x": x,
                    "y": y,
                    "value": value,
                    "fontSize": size,
                    "align": align,
                    "color": "#343A49",
                },
            )
    for x, y, r, t in [box, [465, 5, 1165, 190]] if frame else [] if kind else [box]:
        ed.add(
            "RECT",
            {
                "partId": part,
                "dotX1": x,
                "dotY1": y,
                "dotX2": r,
                "dotY2": t,
                "strokeStyle": "SOLID",
                "fillStyle": "NONE",
                "yAxisDirection": "up",
            },
        )
    for number, (x, y, dx, dy) in pins.items():
        x, y = round(x / 0.254), round(y / 0.254)
        pin = ed.add(
            "PIN",
            {
                "partId": part,
                "x": x,
                "y": y,
                "length": 10,
                "rotation": {(-1, 0): 0, (1, 0): 180, (0, 1): 270, (0, -1): 90}[dx, dy],
                "locked": False,
                "zIndex": 1,
                "display": True,
                "pinShape": "NONE",
                "color": None,
                "yAxisDirection": "up",
            },
        )
        labels = pin_text(kind, number, names[number], x, y, dx, dy)
        for i, (key, value) in enumerate(
            (("Pin Name", names[number]), ("Pin Number", number), ("Pin Type", ""))
        ):
            fields = {}
            index = i - 1 if len(labels) == 1 else i
            if 0 <= index < len(labels):
                tx, ty, _, size, align = labels[index]
                fields = {
                    "x": tx,
                    "y": ty,
                    "fontSize": size,
                    "align": align,
                    "valueVisible": True,
                    "color": "#343A49",
                }
            _attr(ed, pin, key, value, partId=part, **fields)
    if not frame:
        _attr(ed, part, "Name", title, partId=part)
        _attr(ed, part, "Designator", prefix, partId=part)
    return block, part


def _descriptor(block, title):
    return compact({"uuid": block.uuid, "name": title, "source": ""})


def _device(title, symbol, fields):
    block = _document("DEVICE")
    attrs = dict(Name=title, Symbol=symbol.uuid, SymbolName=_descriptor(symbol, title), **fields)
    _Editor(block).add(
        "META",
        {"title": title, "description": "", "tags": [], "images": [], "attributes": attrs},
        "META",
    )
    return block


def _pad_geometry(c, numbers, edge_mm):
    if spec := teaching_footprint(c):
        spec.validate(c)
        for pad in spec.pads:
            yield pad.number, *map(mm_to_pcb_mil, (pad.x, pad.y, pad.width, pad.height, pad.drill))
        return
    geometry = package_pads(c)
    if geometry and geometry.keys() == set(numbers):
        for num, dimensions in geometry.items():
            yield num, *map(mm_to_pcb_mil, dimensions)
        if c.package == "TYPE-C-SMD_TYPE-C-6P_1":
            for x in (-4.32, 4.32):
                for y in (-0.8, 3.0):
                    yield "7", *map(mm_to_pcb_mil, (x, y, 1.1, 1.9, 0.6))
        return
    w, h = map(mm_to_pcb_mil, (c.width_mm, c.footprint_depth_mm))
    mounting = c.role == "mounting_hole"
    connector = c.role == "connector"
    # Edge connectors may sit flush on any side. Fit the entire pad, including
    # its half-width, inside the inset envelope in footprint coordinates.
    margin = mm_to_pcb_mil(edge_mm) if connector else 0
    usable_w, usable_h = w - 2 * margin, h - 2 * margin
    if connector and min(usable_w, usable_h) <= 0:
        raise ValueError(f"{c.designator} 的封装尺寸不足以满足板边铜间距")
    header = any(tag in c.package.upper() for tag in ("HEADER", "TH1", "THT", "DIP", "HDR"))
    nums = list(numbers) or (["1"] if mounting else [])
    rows = (len(nums) + 1) // 2
    for i, num in enumerate(nums):
        if mounting:
            x = y = 0
            diameter = re.search(r"(?:NPTH|PTH)[- ](\d+(?:\.\d+)?)", c.package, re.IGNORECASE)
            drill = mm_to_pcb_mil(float(diameter[1]) if diameter else 2.5 if "2.5" in c.name else 3)
            pw = ph = max(drill + 4, min(h, w))
        elif header:
            pitch = w / len(nums)
            if connector:
                pitch = min(pitch, usable_w / (len(nums) - 1 + 0.72))
            x, y = (i - (len(nums) - 1) / 2) * pitch, 0
            pw = ph = min(pitch * 0.72, h * 0.8, usable_h)
            drill = pw * 0.55
        else:
            left = i < rows
            count = rows if left else len(nums) - rows
            row = i if left else len(nums) - 1 - i
            pitch, pw, offset = h / count, w * 0.25, w * 0.40
            if connector:
                pitch = min(pitch, usable_h / (count - 1 + 0.65))
                pw = min(pw, usable_w * 0.40)
                offset = (usable_w - pw) / 2
            x = -offset if left else offset
            y = ((count - 1) / 2 - row) * pitch
            ph, drill = pitch * 0.65, 0
        yield num, x, y, pw, ph, drill


def offline_routing_pads(design, *, include_drills=False):
    """Keep the router's conservative boxes, or compare exact saved through-hole pads."""
    from ..core.units import oriented_offset, pcb_mil_to_mm
    from ..placement.autorouter import Pad

    teaching = teaching_instances(design)
    nets = defaultdict(dict)
    for net in design.nets:
        for ref, number in net.nodes:
            nets[ref][number] = net.net_name
    pads = []
    for c in design.components:
        if c.role == "mounting_hole":
            continue
        spec = teaching.get(c.designator)
        names = dict.fromkeys([p.number for p in c.pins] + list(nets[c.designator]))
        for num, x, y, w, h, drill in _pad_geometry(c, names, design.dfm.min_copper_to_edge_mm):
            dx, dy = oriented_offset(pcb_mil_to_mm(x), pcb_mil_to_mm(y), c.pcb_rotation, c.layer)
            bore = pcb_mil_to_mm(drill) if drill and include_drills else None
            pads.append(
                Pad.from_footprint(
                    c.designator,
                    num,
                    nets[c.designator].get(spec.pad(num).pin if spec else num),
                    (c.pcb_pos.x + dx, c.pcb_pos.y + dy),
                    pcb_mil_to_mm(w),
                    pcb_mil_to_mm(h),
                    (1, 2) if drill else (1 if c.layer == "top" else 2,),
                    c.pcb_rotation,
                    shape="ELLIPSE" if bore else "RECT",
                    drill_diameter=bore,
                )
            )
    return pads


def _footprint(c, numbers, prefix, edge_mm):
    block = _document("FOOTPRINT")
    ed = _Editor(block)
    spec = teaching_footprint(c)
    description = spec.description if spec else ""
    ed.add("META", {"title": c.package, "description": description, "tags": []}, "META")
    ed.add(
        "CANVAS",
        {"originX": 0, "originY": 0, "unit": "mil", "gridXSize": 5, "gridYSize": 5},
        "CANVAS",
    )
    mounting = c.role == "mounting_hole"
    w, h = map(mm_to_pcb_mil, (c.width_mm, c.footprint_depth_mm))
    for i, (num, x, y, pw, ph, drill) in enumerate(_pad_geometry(c, numbers, edge_mm)):
        slot = c.package == "TYPE-C-SMD_TYPE-C-6P_1" and num == "7"
        ed.add(
            "PAD",
            dict(
                groupId=0,
                netName="",
                layerId=12 if drill else 1,
                num=num,
                centerX=x,
                centerY=y,
                padAngle=0,
                hole={"holeType": "SLOT", "width": mm_to_pcb_mil(1.3), "height": drill}
                if slot
                else {"holeType": "ROUND", "width": drill, "height": drill}
                if drill
                else None,
                defaultPad={
                    "padType": "OVAL" if slot else "ELLIPSE" if drill else "RECT",
                    "width": pw,
                    "height": ph,
                    "radius": 0,
                },
                specialPad=[],
                padOffsetX=0,
                padOffsetY=0,
                relativeAngle=90 if slot else 0,
                plated=not mounting,
                padType="NORMAL",
                locked=False,
                zIndex=i + 1,
                padLen=0,
                **dict.fromkeys(PAD_RULE_FIELDS),
            ),
            f"e{i + 1}",
        )
    x, y = w / 2, h / 2
    for layer in (48, 3):
        ed.add(
            "POLY",
            {
                "layerId": layer,
                "width": 2,
                "path": [-x, -y, "L", x, -y, x, y, -x, y, -x, -y],
                "polyType": "NORMAL",
            },
        )
    if numbers and not mounting:
        marker = (-x, y + 4)
        if header_length(c):
            marker = (-x + 6, y - 6)
        elif c.role == "mcu" and package_pads(c):
            px, py, *_ = package_pads(c)["1"]
            marker = (
                (mm_to_pcb_mil(px), mm_to_pcb_mil(py + 1.2))
                if py < 0
                else (mm_to_pcb_mil(px + 1.2), mm_to_pcb_mil(py))
            )
        ed.add(
            "POLY",
            {"layerId": 3, "width": 2, "path": ["CIRCLE", *marker, 2, 1], "polyType": "NORMAL"},
        )
    _attr(ed, "", "Designator", prefix)
    _attr(ed, "", "Footprint", c.package)
    return block


def _frame(docs, sch, design):
    frame, part = _symbol("Drawing-Symbol_A4", {}, "", frame=True)
    if design.metadata.get("sch_symbols"):
        # The title belongs to the A4 frame itself. No sheet items in the reserved area.
        ed = _Editor(frame)
        layout = design.metadata.get("reference_layout")
        timer = layout in ("breath555", "breath555_ring")
        rows = [
            (490, 155, design.project_name[:24], 23),
            (490, 122, "锂电池供电 · 呼吸灯原理图" if timer else design.schematic_title, 13),
        ]
        array = layout == "breath555_ring"
        for i, (key, value) in enumerate(
            (
                ("充电输入", "USB Type-C"),
                ("充电管理", "TP4056"),
                ("呼吸控制", "TLC555"),
                ("发光单元", "8 × LED" if array else "1 × LED"),
                ("图幅", "A4   /   01"),
            )
            if timer
            else (
                ("板框 mm", f"{design.board.width_mm:g} × {design.board.height_mm:g}"),
                ("器件", str(len(design.components))),
                ("网络", str(len(design.nets))),
                ("图页", design.sheet_title[:12]),
                ("图幅", "A4   /   01"),
            )
        ):
            x = 490 + 138 * i
            rows.extend([(x, 74, key, 11), (x, 42, value, 15)])
        for x, y, value, size in rows:
            ed.add(
                "TEXT",
                {
                    "partId": part,
                    "x": x,
                    "y": y,
                    "value": value,
                    "fontSize": size,
                    "align": "LEFT_MIDDLE",
                    "fontWeight": size > 13,
                    "color": "#173D74" if size > 13 else "#566276",
                },
            )
    device = _device("Drawing-Symbol_A4", frame, {})
    docs["SCH_PAGE"][-1:-1] = [frame, device]
    uid = sch.add(
        "COMPONENT",
        {
            "partId": part,
            "x": 0,
            "y": 0,
            "rotation": 0,
            "isMirror": False,
            "attrs": {
                "DeviceName": _descriptor(device, "Drawing-Symbol_A4"),
                "Devices": "[]",
                "Footprints": "[]",
                "Symbols": "[]",
                "SymbolName": "null",
                "FootprintName": "null",
            },
        },
    )
    _attr(sch, uid, "Symbol", frame.uuid)
    _attr(sch, uid, "Device", device.uuid)


def global_port(net, docs):
    title = "Port-" + net
    block = _document("SYMBOL")
    ed = _Editor(block)
    ed.add("META", {"title": title, "description": "", "tags": [], "docType": 19}, "META")
    ed.add("CANVAS", {"originX": 0, "originY": 0, "yAxisDirection": "up"}, "CANVAS")
    part = ed.add("PART", {"title": title, "BBOX": [0, -7, 25, 7]}, "pid8a0e77bacb214e")
    ed.add(
        "RECT",
        {"partId": part, "dotX1": 5, "dotY1": -7, "dotX2": 25, "dotY2": 7, "yAxisDirection": "up"},
    )
    pin = ed.add(
        "PIN",
        {
            "partId": part,
            "x": 0,
            "y": 0,
            "length": 5,
            "rotation": 0,
            "locked": False,
            "zIndex": 1,
            "display": True,
            "color": None,
            "pinShape": "NONE",
            "yAxisDirection": "up",
        },
    )
    for key, value in (("Pin Number", "1"), ("Pin Type", ""), ("Pin Name", net)):
        _attr(ed, pin, key, value, partId=part)
    device = _device(title, block, {"Global Net Name": net})
    docs[-1:-1] = [block, device]
    return part, block.uuid, device.uuid


def _layers(pcb):
    for number, kind, active_color, inactive_color in (
        (1, "TOP", "#FF0000", "#990000"),
        (2, "BOTTOM", "#0055FF", "#003399"),
        (3, "TOP_SILK", "#FFFF00", "#999900"),
        (4, "BOT_SILK", "#808000", "#4D4D00"),
        (5, "TOP_SOLDER_MASK", "#800080", "#4D004D"),
        (6, "BOT_SOLDER_MASK", "#A855F7", "#6B21A8"),
        (7, "TOP_PASTE_MASK", "#94A3B8", "#64748B"),
        (8, "BOT_PASTE_MASK", "#800000", "#4D0000"),
        (11, "OUTLINE", "#FF00FF", "#990099"),
        (12, "MULTI", "#C0C0C0", "#787878"),
        (48, "COMPONENT_SHAPE", "#808080", "#4D4D4D"),
    ):
        pcb.add(
            "LAYER",
            {
                "layerId": number,
                "layerType": kind,
                "layerName": kind,
                "use": True,
                "show": True,
                "locked": False,
                "activeColor": active_color,
                "inactiveColor": inactive_color,
                "activateTransparency": 1,
                "inactiveTransparency": 1,
            },
            compact(["LAYER", number]),
        )


def library_signature(c, names, prefix, kind, edge_mm):
    """Signature of the locally generated symbol, footprint and device settings."""
    signature = (
        c.name,
        c.package,
        c.role,
        c.width_mm,
        c.footprint_depth_mm,
        tuple(names.items()),
        prefix,
    )
    if kind:
        signature += (kind,)
    if c.role == "connector":
        signature += (edge_mm,)
    if spec := teaching_footprint(c):
        signature += (spec.digest,)
    return hashlib.sha256(compact(signature).encode()).hexdigest()


def embed_libraries(design, docs, sch, pcb, sch_refs, pcb_refs, targets, fresh):
    if fresh:
        _frame(docs, sch, design)
        _layers(pcb)
    schematic = dict(sch.block.active("COMPONENT"))
    placed = dict(pcb.block.active("COMPONENT"))
    nodes = defaultdict(list)
    for net in design.nets:
        for ref, num in net.nodes:
            nodes[ref].append(num)
    # Content keys let a reopened project reuse its generated library. Native documents
    # have no synthesis key and are never rewritten here.
    blocks = {b.uuid: b for b in docs["PCB"][:-1]}
    cache = {}
    for device in blocks.values():
        if device.doc_type != "DEVICE":
            continue
        meta = dict(device.active("META")).get("META", {})
        if key := meta.get("metadata", {}).get("edaPersonaSignature"):
            attrs = meta["attributes"]
            symbol, footprint = blocks[attrs["Symbol"]], blocks[attrs["Footprint"]]
            part = next(symbol.active("PART"))[0]
            cache[key] = symbol, part, footprint, device
    sch_ids = {sch_refs[ref] for ref in targets}
    pcb_ids = {pcb_refs[ref] for ref in targets}
    for editor, ids in ((sch, sch_ids), (pcb, pcb_ids)):
        editor.remove(
            lambda kind, uid, b, ids=ids: (
                kind == "ATTR"
                and b.get("parentId") in ids
                and b.get("key") in {"Symbol", "Device", "Footprint", "Unique ID"}
            )
        )
    occupied = {body.get("attrs", {}).get("Unique ID") for body in placed.values()}
    serial = 1
    for c in design.components:
        ref = c.designator
        if ref not in targets:
            continue
        names = {p.number: p.name for p in c.pins}
        for num in nodes[ref]:
            names.setdefault(num, num)
        prefix = re.sub(r"\d+$", "", ref) + "?"
        kind = design.metadata.get("sch_symbols", {}).get(ref)
        edge_mm = design.dfm.min_copper_to_edge_mm
        key = library_signature(c, names, prefix, kind, edge_mm)
        if key not in cache:
            symbol, part = _symbol(c.name, names, prefix, kind=kind)
            footprint = _footprint(c, names, prefix, edge_mm)
            device = _device(
                c.name,
                symbol,
                {
                    "Designator": prefix,
                    "Footprint": footprint.uuid,
                    "FootprintName": _descriptor(footprint, c.package),
                },
            )
            docs["SCH_PAGE"][-1:-1] = [symbol, footprint, device]
            docs["PCB"][-1:-1] = [symbol, footprint, device]
            meta = {"edaPersonaSignature": key}
            if c.role == "connector":
                meta["edaPersonaPadInsetMm"] = edge_mm
            dict(device.active("META"))["META"]["metadata"] = meta
            cache[key] = symbol, part, footprint, device
        symbol, part, footprint, device = cache[key]
        sid, pid = sch_refs[ref], pcb_refs[ref]
        schematic[sid]["partId"] = part
        for editor, uid, body in ((sch, sid, schematic[sid]), (pcb, pid, placed[pid])):
            body["attrs"]["DeviceName"] = _descriptor(device, c.name)
            _attr(editor, uid, "Device", device.uuid)
            _attr(editor, uid, "Footprint", footprint.uuid)
        _attr(sch, sid, "Symbol", symbol.uuid)
        unique = placed[pid]["attrs"].get("Unique ID")
        if not unique:
            while f"gge{serial}" in occupied:
                serial += 1
            unique = f"gge{serial}"
            occupied.add(unique)
        _attr(sch, sid, "Unique ID", unique)
        placed[pid]["attrs"].update({"Unique ID": unique, "Footprint": footprint.uuid})
        if fresh and (
            design.metadata.get("reference_layout") or design.metadata.get("mcu_breakout")
        ):
            # Single-sheet IDs as emitted by Import Changes for our gge<n> instances.
            placed[pid]["attrs"]["Channel ID"] = f"$1I{serial}"
        placed[pid].update(
            pinSwap=False,
            pinSwapInfo={
                pid + uid: {"pinClass": "", "differentialPairClass": ""}
                for uid, _ in footprint.active("PAD")
            },
        )
