"""Select orderable devices from the client's LCSC catalogue in bounded batches."""

import re
import unicodedata
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal

from ..core.models import CircuitDesign, ComponentSpec, PinDef
from ..core.passives import PASSIVES, nominal_si, passive_kind, passive_value
from ..core.pin_identity import pin_number
from .cli_bridge import LcedaCliBridge


@dataclass(frozen=True)
class ResolvedPart:
    designator: str
    lcsc_id: str
    device_uuid: str
    library_uuid: str
    display_title: str
    footprint_title: str
    symbol_uuid: str
    footprint_uuid: str
    is_basic: bool
    matched_by: str
    fallback_used: bool
    pin_remap: dict[str, str] = field(default_factory=dict)
    # Additional contacts electrically parallel to the original terminal.
    parallel_pins: dict[str, list[str]] = field(default_factory=dict)
    symbol_pins: dict[str, str] = field(default_factory=dict)
    catalog_properties: dict[str, str] = field(default_factory=dict)


def valid_lcsc(value):
    return isinstance(value, str) and bool(
        re.fullmatch(r"C[1-9]\d*", value) and not re.fullmatch(r"C99\d{4,}", value)
    )


_COMMON_LCSC_BY_PASSIVE: dict[tuple[str, float, str], str] = {
    ("R", 100.0, "0603"): "C22775",
    ("R", 220.0, "0603"): "C22962",
    ("R", 330.0, "0603"): "C23138",
    ("R", 470.0, "0603"): "C23179",
    ("R", 1000.0, "0603"): "C21190",
    ("R", 1200.0, "0603"): "C22765",
    ("R", 2000.0, "0603"): "C22975",
    ("R", 2200.0, "0603"): "C4190",
    ("R", 3000.0, "0603"): "C4211",
    ("R", 4700.0, "0603"): "C23162",
    ("R", 5100.0, "0603"): "C23186",
    ("R", 10000.0, "0603"): "C25804",
    ("R", 22000.0, "0603"): "C31850",
    ("R", 47000.0, "0603"): "C25819",
    ("R", 100000.0, "0603"): "C25803",
    ("C", 1e-06, "0805"): "C28323",
    ("R", 47.0, "0805"): "C17714",
    ("R", 100.0, "0805"): "C17408",
    ("R", 220.0, "0805"): "C17557",
    ("R", 330.0, "0805"): "C17630",
    ("R", 470.0, "0805"): "C17710",
    ("R", 1000.0, "0805"): "C17513",
    ("R", 1200.0, "0805"): "C17379",
    ("R", 2000.0, "0805"): "C17604",
    ("R", 2200.0, "0805"): "C17520",
    ("R", 3300.0, "0805"): "C26010",
    ("R", 4700.0, "0805"): "C17673",
    ("R", 5100.0, "0805"): "C27834",
    ("R", 10000.0, "0805"): "C17414",
    ("R", 22000.0, "0805"): "C17560",
    ("R", 47000.0, "0805"): "C17713",
    ("R", 100000.0, "0805"): "C149504",
    ("R", 1000.0, "0402"): "C11702",
    ("R", 5100.0, "0402"): "C25905",
    ("R", 10000.0, "0402"): "C25744",
    ("R", 100000.0, "0402"): "C25741",
    ("C", 1e-8, "0603"): "C57112",
    ("C", 1e-7, "0603"): "C14663",
    ("C", 1e-6, "0603"): "C15849",
    ("C", 1e-5, "0603"): "C70225",
    ("C", 1e-8, "0805"): "C1710",
    ("C", 1e-7, "0805"): "C49678",
    ("C", 1e-5, "0805"): "C15850",
    ("C", 2.2e-5, "0805"): "C45783",
    ("C", 2.2e-5, "SMD-CAN-4"): "C46550398",
    ("C", 1e-7, "0402"): "C1525",
}


_COLORS = (
    ("red", "红"),
    ("green", "绿"),
    ("blue", "蓝"),
    ("white", "白"),
    ("yellow", "黄"),
    ("orange", "橙"),
)


def _size(text):
    match = re.search(r"(?<!\d)(0201|0402|0603|0805|1206|1210)(?!\d)", text)
    return match[1] if match else ""


def _color(text):
    return next(
        (
            zh
            for en, zh in _COLORS
            if re.search(r"\b" + en + r"\b", text, re.IGNORECASE) or zh in text
        ),
        "",
    )


def _usb(text):
    return bool(re.search(r"(?:usb[ -]?c|type[ -]?c)", text, re.IGNORECASE))


def _connector_kind(c):
    if c.role != "connector":
        return ""
    # Explicit footprint families take precedence over what a connector powers.
    for text in (c.package, f"{c.name} {c.value}"):
        key = _identity(text)
        if key.startswith("hdr") or "排针" in text or re.fullmatch(r"[234]p", key):
            return "header"
        if "ph20" in key or "jstph" in key:
            return "ph"
        if "xh254" in key:
            return "xh"
        if _usb(text):
            return "typec"
        if "usb" in key:
            return "usb"
    return ""


_COMMON_LEDS = {
    ("0603", "红"): "C2286",
    ("0603", "绿"): "C12624",
    ("0603", "蓝"): "C2288",
    ("0603", "白"): "C2290",
    ("0805", "红"): "C84256",
    ("0805", "绿"): "C2297",
    ("0805", "蓝"): "C2293",
    ("0805", "白"): "C34499",
}

