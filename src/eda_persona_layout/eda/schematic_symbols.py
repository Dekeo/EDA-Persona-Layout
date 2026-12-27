"""Drawing primitives shared by the embedded symbols and SVG, in SCH units (Y up)."""

from ..core.units import sch_unit_to_mm

# Hotspots include the 10-unit exposed lead. Each direction points out of the body.
_LEFT, _RIGHT, _UP, _DOWN = (-1, 0), (1, 0), (0, 1), (0, -1)
_IC = {
    "ldo_1117": (
        45,
        40,
        {
            "1": (-55, -20, *_LEFT),
            "3": (-55, 20, *_LEFT),
            "2": (55, 20, *_RIGHT),
            "4": (55, -20, *_RIGHT),
        },
    ),
    "quartz4": (
        25,
        25,
        {
            "1": (-35, 10, *_LEFT),
            "2": (-35, -10, *_LEFT),
            "3": (35, 10, *_RIGHT),
            "4": (35, -10, *_RIGHT),
        },
    ),
    "usb": (
        30,
        75,
        {
            "A9": (40, 60, *_RIGHT),
            "B9": (40, 40, *_RIGHT),
            "A5": (40, 10, *_RIGHT),
            "B5": (40, -10, *_RIGHT),
            "A12": (40, -40, *_RIGHT),
            "B12": (40, -60, *_RIGHT),
        },
    ),
    "charger": (
        40,
        60,
        {
            "4": (-50, 40, *_LEFT),
            "8": (-50, 20, *_LEFT),
            "7": (-50, -30, *_LEFT),
            "5": (50, 40, *_RIGHT),
            "9": (50, 10, *_RIGHT),
            "1": (50, -10, *_RIGHT),
            "2": (50, -40, *_RIGHT),
            "3": (0, -70, *_DOWN),
        },
    ),
    "battery": (30, 40, {"1": (40, 30, *_RIGHT), "2": (40, -30, *_RIGHT)}),
    "timer": (
        40,
        60,
        {
            "2": (-50, 20, *_LEFT),
            "6": (-50, -20, *_LEFT),
            "7": (50, 20, *_RIGHT),
            "5": (50, -20, *_RIGHT),
            "4": (-20, 70, *_UP),
            "8": (20, 70, *_UP),
            "1": (0, -70, *_DOWN),
        },
    ),
}
_IC["usb_shield"] = (
    30,
    75,
    {
        **_IC["usb"][2],
        "7": (-40, 45, *_LEFT),
        "8": (-40, 15, *_LEFT),
        "9": (-40, -15, *_LEFT),
        "10": (-40, -45, *_LEFT),
    },
)
_DRIVER = {"1": (-30, 0, *_LEFT), "2": (20, -40, *_DOWN), "3": (20, 40, *_UP)}

# Horizontal primitives run from pin one to pin two, or anode to cathode.
_PATHS = {
    "resistor": [
        [(-20, 0), (-12, 0)],
        [(-12, -5), (-12, 5), (12, 5), (12, -5), (-12, -5)],
        [(12, 0), (20, 0)],
    ],
    "capacitor": [
        [(-20, 0), (-3, 0)],
        [(-3, -10), (-3, 10)],
        [(3, -10), (3, 10)],
        [(3, 0), (20, 0)],
    ],
    "led": [
        [(-20, 0), (-7, 0)],
        [(-7, -8), (-7, 8), (7, 0), (-7, -8)],
        [(7, -8), (7, 8)],
        [(7, 0), (20, 0)],
        [(-4, 9), (3, 16), (3, 12)],
        [(3, 16), (-1, 16)],
        [(4, 9), (11, 16), (11, 12)],
        [(11, 16), (7, 16)],
    ],
    "switch": [[(-20, 0), (-12, 0), (10, 13)], [(12, 0), (20, 0)]],
    "darlington": [
        [(-20, 0), (-12, 0)],
        [(-12, 9), (-12, -9)],
        [(-12, 4), (0, 15), (15, 15), (20, 20), (20, 30)],
        [(-12, -4), (0, -14), (3, -14)],
        [(-6, -12), (0, -14), (-2, -8)],
        [(3, -5), (3, -23)],
        [(3, -10), (15, 0), (15, 15)],
        [(3, -18), (20, -30)],
        [(12, -30), (20, -30), (17, -23)],
    ],
}


