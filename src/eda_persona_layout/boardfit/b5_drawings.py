"""Checksummed dimensional observations, never a part library or an approval.

Only scalar facts and document identities are retained. No PDF is required by
the application, tests or the clean-install demo. The archive reader supplies
checksums, including the digest of each PDF it actually validated.
"""

from decimal import Decimal

from ..core.units import pcb_mil_to_mm

# Distinguish the document itself, the catalogue part and the wording of its
# title block. In particular a generic "GCT" source in the archive is a 4155
# plug, not the 4125 receptacle. Two rows share a single 4125 ordering grid.
DOCUMENTS = {
    "USB4125": (
        "ea33e0b40545e545bf698cbac3bb1c0f5a3fc7ca6b5b7fda83a63134d4affaa7",
        "USB4125",
        "A6",
        1,
    ),
    "USB4135": (
        "96941ffad52b3ee61a6388db4229b02cba07e2a47bb2bf9f94a3d751dfc20ac4",
        "USB4135",
        "A2",
        1,
    ),
    "KH": (
        "0ef8b07fc2b8f38569095b659b7f93b2bdc0d14bd791d9aa788d5b01bf7fbb99",
        "KH-TYPE-C-6P",
        "V0",
        1,
    ),
    "HRO": (
        "e38df7ca56f6fa10a78f0c84ee40d26c90af25a1c6c3a692508e46bee2ee11d1",
        "TYPE-C-31-M-17",
        None,
        1,
    ),
    "XKB": (
        "77875f4f0185c6c04d41e042de3ef2d5c9f00ff1bbba1ca110ae547fa856bace",
        "U262-061N-4BF713",
        "A1",
        1,
    ),
    "GSwitch": (
        "bab7dfddd6454248cf3eb6a6ee1a41475e8fd263d1de78fb7cdd8e2d93969b7d",
        "GT-USB-7042A",
        "A0",
        1,
    ),
    "HYCW225": (
        "e0fff3326efa66af33e91ff97c6ad14ad2d9af87f18968e2aaa28a6299119d03",
        "HYCW225-USBC06-151B",
        None,
        1,
    ),
    "HYCW145": (
        "79c6e6cc069823ef91352b3d5623cd2be8e176d46317c319b434662bc2ed5e49",
        "HYCW145-USBC06-141B",
        None,
        1,
    ),
    "HYCW243": (
        "ba7d6b971093748b8e43c5febc61991fe3cb6ab23782754c83f00837ca052e4c",
        "HYCW243-USBC06-890B",
        None,
        1,
    ),
    "BSQT": (
        "c6b57e224873a6759209e12f52f14429a3ac523bd942cfb04dce08d176afa144",
        "Type-C-6P-BSQT-6.0",
        "A1",
        1,
    ),
    "KUSBX": (
        "c90e7c8ac0c08b4174f1a4747a53eae64e62f8b4fa63522f7f252a42bc555c22",
        "KUSBX-SMT-CS-6-BTR",
        None,
        1,
    ),
    "UJC": (
        "b5f06507f6ac6d4ebb7ee417cbfb35ad82ce3854a52720c89f09d29a0a2de1e0",
        "UJC-HP-3-SMT-TR",
        "2026-08-31",
        2,
    ),
}
# Catalogue code, model, manufacturer and document form a single binding.
BINDINGS = {
    "C3151650": (
        "USB4125-GF-A",
        "GCT",
        "USB4125",
        "ordering_grid",
        "订购表无后缀，壳脚名义伸长 1.00 mm。S 的公差 ±0.25 mm。",
    ),
    "C5246813": (
        "USB4125-GF-A-0190",
        "GCT",
        "USB4125",
        "ordering_grid",
        "订购表 0190 后缀，壳脚名义伸长 1.90 mm。S 的公差 ±0.25 mm。",
    ),
    "C5438410": (
        "USB4135-GF-A",
        "GCT",
        "USB4135",
        "ordering_grid",
        "图纸引脚表标注 SHELL / GND。缺四个固定脚与库编号的一一对应及实际接网证据。",
    ),
    "C709355": (
        "KH-TYPE-C-6P",
        "kinghelm(金航标)",
        "KH",
        "title",
        "四脚插型，仅属本料号。不可移用至 W.SMT 或 W.STM 后缀。",
    ),
    "C283540": ("TYPE-C-31-M-17", "韩国韩荣", "HRO", "title", "图签 -17，不可套用于 -29。"),
    "C2880644": (
        "U262-061N-4BF713",
        "XKB Connection(中国星坤)",
        "XKB",
        "description_conflict",
        "型号相同，图签描述为 PLUG，检索字段为 Female，需核对。",
    ),
    "C2686967": (
        "GT-USB-7042",
        "G-Switch(品赞)",
        "GSwitch",
        "model_conflict",
        "图签模号多 A 后缀。仅作冲突线索，不能认定为该版本的精确图纸。",
    ),
    "C3034190": (
        "HYCW225-USBC06-151B",
        "HOAUC(华宇创)",
        "HYCW225",
        "title",
        "图示双耳中心距 15.10 ±0.04 mm。",
    ),
    "C3034188": (
        "HYCW145-USBC06-141B",
        "HOAUC(华宇创)",
        "HYCW145",
        "title",
        "图示双耳中心距 14.10 ±0.04 mm。",
    ),
    "C3034192": (
        "HYCW243-USBC06-890B",
        "HOAUC(华宇创)",
        "HYCW243",
        "title",
        "推荐孔为 Ø0.80 mm 圆孔。",
    ),
    "C53431226": (
        "Type-C-6P-BSQT-6.0",
        "CAX(创都)",
        "BSQT",
        "item_name",
        "品名匹配，料号栏为 6P-BS-6.0全贴。保留两枚独立固定焊盘。",
    ),
    "C7212849": (
        "KUSBX-SMT-CS-6-BTR",
        "Kycon",
        "KUSBX",
        "ordering_grid",
        "型号与规格页相符。描述包含穿板壳脚，示意图未给推荐槽孔公差。",
    ),
    "C3198015": (
        "UJC-HP-3-SMT-TR",
        "CUI",
        "UJC",
        "manufacturer_unverified",
        "图签供应方 SAME SKY，目录为 CUI。型号字符串一致，尚不能核定厂商与版本沿用，仅作条件核对。",
    ),
}