_BJT = re.compile(r"NPN|PNP|BJT|三极管|MMBT390[46]|2N390[46]|S8[05]50|BC847|BCV47", re.IGNORECASE)
_MOS = re.compile(
    r"[NP][- ]?MOS|MOSFET|[NP][- ]?CHANNEL|场效应|AO34\d\d|2N7002|[NP]沟道", re.IGNORECASE
)
_OPTICAL = re.compile(
    r"LED|发光|光电|光敏|光耦|opto|photo[- ]?(?:transistor|diode|coupler)", re.IGNORECASE
)
_TRANSISTOR_PINS = {"bjt": set("BCE"), "mosfet": set("GDS")}


def _component_kind(c: ComponentSpec) -> str:
    if kind := passive_kind(c.designator, c.name, c.role):
        return kind
    ref = c.designator.upper()
    if c.role == "connector" or re.match(r"^(?:J|CN|CON)[\d_-]", ref):
        return "connector"
    if c.role == "button" or re.match(r"^SW[\d_-]", ref):
        return "switch"
    desc = f"{c.name} {c.value}"
    pins = {_pin_role(p.name, p.number, False) for p in c.pins}
    if pins == _TRANSISTOR_PINS["bjt"] or _BJT.search(desc):
        return "bjt"
    if pins == _TRANSISTOR_PINS["mosfet"] or _MOS.search(desc):
        return "mosfet"
    if (
        c.role == "led"
        or ref.startswith("LED")
        or re.search(r"\bLED\b|发光二极管", desc, re.IGNORECASE)
        and not ref.startswith(("U", "Q"))
    ):
        return "led"
    if ref.startswith("D") or pins == {"A", "K"} or re.search(r"diode|二极管", desc, re.IGNORECASE):
        return "diode"
    if c.role in {"power", "ic", "mcu"} or ref.startswith("U"):
        return "ic"
    return "other"


def _value(c):
    kind = _component_kind(c)
    if kind in PASSIVES.values():
        text = c.value if c.value != "" else passive_value(kind, c.name)
        # Catalogue descriptions also support "10uF/16V". Parse the voltage
        # separately in _passive_matches; never strip a free-form suffix.
        if kind == "capacitor":
            text = re.sub(r"[ \t]*/[ \t]*[0-9]+(?:\.[0-9]+)?[ \t]*[Vv][ \t]*\Z", "", text)
        return text.strip() if _quantity(kind, text) is not None else ""
    return c.value.strip()


def _suggested_lcsc_id(c: ComponentSpec) -> str | None:
    desc = f"{c.name} {c.package} {c.value}".upper()
    pkg = _size(c.package) or c.package.upper()
    category = _component_kind(c)
    if category in PASSIVES.values():
        qty = _quantity(category, _value(c))
        if qty is not None:
            if category == "capacitor" and "X7R" in desc:
                if pkg == "0603" and qty == Decimal("1e-6"):
                    return "C59782"
                if pkg == "0805" and qty == Decimal("1e-5"):
                    return "C408142"
            for (k, v, p), code in _COMMON_LCSC_BY_PASSIVE.items():
                if PASSIVES[k] == category and p == pkg and qty == Decimal(str(v)):
                    return code
        return None
    if category == "led":
        return _COMMON_LEDS.get((pkg, _color(desc)))
    kind = _connector_kind(c)
    if kind == "typec":
        count = re.search(r"(\d+)\s*P", desc)
        contacts = int(count[1]) if count else len(c.pins)
        return {6: "C456012", 16: "C165948"}.get(contacts)
    if c.role == "connector":
        if kind == "header":
            return {2: "C492401", 3: "C49257", 4: "C91552"}.get(len(c.pins))
        if len(c.pins) == 2 and kind == "ph":
            return "C265438"
        if len(c.pins) == 2 and kind == "xh":
            return "C53201001"
    for model, code in (
        ("TP4056", "C16581"),
        ("TLC555", "C6986"),
        ("NE555", "C7593"),
        ("MMBT3904", "C20526"),
        ("2N3904", "C112667" if "SOT23" in _identity(c.package).upper() else "C2874602"),
        ("S8050", "C2146"),
        ("S8550", "C2914406"),
        ("BC847", "C3027113"),
        ("BCV47", "C182127"),
        ("2N7002", "C8545"),
        ("AO3400", "C20917"),
        ("MSK12C02", "C431540"),
        ("JSTPH2", "C265438"),
    ):
        if _identity(model) in _identity(desc):
            return code
    return None


_MODELS = (
    "TP4056",
    "TLC555",
    "NE555",
    "DW01A",
    "FS8205A",
    "AMS1117-3.3",
    "STM32F103C8T6",
    "STM32F030F4P6",
    "1N5819",
    "SS14",
    "MMBT3904",
    "S8050",
    "S8550",
    "2N3904",
    "BC847",
    "BCV47",
    "2N7002",
    "AO3400",
    "MSK-12C02",
)


def _color_en(zh: str) -> str:
    return next((en.capitalize() for en, cn in _COLORS if cn == zh), "")


