"""Small, reproducible dimension excerpts for a clean offline installation.

Only dimensional facts are included. No drawing, device library, external
address or customer project is bundled. A full local survey can replace the
excerpts at runtime. Neither path has any authority to build an exchange.
"""

from math import hypot, sqrt

from ..core.units import pcb_mil_to_mm
from ..mechanical.port import ASSEMBLY_CLEARANCE_MM
from .b5_drawings import DOCUMENTS
from .port_survey import hole_registration

# Document page indices start at one. Distinguish a physical file page from
# its printed page number. The two USB-IF documents have different pagination.
_PANEL = {
    "Takachi": (
        "0ebc249bf3ade8c22cbd762a9b90f891a06fe7975ec0ab65d16c2b9983e494eb",
        "TAKACHI RPA-4B-1F",
        [1, 2, 6],
        "装配、A-A 剖面、C 面板正视。底板与面板各厚 2。左孔 12 × 7.6，R3，孔心距下舌片底 11.8。",
    ),
    "RPAcat": (
        "c0c1f9f8d7294326670a31e71129cda4610b05cd02d1766454a729fdb7a9a051",
        "TAKACHI RPA 系列图册 · 页脚 RPA-2",
        [5],
        "RPA-4B-1F 一栏支柱标称高度 6.5。图册示例，支柱公差缺失。",
    ),
    "USB4125": (
        DOCUMENTS["USB4125"][0],
        "GCT USB4125 A6",
        [1],
        "侧视外高 3.16。插合示意肩距 1.85。按标题栏两位小数通用公差各取 ±0.25。",
    ),
    "USB4135": (
        DOCUMENTS["USB4135"][0],
        "GCT USB4135 A2",
        [1],
        "正视安装脚底到中心线 1.68，插合示意肩距 1.85。各按图签 X.XX 通用公差 ±0.25。外高 3.25 不用于推轴心。",
    ),
    "USB_IF": (
        "304464f84e4428fb4a04a78cddce7c1b0dbe7c41d60915e846b79683e19d524f",
        "USB-IF Compliance Document Rev 2.0 · 图 B-2，印刷页 44",
        [53],
        "USB 2.0 / Power-Only 插头。宽 8.25 ±0.03，高 2.40 ±0.03，长 6.65 ±0.10。包胶最大 12.35 × 6.5。",
    ),
}


def panel_sources(verified=None, *, receiver="USB4125"):
    """Never attribute the excerpt to a different local file of the same name."""
    if receiver not in ("USB4125", "USB4135"):
        raise ValueError("此条件算例缺少对应的母座图纸")
    result = []
    for name in ("Takachi", "RPAcat", receiver, "USB_IF"):
        checksum, title, pages, facts = _PANEL[name]
        local = None if verified is None else verified.get(name)
        if local is not None and local != checksum:
            raise ValueError(f"{name} 与插头算例所用版本的摘要不符，请重新核查图纸")
        result.append(
            {
                "name": name,
                "title": title,
                "file_pages": list(pages),
                "dimensions_mm": facts,
                "sha256": checksum,
                "local_hash_match": True if local else None,
            }
        )
    return result