def _block(kind):
    """Number IC pins counterclockwise and put header pins in connector order."""
    header = kind.startswith("header_")
    count = int(kind.split("_")[1])
    rows = count if header else (count + 1) // 2
    # Keep endpoints on EasyEDA's five-unit electrical grid.
    first = 5 * ((rows - 1) * 3 // 2)
    w, h = (20 if header else 70), 15 * (rows - 1) - first + 10
    pins = {}
    for i in range(count):
        side = -1 if i < rows else 1
        row = i if side < 0 else count - 1 - i
        pins[str(i + 1)] = (side * (w + 10), first - 15 * row, side, 0)
    return w, h, pins


def symbol_pins(kind, numbers):
    if kind in _IC:
        pins = _IC[kind][2]
    elif kind.startswith(("mcu_", "header_")):
        pins = _block(kind)[2]
    elif kind == "darlington":
        pins = _DRIVER
    elif kind == "hole":
        pins = {}
    else:
        a, b = numbers
        if kind.endswith("_v"):
            pins = {a: (0, 30, *_UP), b: (0, -30, *_DOWN)}
        else:
            pins = {a: (-30, 0, *_LEFT), b: (30, 0, *_RIGHT)}
    if set(numbers) != set(pins):
        raise ValueError(f"Unexpected pin set for {kind}")
    return {n: (sch_unit_to_mm(x), sch_unit_to_mm(y), dx, dy) for n, (x, y, dx, dy) in pins.items()}


def symbol_drawing(kind):
    """Return the body box, open polylines and internal lettering (x, y, text, size, align)."""
    if kind in _IC or kind.startswith(("mcu_", "header_")):
        w, h, _ = _IC[kind] if kind in _IC else _block(kind)
        title = {"usb": "USB-C", "charger": "TP4056", "timer": "TLC555", "battery": "1S"}.get(kind)
        offset = -10 if kind == "usb" else 0
        paths = [[(-w, -h), (-w, h), (w, h), (w, -h), (-w, -h)]]
        if kind == "quartz4":
            paths.extend(
                [
                    [(-6, -10), (-6, 10), (6, 10), (6, -10), (-6, -10)],
                    [(-10, -12), (-10, 12)],
                    [(10, -12), (10, 12)],
                ]
            )
        return (
            (w, h),
            paths,
            [(offset, 0, title, 9, "CENTER_MIDDLE")] if title else [],
        )
    if kind == "hole":
        return (
            (12, 12),
            [
                [
                    (-10, 4),
                    (-4, 10),
                    (4, 10),
                    (10, 4),
                    (10, -4),
                    (4, -10),
                    (-4, -10),
                    (-10, -4),
                    (-10, 4),
                ]
            ],
            [],
        )
    if kind == "darlington":
        return (20, 30), _PATHS[kind], []
    base = kind.removesuffix("_v")
    paths = _PATHS["capacitor" if base == "polar" else base]
    if kind.endswith("_v"):
        paths = [[(y, -x) for x, y in path] for path in paths]
    return (20, 20), paths, [(-10, 11, "+", 10, "CENTER_MIDDLE")] if base == "polar" else []


def pin_text(kind, number, name, x, y, dx, dy):
    if kind not in _IC and not (kind or "").startswith(("mcu_", "header_")):
        return []
    if kind.startswith("header_") or kind == "quartz4":
        # The wire carries the signal name. Keep the physical pin number inside.
        return [(x - dx * 17, y, number, 8, "CENTER_MIDDLE")]
    if kind == "battery":
        name = "+" if number == "1" else "−"
    if dx:
        return [
            (
                x - dx * 14,
                y,
                name.split("/")[0][:10],
                8,
                "RIGHT_MIDDLE" if dx > 0 else "LEFT_MIDDLE",
            ),
            (x - dx * 5, y + 6, number, 7, "CENTER_MIDDLE"),
        ]
    return [
        (x, y - dy * 18, name, 8, "CENTER_MIDDLE"),
        (x - 6, y - dy * 5, number, 7, "CENTER_MIDDLE"),
    ]


def symbol_captions(kind):
    """Designator and value anchors relative to the symbol origin."""
    if kind in _IC or kind.startswith(("mcu_", "header_")):
        w, h, _ = _IC[kind] if kind in _IC else _block(kind)
        return (-w, h + 10, "LEFT_MIDDLE"), (0, -h - 12, "CENTER_MIDDLE")
    if kind.endswith("_v"):
        x = 20 if kind == "led_v" else 14
        return (x, 6, "LEFT_MIDDLE"), (x, -7, "LEFT_MIDDLE")
    if kind == "darlington":
        return (23, 6, "LEFT_MIDDLE"), (23, -7, "LEFT_MIDDLE")
    return (0, 24 if kind in ("switch", "led") else 14, "CENTER_MIDDLE"), (0, -15, "CENTER_MIDDLE")


def label_font_size(net, design):
    """Short compact stubs share space with the printed pin number."""
    if design.metadata.get("compact_stub_mm", 10) < 8 and len(net) > 3:
        return 6
    return 7 if net.startswith("LED_A") else 9


def power_marks(net, design=None):
    # Generic MCU symbols can have adjacent labels at a 15-unit pitch. Use a
    # baseline-aligned GND label there, just like the other port labels.
    if (
        design
        and design.metadata.get("mcu_breakout")
        and not design.metadata.get("reference_layout")
    ):
        return []
    if net == "GND":
        return [[(-width, -3 * i), (width, -3 * i)] for i, width in enumerate((10, 7, 4))]
    if net in ("VIN", "VBUS", "BAT"):
        return [[(-8, 0), (8, 0)]]
    return []