def search_terms(c: ComponentSpec, *, edition: str = "mainland") -> list[str]:
    if c.role == "mounting_hole":
        return []
    desc = f"{c.name} {c.package} {c.value}".upper()
    category = _component_kind(c)
    value = _value(c).replace("µ", "u").replace("μ", "u")
    if category == "resistor":
        value = value.removesuffix("Ω").removesuffix("Ω")
    intl = edition == "international"
    if any(k in desc for k in ("电位器", "POTENTIOMETER", "TRIMMER")):
        en = [f"{c.value} Potentiometer {c.package}".strip(), f"{c.value} Potentiometer".strip()]
        zh = [f"{c.value} 电位器 {c.package}", f"{c.value} 电位器"]
        return list(dict.fromkeys([*en, *zh] if intl else [*zh, *en]))
    if category in PASSIVES.values():
        if not value:
            return []
        if category == "resistor" and value.isdecimal():
            value += "R"
        if "SMD-CAN" in desc:
            en_v = (
                f"{value} {c.rated_voltage:g}V electrolytic"
                if c.rated_voltage
                else f"{value} electrolytic"
            )
            zh_v = f"{value} {c.rated_voltage:g}V 铝电解" if c.rated_voltage else f"{value} 铝电解"
            return [en_v, zh_v] if intl else [zh_v, en_v]
        return (
            [f"{value} {c.package}"]
            if intl
            else [f"{value} {c.package} 基础", f"{value} {c.package}"]
        )
    if category == "led":
        color = _color(desc)
        size = _size(c.package) or c.package
        term_zh = " ".join(filter(None, (size, color + "光" if color else "", "LED")))
        term_en = " ".join(filter(None, (size, _color_en(color), "LED")))
        return (
            list(dict.fromkeys([term_en, term_zh]))
            if intl
            else list(dict.fromkeys([term_zh + " 基础", term_zh, term_en]))
        )
    kind = _connector_kind(c)
    if kind == "typec":
        pins = re.search(r"(\d+)\s*P\b", desc)
        return ["TYPE-C " + pins[1] + "P" if pins else "TYPE-C"]
    if kind == "ph":
        return [f"PH2.0 {len(c.pins)}P", f"B{len(c.pins)}B-PH-K"]
    if kind == "xh":
        return [f"XH2.54 {len(c.pins)}P", f"XH-{len(c.pins)}A"]
    if kind == "header":
        en = [f"2.54mm 1x{len(c.pins)}P Pin Header", f"HDR-TH_{len(c.pins)}P-P2.54"]
        zh = [f"2.54mm 1x{len(c.pins)}P 排针", f"HDR-TH_{len(c.pins)}P-P2.54"]
        return list(dict.fromkeys([*en, *zh] if intl else [*zh, *en]))
    if category == "switch" and re.search(r"reset|momentary|tact|复位|轻触", desc, re.IGNORECASE):
        return ["3x4mm 2P Tact Switch", "轻触开关 3x4 2P", c.package]
    if any(k in desc for k in ("拨动", "SLIDE", "SPST", "POWER SWITCH")):
        return ["MSK-12C02", "SS-12D00"]
    for model in _MODELS:
        if model in desc:
            return [f"{model} {c.package}", model]
    if ("MODULE" in desc or "模块" in desc) and len(c.pins) == 3:
        return [c.package, c.name]
    ic_tokens = (
        re.findall(r"[A-Za-z]+[A-Za-z0-9-]*\d[A-Za-z0-9-]*", f"{c.value} {c.name}")
        if category == "ic"
        else []
    )
    return list(
        dict.fromkeys(
            filter(
                None,
                [
                    *[f"{tok} {c.package}".strip() for tok in ic_tokens[:2]],
                    *ic_tokens[:2],
                    f"{c.value} {c.package}".strip() if c.value else "",
                    c.value.strip(),
                    f"{c.name} {c.package}".strip(),
                    c.package,
                    c.name,
                ],
            )
        )
    )


def _identity(text):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(text).lower())


def _quantity(kind, text):
    try:
        return nominal_si(kind, text)
    except ValueError:
        return None


def _extract_value(kind, attrs: dict, title: str, description: str):
    keys = {
        "resistor": ("Resistance", "阻值", "Value"),
        "capacitor": ("Capacitance", "容值", "Value"),
        "inductor": ("Inductance", "感值", "Value"),
    }
    fields = [attrs[k] for k in keys[kind] if attrs.get(k) not in (None, "")]
    if not fields:
        fields = [
            token
            for text in (description, attrs.get("LCSC Part Name", ""), title)
            if text and (token := passive_value(kind, str(text)))
        ]
    # A contradictory nominal or malformed dimension is not overridden by
    # a more convenient label elsewhere in the catalogue entry.
    values = {_quantity(kind, text) for text in fields}
    return values.pop() if len(values) == 1 else None


def _pin_role(name, number, usb):
    name = unicodedata.normalize("NFKC", name).upper().strip().strip("#~/")
    if usb:
        if re.fullmatch(r"(?:SHIELD|SHELL|EH|S)\d*", name):
            return "SHIELD"
        for pattern, role in (
            (r"VBUS\d*", "VBUS"),
            (r"GND\d*", "GND"),
            (r"(?:DP|D\+)\d*", "DP"),
            (r"(?:DN|DM|D-)\d*", "DN"),
        ):
            if re.fullmatch(pattern, name):
                return role
    return {
        "ANODE": "A",
        "+": "A",
        "CATHODE": "K",
        "-": "K",
        "EXPOSED PAD": "EP",
        "EXPOSED_PAD": "EP",
        "BASE": "B",
        "COLLECTOR": "C",
        "EMITTER": "E",
        "GATE": "G",
        "DRAIN": "D",
        "SOURCE": "S",
    }.get(name, name)


