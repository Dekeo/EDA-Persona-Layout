"""Explicit A4 drawing for the built-in TLC555 circuits. Dimensions are SCH grid units."""

from itertools import pairwise

from ..core.models import BBox, NetLabel, Point2D, WireSegment
from ..core.units import sch_unit_to_mm as mm
from ..placement.breath555 import RING_LEDS


def draw_reference(design, profile):
    layout = design.metadata.get("reference_layout")
    source = getattr(design, "_eprj3_source", None)
    if (
        layout not in ("breath555", "breath555_ring")
        or profile.profile_name not in ("modular_netlabel", "teaching_standard")
        or not profile.use_module_boxes
        # Switching assembly mode keeps our electrical symbols. Never apply their
        # coordinates to an imported sheet or to real catalogue package pins.
        or (source and (source.sheet_path or not design.metadata.get("sch_symbols")))
    ):
        return None
    ring = layout == "breath555_ring"
    # A sheet has its own visual sections. Keep the electrical module names used by placement.
    sections = [
        ("01   USB Type-C 输入", (20, 530, 315, 805), "CC1 / CC2 独立下拉 · 仅取电"),
        ("02   TP4056 充电管理", (325, 530, 830, 805), "D2 充电指示 · R3 设定充电电流"),
        ("03   单节锂电池接口", (840, 530, 1150, 805), "J2 接带保护的 1S 电池"),
        ("04   电源开关", (20, 210, 200, 520), "BAT → VIN"),
        ("05   TLC555 振荡器", (210, 210, 635, 520), "R5、R6 与 C3 设定周期 · RAMP 取自定时电容"),
        (
            "06   LED 驱动" + ("与八灯阵列" if ring else ""),
            (645, 210, 1150, 520),
            "八路独立串联电阻" if ring else "R7 设定发射极电流",
        ),
    ]
    parts = {
        "J1": ("usb", 80, 660),
        "R1": ("resistor", 190, 680),
        "R2": ("resistor", 190, 640),
        "U1": ("charger", 610, 660),
        "C1": ("capacitor_v", 360, 650),
        "R4": ("resistor", 440, 630),
        "D2": ("led", 510, 630),
        "R3": ("resistor_v", 710, 590),
        "J2": ("battery", 920, 660),
        "C2": ("capacitor_v", 1070, 660),
        "S1": ("switch", 110, 370),
        "U2": ("timer", 430, 360),
        "C5": ("capacitor_v", 250, 410),
        "C3": ("polar_v", 300, 300),
        "C4": ("capacitor_v", 510, 310),
        "R5": ("resistor_v", 570, 420),
        "R6": ("resistor_v", 570, 320),
        "Q1": ("darlington", 700, 280),
        "R7": ("resistor", 810, 240),
    }
    if ring:
        for i, ref in enumerate(RING_LEDS):
            x = 760 + i * 50
            parts[f"R{i + 8}"] = ("resistor_v", x, 430)
            parts[ref] = ("led_v", x, 360)
    else:
        parts["D1"] = ("led_v", 980, 390)
    holes = [c for c in design.components if c.role == "mounting_hole"]
    if holes:
        sections.append(("机械安装孔", (20, 40, 440, 185), "NPTH · 与电气网络隔离"))
        for i, c in enumerate(holes):
            parts[c.designator] = ("hole", 80 + 100 * i, 110)
    if set(parts) != {c.designator for c in design.components} or len(holes) > 4:
        return None
    # Both horizontal symbols have the same 60-unit pin span. Place the
    # supply-side element first, without changing the PCB or panel openings.
    indicator = {
        ref: {p.number: p.net for p in design.get_component(ref).pins} for ref in ("R4", "D2")
    }
    if indicator == {"R4": {"1": "IND", "2": "CHG"}, "D2": {"2": "VBUS", "1": "IND"}}:
        parts["D2"] = ("led", 440, 630)
        parts["R4"] = ("resistor", 510, 630)

    def point(x, y):
        return Point2D(x=mm(x), y=mm(y))

    for c in design.components:
        _, x, y = parts[c.designator]
        c.sch_pos, c.sch_rotation = point(x, y), 0
    design.metadata["sch_symbols"] = {r: kind for r, (kind, _, _) in parts.items()}
    design.metadata["schematic_spacing_factor"] = 1.0
    design.wires, design.net_labels = [], []

    def wire(net, *vertices, label=None, right=False):
        for a, b in pairwise(vertices):
            design.wires.append(WireSegment(net_name=net, start=point(*a), end=point(*b)))
        if label is not None:
            design.net_labels.append(
                NetLabel(net_name=net, pos=point(*vertices[label]), align_right=right)
            )

    # A branch is always an endpoint of every incident segment.
    wire("VBUS", (120, 720), (260, 720), (260, 750), label=-1)
    wire("VBUS", (120, 700), (260, 700), (260, 720))
    wire("CC1", (120, 670), (140, 670), (140, 680), (160, 680), label=2)
    wire("CC2", (120, 650), (140, 650), (140, 640), (160, 640), label=2)
    wire("GND", (220, 680), (260, 680), (260, 640), (260, 600), (260, 580), label=-1)
    wire("GND", (220, 640), (260, 640))
    wire("GND", (120, 620), (130, 620), (130, 600), (260, 600))
    wire("GND", (120, 600), (130, 600))

    wire("VBUS", (360, 750), (360, 700), (400, 700), (520, 700), (560, 700), label=0)
    wire("VBUS", (360, 700), (360, 680))
    wire("VBUS", (400, 700), (400, 630), (410, 630))
    wire("VBUS", (520, 700), (520, 680), (560, 680))
    wire("GND", (360, 620), (360, 580), label=-1)
    wire("IND", (470, 630), (480, 630))
    wire("CHG", (540, 630), (560, 630))
    wire("BAT", (660, 700), (780, 700), (780, 750), label=-1)
    wire("PROG", (660, 620), (710, 620))
    wire("GND", (660, 670), (780, 670), (780, 650), (780, 560), (710, 560), (610, 560), (610, 590))
    wire("GND", (660, 650), (780, 650))
    wire("GND", (780, 560), (780, 540), label=-1)

    wire("BAT", (960, 690), (1000, 690), (1000, 720), (1070, 720), (1070, 750), label=-1)
    wire("BAT", (1070, 720), (1070, 690))
    wire("GND", (960, 630), (1000, 630), (1000, 600), (1070, 600), (1070, 580), label=-1)
    wire("GND", (1070, 630), (1070, 600))
    wire("BAT", (80, 370), (60, 370), (60, 440), label=-1)
    wire("VIN", (140, 370), (160, 370), (160, 440), label=-1)

    wire("VIN", (250, 440), (250, 450), (410, 450), (450, 450), (570, 450))
    wire("VIN", (410, 450), (410, 430))
    wire("VIN", (450, 430), (450, 450), (450, 470), label=-1)
    wire("GND", (250, 380), (250, 360), label=-1)
    wire("GND", (430, 290), (430, 270), label=-1)
    wire("CTRL", (480, 340), (510, 340))
    wire("GND", (510, 280), (510, 270), label=-1)
    wire("DIS", (570, 390), (570, 380), (570, 350))
    wire("DIS", (480, 380), (570, 380))
    wire("RAMP", (380, 380), (340, 380), (340, 340), (380, 340))
    wire(
        "RAMP",
        (250, 330),
        (300, 330),
        (300, 340),
        (340, 340),
        (340, 250),
        (570, 250),
        (570, 290),
        label=0,
    )
    wire("GND", (300, 270), (300, 250), label=-1)

    wire("RAMP", (650, 280), (670, 280), label=0)
    wire("EMIT", (720, 240), (780, 240))
    wire("GND", (840, 240), (860, 240), (860, 230), label=-1)
    if ring:
        xs = [parts[r][1] for r in RING_LEDS]
        wire("VIN", (xs[0], 480), *((x, 470) for x in xs), label=0)
        wire("LEDK", (720, 320), *((x, 320) for x in xs))
        for i, x in enumerate(xs):
            wire("VIN", (x, 470), (x, 460))
            wire(f"LED_A{i + 1}", (x, 400), (x, 390), label=0)
            wire("LEDK", (x, 330), (x, 320))
    else:
        wire("VIN", (980, 420), (980, 460), label=-1)
        wire("LEDK", (720, 320), (980, 320), (980, 360))

    boxes = {
        name: BBox(min_x=mm(x), min_y=mm(y), max_x=mm(r), max_y=mm(t))
        for name, (x, y, r, t), _ in sections
    }
    return boxes, {name: note for name, _, note in sections} if profile.add_module_notes else {}