def panel_conditions(*, receiver="USB4125"):
    """A conditional stack. Independent of the synthetic B5 board and old shell."""
    sources = panel_sources(receiver=receiver)
    direct = receiver == "USB4135"
    return {
        "receiver": receiver,
        "aperture_mm": [12.0, 7.6, 3.0],
        "opening_z_mm": 11.8,
        "base_mm": 2.0,
        "wall_mm": 2.0,
        "standoff_mm": 6.5,
        "board_mm": 1.6,
        "board_uncertainty_mm": 0.16,
        "axis_basis": "feet_to_center" if direct else "half_assumed",
        "axis_mm": 1.68 if direct else 3.16 / 2,
        "axis_uncertainty_mm": 0.25 if direct else 0.25 / 2,
        "body_height_mm": 3.25 if direct else 3.16,
        "body_uncertainty_mm": 0.25,
        "tip_nominal_mm": [8.25, 2.40, 6.65],
        "tip_uncertainty_mm": [0.03, 0.03, 0.10],
        "overmold_max_mm": [12.35, 6.50],
        "shoulder_mm": 1.85,
        "shoulder_uncertainty_mm": 0.25,
        "reserve_mm": ASSEMBLY_CLEARANCE_MM,
        "sources": [
            f"{r['title']}，文件第 {'、'.join(map(str, r['file_pages']))} 页" for r in sources
        ],
        "conditions": [
            "只看 C 面板左一孔，沿 Y 偏移默认 0。假设面板下端舌片与底板外底齐平。",
            "假设试验板厚 1.60 ±0.16 mm，母座安装脚贴平。"
            + (
                "轴高取图纸正视图安装脚底至中心线。"
                if direct
                else "假设轴线在外高的一半，图纸未确认该轴高。"
            ),
            "直线插入，金属端取最大外接矩形。支柱、面板和底板只取标称值。装配预留为项目规则。",
            "轴向默认口沿与面板内表面齐平。肩距按插合示意独立取值，未再叠加插头长度公差。",
            "缺实际口沿位置、插深、包胶过渡段、焊料高度和完整公差。未核对整机装配。",
        ],
        "measured_legacy_shell": False,
    }


def panel_measurement(data, standoff, lateral=0.0):
    """Exact 2D signed distance to the rounded slot, conditional on a straight stroke."""
    if type(standoff) not in (float, int) or not 0 <= standoff <= 50:
        raise ValueError("支柱高度超出条件算例范围")
    if type(lateral) not in (float, int) or not -2.5 <= lateral <= 2.5:
        raise ValueError("横向偏移超出条件算例范围")
    w, h, r = data["aperture_mm"]
    tip = [x + t for x, t in zip(data["tip_nominal_mm"], data["tip_uncertainty_mm"], strict=True)]
    z0 = data["base_mm"] + data["board_mm"] + data["axis_mm"]
    dz = z0 + standoff - data["opening_z_mm"]
    span = data["board_uncertainty_mm"] + data["axis_uncertainty_mm"]
    reserve = data["reserve_mm"]

    def corner(dim):
        u = dim[0] / 2 + abs(lateral) - (w / 2 - r)
        v = dim[1] / 2 + abs(dz) + span - (h / 2 - r)
        return r - hypot(max(0, u), max(0, v)) - min(0, max(u, v))

    # Erode the slot by the reserved clearance. At the far corner, the
    # positive distances beyond the straight edges must fit one circle.
    u = tip[0] / 2 - (w / 2 - r)
    v = tip[1] / 2 + span - (h / 2 - r)

    def limit(fixed, other):
        disc = (r - reserve) ** 2 - max(0, fixed) ** 2
        if disc < 0:
            return None
        result = sqrt(disc) - other
        return result if result >= 0 else None

    critical = limit(u + abs(lateral), v)
    center = data["opening_z_mm"] - z0
    low = center - critical if critical is not None else None
    high = center + critical if critical is not None else None
    clear = corner(tip)
    mold = data["overmold_max_mm"]
    intrusion = data["wall_mm"] - data["shoulder_mm"]
    return {
        "standoff_mm": standoff,
        "lateral_mm": lateral,
        "lateral_limit_mm": limit(v + abs(dz), u),
        "center_z_mm": round(z0 + standoff, 8),
        "z_error_mm": round(dz, 8),
        "span_mm": span,
        "tip_max_mm": tip,
        "corner_mm": round(clear, 8),
        "remaining_mm": round(clear - reserve, 8),
        # Do not authorize a point outside a bound because its margin
        # happens to round to zero in the display.
        "clear": low is not None and low <= standoff <= high,
        "shoulder_intrusion_mm": round(intrusion, 8),
        "partial_worst_intrusion_mm": round(intrusion + data["shoulder_uncertainty_mm"], 8),
        "overmold_side_mm": round((w - mold[0]) / 2 - abs(lateral), 8),
        "overmold_corner_mm": round(corner(mold), 8),
        "critical_low_mm": low,
        "critical_high_mm": high,
        "centered_mm": round(center, 8),
    }