def _special_ic_role(name):
    """Roles that require an explicit matching instruction on an IC."""
    role = re.sub(r"[\s_.-]", "", _pin_role(name, "", False))
    if re.fullmatch(r"(?:NC|NOCONNECT|DNC|DONOTCONNECT)\d*", role):
        return "NC"
    if re.fullmatch(r"(?:EP|EXPOSEDPAD)\d*", role):
        return "EP"
    if re.fullmatch(r"(?:SHIELD|SHELL)\d*", role):
        return "SHIELD"
    if re.fullmatch(r"(?:PAD|THERMALPAD)\d*", role):
        return "PAD"
    return None


def _ic_roles_match(component, numbers, remap):
    claimed = set()
    for pin in component.pins:
        number = remap.get(pin.number, pin.number)
        role = _special_ic_role(numbers[number])
        if role != _special_ic_role(pin.name) or (role == "NC" and pin.net):
            return False
        claimed.add(number)
    return all(_special_ic_role(numbers[n]) != "EP" for n in numbers.keys() - claimed)


def _polar_pin_roles(c: ComponentSpec) -> dict[str, str]:
    """Infer A/K roles for 2-pin LEDs/diodes even when pin names carry net names (e.g. LED_A, GND)."""
    if len(c.pins) != 2:
        return {}
    if c.polarity == "pin1_anode":
        return {c.pins[0].number: "A", c.pins[1].number: "K"}
    if c.polarity == "pin1_cathode":
        return {c.pins[0].number: "K", c.pins[1].number: "A"}

    def classify(text: str) -> str | None:
        token = text.upper().strip().strip("#~/")
        if token in {"A", "ANODE", "+"} or re.search(
            r"(?:^|_)(?:A|ANODE|POS|PLUS|VBUS|VCC|VDD|VIN|3V3|5V)$", token
        ):
            return "A"
        if token in {"K", "CATHODE", "-"} or re.search(
            r"(?:^|_)(?:K|CATHODE|NEG|MINUS|GND|VSS|CHRG|STDBY)$", token
        ):
            return "K"
        return None

    inferred = {}
    for pin in c.pins:
        role = classify(pin.name) or classify(pin.net or "")
        if role:
            inferred[pin.number] = role
    if len(inferred) == 1:
        known_num, known_role = next(iter(inferred.items()))
        other = next(p.number for p in c.pins if p.number != known_num)
        inferred[other] = "K" if known_role == "A" else "A"
    elif len(inferred) == 2 and set(inferred.values()) != {"A", "K"}:
        inferred = {}
    if not inferred:
        inferred = {c.pins[0].number: "A", c.pins[1].number: "K"}
    return inferred


def _map_pins(c, numbers, usb, charger, polar=False):
    roles = defaultdict(list)
    for n, name in numbers.items():
        roles[_pin_role(name, n, usb)].append(n)
    polar_roles = _polar_pin_roles(c) if polar else {}
    mapped, extras = {}, {}
    uses = defaultdict(list)
    for pin in c.pins:
        role = _pin_role(pin.name, pin.number, usb)
        if polar and role not in {"A", "K"} and pin.number in polar_roles:
            role = polar_roles[pin.number]
        if usb and _special_ic_role(role) == "NC":
            if pin.net:
                return None
            continue
        targets = roles.get(role, [])
        if not targets:
            return None
        uses[tuple(targets)].append(pin)
    for targets, pins in uses.items():
        nets = {p.net for p in pins}
        if len(nets) > 1 or (charger and max(len(targets), len(pins)) > 1):
            # Distinct nets and repeated charger labels require explicit
            # identities. USB parallel contacts have their own rules.
            if not all(p.number in targets for p in pins) or len(targets) != len(pins):
                return None
            for p in pins:
                mapped[p.number] = p.number
            continue
        for i, p in enumerate(pins):
            mapped[p.number] = p.number if p.number in targets else targets[i % len(targets)]
        remaining = [n for n in targets if n not in mapped.values()]
        if remaining:
            extras[pins[0].number] = remaining
    if charger and set(roles.get("EP", ())) - set(mapped.values()):
        # An EP and a signal ground are separate requirements. Neither the
        # family name nor the presence of a GND pin establishes an EP net.
        return None
    return mapped, extras


def _passive_matches(c, category, attrs, text, package, title, description):
    """Require positive family evidence, even for exact IDs and local project devices."""
    if (
        _OPTICAL.search(text)
        or _BJT.search(text)
        or _MOS.search(text)
        or re.search(r"diode|二极管|transistor|晶体管", text, re.IGNORECASE)
    ):
        return False
    family = (package + " " + str(attrs.get("3D Model Title", ""))).upper()
    families = {
        kind
        for kind, pattern in (
            (
                "resistor",
                r"resistor|resistance|电阻|阻值|电位器|potentiometer|(?:^|\s)(?:R[01]\d{3}|RES-)",
            ),
            ("capacitor", r"capacitor|capacitance|电容|容值|mlcc|(?:^|\s)(?:C[01]\d{3}|CAP-)"),
            ("inductor", r"inductor|inductance|电感|感值|(?:^|\s)(?:L[01]\d{3}|IND-)"),
        )
        if re.search(pattern, text + " " + " ".join(attrs), re.IGNORECASE)
    }
    if families != {category}:
        return False
    if category == "capacitor":
        dielectric = re.search(r"\bX[57]R\b", c.name.upper())
        actual_dielectric = str(attrs.get("Temperature Coefficient", "")).upper()
        if dielectric and dielectric[0] != actual_dielectric:
            return False
        voltage = re.search(r"(\d+(?:\.\d+)?)\s*V\b", f"{c.value} {c.name}", re.IGNORECASE)
        required = c.rated_voltage or (float(voltage[1]) if voltage else 0)
        rating = re.match(
            r"(\d+(?:\.\d+)?)\s*V", str(attrs.get("Voltage Rating", "")), re.IGNORECASE
        )
        if required and (not rating or float(rating[1]) < required):
            return False
    if "SMD-CAN" in c.package.upper() and not re.search("CAP-SMD|SMD-CAN", family):
        return False
    requested = _quantity(category, _value(c))
    actual = _extract_value(category, attrs, title, description)
    return requested is not None and requested == actual


