"""Select orderable devices from the client's LCSC catalogue in bounded batches."""

import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from math import isclose

from ..core.models import CircuitDesign, ComponentSpec, PinDef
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
    ("C", 1e-8, "0805"): "C1710",
    ("C", 1e-7, "0805"): "C49678",
    ("C", 1e-5, "0805"): "C15850",
    ("C", 2.2e-5, "0805"): "C45783",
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


def _suggested_lcsc_id(c: ComponentSpec) -> str | None:
    desc = f"{c.name} {c.package} {c.value}".upper()
    pkg = _size(c.package)
    if re.fullmatch(r"[RC]\d+", c.designator, re.IGNORECASE) and c.value:
        qty = _quantity(c.value)
        if qty is not None:
            kind = c.designator[0].upper()
            for (k, v, p), code in _COMMON_LCSC_BY_PASSIVE.items():
                if k == kind and p == pkg and isclose(qty, v, rel_tol=0.02):
                    return code
    if c.role == "led":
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
        ("BCV47", "C182127"),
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
    "1N5819",
    "SS14",
    "S8050",
    "2N3904",
    "BC847",
    "BCV47",
    "MSK-12C02",
)


def _color_en(zh: str) -> str:
    return next((en.capitalize() for en, cn in _COLORS if cn == zh), "")


def search_terms(c: ComponentSpec, *, edition: str = "mainland") -> list[str]:
    if c.role == "mounting_hole":
        return []
    desc = f"{c.name} {c.package} {c.value}".upper()
    value = c.value.strip().replace("Ω", "").replace("µ", "u").replace("μ", "u")
    intl = edition == "international"
    if any(k in desc for k in ("电位器", "POTENTIOMETER", "TRIMMER")):
        en = [f"{c.value} Potentiometer {c.package}".strip(), f"{c.value} Potentiometer".strip()]
        zh = [f"{c.value} 电位器 {c.package}", f"{c.value} 电位器"]
        return list(dict.fromkeys([*en, *zh] if intl else [*zh, *en]))
    if re.fullmatch(r"[RC]\d+", c.designator, re.IGNORECASE) and value:
        if c.designator.startswith("R") and value.isdecimal():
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
    if c.role == "led":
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
    if any(k in desc for k in ("拨动", "SLIDE", "SPST", "POWER SWITCH")):
        return ["MSK-12C02", "SS-12D00"]
    for model in _MODELS:
        if model in desc:
            return [f"{model} {c.package}", model]
    if ("MODULE" in desc or "模块" in desc) and len(c.pins) == 3:
        return [c.package, c.name]
    return list(dict.fromkeys(filter(None, [f"{c.name} {c.package}".strip(), c.package, c.name])))


def _identity(text):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(text).lower())