def shoulder_measurement(data, recess):
    """Signed position of the entering shoulder at mating, before any taper.

    X=0 is the outer face. Positive X points into the box. Only the GCT
    mating dimension varies. Any possible intrusion still requires a check
    of the transition to the overmold, even at the small-incursion limit.
    """
    if type(recess) not in (float, int) or not -1 <= recess <= 1:
        raise ValueError("口沿偏移超出条件算例范围")
    mouth = data["wall_mm"] + recess
    nominal = mouth - data["shoulder_mm"]
    uncertainty = data["shoulder_uncertainty_mm"]
    low = round(nominal - uncertainty, 8)
    high = round(nominal + uncertainty, 8)
    return {
        "recess_mm": recess,
        "mouth_x_mm": round(mouth, 8),
        "shoulder_x_mm": round(nominal, 8),
        "low_mm": low,
        "high_mm": high,
        "state": "outside" if high < 0 else "inside" if low > 0 else "boundary",
        "body_enters_panel": recess < 0,
        "writable": False,
    }


def _receiver_example(verified, receiver):
    data = panel_conditions(receiver=receiver)
    sample = panel_measurement(data, data["standoff_mm"])
    return {
        "conditions": data,
        "source_records": panel_sources(verified, receiver=receiver),
        "nominal": sample,
        "shoulder": shoulder_measurement(data, 0.0),
        "limits": [
            panel_measurement(data, sample["critical_high_mm"] + x) for x in (-0.01, 0, 0.01)
        ],
        "writable": False,
    }


def panel_example(verified=None):
    return {
        **_receiver_example(verified, "USB4125"),
        "direct_axis": _receiver_example(verified, "USB4135"),
    }


# Selected raw readings (mil). They are not full footprints or board coordinates.
_RIGHT = "Surface Mount, Right Angle"
_REFERENCE = [
    ("C2880644", "XKB", "U262-061N-4BF713", _RIGHT, "96a1651f", "24f080019cd4"),
    ("C2686967", "G-Switch", "GT-USB-7042", "Laminated board", "1e3ef0fc", "632cc870cc48"),
    ("C2688790", "金航标", "KH-TYPE-C-W.SMT-6P", _RIGHT, "86b87439", "a17aea3290e8"),
    ("C2919646", "金航标", "KH-TYPE-C-W.STM-6P-T", _RIGHT, "5361c743", "5120e243b753"),
    ("C2689836", "元迪", "TYPE-602A-T3", _RIGHT, "34eea62c", "1a48f93cc797"),
    ("C19274013", "虹成电子", "HC-TYPE-C-6P-012A", _RIGHT, "fb484fb1", "c0b4ad09f17b"),
    (
        "C42463335",
        "连欣科技",
        "TYPE-C-6PIN XUBF-0331-0628",
        "Surface Mount,Vertical",
        "fb484fb1",
        "c0b4ad09f17b",
    ),
]
_PINS = ("B12", "B9", "A5", "B5", "A9", "A12")
_HOLES = {
    "C2880644": (
        {"e31": [-270.475, -235.31, 31.496], "e32": [270.475, -235.31, 31.496]},
        [
            -364.173,
            -281.377,
            -215,
            -281.377,
            -215,
            -30.584,
            215.472,
            -30.584,
            215.472,
            -281.377,
            364.173,
            -281.377,
        ],
    ),
    "C2686967": (
        {"e33": [-270.475, -226.38, 31.496], "e34": [270.475, -226.38, 31.496]},
        [
            -255.905,
            -370.078,
            -214.566,
            -370.078,
            -214.566,
            -27.559,
            214.567,
            -27.559,
            214.567,
            -370.078,
            259.842,
            -370.078,
        ],
    ),
}
_BBOX = {
    "C2688790": [-230.436, -186.104, 232.798, 132.945],
    "C2919646": [-225.298, -186.105, 227.656, 132.945],
    "C2689836": [-224.313, -186.104, 226.676, 91.613],
}