def _polarities(text, category):
    if category == "bjt":
        patterns = {
            "NPN": r"NPN|(?:MMBT|2N)3904|S8050|BC847|BCV47",
            "PNP": r"PNP|(?:MMBT|2N)3906|S8550",
        }
    else:
        patterns = {"N": r"N[- ]?(?:MOS|CHANNEL|沟道)|2N7002", "P": r"P[- ]?(?:MOS|CHANNEL|沟道)"}
    return {key for key, pattern in patterns.items() if re.search(pattern, text, re.IGNORECASE)}


def _transistor_matches(c, category, text, numbers):
    roles = {_pin_role(name, n, False) for n, name in numbers.items()}
    requested = {_pin_role(p.name, p.number, False) for p in c.pins}
    if roles != _TRANSISTOR_PINS[category] or requested != roles or len(numbers) != 3:
        return False
    opposite = _MOS if category == "bjt" else _BJT
    request = f"{c.name} {c.value}"
    if opposite.search(text) or opposite.search(request) or _OPTICAL.search(text):
        return False
    expected, actual = _polarities(request, category), _polarities(text, category)
    return len(actual) <= 1 and (not expected or expected == actual)


def select_candidate(c, devices, library_uuid, term, *, exact=False, fallback=False):
    ranked = []
    kind = _connector_kind(c)
    category = _component_kind(c)
    request = _identity(c.name + " " + c.package + " " + c.value)
    model = ""
    if category not in PASSIVES.values():
        model = next((_identity(m) for m in _MODELS if _identity(m) in request), "")
    for device in devices:
        attrs = device.get("attributes") or {}
        code = attrs.get("Supplier Part") or device.get("supplierId")
        sym, fp = device.get("symbol") or {}, device.get("footprint") or {}
        if not (
            valid_lcsc(code)
            and sym.get("uuid")
            and fp.get("uuid")
            and device.get("uuid")
            and library_uuid
        ):
            continue
        if exact and code != c.lcsc_part:
            continue
        title = device.get("displayTitle") or device.get("title") or ""
        description = device.get("description") or ""
        package = (
            fp.get("displayTitle")
            or fp.get("title")
            or attrs.get("Package")
            or attrs.get("Supplier Footprint")
            or attrs.get("3D Model Title")
            or ""
        )
        package_match = _identity(c.package) in _identity(package)
        requested_size = _size(c.package)
        if requested_size and requested_size != (
            _size(package) or _size(str(attrs.get("Supplier Footprint", "")))
        ):
            continue
        requested_ic = re.fullmatch(
            r"(E?SOP|SOIC|TSSOP|QFN|LQFP|DIP|SOT)-?(\d+)(?:-EP)?", c.package.upper()
        )
        if requested_ic:
            family, count = requested_ic.groups()
            if (
                c.role in {"ic", "mcu", "power"}
                and family in {"ESOP", "SOP", "SOIC"}
                and count in {"8", "16"}
            ):
                family = "(?:ESOP|SOP|SOIC)"
            package_match = bool(
                re.search(r"(?<![A-Z])" + family + "-?" + count + r"(?!\d)", package.upper())
            )
            if not package_match:
                continue
        text = " ".join(
            str(x)
            for x in (
                title,
                device.get("title", ""),
                description,
                package,
                fp.get("title", ""),
                sym.get("name", ""),
                *[
                    attrs.get(key, "")
                    for key in (
                        "Manufacturer Part",
                        "LCSC Part Name",
                        "Type",
                        "type",
                        "Description",
                        "3D Model Title",
                        "Supplier Footprint",
                        "Package",
                        "Transistor Type",
                        "Number",
                        "Channel Type",
                        "Designator",
                    )
                ],
            )
        )
        if category in PASSIVES.values() and not _passive_matches(
            c, category, attrs, text, package, title, description
        ):
            continue
        info = _identity(
            " ".join(
                str(s)
                for s in (
                    title,
                    description,
                    attrs.get("Manufacturer Part", ""),
                    attrs.get("LCSC Part Name", ""),
                )
            )
        )
        if term == "project-library" and not exact and not model and category == "other":
            continue
        if model and model not in info:
            continue
        if category == "ic" and not model:
            tokens = re.findall(r"[a-zA-Z]+[a-zA-Z0-9-]*\d[a-zA-Z0-9-]*", c.name)
            if "module" in request or "模块" in request:
                tokens.append(c.package)
            if tokens and not any(_identity(t) in info for t in tokens):
                continue
            if not tokens and not any(
                k in info
                for k in (
                    "芯片",
                    "控制器",
                    "定时器",
                    "稳压",
                    "regulator",
                    "controller",
                    "microcontroller",
                    "timer",
                    "converter",
                )
            ):
                continue
        if category == "switch" and (
            _MOS.search(text)
            or _BJT.search(text)
            or not any(k in info for k in ("switch", "开关", "按键", "msk12", "按钮"))
        ):
            continue
        momentary = category == "switch" and re.search(
            r"reset|momentary|tact|复位|轻触", f"{c.name} {c.value} {c.package}", re.IGNORECASE
        )
        if momentary and re.search(r"slide|msk12|toggle|自锁|拨动|拨码", info, re.IGNORECASE):
            continue
        if category == "connector":
            if kind not in {"typec", "usb"} and any(
                k in info + _identity(package) for k in ("usb", "typec")
            ):
                continue
            if kind == "typec":
                contacts = re.search(r"(\d+)\s*P", c.package, re.IGNORECASE)
                actual = attrs.get("Number of Contacts")
                if contacts and actual and str(actual).upper() != contacts[1] + "P":
                    continue
                family = ("typec", "usbc")
            elif kind == "usb":
                if _usb(info + _identity(package)):
                    continue
                family = ("usb",)
            elif kind == "ph":
                family = ("ph20", "ph2", "b2bph")
            elif kind == "header":
                family = ("hdr", "header", "排针", "排母")
                if len(c.pins) >= 5 and re.fullmatch(r"HDR-1x\d+", c.package, re.IGNORECASE):
                    spec = f"{package} {attrs.get('Pitch', '')} {text}"
                    if not re.search(r"2\.54", spec) or re.search(
                        r"\b2\s*[x×]\s*\d+|双排|double row|HDR-SMD", spec, re.IGNORECASE
                    ):
                        continue
            elif kind == "xh":
                pitch = attrs.get("Pitch") or attrs.get("Supplier Footprint") or package
                if not re.search(r"(?:P(?:itch)?[= -]?)?2\.54(?:mm|\b)", pitch, re.IGNORECASE):
                    continue
                family = ("xh254", "xh2", "b2bxh")
            else:
                family = ("connector", "连接器", "端子", "header", "usb", "排针", "排母")
            if not any(k in info + _identity(package) for k in family):
                continue
        if category == "diode" and (
            _OPTICAL.search(text)
            or not (
                model or re.search(r"diode|二极管|schottky|rectifier|肖特基", text, re.IGNORECASE)
            )
        ):
            continue
        if category == "led" and not any(
            k in info + _identity(package) for k in ("led", "发光", "红光", "绿光", "蓝光")
        ):
            continue
        if category == "led":
            color = _color(f"{c.name} {c.value}")
            actual_color = str(
                attrs.get("Illumination Color")
                or attrs.get("发光颜色")
                or f"{description} {attrs.get('LCSC Part Name', '')} {title}"
            )
            if color and _color(actual_color) != color:
                continue
        pins = device.get("pins") or []
        max_num = max((int(p.number) for p in c.pins if p.number.isdigit()), default=0)
        pkg_match = re.search(
            r"(?:LQFP|QFP|QFN|TSSOP|SSOP|SOIC|SOP|DIP|BGA|WLCSP)[- _]?(\d+)",
            c.package,
            re.IGNORECASE,
        )
        pkg_pins = int(pkg_match[1]) if pkg_match else 0
        if kind == "typec":
            max_pins = 24
        else:
            max_pins = max(len(c.pins) + 4, 2 * len(c.pins))
            if category == "ic" or c.role == "mcu":
                max_pins = max(max_pins, max_num + 8, pkg_pins + 4)
        if not pins or len(pins) > max_pins:
            continue
        if any(not isinstance(p, dict) for p in pins):
            continue
        numbers = {pin_number(p.get("pinNumber")): str(p.get("pinName", "")).upper() for p in pins}
        if None in numbers or len(numbers) != len(pins):
            continue
        if momentary and len(numbers) != len(c.pins):
            continue
        if kind in {"header", "ph", "xh"} and len(numbers) != len(c.pins):
            continue
        usb = kind == "typec"
        charger = category == "ic" and "tp4056" in request
        transistor = category in _TRANSISTOR_PINS
        if transistor and not _transistor_matches(c, category, text, numbers):
            continue
        polar = category == "led" or (
            category == "diode"
            and any(_pin_role(p.name, p.number, False) in {"A", "K"} for p in c.pins)
        )
        mapping = (None, {})
        if usb or charger or polar or transistor:
            mapping = _map_pins(c, numbers, usb, charger, polar=polar)
            if mapping is None:
                continue
        elif any(p.number not in numbers for p in c.pins):
            continue
        remap, parallel = mapping
        if category == "ic" and not _ic_roles_match(c, numbers, remap or {}):
            continue
        aliases = {
            "ANODE": "A",
            "CATHODE": "K",
            "+": "A",
            "-": "K",
            "VSS": "GND",
            "VDD": "VCC",
            "VBUS": "VCC",
        }
        conflicts = [
            {"A", "K"},
            {"VCC", "GND"},
            {"B", "E"},
            {"B", "C"},
            {"C", "E"},
            {"D", "S"},
            {"G", "D"},
            {"G", "S"},
        ]
        if remap is None and any(
            {
                aliases.get(p.name.upper(), p.name.upper()),
                aliases.get(numbers[p.number], numbers[p.number]),
            }
            in conflicts
            for p in c.pins
        ):
            continue
        part_class = str(attrs.get("JLCPCB Part Class", "")).lower()
        basic = "basic" in part_class or "基础" in part_class
        score = (basic, package_match, len(pins) == len(c.pins))
        ranked.append(
            (
                score,
                ResolvedPart(
                    c.designator,
                    code,
                    device["uuid"],
                    library_uuid,
                    title,
                    package,
                    sym["uuid"],
                    fp["uuid"],
                    basic,
                    term,
                    fallback,
                    remap or {},
                    parallel,
                    numbers if remap else {},
                    {k: attrs[k] for k in ("Name", "Value") if attrs.get(k)},
                ),
            )
        )
    return max(ranked, key=lambda pair: pair[0])[1] if ranked else None