def drawing_for(row, verified):
    """Bind only the document actually reviewed. Never fall back to a similar name."""
    link = BINDINGS.get(row["code"])
    if link is None:
        return None
    model, maker, key, match, note = link
    if row["model"] != model or row["manufacturer"] != maker:
        raise ValueError(f"{row['code']} 的型号或厂商不同，须重新核对图签")
    checksum, title, revision, page = DOCUMENTS[key]
    if key not in verified:
        return None
    if verified[key] != checksum:
        raise ValueError(f"{key} 摘要与本轮图签记录不符，须重新核对图纸版本")
    return {
        "name": key,
        "model": title,
        "revision": revision,
        "page": page,
        "match": match,
        "note": note,
        "sha256": checksum,
        "approved": False,
    }


def _measured(item, key):
    return pcb_mil_to_mm(item[key])


def _pins(pads):
    return sorted(pads, key=lambda p: (p["x"], p["y"], p["padId"]))


def _two_rows(tabs):
    ordered = sorted(tabs, key=lambda p: (-p["y"], p["x"], p["padId"]))
    return _pins(ordered[:2]), _pins(ordered[2:])


def _mm_between(a, b, key):
    return abs(_measured(a, key) - _measured(b, key))


def _tab_kind(pad):
    if pad.get("holeType") == "SLOT" and pad["plated"]:
        return "plated_slot"
    if pad.get("holeType") is None and pad["layerIds"] == [1] and pad["shape"] == "RECT":
        return "smt_rect"
    return "other"


def _extent(pad):
    if pad["rotation"] % 90:
        raise ValueError("图纸扩展对照仅支持正交焊盘")
    w, h = (_measured(pad, k) for k in ("width", "height"))
    return (h, w) if pad["rotation"] % 180 else (w, h)


def _check_grid(check, tabs, widths, pitches):
    horizontal, vertical = pitches
    top, bottom = _two_rows(tabs)
    for row in (top, bottom):
        for pad in row:
            w, h = _extent(pad)
            check(pad["padId"] + " 宽", widths[0], w)
            check(pad["padId"] + " 高", widths[1 if row is top else 2], h)
        check(" / ".join(p["padId"] for p in row) + " 横距", horizontal, _mm_between(*row, "x"))
    for a, b in zip(top, bottom, strict=True):
        check(a["padId"] + " / " + b["padId"] + " 纵距", vertical, _mm_between(a, b, "y"))


