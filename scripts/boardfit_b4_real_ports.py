"""Replay the B4 6P connector review from pinned international library measurements.

No automatic approval of a commercial part. Only a newly generated, isolated
BF-610 test fixture can be written. Use --library to compare raw EasyEDA Pro
receipts, --native in offline desktop mode, or --validate for the entire B4 tree.
"""

import argparse
import json
import math
import os
import subprocess
from collections import Counter
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from eda_persona_layout.boardfit.b3_examples import B3_TEXT, _confirmed_fixture, make_original
from eda_persona_layout.boardfit.port_records import (
    LandPattern,
    PatternPad,
    PortConditions,
    PortRecord,
    Reading,
    Source,
)
from eda_persona_layout.boardfit.replacement import verify_exchange
from eda_persona_layout.boardfit.store import file_hash, local_path, output_path, project_hash
from eda_persona_layout.boardfit.verification import format_edition, save
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.cli_bridge import discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks
from eda_persona_layout.mechanical.port import (
    ASSEMBLY_CLEARANCE_MM,
    Mouth,
    Placement,
    evaluate_port,
)

ROOT = Path(__file__).resolve().parents[1] / "outputs" / "boardfit-b4"
SAMPLE = Path(__file__).with_name("boardfit_b4_ports.json")
GCT = ("C3151650", "C5246813")
HOAUC = ("C3034190", "C3034188")
XKB = "C2880644"
GSWITCH = "C2686967"
WINGED = (XKB, GSWITCH)
WITH_POSTS = (*HOAUC, *WINGED)
OUTLINE_SEGMENTS = {HOAUC[0]: 3, XKB: 1, GSWITCH: 1}
CONTACTS = {"A12": "GND", "B12": "GND", "A9": "VBUS", "B9": "VBUS", "A5": "CC1", "B5": "CC2"}
GCT_DRAWING = "https://gct.co/files/drawings/USB4125.pdf"
LCSC_PDF = "https://atta.szlcsc.com/upload/public/pdf/source/"
DRAWINGS = {
    **{code: GCT_DRAWING for code in GCT},
    GSWITCH: "https://jlcpcb.com/partdetail/G_Switch-GT_USB7042/C2686967",
    XKB: LCSC_PDF + "20260728/B9691A567777F831D0044679AF0CD99E.pdf",
    HOAUC[0]: LCSC_PDF + "20220630/94B4735767207C80F8ABB6C19B329847.pdf",
    HOAUC[1]: LCSC_PDF + "20220629/A28D1373580BEE9DC112F6D2BD9691B2.pdf",
    "C53431226": LCSC_PDF + "20260122/9D46C4D8156F1852575E55DC896F0DA6.pdf",
    "C3034192": LCSC_PDF + "20220630/D46D6375547A3564DCF19A52164A6D3C.pdf",
    "C709355": LCSC_PDF + "20250117/2540434738F6D484C036EB4C5EFDD029.pdf",
    "C283540": "https://datasheet.lcsc.com/datasheet/pdf/26d9c5bff410f020782d77a1fd4062b2.pdf",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def mechanical_features(code, block):
    """Keep non-PAD cutouts. A round MULTI FILL alone doesn't prove a locator.

    The drawings confirm posts on HOAUC, XKB and G-Switch parts. One
    edge cutout is drawn with three separate strokes or one open polyline.
    """
    locators, outline = {}, {}
    for kind in ("LINE", "POLY", "ARC", "FILL", "POUR", "REGION"):
        for uid, body in block.active(kind):
            layer = body.get("layerId")
            if layer not in (1, 2, 11, 12, 47):
                continue
            path = body.get("path") or []
            if (
                code in WITH_POSTS
                and kind == "FILL"
                and layer == 12
                and body.get("fillStyle") == "SOLID"
                and len(path) == 4
                and path[0] == "CIRCLE"
                and path[3] > 0
            ):
                locators[uid] = path[1:]
            elif (
                code in OUTLINE_SEGMENTS
                and kind == "POLY"
                and layer == 11
                and body.get("polyType") == "BOARD_OUTLINE"
                and len(path) == (13 if code in WINGED else 5)
                and path[2] == "L"
            ):
                outline[uid] = path
            else:
                raise ValueError(f"{code} {uid} 未核对的 {kind} 图元，层 {layer}，禁止换型")
    require(len(locators) == (2 if code in WITH_POSTS else 0), f"{code} 定位孔数量与复核记录不符")
    require(len(outline) == OUTLINE_SEGMENTS.get(code, 0), f"{code} 板框段数量与复核记录不符")
    return {"locator_circles_mil": locators, "edge_cutout_mil": outline}


def symbol_pins(code, device, symbol, schedule):
    """Read the library's actual number-to-name relation. E.g. HRO uses 3 for A5."""
    (block,) = parse_document_blocks(symbol["source"])
    geom = symbol["geometry"]
    require(
        block.doc_type == "SYMBOL" and block.uuid == geom["uuid"] == device["symbolUuid"],
        f"{code} 符号身份不一致",
    )
    pins = {p["pinId"]: p for p in geom["pins"]}
    require(len(pins) == len(geom["pins"]), f"{code} 重复的符号图元")
    rows = []
    for uid, _ in block.active("PIN"):
        p = pins.pop(uid, None)
        attrs = [
            (a["key"], a["value"])
            for _, a in block.active("ATTR")
            if a.get("parentId") == uid and a.get("key") in ("Pin Name", "Pin Number")
        ]
        require(
            p and sorted(attrs) == [("Pin Name", p["pinName"]), ("Pin Number", p["pinNumber"])],
            f"{code} 符号 {uid} 的脚号或引脚名称与 API 不一致",
        )
        rows.append([uid, p["pinNumber"], p["pinName"]])
    require(
        not pins and {r[1] for r in rows} == {r[1] for r in schedule},
        f"{code} 符号与封装脚号集合不一致",
    )
    return rows


def library_row(code, device, meta, land, symbol):
    """Read raw mil values. Check each PAD against the geometry API by id, never by pin."""
    info = device["otherProperty"]
    geometry = land["geometry"]
    (block,) = parse_document_blocks(land["source"])
    require(
        info["Supplier Part"] == code
        and info["Connector Type"] == "Type-C"
        and info["Number of Contacts"] == "6P"
        and info["Gender"] == "Female"
        and block.doc_type == "FOOTPRINT"
        and block.uuid == device["footprintUuid"] == meta["uuid"] == geometry["uuid"]
        and meta["libraryUuid"] == device["libraryUuid"],
        f"{code} 料号、器件或封装身份不符",
    )
    api = {p["padId"]: p for p in geometry["pads"]}
    schedule = []
    for uid, pad in block.active("PAD"):
        require(uid in api, f"{code} 缺失或重复的焊盘 ID {uid}")
        p = api.pop(uid)
        copper = pad["defaultPad"]
        hole = pad["hole"] or {}
        length, drill = hole.get("width", 0), hole.get("height", 0)
        require(
            (
                pad["num"],
                pad["centerX"],
                pad["centerY"],
                pad["padAngle"],
                copper["width"],
                copper["height"],
                copper["padType"],
            )
            == (p["padNumber"], p["x"], p["y"], p["rotation"], p["width"], p["height"], p["shape"])
            and pad["padAngle"] % 90 == 0
            and not copper.get("radius")
            and not pad.get("specialPad")
            and (
                (
                    length == drill == 0
                    and not p.get("holeType")
                    and pad["layerId"] == 1
                    and p["layerIds"] == [1]
                )
                or (
                    length >= drill > 0
                    and hole["holeType"] == p["holeType"] == "SLOT"
                    and pad["layerId"] == 12
                    and pad["plated"] is p["plated"] is True
                    and {1, 2} <= set(p["layerIds"])
                    and p["slotSize"] == {"length": length, "width": drill}
                )
            ),
            f"{code} {uid} 焊盘与 API 几何不符或有未复核的孔型",
        )
        schedule.append(
            [
                uid,
                p["padNumber"],
                p["x"],
                p["y"],
                p["width"],
                p["height"],
                p["rotation"],
                p["shape"],
                pad["layerId"],
                length,
                drill,
            ]
        )
    require(not api and len(schedule) == len(geometry["pads"]), f"{code} 焊盘表不完整")
    require(not list(block.active("HOLE")), f"{code} 出现未收录的独立孔")
    return {
        **mechanical_features(code, block),
        "symbol_uuid": device["symbolUuid"],
        "pins": symbol_pins(code, device, symbol, schedule),
        "manufacturer": info["Manufacturer"],
        "model": info["Manufacturer Part"],
        "mount": info["Mounting Type"],
        "footprint": meta["name"],
        "uuid": block.uuid,
        "catalogue": info["Datasheet"],
        "pads_mil": schedule,
        "hole_offsets_mil_deg": {
            uid: [b["padOffsetX"], b["padOffsetY"], b["relativeAngle"]]
            for uid, b in block.active("PAD")
            if (b.get("hole") or {}).get("height")
        },
    }


def samples(library=None):
    rows = json.loads(SAMPLE.read_bytes())["parts"]
    if library is not None:
        for code, expected in rows.items():
            values = []
            for kind in ("device", "meta", "land", "symbol"):
                receipt = json.loads((library / f"{kind}-{code}.json").read_bytes())
                require(receipt["ok"] is True, f"{code} {kind} 缺少成功回执")
                values.append(receipt["value"])
            require(library_row(code, *values) == expected, f"{code} 与冻结库记录不一致，需复核")
    return rows


def mm(mil):
    return round(mil * 0.0254, 8)


def port_record(code, row):
    """Independent of the board. Keep all shield pads, including duplicate numbers."""
    pads, shields, slots = [], [], []
    # The G-Switch drawing shows horizontal insertion but the catalogue lists
    # a recessed mount. Preserve both the contact frame and the veto.
    side_entry = row["mount"] == "Surface Mount, Right Angle" or code == GSWITCH
    names = {number: name for _, number, name in row["pins"]}
    require(all(names[n] == name for _, n, name in row["pins"]), f"{code} 同编号符号脚名称冲突")
    for uid, number, x, y, w, h, angle, shape, layer, length, drill in row["pads_mil"]:
        # Side entry, library -Y to BoardFit -X. Preserve the original library
        # origin. Width/height are local PAD dimensions before padAngle.
        if side_entry:
            x, y = y, -x
        if (angle - (90 if side_entry else 0)) % 180:
            w, h = h, w
        # Keep the actual pad number even when its name is the USB contact ID.
        signal = names[number] if code == "C283540" else number
        contact = signal in CONTACTS
        function = CONTACTS.get(signal, "SHIELD")
        if contact and code != "C283540":
            require(names[number] in (signal, function), f"{code} {number} 定义与图纸冲突")
        pad = PatternPad(
            number=number,
            function=function,
            x=mm(x),
            y=mm(y),
            width=mm(w),
            height=mm(h),
            shape=shape,
            layer=layer,
            drill_mm=mm(drill) if drill else None,
        )
        pads.append(pad)
        label = f"{uid} / {number} @ ({pad.x:g}, {pad.y:g}) mm"
        if not contact:
            shields.append(label + (" 金属化通孔" if drill else " 表贴固定焊盘"))
        if drill:
            dx, dy, rotation = row["hole_offsets_mil_deg"][uid]
            slots.append(
                label + f" 槽长 {mm(length):g} × 孔径 {mm(drill):g} mm，"
                f"原库孔偏移 ({mm(dx):g}, {mm(dy):g}) mm，相对角 {rotation:g}°"
            )
    require(
        Counter(p.function for p in pads if p.function != "SHIELD") == Counter(CONTACTS.values()),
        f"{code} 供电脚或 CC 端子不全",
    )
    locators = []
    for uid, (x, y, radius) in row["locator_circles_mil"].items():
        if side_entry:
            x, y = y, -x
        locators.append(f"{uid} / 层 12 FILL @ ({mm(x):g}, {mm(y):g}) mm，Ø{mm(2 * radius):g} mm")
    outline = row["edge_cutout_mil"]
    if outline:
        slots.append(" / ".join(outline) + f" 层 11 板框切口，{len(outline)} 条折线需复核")
    pattern = LandPattern(
        name=row["footprint"],
        evidence=f"EasyEDA Pro 国际版 {code} · {row['uuid']} · PIN/PAD/FILL/POLY 与 getGeometry",
        mount=(
            "mid-mount"
            if code == GSWITCH
            else "through-hole"
            if not side_entry
            else "top-smt+shield-pth"
            if any(p.drill_mm for p in pads)
            else "top-smt"
        ),
        datum="library-origin",
        face="-X" if side_entry and code != "C53431226" else "unverified",
        pads=pads,
        shields=shields,
        slots=slots,
        locators=locators,
    )
    fields = {}
    if code in GCT:
        for name, (nom, tol, note) in {
            "mouth_width": (8.34, 0.06, "正视图 +0.06/−0.02，外包取上偏差"),
            "mouth_height": (2.56, 0.04, "正视图 ±0.04"),
            "body_x": (6.80, 0.15, "俯视图 ±0.15"),
            "body_y": (8.94, 0.25, "俯视图，适用 X.XX 通用公差"),
            "body_z": (3.16, 0.25, "侧视图，适用 X.XX 通用公差"),
        }.items():
            fields[name] = Reading(
                raw=nom, unit="mm", tolerance=tol, annotation="USB4125 A6 p.1 " + note
            )
    elif code in HOAUC:
        width, drawing = (
            (19.56, "HYC-USB1908152831") if code == HOAUC[0] else (17.60, "HYC-USB18062155")
        )
        for name, nom, tol, view in (
            ("mouth_width", 8.34, 0.06, "正视图 +0.06/−0.02"),
            ("mouth_height", 2.56, 0.04, "正视图 ±0.04"),
            ("body_y", width, 0.25, "含双耳总宽，X.XX 通用公差"),
            ("center_z", 2.26, 0.25, "侧视图，自焊接面至中心线"),
        ):
            fields[name] = Reading(
                raw=nom, unit="mm", tolerance=tol, annotation=drawing + " p.1 " + view
            )
    elif code == GSWITCH:
        for name, value, tol, view in (
            ("mouth_width", 8.34, 0.06, "正视图 +0.06/−0.02"),
            ("mouth_height", 2.56, 0.15, "正视图 X.XX 通用公差"),
            ("center_z", 1.68, 0.15, "CH，X.XX 通用公差"),
            ("body_y", 18.50, 0.15, "含双耳总宽，X.XX 通用公差"),
        ):
            fields[name] = Reading(
                raw=value,
                unit="mm",
                tolerance=tol,
                annotation="C2686967.pdf · 模号 GT-USB-7042A A0 p.1 " + view,
            )
    elif code == XKB:
        for name, raw, tol, view in (
            ("mouth_width", "8.34 [0.328]", 0.06, "正视图 +0.06/−0.02"),
            ("mouth_height", "2.56 [0.101]", 0.04, "正视图 ±0.04"),
            ("body_y", "18.50 [0.728]", 0.20, "含双耳总宽，X.XX 通用公差"),
            ("center_z", "1.68 [0.066]", 0.20, "CH，X.XX 通用公差"),
        ):
            fields[name] = Reading(
                raw=raw, unit="mm", tolerance=tol, annotation="XKB A1 p.1 " + view
            )
    elif code in ("C283540", "C709355", "C3034192"):
        for name, value, tol, view in (
            ("mouth_width", 8.34, 0.06, "正视图 +0.06/−0.02"),
            ("mouth_height", 2.56, 0.04, "正视图 ±0.04"),
        ):
            fields[name] = Reading(
                raw=value, unit="mm", tolerance=tol, annotation=row["model"] + " p.1 " + view
            )
        if code == "C283540":
            for name, value in (("body_x", 6.8), ("body_y", 8.94), ("body_z", 3.16)):
                fields[name] = Reading(
                    raw=value, unit="mm", annotation="HRO p.1 与产品页 722，3.16 为参考尺寸"
                )
    return PortRecord(
        model=row["model"],
        drawing_model=row["model"] if code in DRAWINGS else "",
        unit="mm",
        source=Source(
            name=f"{code} · "
            + ("GCT USB4125 A6" if code in GCT else row["model"] + " 国际版库快照"),
            page=1,
            kind="json",
        ),
        pattern=pattern,
        fields=fields,
    )


def drawing_review(code, row):
    """Check recommended component-side lands, before rotating to the board frame.

    Compare the spans/widths called out on the drawing, not centers inferred
    from a silkscreen or an assumed origin. Never write back corrected numbers.
    """
    ordered = sorted(row["pads_mil"], key=lambda p: p[2])
    names = {pin: name for _, pin, name in row["pins"]}

    def contact(p):
        return names[p[1]] if code == "C283540" else p[1]

    signal = [p for p in ordered if contact(p) in CONTACTS]
    labels = ["B12", "B9", "A5", "B5", "A9", "A12"]
    if code == "C709355":
        labels = ["A1", "B9", "A5", "B5", "B4", "A12"]
    if code == "C53431226":
        labels.reverse()
    results = []

    def check(item, nominal, measured, tolerance=0.05):
        diff = round(measured - nominal, 8)
        results.append(
            {
                "dimension": item,
                "drawing_mm": nominal,
                "library_mm": measured,
                "delta_mm": diff,
                "tolerance_mm": tolerance,
                "within_tolerance": abs(diff) <= tolerance,
                # Flag display-rounding ties without relaxing the numerical test.
                "at_limit_when_rounded_to_1um": round(abs(diff), 3) == tolerance,
            }
        )

    require(len(signal) == 6, f"{code} 未能定位六枚信号焊盘")
    measured = [contact(p) for p in signal]
    if code in GCT or code in ("C709355", "C283540"):
        length, widths, slot = {
            "C709355": (1.50, (0.8, 0.8, 0.8), (1.45, 0.65)),
            "C283540": (1.60, (0.9, 0.8, 0.7), (1.20, 0.50)),
        }.get(code, (1.20, (0.8, 0.76, 0.7), (1.20, 0.6)))
        for pad, width in zip(signal, (*widths, *reversed(widths)), strict=True):
            check(f"{pad[0]} 焊盘长", length, mm(pad[5]))
            check(f"{pad[0]} 焊盘宽", width, mm(pad[4]))
        for pad in ordered:
            if pad[10]:
                check(f"{pad[0]} 槽长", slot[0], mm(pad[9]))
                check(f"{pad[0]} 槽宽", slot[1], mm(pad[10]))
    elif code in WITH_POSTS:
        dia, span, pitch = (1.60, 13.74, 5.50) if code in WINGED else (1.20, 5.00, 5.99)
        for uid, (_, _, r) in row["locator_circles_mil"].items():
            check(f"{uid} 定位孔直径", dia, mm(2 * r))
        xa, xb = sorted(p[0] for p in row["locator_circles_mil"].values())
        check("定位孔中心距", span, mm(xb - xa))
        check("两端焊盘中心距", pitch, mm(signal[-1][2] - signal[0][2]))
        if code in WINGED:
            (path,) = row["edge_cutout_mil"].values()
            check("板框开口宽", 10.90, mm(path[7] - path[5]))
    elif code == "C3034192":
        for p in signal:
            check(f"{p[0]} 孔短轴", 0.80, mm(p[10]))
    elif code == "C53431226":
        # The 0.70 x 1.00 leader points at the rightmost contact only.
        last = signal[-1]
        check(f"{last[0]} 焊盘宽", 0.70, mm(last[4]))
        check(f"{last[0]} 焊盘长", 1.00, mm(last[5]))
        for a, b in pairwise(signal[:4]):
            check(f"{a[0]} 到 {b[0]} 中心距", 1.10, mm(b[2] - a[2]))
        check("固定脚中心距", 10.10, mm(ordered[-1][2] - ordered[0][2]))
    return {
        "source": DRAWINGS[code],
        "page": 1,
        "drawing_contacts": labels,
        "library_contacts": measured,
        "contact_labels_match": measured == labels,
        "dimensions": results,
        "outside_tolerance": sum(r["within_tolerance"] is False for r in results),
        "caveats": {
            GSWITCH: "JLCPCB 的 C2686967.pdf 图签模号为 GT-USB-7042A。库标沉板，"
            "图示高度有 4.86、4.96 两处，未给整机高度放行。",
            XKB: "图签写 PLUG，库中为 Female。保留文字分歧，定位孔和板边切口已足以否决。",
            "C709355": "厂商图为 A1、B4，国际版库为 B12、A9。图示 L 有两种，未指定其中一种。",
            "C3034192": "推荐孔为 Ø0.80 圆孔，库中为长圆槽。短轴一致不能证明孔型相同。",
            "C53431226": "图中有两枚壳体贴片固定脚。方位仍待实物确认。",
        }.get(code),
    }


def compare_gct(rows):
    """Compare actual six contact lands even though the four stakes already veto a swap."""
    left, right = (port_record(c, rows[c]) for c in GCT)
    signals = []
    for number, cross_mm, width_mm in (
        ("B12", -2.75, 0.8),
        ("B9", -1.52, 0.76),
        ("A5", -0.5, 0.7),
        ("B5", 0.5, 0.7),
        ("A9", 1.52, 0.76),
        ("A12", 2.75, 0.8),
    ):
        old, new = (
            next(p for p in record.pattern.pads if p.number == number) for record in (left, right)
        )
        delta = {
            k: round(getattr(new, k) - getattr(old, k), 8) for k in ("x", "y", "width", "height")
        }
        signals.append(
            {
                "pin": number,
                "old": old.model_dump(),
                "new": new.model_dump(),
                "new_minus_old_mm": delta,
                "drawing_mm": {"lateral": -cross_mm, "length": 1.20, "width": width_mm},
                "within_drawing_size_tolerance": [
                    abs(p.width - 1.2) <= 0.05 and abs(p.height - width_mm) <= 0.05
                    for p in (old, new)
                ],
            }
        )
    return {
        "source": GCT_DRAWING,
        "page": "1 / A6",
        "order": list(GCT),
        "drawing_stake_length_mm": [1, 1.90],
        "stake_tolerance_mm": 0.25,
        "drawing_slot_mm": [1.20, 0.60],
        "drawing_land_tolerance_mm": 0.05,
        "contact_differences": signals,
        "rigid_translation_possible": (
            len({(v["new_minus_old_mm"]["x"], v["new_minus_old_mm"]["y"]) for v in signals}) == 1
            and all(
                v["new_minus_old_mm"]["width"] == v["new_minus_old_mm"]["height"] == 0
                for v in signals
            )
        ),
        "independent_shields": [r.pattern.shields for r in (left, right)],
        "plated_slots": [r.pattern.slots for r in (left, right)],
    }


def rejection(folder, source, old, new):
    """Exercise the production planner with no writable candidate or artificial pin mapping."""
    studio = Studio(folder)
    before = project_hash(source[0])
    plan = studio.plan_replacement(
        studio.open_project(*source),
        B3_TEXT,
        ref="J1",
        old=old,
        new=new,
        approve_scope=True,
    )
    result = plan["replacement"]
    after = project_hash(source[0])
    require(
        result["outcome"] == "blocked"
        and not plan["id"]
        and not folder.exists()
        and before == after,
        f"{new.model} 未通过禁止写入检查",
    )
    return {
        "before": before,
        "after": after,
        "plan_id": plan["id"],
        "candidate": None,
        "result": result,
    }


def synthetic_control(folder, source):
    """Only this internal BF-610 → BF-612 fixture has a simulated approval."""
    before = project_hash(source[0])
    studio = Studio(folder)
    draft = studio.open_project(*source)
    nets = sorted(n.net_name for n in draft.design.nets)
    plan = studio.plan_replacement(
        draft,
        B3_TEXT,
        ref="J1",
        old=_confirmed_fixture("original"),
        new=_confirmed_fixture("shift"),
        protected=nets,
        approve_scope=True,
    )
    require(plan["replacement"]["outcome"] == "compensated" and plan["id"], "合成补偿对照未就绪")
    run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
    candidate = run["candidates"]["local"]
    original = Eprj3IO.read(source[0])
    actual = Eprj3IO.read(candidate["project"])
    checked = verify_exchange(original, actual, draft.spec, plan["replacement"])
    locked = sorted(c.designator for c in original.components if c.designator != "J1")
    copper_equal = Eprj3IO.read_copper(original) == Eprj3IO.read_copper(actual)
    after = project_hash(source[0])
    require(
        checked["passed"]
        and checked["model"] == "BF-612"
        and before == after
        and copper_equal
        and len(locked) == 23
        and locked == sorted(plan["locks"])
        and len(nets) == 14
        and nets == sorted(candidate["preserved_nets"])
        and not candidate["changed_nets"]
        and not candidate["checks"]["unrouted_pairs"],
        "合成对照回读、原工程或保护范围核查失败",
    )
    return {
        "synthetic": True,
        "before": before,
        "after": after,
        "project": candidate["project"],
        "project_sha256": project_hash(Path(candidate["project"])),
        "identity": checked["identity"],
        "prior_identity": checked["prior_identity"],
        "origin_before_mm": checked["original"]["origin_mm"],
        "origin_after_mm": checked["measured"]["origin_mm"],
        "center_error_mm": checked["measured"]["along_error_mm"],
        "unchanged_components": locked,
        "protected_nets": nets,
        "copper_equal": copper_equal,
        "formats": candidate["formats"],
        "unrouted_pairs": candidate["checks"]["unrouted_pairs"],
    }


def corner_clearance(slot, width, height, z_error):
    """Signed distance of the outermost envelope corner to the rounded aperture."""
    u = width / 2 - (slot.width_mm / 2 - slot.radius)
    v = height / 2 + abs(z_error) - (slot.height_mm / 2 - slot.radius)
    return slot.radius - math.hypot(max(0, u), max(0, v)) - min(0, max(u, v))


def mechanical_case():
    """Cross-section of an actual catalogue panel with a specified test stack.

    The datums below are a disclosed test configuration. No production board,
    measured shell, CAD collision result or verified mating depth is implied.
    """
    from eda_persona_layout.mechanical.interference import Box

    slot = SimpleNamespace(
        edge="left",
        center_along_edge_mm=15.0,
        z_bottom_mm=11.8 - 7.6 / 2,
        width_mm=12.0,
        height_mm=7.6,
        radius=3.0,
        tolerance_mm=0,
    )
    panel = SimpleNamespace(
        wall_thickness_mm=2.0,
        standoff_height_mm=6.5,
        board_thickness_mm=1.6,
        board_size_mm=(58, 88.5),
        max_component_height_mm=23.5 - 1.6,
        xy_fit_per_side_mm=0,
    )
    plug = {"width_mm": 8.28, "height_mm": 2.43, "depth_mm": 6.75}
    conditions = PortConditions(
        evidence="USB-IF Compliance Rev 2.0 B-2，金属端取上限。JLCPCB 1.6 mm 成品板 ±10%。",
        tolerances_mm={"board": 0.16},
        plug=plug,
    )
    # Height is conditional on a symmetric shell and a flush mounting plane.
    # No fictitious datum, projection or in-plane tolerance is signed off.
    tol = {"mouth_width": 0.06, "mouth_height": 0.04, "body_z": 0.25, "center_z": 0.25 / 2}
    z_span = tol["center_z"] + conditions.tolerances_mm["board"]
    nominal_center = 3.16 / 2
    mouth = Mouth(8.34, 2.56, 0, nominal_center, 6.80 / 2, 0, 3.16)
    evaluated = evaluate_port(
        panel,
        slot,
        Placement(mouth.reach, slot.center_along_edge_mm, 0, "top"),
        mouth,
        tol,
        center_limit=0,
        reference_projection=0,
        shell_tolerances=conditions.tolerances_mm,
        plug=plug,
    )
    keep = (
        "left",
        "right",
        "bottom",
        "top",
        "body",
        "plug_left",
        "plug_right",
        "plug_bottom",
        "plug_top",
    )
    margins = {k: evaluated["margins"][k] for k in keep}
    # evaluate_port accepts a fixed outer envelope. For reporting, also give
    # the real nominal plug, with its positive half-tolerance in the stack.
    for direction, delta in (("left", 0.03), ("right", 0.03), ("bottom", 0.03), ("top", 0.03)):
        edge = margins["plug_" + direction]
        edge["nominal_mm"] = round(edge["nominal_mm"] + delta / 2, 8)
        edge["uncertainty_mm"] = round(edge["uncertainty_mm"] + delta / 2, 8)
    # Sweep along panel-local +X. Every slice through the 2 mm extrusion
    # has the same R3 aperture. A rectangle bounds the rounded metal tip.
    w, h, d = plug.values()
    face_z = evaluated["center_mm"][2]
    edge_y = slot.center_along_edge_mm
    tip = Box("USB-C", (-d, edge_y - w / 2, face_z - h / 2), (0, edge_y + w / 2, face_z + h / 2))
    stroke = d + panel.wall_thickness_mm
    swept = tip.swept((stroke, 0, 0))
    dz = evaluated["z_error_mm"]
    worst = corner_clearance(slot, w, h, abs(dz) + z_span)
    # Check the actual outer shell separately when the receptacle projects
    # into the cutout. T and Z=T/2 vary together, not independently.
    case_corner = min(
        corner_clearance(slot, 8.94 + 0.25, 3.16 + dt, dz + dt / 2 + db)
        for dt in (-tol["body_z"], tol["body_z"])
        for db in (-conditions.tolerances_mm["board"], conditions.tolerances_mm["board"])
    )
    shoulder_gap = 1.85  # GCT p.1, Plug and Receptacle Mating View
    intrusion = panel.wall_thickness_mm - shoulder_gap
    reserve = ASSEMBLY_CLEARANCE_MM
    # The upper limit follows the circle at the outermost corner of the
    # bounding rectangle, inset by the BoardFit minimum running clearance.
    lateral = max(0, w / 2 - (slot.width_mm / 2 - slot.radius))
    critical = (
        slot.height_mm / 2
        - slot.radius
        + math.sqrt((slot.radius - reserve) ** 2 - lateral**2)
        - h / 2
        - z_span
    )
    near = []
    for adjustment in (-0.01, 0, 0.01):
        shift = critical + adjustment
        remaining = corner_clearance(slot, w, h, shift + z_span) - reserve
        near.append(
            {
                "z_offset_mm": round(shift, 8),
                "standoff_mm": round(panel.standoff_height_mm + shift - dz, 8),
                "remaining_mm": round(remaining, 8),
                "clear": remaining >= -1e-8,
            }
        )
    # Compare the distributor's older A2/A3 1.00 mm stack for sensitivity.
    # The current A6 figure omits this recommendation. S minus board thickness
    # estimates stake projection only, not the acceptability of the solder joint.
    stacks = []
    for thickness, tolerance in (
        (1.0, 0.10),
        (panel.board_thickness_mm, conditions.tolerances_mm["board"]),
    ):
        offset = dz + thickness - panel.board_thickness_mm
        high = abs(offset) + tolerance + tol["center_z"]
        stacks.append(
            {
                "thickness_mm": thickness,
                "tolerance_mm": tolerance,
                "z_error_mm": round(offset, 8),
                "tip_remaining_mm": round(corner_clearance(slot, w, h, high) - reserve, 8),
                "stake_projection_mm": {
                    code: [
                        round(s - thickness - 0.25 - tolerance, 8),
                        round(s - thickness + 0.25 + tolerance, 8),
                    ]
                    for code, s in zip(GCT, (1.00, 1.90), strict=True)
                },
            }
        )
    return {
        "status": "conditional",
        "measured_original_shell": None,
        "sources": {
            "GCT USB4125 A6 p.1": GCT_DRAWING,
            "GCT A2 p.1": LCSC_PDF + "20220622/D82A7326A70B8039624EBE00774CB093.pdf",
            "GCT A3 p.1": LCSC_PDF + "20240130/1592EA05E8D8A11041A339B8C2CA0ED6.pdf",
            "TAKACHI RPA-4B-1F pp.1,2,6": "https://www.takachi-enclosure.com/assets/attachments/images/RPA-4B-1F.pdf",
            "TAKACHI RPA-2 p.5": "https://www.takachi-enclosure.com/assets/attachments/images/takachi_raspberry_pi_cases_2020.pdf",
            "JLCPCB 1.6 mm": "https://jlcpcb.com/resources/pcb-thickness",
            "USB-IF Rev 2.0 fig. B-2 p.44": "https://www.usb.org/sites/default/files/USB%20Type-C_Compliance%20Document_rev_2_0.pdf",
        },
        "assumptions": [
            "仅核对 C 面板左一开孔。以面板下端舌片和底板外底齐平为 Z 基准，横向居中。",
            "1.6 mm 为选定试验板。母座贴平，轴线按 T/2 对称推算，相关高度公差取 T 公差的一半。",
            "面板与支柱只给标称值。其未标公差、焊料与定位误差均未计入，未授权写入。",
            "金属端按外接矩形沿面板法向连续扫过 2 mm 等截面。扫掠行程不代表有效插深。",
        ],
        "board_sensitivity": stacks,
        "stake_note": "A2/A3 载有 1.00±0.10 mm 板厚，A6 未标。伸出量按 S 减板厚计算，负值表示脚端未穿出板底，不能据此认定焊接质量。",
        "aperture": vars(slot),
        "panel": vars(panel),
        "conditions": conditions.model_dump(exclude_none=True),
        "mouth_mm": {
            "width": mouth.width,
            "height": mouth.height,
            "body_height": mouth.body_height,
            "conditional_center_z": nominal_center,
        },
        "connector_tolerances_mm": tol,
        "plug_nominal_mm": [8.25, 2.40, 6.65],
        "plug_tolerances_mm": [0.03, 0.03, 0.10],
        "center_z_mm": face_z,
        "z_error_mm": dz,
        "margins": margins,
        "sweep": {
            "profile": "metal_tip_max_rect",
            "travel_mm": stroke,
            "bounds_mm": [swept.low, swept.high],
            "nominal_corner_mm": round(corner_clearance(slot, 8.25, 2.40, dz), 8),
            "worst_corner_mm": round(worst, 8),
            "reserve_mm": reserve,
            "remaining_mm": round(worst - reserve, 8),
            "clear": worst >= reserve,
        },
        "outer_shell_if_entering": {
            "nominal_section_mm": [8.94, 3.16],
            "tolerance_mm": [0.25, 0.25],
            "nominal_corner_mm": round(corner_clearance(slot, 8.94, 3.16, dz), 8),
            "worst_corner_mm": round(case_corner, 8),
            "remaining_mm": round(case_corner - reserve, 8),
        },
        "overmold_if_entering": {
            "datum": "GCT 插合示意图。仅假定母座口沿与面板内表面齐平。",
            "shoulder_to_face_mm": shoulder_gap,
            "general_tolerance_mm": 0.25,
            "nominal_intrusion_mm": round(intrusion, 8),
            "partial_worst_intrusion_mm": round(intrusion + 0.25, 8),
            "max_section_mm": [12.35, 6.50],
            "side_mm": round((slot.width_mm - 12.35) / 2, 8),
            "worst_corner_mm": round(corner_clearance(slot, 12.35, 6.50, abs(dz) + z_span), 8),
            "full_max_width_fits": 12.35 <= slot.width_mm,
        },
        "height_limit_sweep": near,
        "pending": [
            "旧壳与原装件实测",
            "有效插深及包胶止挡",
            "完整公差链",
            "STEP 三维碰撞",
            "样件试装",
        ],
    }


def international():
    exe = discover_lceda_executable("international")
    require(exe and Path(exe).resolve().stem.lower() == "easyeda-pro", "仅允许国际版 easyeda-pro")
    return exe


def capture_library(folder):
    """Explicit read-only lookup in a new empty international CLI renderer."""
    require(os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1", "离线模式不查询在线器件库")
    exe = international()
    folder = output_path(folder)
    folder.mkdir(parents=True, exist_ok=False)

    def run(name, *args):
        proc = subprocess.run([exe, *args], capture_output=True, timeout=135, check=False)
        (folder / (name + ".json")).write_bytes(proc.stdout)
        data = json.loads(proc.stdout)
        require(proc.returncode == 0 and data.get("ok") is True, f"国际版查询失败，见 {name}.json")
        return data["value"]

    mode = run("mode", "mode", "query")
    require(mode["mode"] == "HALF_OFFLINE", "查库请使用半离线模式，不自动更改客户端设置")
    previous = {s["sessionId"] for s in run("before", "session", "list")}
    opened = run("open", "open", "--headless", "true")
    sid = opened.get("sessionId")
    require(
        sid and sid not in previous and opened.get("headless") is True and not opened.get("path"),
        "未获得空白独立会话",
    )

    def owned(stage):
        rows = run(stage, "session", "list")
        return any(
            r["sessionId"] == sid
            and r.get("origin") == "cli"
            and r.get("headless") is True
            and r.get("status") == "alive"
            and not r.get("path")
            for r in rows
        )

    def invoke(name, code, arg):
        return run(
            name,
            "invoke",
            "--session",
            sid,
            "--timeout",
            "110000",
            "--code",
            code,
            "--args",
            json.dumps({"data": arg}),
        )

    try:
        require(owned("active"), "无法确认新查库会话归属")
        for code in samples():
            device = invoke(
                "device-" + code,
                "return await eda.lib_Device.getByLcscIds(__CLI__.args.data)",
                code,
            )
            require(device["otherProperty"]["Supplier Part"] == code, "返回的 LCSC 料号不符")
            invoke(
                "symbol-" + code,
                "const [s,l]=__CLI__.args.data;return {"
                "geometry:await eda.lib_Symbol.getGeometry(s,l),"
                "source:await eda.lib_Symbol.getDocumentSource(s,l)}",
                [device["symbolUuid"], device["libraryUuid"]],
            )
            ids = [device["footprintUuid"], device["libraryUuid"]]
            invoke("meta-" + code, "return await eda.lib_Footprint.get(...__CLI__.args.data)", ids)
            invoke(
                "land-" + code,
                "const [u,l]=__CLI__.args.data;return {"
                "geometry:await eda.lib_Footprint.getGeometry(u,l),"
                "source:await eda.lib_Footprint.getDocumentSource(u,l)}",
                ids,
            )
    finally:
        require(owned("closing"), "查库会话归属变化，未关闭其他会话")
        run("close", "session", "close", "--session", sid, "--destroy", "true")
        require(not owned("after"), "请检查未关闭的查库会话")
    samples(folder)
    return folder


def validate_tree(root, receipts):
    """A fresh, strict, byte-for-byte CLI receipt for every source, including duplicates."""
    exe = international()
    receipts.mkdir(parents=True, exist_ok=False)
    rows = []

    def sources():
        return sorted(
            local_path(p)
            for p in root.rglob("*")
            if p.suffix.lower() in {".esch2", ".epcb2"} and p.is_file()
        )

    files = sources()
    require(files, "没有可校验的原理图或 PCB")
    for i, path in enumerate(files):
        sha = file_hash(path)
        raw = receipts / f"{i:04}-{path.name}.json"
        result = subprocess.run(
            [exe, "format", "validate", "--file", str(path)],
            capture_output=True,
            timeout=90,
            check=False,
        )
        raw.write_bytes(result.stdout)
        if result.stderr:
            raw.with_suffix(".stderr.txt").write_bytes(result.stderr)
        try:
            data = json.loads(result.stdout)
        except ValueError:
            data = {}
        value = data.get("value") or {}
        summary = value.get("summary") or {}
        count = summary.get("error")
        ok = (
            result.returncode == 0
            and data.get("ok") is True
            and value.get("ok") is True
            and type(count) is int
            and count == 0
            and sha == file_hash(path)
            and Path(value.get("input", {}).get("path", "")).resolve() == path
        )
        rows.append(
            {
                "file": path.relative_to(root).as_posix(),
                "sha256": sha,
                "receipt": raw.name,
                "receipt_sha256": file_hash(raw),
                "exit": result.returncode,
                "passed": ok,
                "summary": summary,
            }
        )
    totals = Counter()
    for row in rows:
        for k in ("error", "warning", "info"):
            n = row["summary"].get(k)
            if type(n) is int:
                totals[k] += n
    stable = files == sources() and all(
        file_hash(root / row["file"]) == row["sha256"] for row in rows
    )
    report = {
        "client": Path(exe).name,
        "files": rows,
        "totals": dict(totals),
        "stable": stable,
        "passed": stable and all(r["passed"] for r in rows),
    }
    save(receipts / "summary.json", report)
    require(report["passed"], "文件有变化或国际版格式校验未通过，详见 summary.json")
    return report


def replay(root, *, library=None, native=False, validate=False):
    """Isolated, offline by default. Never accept a user's board as the control."""
    root = output_path(root)
    root.mkdir(parents=True, exist_ok=False)
    rows = samples(library)
    source = make_original(root / "source")
    before = project_hash(source[0])
    shell_hash = file_hash(source[1])
    records = {code: port_record(code, row) for code, row in rows.items()}
    # The real pair is checked against each other first, THEN against the
    # fixture. Never relabel the old project's identity as a real part.
    pair = compare_gct(rows)
    # This pair even has identical electrical lands. The complete documents
    # and drawings still veto it, regardless of origin compensation.
    a, b = (records[c].pattern for c in HOAUC)
    a_by_pin, b_by_pin = ({p.number: p for p in pattern.pads} for pattern in (a, b))
    require(
        len(a_by_pin) == len(a.pads) == len(b.pads) == 6 and a_by_pin == b_by_pin,
        "华宇创两款的六个电气焊盘记录已变化",
    )
    winged = [records[c].pattern for c in WINGED]
    schedules = [{p.number: p for p in pat.pads} for pat in winged]
    require(
        len(schedules[0]) == 6 and schedules[0] == schedules[1],
        "星坤与品赞两款的六个电气焊盘记录已变化",
    )
    # Use signed coordinates relative to the contact row, so that a mere
    # change of library origin cannot explain a mismatch between post holes.
    offsets = []
    for c in WINGED:
        ys = {p[3] for p in rows[c]["pads_mil"]}
        post_ys = {p[1] for p in rows[c]["locator_circles_mil"].values()}
        require(len(ys) == len(post_ys) == 1, f"{c} 定位柱或接触焊盘不共线")
        offsets.append(mm(post_ys.pop() - ys.pop()))
    probe = rejection(root / "r1-denied", source, *(records[c] for c in GCT))
    r1 = {
        "outcome": "blocked",
        "compatible_real_exchange": False,
        "pair": pair,
        "same_six_contacts": {
            "order": list(HOAUC),
            "equal": True,
            "pins": {k: p.model_dump() for k, p in a_by_pin.items()},
            "locators": [a.locators, b.locators],
            "outline_cutouts": [a.slots, b.slots],
            "ear_spacing_mm": [15.10, 14.10],
            "ear_spacing_tolerance_mm": 0.04,
            "overall_width_mm": [19.56, 17.60],
            "sources": [DRAWINGS[c] for c in HOAUC],
            "note": "两款都有定位柱，双耳孔距还相差 1 mm，不符合无孔顶贴限制。",
        },
        "same_contacts_different_post_depth": {
            "order": list(WINGED),
            "equal_contacts": True,
            "mounts": [rows[c]["mount"] for c in WINGED],
            "locators": [p.locators for p in winged],
            "outline_cutouts": [p.slots for p in winged],
            "post_y_from_contact_row_mm": offsets,
            "absolute_difference_mm": round(abs(offsets[1] - offsets[0]), 8),
            "sources": [DRAWINGS[c] for c in WINGED],
            "note": "按引脚对齐后，两款定位孔与焊盘排的垂距仍不同。两者均须板边切口。",
        },
        "project_probe": probe,
        "note": "两款均有四个独立金属化槽脚。试验板 J1 是 BF-610，未认定装有 GCT。",
    }
    r2 = {}
    for code, record in records.items():
        r2[code] = rejection(
            root / ("denied-" + code), source, _confirmed_fixture("original"), record
        )
        r2[code]["drawing_review"] = drawing_review(code, rows[code])
    r3 = mechanical_case()
    for name, case in (("R1", r1), ("R2", r2), ("R3", r3)):
        save(root / (name + ".json"), case)
    with format_edition("international" if validate or native else None):
        control = synthetic_control(root / "synthetic", source)
        save(root / "synthetic.json", control)
        if native:
            from boardfit_b3_native import inspect_copy

            require(os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1", "原生检查须打开离线保护")
            native_result = inspect_copy(
                Path(control["project"]), root / "native", edition="international"
            )
            require(native_result["passed"], "合成正对照的原生保存或重开未通过")
    after = project_hash(source[0])
    require(after == before and file_hash(source[1]) == shell_hash, "试验原板或原壳变化")
    report = {
        "source": str(source[0]),
        "before": before,
        "after": after,
        "shell_sha256": shell_hash,
        "fixture": "合成单灯工程 BF-610 与演示壳",
        "samples": rows,
        "drawings": DRAWINGS,
        "product_pages": {
            GSWITCH: "https://www.dg-conn.com/USBchazuo/TYPE_C/3287.html",
            XKB: "https://item.szlcsc.com/3091136.html",
            HOAUC[0]: "https://item.szlcsc.com/3578033.html",
            HOAUC[1]: "https://item.szlcsc.com/3578031.html",
            "C283540": "https://en.krhro.com/Product-Details/722.html",
            "C709355": "https://kinghelm.com.cn/productDetail/12244161",
            "C53431226": "https://item.szlcsc.com/56569754.html",
            "C3034192": "https://item.szlcsc.com/3578035.html",
        },
        "sample_sha256": file_hash(SAMPLE),
        "library_receipts_checked": library is not None,
        "library_directory": str(library) if library else None,
        "receipt_hashes": {
            p.name: file_hash(p) for code in rows for p in library.glob(f"*-{code}.json")
        }
        if library
        else {},
        "R1": r1["outcome"],
        "R2": {k: v["result"]["outcome"] for k, v in r2.items()},
        "R3": r3["status"],
        "control": control,
        "native": "passed" if native else "not_run",
    }
    save(root / "summary.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    lookup = parser.add_mutually_exclusive_group()
    lookup.add_argument(
        "--lookup", action="store_true", help="使用半离线国际版重新只读查库，保存新回执"
    )
    lookup.add_argument(
        "--library", action="store_true", help="核对 B4/library 中国际版每个料号的四类原始回执"
    )
    parser.add_argument(
        "--native", action="store_true", help="在已完全离线的国际版中保存重开合成对照副本"
    )
    parser.add_argument(
        "--validate", action="store_true", help="校验 B4 下所有原理图与 PCB 并留存原始回执"
    )
    args = parser.parse_args()
    root = output_path(ROOT)
    if args.native and args.lookup:
        parser.error("查库与完全离线原生检查应分两次执行")
    if args.native or args.validate:
        international()
    run = uuid4().hex[:10]
    library = local_path(root / "library") if args.library else None
    if args.lookup:
        library = capture_library(root / ("library-" + run))
    if not args.validate or args.native or library:
        target = root / ("cases-" + run)
        report = replay(
            target,
            library=library,
            native=args.native,
            validate=args.validate,
        )
        print(target, {k: report[k] for k in ("R1", "R2", "R3", "native", "before", "after")})
    if args.validate:
        folder = root / ("format-" + run)
        result = validate_tree(root, folder)
        print(folder, result["client"], len(result["files"]), result["totals"])


if __name__ == "__main__":
    main()