_EXACT = """
const result = [];
for (const id of input.ids) {
    let hit;
    try { hit = await eda.lib_Device.getByLcscIds(id, input.library); }
    catch (_err) { continue; }
    for (const row of Array.isArray(hit) ? hit : hit ? [hit] : []) {
        if (!row.symbol?.uuid || !row.footprint?.uuid) continue;
        const attrs = row.otherProperty || {};
        let g;
        try { g = await eda.lib_Symbol.getGeometry(row.symbol.uuid, input.library); }
        catch (_err) { continue; }
        result.push({
            uuid: row.uuid, displayTitle: row.name, description: row.description || '',
            symbol: row.symbol, footprint: {...row.footprint,
                title: row.footprint.name || attrs.Package || attrs['3D Model Title'] || attrs['Supplier Footprint']},
            attributes: attrs, pins: (g?.pins || []).map(({pinNumber,pinName})=>({pinNumber,pinName})),
        });
    }
}
return result;
"""
_BATCH = """
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function runPool(items, limit, fn) {
    const out = new Array(items.length);
    let idx = 0;
    const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
        while (idx < items.length) {
            const cur = idx++;
            out[cur] = await fn(items[cur], cur);
        }
    });
    await Promise.all(workers);
    return out;
}
async function searchSafe(wd) {
    const clean = wd.replace(/\\s+基础$/u, '');
    for (let attempt = 0; attempt < 5; attempt++) {
        try {
            const raw = (await eda.lib_Device.search(clean, input.library, undefined, undefined, 30, 1)) || [];
            return raw.filter((item) => {
                const sid = String(item?.supplierId || '');
                return /^C[1-9]\\d*$/.test(sid) && !/^C99\\d{4,}$/.test(sid);
            }).slice(0, 5);
        } catch (err) {
            if (attempt < 4 && String(err?.code || err?.message || err).includes('DOCUMENT_NOT_READY')) {
                await sleep(700);
                continue;
            }
            return [];
        }
    }
    return [];
}
let groups;
try {
    groups = await eda.lib_Device.batchSearchDevices({
        uid: 'lcsc', queries: input.terms.map((wd) => ({ wd, limit: 10 }))
    });
} catch (_err) {
    const detailCache = new Map();
    const rawGroups = await runPool(input.terms, 6, async (wd) => ({
        wd,
        items: await searchSafe(wd),
    }));
    const uniqueItems = [];
    const seen = new Set();
    for (const g of rawGroups) {
        for (const item of g.items) {
            if (item?.uuid && !seen.has(item.uuid)) {
                seen.add(item.uuid);
                uniqueItems.push(item);
            }
        }
    }
    await runPool(uniqueItems, 8, async (item) => {
        try {
            const d = await eda.lib_Device.get(item.uuid, item.libraryUuid || input.library);
            if (!d?.association?.symbol || !d.association.footprint) return;
            detailCache.set(item.uuid, {
                uuid: d.uuid,
                displayTitle: d.name,
                description: d.description || '',
                symbol: d.association.symbol,
                footprint: {
                    ...d.association.footprint,
                    title: d.property?.otherProperty?.Package
                        || d.property?.otherProperty?.['Supplier Footprint']
                        || d.property?.otherProperty?.['3D Model Title'],
                },
                supplierId: d.property?.supplierId || item.supplierId,
                attributes: d.property?.otherProperty || {},
            });
        } catch (_e) {
            // Skip individual malformed device entries.
        }
    });
    groups = rawGroups.map((g) => ({
        wd: g.wd,
        devices: g.items.map((item) => detailCache.get(item.uuid)).filter(Boolean),
    }));
}
const symUuids = [];
const symSeen = new Set();
for (const group of groups) {
    for (const device of group.devices) {
        const uuid = device.symbol?.uuid;
        if (uuid && device.footprint?.uuid && !symSeen.has(uuid)) {
            symSeen.add(uuid);
            symUuids.push(uuid);
        }
    }
}
const pins = new Map();
await runPool(symUuids, 8, async (uuid) => {
    try {
        const g = await eda.lib_Symbol.getGeometry(uuid, input.library);
        pins.set(uuid, (g?.pins || []).map(({ pinNumber, pinName }) => ({ pinNumber, pinName })));
    } catch (_e) {
        pins.set(uuid, null);
    }
});
for (const group of groups) {
    for (const device of group.devices) {
        const uuid = device.symbol?.uuid;
        if (uuid && pins.get(uuid)) {
            device.pins = pins.get(uuid);
        }
    }
}
return groups;
"""


