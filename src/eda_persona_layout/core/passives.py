"""Passive identity and unit-bearing values shared by the planner and catalogue."""

import re
from decimal import Decimal

PASSIVES = {"R": "resistor", "C": "capacitor", "L": "inductor"}
_NAMES = {
    "resistor": r"resistor|resistance|电阻|电位器|potentiometer",
    "capacitor": r"capacitor|capacitance|电容|mlcc",
    "inductor": r"inductor|inductance|电感",
}
_UNITS = {
    "resistor": r"(?:[kKM](?:Ω|Ω|[Oo]hms?)?|[mµμu]?(?:Ω|Ω|[Oo]hms?)|[Rr])",
    "capacitor": r"[pnuµμm]?[Ff]",
    "inductor": r"[pnuµμm]?[Hh]",
}
_NOMINALS = {
    "resistor": r"([µμumkKM]?)(?:Ω|Ω|[Oo]hms?|[Rr])?",
    "capacitor": r"([pnuµμm]?)[Ff]",
    "inductor": r"([pnuµμm]?)[Hh]",
}
_EXPONENT = {"p": -12, "n": -9, "u": -6, "µ": -6, "μ": -6, "m": -3, "": 0, "k": 3, "K": 3, "M": 6}


def passive_kind(ref, name, role):
    # A load mentioned in a part name (e.g. "LED resistor") is not its category.
    if match := re.match(r"^(RES|CAP|IND|[RCL])(?=[\d_-]|$)", ref.upper()):
        return PASSIVES[{"RES": "R", "CAP": "C", "IND": "L"}.get(match[1], match[1])]
    if role == "decoupling":
        return "capacitor"
    if role in ("passive", "other", *PASSIVES.values()):
        for kind, pattern in _NAMES.items():
            if role == kind or re.search(pattern, name, re.IGNORECASE):
                return kind
    return None


def passive_value(kind, text):
    """Extract a single labelled value from a name, never a substring of a broken unit."""
    if kind not in _UNITS:
        return ""
    pattern = (
        rf"(?<![a-zA-Z0-9.ΩΩµμ+\-])([0-9]+(?:\.[0-9]+)?)[ \t]*"
        rf"({_UNITS[kind]})(?![a-zA-Z0-9.ΩΩµμ])"
    )
    values = {n + unit for n, unit in re.findall(pattern, text)}
    return values.pop() if len(values) == 1 else ""


def nominal_si(kind: str, text: str) -> Decimal:
    """A complete nominal with its dimension. Keep decimal precision for kit comparisons."""
    if kind not in _NOMINALS or not isinstance(text, str) or len(text) > 40:
        raise ValueError("Invalid passive value")
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)[ \t]*" + _NOMINALS[kind], text.strip(" \t\u3000"))
    if not match:
        raise ValueError("Invalid passive value")
    # String construction avoids rounding to the process's Decimal context precision.
    value = Decimal(f"{match[1]}e{_EXPONENT[match[2]]}")
    if value <= 0:
        raise ValueError("Non-positive passive value")
    return value


def passive_si(kind: str, text: str) -> float:
    """Convert a validated nominal for the numerical simulator."""
    return float(nominal_si(kind, text))


def validate_passive_value(ref, name, role, value) -> float | None:
    """Validate the actual R/C field. Neither the component name nor a default repairs it."""
    kind = passive_kind(ref, name, role)
    if kind not in {"resistor", "capacitor"}:
        return None
    try:
        return passive_si(kind, value)
    except ValueError as exc:
        unit = "电阻（Ω）" if kind == "resistor" else "电容（F）"
        raise ValueError(
            f"{ref}.value: {unit}标称值 {value!r} 无效，请核对完整数值和单位。"
        ) from exc


def passive_issues(parts):
    """Yield component-scoped errors for declared nominals, including in-place edits."""
    for part in parts:
        raw = part if isinstance(part, dict) else getattr(part, "__dict__", {})
        value = raw.get("value", "")
        if value == "":
            # Geometry-only imports and old schematic placeholders may omit the field.
            # A required circuit function checks for a concrete value separately.
            continue
        ref = str(raw.get("designator", "")).strip()
        name = str(raw.get("name", ""))
        role = str(raw.get("role", "other")).strip().lower()
        try:
            validate_passive_value(ref, name, role, value)
        except ValueError as exc:
            yield ref, str(exc)