def _quantity(text):
    """Parse a catalogue resistance or capacitance including its engineering prefix."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([pnuµμmkKM]?)(?:[rRΩfF]|ohms?)?", str(text).strip())
    if match is None:
        return None
    scales = {
        "p": 1e-12,
        "n": 1e-9,
        "u": 1e-6,
        "μ": 1e-6,
        "µ": 1e-6,
        "m": 1e-3,
        "k": 1e3,
        "K": 1e3,
        "M": 1e6,
        "": 1,
    }
    return float(match[1]) * scales[match[2]]


def _extract_value(attrs: dict, title: str, description: str):
    for key in ("Value", "Resistance", "Capacitance", "阻值", "容值"):
        if (raw := attrs.get(key)) and (qty := _quantity(raw)) is not None:
            return qty
    for text in (description, attrs.get("LCSC Part Name", ""), title):
        if not text:
            continue
        for match in re.finditer(
            r"(?:阻值|容值)[:：]?\s*(\d+(?:\.\d+)?\s*[pnuµμmkKM]?(?:[rRΩfF]))|"
            r"\b(\d+(?:\.\d+)?\s*[pnuµμmkKM](?:[rRΩfF]|(?=\b))|\d+(?:\.\d+)?\s*[rRΩ])\b",
            str(text),
        ):
            token = match.group(1) or match.group(2)
            if token and (qty := _quantity(token)) is not None:
                return qty
    return None


def _pin_role(name, number, usb):
    name = name.upper().strip().strip("#~/")
    if usb:
        if re.fullmatch(r"(?:SHIELD|SHELL|EH|S)\d*", name) or re.fullmatch(r"(?:S|EH)\d+", number):
            return "SHIELD"
        for pattern, role in (
            (r"VBUS\d*", "VBUS"),
            (r"GND\d*", "GND"),
            (r"(?:DP|D\+)\d*", "DP"),
            (r"(?:DN|DM|D-)\d*", "DN"),
        ):
            if re.fullmatch(pattern, name):
                return role
    return {"ANODE": "A", "+": "A", "CATHODE": "K", "-": "K", "PAD": "EP"}.get(name, name)


def _map_pins(c, numbers, usb, charger):
    roles = defaultdict(list)
    for n, name in numbers.items():
        roles[_pin_role(name, n, usb)].append(n)
    mapped, extras = {}, {}
    uses = defaultdict(list)
    for pin in c.pins:
        role = _pin_role(pin.name, pin.number, usb)
        if usb and re.fullmatch(r"(?:NC|NO_CONNECT)\d*", role) and not pin.net:
            continue
        targets = roles.get(role, [])
        if usb and role == "SHIELD" and not targets:
            targets = roles.get("GND", [])
        if not targets:
            return None
        uses[tuple(targets)].append(pin)
    for targets, pins in uses.items():
        nets = {p.net for p in pins}
        if len(nets) > 1:
            # Distinct nets require individually identifiable contacts.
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
    if charger and roles.get("EP") and not any(n in mapped.values() for n in roles["EP"]):
        ground = next((p.number for p in c.pins if p.name.upper() == "GND"), None)
        if not ground:
            return None
        extras.setdefault(ground, []).extend(roles["EP"])
    return mapped, extras


def select_candidate(c, devices, library_uuid, term, *, exact=False, fallback=False):
    ranked = []
    kind = _connector_kind(c)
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
        if requested_size and requested_size != _size(package):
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
        if re.fullmatch(r"[RC]\d+", c.designator):
            requested = _quantity(c.value)
            actual = _extract_value(attrs, title, description)
            if requested is None or (
                actual is None or not isclose(requested, actual, rel_tol=0.02)
            ):
                continue
            family = str(fp.get("title") or attrs.get("3D Model Title") or package or "").upper()
            identity = " ".join((title, description, str(attrs.get("LCSC Part Name", "")))).lower()
            resistive = (
                family.startswith(("R0", "R1", "RES"))
                or any(k in attrs for k in ("Resistance", "阻值"))
                or any(k in identity for k in ("resistor", "电阻", "电位器", "potentiometer"))
            )
            capacitive = (
                family.startswith(("C0", "C1", "CAP"))
                or any(k in attrs for k in ("Capacitance", "容值"))
                or any(k in identity for k in ("capacitor", "电容", "mlcc"))
            )
            if (resistive, capacitive) != (
                c.designator.startswith("R"),
                c.designator.startswith("C"),
            ):
                continue
            if "SMD-CAN" in c.package.upper() and not any(
                word in family for word in ("CAP-SMD", "SMD-CAN")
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
        request = _identity(c.name + " " + c.package + " " + c.value)
        model = next((_identity(m) for m in _MODELS if _identity(m) in request), "")
        if (
            term == "project-library"
            and not exact
            and not (
                model
                or re.fullmatch(r"[RC]\d+", c.designator)
                or c.role in {"power", "ic", "mcu", "connector", "led", "button"}
            )
        ):
            continue
        if model and model not in info:
            continue
        if c.role in {"power", "ic", "mcu"} and not model:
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
        if c.role == "button" and not any(
            k in info for k in ("switch", "开关", "按键", "msk12", "按钮")
        ):
            continue
        if c.role == "connector":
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
            elif kind == "xh":
                pitch = attrs.get("Pitch") or attrs.get("Supplier Footprint") or package
                if not re.search(r"(?:P(?:itch)?[= -]?)?2\.54(?:mm|\b)", pitch, re.IGNORECASE):
                    continue
                family = ("xh254", "xh2", "b2bxh")
            else:
                family = ("connector", "连接器", "端子", "header", "usb", "排针", "排母")
            if not any(k in info + _identity(package) for k in family):
                continue
        if c.role == "led" and not any(
            k in info + _identity(package) for k in ("led", "发光", "红光", "绿光", "蓝光")
        ):
            continue
        if c.role == "led":
            color = _color(f"{c.name} {c.value}")
            actual_color = str(
                attrs.get("Illumination Color")
                or attrs.get("发光颜色")
                or f"{description} {attrs.get('LCSC Part Name', '')} {title}"
            )
            if color and _color(actual_color) != color:
                continue
        pins = device.get("pins") or []
        if not pins or len(pins) > max(len(c.pins) + 4, 2 * len(c.pins)):
            continue
        numbers = {str(p["pinNumber"]): str(p.get("pinName", "")).upper() for p in pins}
        if kind in {"header", "ph", "xh"} and len(numbers) != len(c.pins):
            continue
        usb = kind == "typec"
        charger = "tp4056" in request
        polar = c.role == "led" or (
            c.designator.startswith("D")
            and any(_pin_role(p.name, p.number, False) in {"A", "K"} for p in c.pins)
        )
        mapping = (None, {})
        if usb or charger or polar:
            mapping = _map_pins(c, numbers, usb, charger)
            if mapping is None:
                continue
        elif any(p.number not in numbers for p in c.pins):
            continue
        remap, parallel = mapping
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
    ids = list(
        dict.fromkeys(
            c.lcsc_part for c in parts if c.designator not in found and valid_lcsc(c.lcsc_part)
        )
    )
    if ids:
        rows = session.invoke(_EXACT, {"ids": ids, "library": library})
        for c in parts:
            if item := select_candidate(c, rows, library, "getByLcscIds", exact=True):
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
    suggested = {
        c.designator: code for c in still_missing if (code := _suggested_lcsc_id(c)) is not None
    }
    if suggested:
        rows = session.invoke(
            _EXACT, {"ids": list(dict.fromkeys(suggested.values())), "library": library}
        )
        for c in still_missing:
            code = suggested.get(c.designator)
            if not code:
                continue
            proxy = c.model_copy(update={"lcsc_part": code})
            if item := select_candidate(
                proxy, rows, library, "getByLcscIds", exact=True, fallback=True
            ):
                found[c.designator] = item
    for c in parts:
        verified = found.get(c.designator)
        c.lcsc_part = verified.lcsc_id if verified else None
    apply_pin_remaps(design, found)
    design.metadata["lcsc_resolution"] = {ref: asdict(p) for ref, p in found.items()}
    return found