def usb4125_grid(drawing, geometry, base):
    """Rebuild the B4 callouts independently, then measure the remaining spans.

    A6 page 1, recommended PCB layout. Centers refer to annular lands,
    never the possible offset of a slot in the source. 2.60 has no
    verified board edge reference in the receipt and is not tested here.
    """
    if not drawing or drawing["name"] != "USB4125":
        return None
    checksum, _, revision, page = DOCUMENTS["USB4125"]
    if (drawing.get("sha256"), drawing.get("revision"), drawing.get("page")) != (
        checksum,
        revision,
        page,
    ):
        raise ValueError("USB4125 的版次、页码或摘要变化")
    labels = ["B12", "B9", "A5", "B5", "A9", "A12"]
    pads = geometry["pads"]
    contacts = _pins([r for r in pads if r["padNumber"] in labels])
    tabs = [r for r in pads if r["padNumber"] not in labels]
    if (
        len(contacts) != 6
        or len(tabs) != 4
        or len({p["padId"] for p in pads}) != 10
        or [p["padNumber"] for p in contacts] != labels
        or any(_tab_kind(p) != "smt_rect" for p in contacts)
        or any(
            _tab_kind(t) != "plated_slot" or t["shape"] != "OVAL" or not t.get("slotSize")
            for t in tabs
        )
    ):
        raise ValueError("USB4125 的六触点与四处固定脚槽需重新核对")
    existing = {}
    for idx, p in enumerate(contacts):
        w, h = _extent(p)
        existing[p["padId"] + " 焊盘长"] = (1.2, h)
        existing[p["padId"] + " 焊盘宽"] = ((0.80, 0.76, 0.70, 0.70, 0.76, 0.80)[idx], w)
    for pad in tabs:
        existing[pad["padId"] + " 槽长"] = (1.2, _measured(pad["slotSize"], "length"))
        existing[pad["padId"] + " 槽宽"] = (0.6, _measured(pad["slotSize"], "width"))
    if (
        not base
        or base["page"] != page
        or base["drawing_contacts"] != labels
        or base["library_contacts"] != labels
        or base["contact_labels_match"] is not True
        or len(base["dimensions"]) != len(existing)
        or {d["dimension"] for d in base["dimensions"]} != set(existing)
    ):
        raise ValueError("USB4125 的原有触点或槽孔项目不全")
    for row in base["dimensions"]:
        nominal, observed = existing[row["dimension"]]
        delta = Decimal(str(observed)) - Decimal(str(nominal))
        if (
            row["drawing_mm"] != nominal
            or row["library_mm"] != round(observed, 8)
            or row["delta_mm"] != round(float(delta), 8)
            or row["tolerance_mm"] != 0.05
            or row["within_tolerance"] is not (abs(delta) <= Decimal("0.05"))
        ):
            raise ValueError("USB4125 原有项目与原始几何复算不一致 · " + row["dimension"])
    outside = sum(not r["within_tolerance"] for r in base["dimensions"])
    if base.get("outside_tolerance") != outside:
        raise ValueError("USB4125 的基础项目超差计数有变")

    extra = []

    def measure(title, mm, actual, *refs):
        diff = Decimal(str(actual)) - Decimal(str(mm))
        extra.append(
            {
                "dimension": title,
                "pad_ids": [p["padId"] for p in refs],
                "drawing_mm": mm,
                "library_mm": float(actual),
                "delta_mm": float(diff),
                "tolerance_mm": 0.05,
                "within_tolerance": abs(diff) <= Decimal("0.05"),
            }
        )

    def ordinate(p, key):
        return Decimal(str(_measured(p, key)))

    for i, width in enumerate((5.50, 3.04, 1.00)):
        left, right = contacts[i], contacts[-1 - i]
        measure("触点横距", width, ordinate(right, "x") - ordinate(left, "x"), left, right)
    top, bottom = _two_rows(tabs)
    for a, b in (top, bottom):
        for p in (a, b):
            w, h = _extent(p)
            measure("固定脚外铜宽", 1.10, w, p)
            measure("固定脚外铜高", 1.70, h, p)
        measure("固定脚横距", 8.64, ordinate(b, "x") - ordinate(a, "x"), a, b)
    for a, b, contact in zip(top, bottom, (contacts[0], contacts[-1]), strict=True):
        measure("固定脚排距", 3.80, ordinate(a, "y") - ordinate(b, "y"), a, b)
        contact_top = ordinate(contact, "y") + Decimal(str(_extent(contact)[1])) / 2
        measure("触点上沿到近排固定脚中心", 0.68, contact_top - ordinate(a, "y"), contact, a)
    more = sum(not d["within_tolerance"] for d in extra)
    return {
        "source": "GCT USB4125 A6 · 第 1 页推荐 PCB 布局",
        "method": "外铜中心与钻孔中心分开。0.68 按两端触点上沿到近排固定脚外铜中心逐侧核对。未将 2.60 解释为板边要求。",
        "base_dimensions_rechecked": len(existing),
        "dimensions": extra,
        "outside_tolerance": more,
        "total_outside": outside + more,
        "total_count": len(extra) + len(existing),
        "write_allowed": False,
    }


