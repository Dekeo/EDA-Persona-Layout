"""Readable pin numbers on generated MCU sheets, with a wired A4 reference."""

from itertools import pairwise

from ..core.models import BBox, NetLabel, Point2D, WireSegment
from ..core.units import sch_unit_to_mm as mm
from ..eda.package_geometry import header_length
from ..eda.schematic_symbols import symbol_pins


def prepare_symbols(design):
    if getattr(design, "_eprj3_source", None) or not design.metadata.get("mcu_breakout"):
        return
    symbols = {}
    for c in design.components:
        n = len(c.pins)
        numbers = {p.number for p in c.pins}
        if c.package == "TYPE-C-SMD_TYPE-C-6P_1" and numbers == {
            "A9",
            "B9",
            "A5",
            "B5",
            "A12",
            "B12",
        }:
            symbols[c.designator] = "usb"
        if not n or numbers != {str(i + 1) for i in range(n)}:
            continue
        if c.role == "mcu":
            symbols[c.designator] = f"mcu_{n}"
        elif header_length(c):
            symbols[c.designator] = f"header_{n}"
        elif n == 4 and "AMS1117" in (c.name + c.value).upper():
            symbols[c.designator] = "ldo_1117"
        elif n == 4 and c.package == "CRYSTAL-SMD-4P-5032":
            symbols[c.designator] = "quartz4"
        elif n == 2 and c.role == "button":
            symbols[c.designator] = "switch"
        elif (
            n == 2
            and c.role == "led"
            and c.pins[0].number == "1"
            and (
                c.polarity == "pin1_anode"
                or (
                    c.pins[0].name.upper() in {"A", "ANODE"}
                    and c.pins[1].name.upper() in {"K", "CATHODE"}
                )
            )
        ):
            symbols[c.designator] = "led"
        elif n == 2 and c.role in {"passive", "decoupling"} and c.designator.startswith(("R", "C")):
            symbols[c.designator] = "resistor" if c.designator.startswith("R") else "capacitor"
    if symbols:
        design.metadata["sch_symbols"] = symbols


