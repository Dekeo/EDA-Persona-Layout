"""Select orderable devices from the client's LCSC catalogue in bounded batches."""

import re
from dataclasses import asdict, dataclass
from math import isclose

from ..core.models import CircuitDesign, ComponentSpec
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


def _suggested_lcsc_id(c: ComponentSpec) -> str | None:
    desc = f"{c.name} {c.package} {c.value}".upper()
    pkg = re.sub(r"^[RC]", "", c.package.strip().upper())
    if re.fullmatch(r"[RC]\d+", c.designator, re.IGNORECASE) and c.value:
        qty = _quantity(c.value)
        if qty is not None:
            kind = c.designator[0].upper()
            for (k, v, p), code in _COMMON_LCSC_BY_PASSIVE.items():
                if k == kind and p == pkg and isclose(qty, v, rel_tol=0.02):
                    return code
    if "TYPE-C" in desc or "USB-C" in desc:
        if "6P" in desc or len(c.pins) <= 8:
            return "C456012"
        return "C2765186"
    for model, code in (
        ("TP4056", "C16581"),
        ("TLC555", "C6986"),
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


def search_terms(c: ComponentSpec) -> list[str]:
    if c.role == "mounting_hole":
        return []
    desc = f"{c.name} {c.package} {c.value}".upper()
    value = c.value.strip().replace("Ω", "").replace("µ", "u").replace("μ", "u")
    if any(k in desc for k in ("电位器", "POTENTIOMETER", "TRIMMER")):
        return [f"{c.value} 电位器 {c.package}", f"{c.value} 电位器"]
    if re.fullmatch(r"[RC]\d+", c.designator, re.IGNORECASE) and value:
        if c.designator.startswith("R") and value.isdecimal():
            value += "R"
        if "SMD-CAN" in desc:
            return [
                f"{value} {c.rated_voltage:g}V 铝电解" if c.rated_voltage else f"{value} 铝电解"
            ]
        return [f"{value} {c.package} 基础", f"{value} {c.package}"]
    if c.role == "led":
        color = (
            "绿光"
            if any(k in desc for k in ("绿", "GREEN"))
            else ("蓝光" if any(k in desc for k in ("蓝", "BLUE")) else "红光")
        )
        term = f"{c.package} {color} LED"
        return [term + " 基础", term]
    if "TYPE-C" in desc or "USB-C" in desc:
        pins = re.search(r"(\d+)\s*P\b", desc)
        return ["TYPE-C " + pins[1] + "P" if pins else "TYPE-C"]
    if "PH2.0" in desc or "JST-PH-2" in desc:
        return ["PH2.0 2P", "B2B-PH-K"]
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


def select_candidate(c, devices, library_uuid, term, *, exact=False, fallback=False):
    ranked = []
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
        package_match = _identity(c.package) in _identity(package) or _identity(
            c.package
        ) in _identity(title)
        specified_package = re.fullmatch(
            r"(0201|0402|0603|0805|1206|1210|(?:E?SOP|SOIC|TSSOP|QFN|LQFP|DIP|SOT)-?\d+)",
            c.package.upper(),
        )
        if specified_package and not package_match:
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
            if "usbc" in request or "typec" in request:
                family = ("typec", "usbc")
            elif "jstph" in request or "ph20" in request:
                family = ("ph20", "ph2", "b2bph")
            else:
                family = ("connector", "连接器", "端子", "header", "usb", "排针", "排母")
            if not any(k in info + _identity(package) for k in family):
                continue
        if c.role == "led" and not any(
            k in info + _identity(package) for k in ("led", "发光", "红光", "绿光", "蓝光")
        ):
            continue
        if c.role == "led":
            colors = (("red", "红"), ("green", "绿"), ("blue", "蓝"))
            if any(
                any(k in request for k in pair) and not any(k in info for k in pair)
                for pair in colors
            ):
                continue
        pins = device.get("pins") or []
        numbers = {str(p.get("pinNumber")): str(p.get("pinName", "")).upper() for p in pins}
        if not pins or any(p.number not in numbers for p in c.pins):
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
        if any(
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
        const d = await eda.lib_Device.get(row.uuid, input.library);
        if (!d?.association?.symbol || !d.association.footprint) continue;
        let symPins = null;
        try {
            const g = await eda.lib_Symbol.getGeometry(d.association.symbol.uuid, input.library);
            symPins = (g?.pins || []).map(({ pinNumber, pinName }) => ({ pinNumber, pinName }));
        } catch (_e) {
            symPins = null;
        }
        result.push({
            uuid: d.uuid,
            displayTitle: d.name,
            description: d.description || '',
            symbol: d.association.symbol,
            footprint: {
                ...d.association.footprint,
                title: d.property?.otherProperty?.Package || d.property?.otherProperty?.['Supplier Footprint'] || d.property?.otherProperty?.['3D Model Title'],
            },
            supplierId: d.property?.supplierId,
            attributes: d.property?.otherProperty || {},
            ...(symPins ? { pins: symPins } : {}),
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


def resolve_parts(
    design: CircuitDesign, session: LcedaCliBridge, *, project_devices=()
) -> dict[str, ResolvedPart]:
    parts = [c for c in design.components if c.role != "mounting_hole"]
    terms = {}
    for c in parts:
        words = [word[:250].strip() for word in search_terms(c) if word.strip()]
        if words:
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
    design.metadata["lcsc_resolution"] = {ref: asdict(p) for ref, p in found.items()}
    return found