def grid_totals(rows):
    return {
        row["code"]: {
            k: layout[k] for k in ("base_dimensions_rechecked", "total_outside", "total_count")
        }
        for row in rows
        if (layout := (row.get("drawing_check") or {}).get("additional_grid"))
    }


def supplemental_check(drawing, geometry):
    """Compare drawing callouts with each physical land, not the bounding box.

    Values from the Recommended PCB Layout, not nominal pin dimensions. The
    Kycon sheet has no comparable land schedule. No terminal assignment,
    actual net, axis height, datum or insertion depth is inferred here.
    """
    if not drawing or drawing["name"] not in {"USB4135", "UJC", "KUSBX"}:
        return None
    key = drawing["name"]
    labels = ["B12", "B9", "A5", "B5", "A9", "A12"]
    pads = geometry["pads"]
    contacts = _pins([r for r in pads if r["padNumber"] in labels])
    tabs = [r for r in pads if r["padNumber"] not in labels]
    if len(contacts) != 6 or len(tabs) != 4 or len({p["padId"] for p in pads}) != 10:
        raise ValueError(f"{key} 推荐焊盘与当前回执无法一一核对")
    dimensions = []

    def check(label, drawing_mm, measured):
        tolerance = 0.05  # PCB layout tolerance stated on both compared drawings
        delta = measured - drawing_mm
        dimensions.append(
            {
                "dimension": label,
                "drawing_mm": drawing_mm,
                "library_mm": round(measured, 9),
                "delta_mm": round(delta, 9),
                "tolerance_mm": tolerance,
                "within_tolerance": abs(delta) <= tolerance,
            }
        )

    if key != "KUSBX":
        width, depth = ([0.8, 0.76, 0.70], 1.2) if key == "USB4135" else ([0.9, 0.8, 0.7], 1.15)
        for p, w in zip(contacts, width + width[::-1], strict=True):
            actual_w, actual_h = _extent(p)
            name = p["padId"] + " " + p["padNumber"]
            check(name + " 宽", w, actual_w)
            check(name + " 长", depth, actual_h)
        for i, pitch in enumerate([5.5, 3.04, 1.0]):
            left, right = contacts[i], contacts[-1 - i]
            check(
                left["padId"] + " / " + right["padId"] + " 横距",
                pitch,
                _mm_between(left, right, "x"),
            )
        if key == "USB4135":
            _check_grid(check, tabs, (1.8, 1.35, 1.5), (10.25, 3.58))
            top, _ = _two_rows(tabs)
            for p, t in zip((contacts[0], contacts[-1]), top, strict=True):
                gap = (
                    _measured(p, "y") - _extent(p)[1] / 2 - (_measured(t, "y") - _extent(t)[1] / 2)
                )
                check(t["padId"] + " 下边与触点下边的高度差", 0.13, gap)
        else:
            _check_grid(check, tabs, (1.0, 1.7, 1.7), (8.64, 3.8))
            for land in tabs:
                slot = land.get("slotSize")
                if slot and land.get("holeType") == "SLOT":
                    check(land["padId"] + " 金属化槽短轴", 0.50, _measured(slot, "width"))
                    check(land["padId"] + " 金属化槽长轴", 1.20, _measured(slot, "length"))
    expect = "smt_rect" if key == "USB4135" else "plated_slot"
    seen = [p["padNumber"] for p in contacts]
    return {
        "page": drawing["page"],
        "drawing_contacts": labels if key != "KUSBX" else [],
        "library_contacts": seen,
        "contact_labels_match": seen == labels if key != "KUSBX" else None,
        # The drawing's signal table is an independent requirement. Never
        # turn it into the net of an observed pad or resolve the shell IDs.
        "drawing_signals": {
            "B12": "GND",
            "B9": "VBUS",
            "A5": "CC1",
            "B5": "CC2",
            "A9": "VBUS",
            "A12": "GND",
            "SHELL": "GND",
        }
        if key == "USB4135"
        else None,
        "dimensions": dimensions,
        "outside_tolerance": sum(not v["within_tolerance"] for v in dimensions),
        "tab_details": [
            {
                "id": p["padId"],
                "number": p["padNumber"],
                "type": _tab_kind(p),
                "net": None,
                "assignment": None,
            }
            for p in tabs
        ],
        "tabs_checked": all(_tab_kind(p) == expect for p in tabs),
        "caveats": {
            "USB4135": "推荐焊盘可比对。四个面贴固定脚与库编号的逐一映射及实际网络尚无证据。",
            "UJC": "图签厂商不同。第 2 页指定 0.8 mm 板厚，若为同版需复核触点长度与槽孔尺寸。",
            "KUSBX": "规格页只说明穿板壳脚，不为槽孔尺寸、金属化或引脚顺序提供确认。",
        }[key],
    }