def apply_pin_remaps(design, parts):
    """Replace logical terminals and netlist nodes together, including parallel contacts."""
    for c in design.components:
        part = parts.get(c.designator)
        if not part or not part.pin_remap:
            continue
        actual = {n: PinDef(number=n, name=name) for n, name in part.symbol_pins.items()}
        for net in design.nets:
            nodes = []
            for ref, n in net.nodes:
                if ref != c.designator:
                    nodes.append((ref, n))
                    continue
                for target in [part.pin_remap[n], *part.parallel_pins.get(n, [])]:
                    if actual[target].net not in (None, net.net_name):
                        raise ValueError(f"{ref}.{target}: conflicting nets after pin remap")
                    actual[target].net = net.net_name
                    nodes.append((ref, target))
            net.nodes = list(dict.fromkeys(nodes))
        c.pins = list(actual.values())
        if "1" in actual and c.role == "led":
            polarity = _pin_role(actual["1"].name, "1", False)
            c.polarity = {"K": "pin1_cathode", "A": "pin1_anode"}.get(polarity, "none")


def resolve_parts(
    design: CircuitDesign, session: LcedaCliBridge, *, project_devices=()
) -> dict[str, ResolvedPart]:
    parts = [c for c in design.components if c.role != "mounting_hole"]
    edition = getattr(session, "edition", "mainland")
    terms = {}
    for c in parts:
        if not c.value.strip():
            c.value = _value(c)
        words = [word[:250].strip() for word in search_terms(c, edition=edition) if word.strip()]
        if words and edition != "international":
            basic = words[0].removesuffix(" 基础") + " 基础"
            words = list(dict.fromkeys([basic, *words]))
        terms[c.designator] = words
    found = {}
    if project_devices:
        rows = session.invoke(
            """
            for (const row of input.rows) {
                const g=await eda.lib_Symbol.getGeometry(row.symbol.uuid,'project');
                row.pins=(g?.pins || []).map(({pinNumber,pinName})=>({pinNumber,pinName}));
            }
            return input.rows;
        """,
            {"rows": project_devices},
        )
        for c in parts:
            candidate = select_candidate(c, rows, "project", "project-library", exact=True)
            if candidate is None:
                candidate = select_candidate(c, rows, "project", "project-library", fallback=True)
            if candidate:
                found[c.designator] = candidate
    need_library = len(found) != len(parts)
    library = (
        session.invoke("return await eda.lib_LibrariesList.getSystemLibraryUuid();")
        if need_library
        else None
    )
    if need_library and not library:
        raise ValueError("LCSC system library unavailable")
    pending = [c for c in parts if c.designator not in found]
    ids = list(dict.fromkeys(c.lcsc_part for c in pending if valid_lcsc(c.lcsc_part)))
    if edition == "international":
        # International keyword search also returns unrelated package-only matches.
        ids = list(
            dict.fromkeys([*ids, *(code for c in pending if (code := _suggested_lcsc_id(c)))])
        )
    if ids:
        rows = session.invoke(_EXACT, {"ids": ids, "library": library})
        for c in pending:
            if item := select_candidate(c, rows, library, "getByLcscIds", exact=True):
                found[c.designator] = item
            elif (code := _suggested_lcsc_id(c)) in ids:
                proxy = c.model_copy(update={"lcsc_part": code})
                if item := select_candidate(
                    proxy, rows, library, "getByLcscIds", exact=True, fallback=True
                ):
                    found[c.designator] = item
    for wide in (False, True):
        pending = [c for c in parts if c.designator not in found]
        queries = {
            c.designator: terms[c.designator][1:] if wide else terms[c.designator][:1]
            for c in pending
        }
        words = list(dict.fromkeys(w for group in queries.values() for w in group))
        groups = {}
        for start in range(0, len(words), 100):
            rows = session.invoke(_BATCH, {"terms": words[start : start + 100], "library": library})
            groups.update({row["wd"].casefold(): row["devices"] for row in rows})
        for c in pending:
            for word in queries[c.designator]:
                if match := select_candidate(
                    c,
                    groups.get(word.casefold(), []),
                    library,
                    word,
                    fallback=wide or valid_lcsc(c.lcsc_part),
                ):
                    found[c.designator] = match
                    break
    still_missing = [c for c in parts if c.designator not in found]
    # On new layouts only, allow a preferred (unpinned) 0603 MLCC to grow one
    # size when the 16 V X7R rating cannot be satisfied. Never relax the category,
    # capacitance, dielectric or voltage, and let placement use the real footprint.
    alternatives = {}
    for c in still_missing:
        if (
            _component_kind(c) == "capacitor"
            and c.package == "0603"
            and not c.lcsc_part
            and _quantity("capacitor", _value(c)) == Decimal("1e-5")
        ):
            alternatives[c.designator] = c.model_copy(update={"package": "0805"})
    suggested = {
        c.designator: code
        for c in still_missing
        if (code := _suggested_lcsc_id(alternatives.get(c.designator, c))) is not None
    }
    if suggested:
        rows = session.invoke(
            _EXACT, {"ids": list(dict.fromkeys(suggested.values())), "library": library}
        )
        for c in still_missing:
            code = suggested.get(c.designator)
            if not code:
                continue
            proxy = alternatives.get(c.designator, c).model_copy(update={"lcsc_part": code})
            if item := select_candidate(
                proxy, rows, library, "getByLcscIds", exact=True, fallback=True
            ):
                found[c.designator] = item
                if c.designator in alternatives:
                    design.metadata.setdefault("package_changes", {})[c.designator] = {
                        "requested": c.package,
                        "selected": proxy.package,
                        "reason": c.name,
                    }
    for c in parts:
        verified = found.get(c.designator)
        c.lcsc_part = verified.lcsc_id if verified else None
    apply_pin_remaps(design, found)
    design.metadata["lcsc_resolution"] = {ref: asdict(p) for ref, p in found.items()}
    return found
