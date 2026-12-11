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


def search_terms(c: ComponentSpec) -> list[str]:
    if c.role == "mounting_hole":
        return []
    desc = f"{c.name} {c.package} {c.value}".upper()
    value = c.value.strip().replace("Ω", "").replace("µ", "u").replace("μ", "u")
    if re.fullmatch(r"[RC]\d+", c.designator, re.IGNORECASE) and value:
        if c.designator.startswith("R") and value.isdecimal():
            value += "R"
        if "SMD-CAN" in desc:
            return [
                f"{value} {c.rated_voltage:g}V 铝电解" if c.rated_voltage else f"{value} 铝电解"
            ]
        return [f"{value} {c.package} 基础", f"{value} {c.package}"]
    if c.role == "led":
        color = "绿光" if any(k in desc for k in ("绿", "GREEN")) else "红光"
        term = f"{c.package} {color} LED"
        return [term + " 基础", term]
    if "TYPE-C" in desc or "USB-C" in desc:
        pins = re.search(r"(\d+)\s*P\b", desc)
        return ["TYPE-C " + pins[1] + "P" if pins else "TYPE-C"]
    if "PH2.0" in desc or "JST-PH-2" in desc:
        return ["PH2.0 2P", "B2B-PH-K"]
    if any(k in desc for k in ("拨动", "SLIDE", "SPST", "POWER SWITCH")):
        return ["MSK-12C02", "SS-12D00"]
    for model in ("TP4056", "TLC555", "NE555", "BCV47"):
        if model in desc:
            return [f"{model} {c.package}", model]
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
        package = fp.get("displayTitle") or fp.get("title") or attrs.get("Package", "")
        package_match = _identity(c.package) in _identity(package)
        if (
            not exact
            and re.fullmatch(r"(0201|0402|0603|0805|1206|1210)", c.package)
            and not package_match
        ):
            continue
        if not exact and re.fullmatch(r"[RC]\d+", c.designator):
            requested = _quantity(c.value)
            actual = _quantity(attrs.get("Value", ""))
            if requested is not None and (actual is None or not isclose(requested, actual)):
                continue
            family = str(fp.get("title", package)).upper()
            if (c.designator.startswith("R") and family.startswith("C")) or (
                c.designator.startswith("C") and family.startswith("R")
            ):
                continue
        info = _identity(
            " ".join(
                str(s)
                for s in (title, device.get("description", ""), attrs.get("Manufacturer Part", ""))
            )
        )
        if not exact and (c.role in {"power", "ic", "mcu"} or c.designator.startswith("Q")):
            model = next(
                (t for t in (c.name.partition(" ")[0], c.package) if re.search(r"[A-Za-z].*\d", t)),
                "",
            )
            if model and _identity(model) not in info:
                continue
        pins = device.get("pins")
        if pins is not None:
            numbers = {str(p["pinNumber"]): str(p["pinName"]).upper() for p in pins}
            if any(p.number not in numbers for p in c.pins):
                continue
            if any(
                {p.name.upper(), numbers[p.number]}
                in ({"A", "K"}, {"+", "-"}, {"VCC", "GND"}, {"B", "E"}, {"B", "C"}, {"C", "E"})
                for p in c.pins
            ):
                continue
        count = str(len(pins) if pins is not None else attrs.get("Pin Count", ""))
        if count.isdecimal() and int(count) < len(c.pins):
            continue
        basic = term.endswith(" 基础") or str(attrs.get("JLCPCB Part Class", "")).lower() in {
            "basic",
            "基础库",
        }
        score = (basic, package_match, count == str(len(c.pins)))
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
    const hit = await eda.lib_Device.getByLcscIds(id, input.library);
    for (const row of Array.isArray(hit) ? hit : hit ? [hit] : []) {
        const d = await eda.lib_Device.get(row.uuid, input.library);
        if (!d?.association?.symbol || !d.association.footprint) continue;
        result.push({uuid:d.uuid, displayTitle:d.name, symbol:d.association.symbol,
            footprint:{...d.association.footprint, title:d.property.otherProperty?.Package},
            supplierId:d.property.supplierId, attributes:d.property.otherProperty});
    }
}
return result;
"""
_BATCH = """
const groups = await eda.lib_Device.batchSearchDevices({
    uid:'lcsc', queries:input.terms.map(wd => ({wd, limit:10}))
});
const pins = new Map();
for (const group of groups) {
    for (const device of group.devices) {
        const uuid = device.symbol?.uuid;
        if (!uuid || !device.footprint?.uuid) continue;
        if (!pins.has(uuid)) {
            const g = await eda.lib_Symbol.getGeometry(uuid,input.library);
            pins.set(uuid,(g?.pins || []).map(({pinNumber,pinName}) => ({pinNumber,pinName})));
        }
        device.pins = pins.get(uuid);
    }
}
return groups;
"""


def resolve_parts(design: CircuitDesign, session: LcedaCliBridge) -> dict[str, ResolvedPart]:
    parts = [c for c in design.components if c.role != "mounting_hole"]
    terms = {}
    for c in parts:
        words = [word[:250].strip() for word in search_terms(c) if word.strip()]
        if words:
            basic = words[0].removesuffix(" 基础") + " 基础"
            words = list(dict.fromkeys([basic, *words]))
        terms[c.designator] = words
    library = session.invoke("return await eda.lib_LibrariesList.getSystemLibraryUuid();")
    if not library:
        raise ValueError("LCSC system library unavailable")
    found = {}
    ids = list(dict.fromkeys(c.lcsc_part for c in parts if valid_lcsc(c.lcsc_part)))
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
    for c in parts:
        if c.designator in found:
            c.lcsc_part = found[c.designator].lcsc_id
    design.metadata["lcsc_resolution"] = {ref: asdict(p) for ref, p in found.items()}
    return found