def draw_mcu(design, profile):
    if (
        design.metadata.get("reference_layout") != "stm32f103"
        or profile.profile_name not in {"modular_netlabel", "teaching_standard"}
        or not profile.use_module_boxes
        or getattr(design, "_eprj3_source", None)
    ):
        return None
    parts = {
        "J1": ("usb", 85, 660),
        "R1": ("resistor", 210, 680),
        "R2": ("resistor", 210, 630),
        "C1": ("capacitor_v", 335, 660),
        "U1": ("ldo_1117", 205, 395),
        "C2": ("capacitor_v", 350, 385),
        "R3": ("resistor", 140, 320),
        "D1": ("led", 300, 320),
        "U2": ("mcu_48", 615, 590),
        "J3": ("header_20", 925, 590),
        "J4": ("header_20", 1090, 590),
        "Y1": ("quartz4", 595, 280),
        "C10": ("capacitor_v", 495, 280),
        "C11": ("capacitor_v", 690, 280),
        "R4": ("resistor", 820, 305),
        "R5": ("resistor", 820, 250),
        "SW1": ("switch", 965, 300),
        "C12": ("capacitor", 965, 250),
        "J2": ("header_5", 1110, 280),
    }
    for i in range(7):
        parts[f"C{i + 3}"] = ("capacitor_v", 55 + 55 * i, 140)
    if set(parts) != {c.designator for c in design.components} or any(
        len(design.get_component(ref).pins) != 20 for ref in ("J3", "J4")
    ):
        return None
    sections = [
        ("01   USB-C 供电", (20, 510, 440, 805), "仅取电    CC1 和 CC2 分别下拉"),
        ("02   3.3 V 稳压与指示", (20, 275, 440, 495), "U1 的 2 脚和散热片同接输出"),
        ("03   主控去耦", (20, 20, 440, 260), "C3 至 C7 分别靠近 VDDA、VDD1、VDD2、VDD3 和 VBAT"),
        ("04   主控", (455, 375, 775, 805), "PD0 / PD1 接晶振"),
        ("05   GPIO 扩展", (790, 375, 1150, 805), "J3 下排    J4 上排    2.54 mm    共 33 路 GPIO"),
        ("06   外部时钟", (455, 205, 730, 360), "负载电容按晶体规格及寄生电容复核"),
        ("07   复位、启动与下载", (740, 205, 1150, 360), "BOOT0 默认下拉    J2 接 SWD"),
    ]

    def point(x, y):
        return Point2D(x=mm(x), y=mm(y))

    def wire(net, *points, label=None, right=False):
        for a, b in pairwise(points):
            design.wires.append(WireSegment(net_name=net, start=point(*a), end=point(*b)))
        if label is not None:
            design.net_labels.append(
                NetLabel(net_name=net, pos=point(*points[label]), align_right=right)
            )

    design.wires, design.net_labels = [], []
    design.metadata.update(
        sch_symbols={r: k for r, (k, _, _) in parts.items()}, schematic_spacing_factor=1
    )
    for c in design.components:
        kind, x, y = parts[c.designator]
        c.sch_pos, c.sch_rotation = point(x, y), 0
        if c.designator not in {"U2", "J2", "J3", "J4", "R4", "R5", "SW1", "C12"}:
            continue
        pins = symbol_pins(kind, [p.number for p in c.pins])
        for p in c.pins:
            if p.net:
                px, py, dx, _ = pins[p.number]
                u, v = x + round(px / mm(1)), y + round(py / mm(1))
                if c.designator in {"C12", "J2"} and p.net == "GND":
                    wire(p.net, (u, v), (1030, 250), label=1 if c.designator == "J2" else None)
                    continue
                length = 50 if c.role in {"mcu", "connector"} else 30
                if c.designator == "J2":
                    length = 40
                elif p.net == "GND" and c.role in {"mcu", "connector"}:
                    length = 65
                wire(p.net, (u, v), (u + dx * length, v), label=-1, right=dx > 0)
    supply = next(p.net for p in design.get_component("U2").pins if p.number == "24")
    wire("VBUS", (125, 720), (275, 720), (335, 720), (335, 690), label=1)
    wire("VBUS", (125, 700), (275, 700), (275, 720))
    wire("CC1", (125, 670), (145, 670), (145, 680), (180, 680), label=2)
    wire("CC2", (125, 650), (145, 650), (145, 630), (180, 630), label=2)
    wire("GND", (240, 680), (275, 680), (275, 630), (275, 600), (335, 600), (335, 630))
    wire("GND", (240, 630), (275, 630))
    wire("GND", (125, 620), (140, 620), (140, 600))
    wire("GND", (125, 600), (140, 600), (275, 600), (275, 565), label=-1)
    wire("VBUS", (90, 415), (150, 415), label=0)
    wire("GND", (150, 375), (90, 375), (90, 355), label=-1)
    wire(supply, (260, 415), (295, 415), (350, 415), (390, 415), label=-1, right=True)
    wire(supply, (260, 375), (295, 375), (295, 415))
    wire("GND", (350, 355), (390, 355), label=-1)
    wire(supply, (60, 320), (110, 320), label=0)
    wire("LED_A", (170, 320), (270, 320), label=-1, right=True)
    wire("GND", (330, 320), (390, 320), label=-1)
    for x in range(55, 386, 55):
        wire(supply, (x, 170), (x, 200))
        wire("GND", (x, 110), (x, 80))
        if x > 55:
            wire(supply, (x - 55, 200), (x, 200), label=0 if x == 110 else None)
            wire("GND", (x - 55, 80), (x, 80), label=0 if x == 110 else None)
    for x, side, net in [(495, 560, "OSC_IN"), (690, 630, "OSC_OUT")]:
        wire(net, (x, 310), (side, 310), (side, 290), label=0 if x < side else 1)
        wire("GND", (side, 270), (side, 250), (x, 250), label=-1)
    boxes = {
        name: BBox(min_x=mm(a), min_y=mm(b), max_x=mm(c), max_y=mm(d))
        for name, (a, b, c, d), _ in sections
    }
    return boxes, {name: note for name, _, note in sections} if profile.add_module_notes else {}