def reference_excerpt():
    """A few labelled measurements, explicitly distinct from a fresh catalogue recount."""
    items = []
    for code, make, model, mount, uid, receipt in _REFERENCE:
        coordinates = []
        circles = None
        edges = None
        if code in _HOLES:
            circles, edge = _HOLES[code]
            edges = [edge]
            xs = (-108.265, -59.845, -19.685, 19.685, 59.845, 108.265)
            ws = (31.496, 29.921, 27.559, 27.559, 29.921, 31.496)
            coordinates = [(n, x, 0, w, 43.307, 0) for n, x, w in zip(_PINS, xs, ws, strict=True)]
        elif code in _BBOX:
            xs = (-108.275, -59.855, -19.685, 19.685, 59.845, 108.265)
            coordinates = [
                (n, x, 70.865, 31.496, 55.118, 0) for n, x in zip(_PINS, xs, strict=True)
            ]
            coordinates.extend(
                [
                    ("7", 194.685, 70.865, 47.244, 76.772, 90),
                    ("8", 194.685, -70.865, 62.992, 76.772, 90),
                    ("9", -194.685, -70.865, 62.992, 76.772, 90),
                    ("10", -194.685, 70.865, 47.244, 76.772, 90),
                ]
            )
        pads = [
            {"pin": n, "x": x, "y": y, "w": w, "h": h, "angle": rot, "shape": "RECT"}
            for n, x, y, w, h, rot in coordinates
        ]
        conflict = []
        if circles:
            conflict = ["有独立定位孔和板边切口，超出支持范围"]
        if "Vertical" in mount:
            conflict.append("目录标为立式，超出卧式支持范围")
        missing = ["原板身份和实际网络", "原壳实测、插接面基准、轴高和有效插深"]
        if not circles:
            missing.extend(["独立图纸及完整库关联", "固定脚用途及实际接网", "孔槽和板边要求"])
        items.append(
            {
                "code": code,
                "model": model,
                "manufacturer": make,
                "mount": mount,
                "uuid": uid,
                "geometry_sha256": receipt,
                "pads": pads,
                "circles_mil": circles,
                "edges_mil": edges,
                "bbox_mil": _BBOX.get(code),
                "status": "blocked" if conflict else "review",
                "conflicts": conflict,
                "missing": missing,
                "pad_count": 6 if circles else 10,
                "write_allowed": False,
                "top_only": True,
                "excerpt": True,
            }
        )
    register = []
    for item in items[:2]:
        register.append(
            hole_registration(
                [{"padNumber": p["pin"], "x": p["x"], "y": p["y"]} for p in item["pads"]],
                item["circles_mil"],
            )
        )
    errors = [
        round(abs(a["distance_mm"] - b["distance_mm"]), 10)
        for a, b in zip(*(r["holes"] for r in register), strict=True)
    ]
    pairs = [
        {
            "from": items[0]["code"],
            "to": items[1]["code"],
            "registration": register,
            "holes": [{"residual_mm": v} for v in errors],
            "status": "blocked",
            "conflicts": ["定位孔偏移，板边切口也不同"],
            "same_pad_records": True,
            "same_uuid": False,
            "write_allowed": False,
        }
    ]
    for code in ("C2919646", "C2689836"):
        deltas = [pcb_mil_to_mm(b - a) for a, b in zip(_BBOX["C2688790"], _BBOX[code], strict=True)]
        pairs.append(
            {
                "from": "C2688790",
                "to": code,
                "status": "review",
                "conflicts": [],
                "same_pad_records": True,
                "same_uuid": False,
                "same_body_bbox": False,
                "body_bbox_delta_mm": dict(
                    zip(("minX", "minY", "maxX", "maxY"), deltas, strict=True)
                ),
                "write_allowed": False,
            }
        )
    pairs.append(
        {
            "from": "C19274013",
            "to": "C42463335",
            "same_uuid": True,
            "same_pad_records": True,
            "status": "blocked",
            "conflicts": ["目录安装方式不一致，卧式与立式不能直接互换"],
            "write_allowed": False,
        }
    )
    return {
        "full": False,
        "summary": {"codes": len(items)},
        "items": items,
        "pairs": pairs,
        "panel": panel_example(),
        "scope": "内置少量尺寸摘录，未读取完整库回执。UUID 和 SHA-256 仅显示前缀。",
    }
