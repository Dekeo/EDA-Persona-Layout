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
    "resistor": r"(?:[kKM](?:Ω|ohms?)?|[mµμu]?(?:Ω|ohms?)|[Rr])",
    "capacitor": r"[pnuµμm]?[Ff]",
    "inductor": r"[pnuµμm]?[Hh]",
}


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
    """Ignore package codes, supply voltages, identifiers and dielectric codes like X7R."""
    if kind not in _UNITS:
        return ""
    pattern = rf"(?<![a-zA-Z0-9.])(\d+(?:\.\d+)?)\s*({_UNITS[kind]})(?![a-zA-Z0-9])"
    values = {n + unit for n, unit in re.findall(pattern, text)}
    return values.pop() if len(values) == 1 else ""


def passive_si(kind: str, text: str) -> float:
    """Parse a complete, positive component value. Never extract numbers from free text."""
    units = {
        "resistor": r"([µμumkKM]?)(?:Ω|[Oo]hms?|[Rr])?",
        "capacitor": r"([pnuµμm]?)[Ff]",
    }
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)[ \t]*" + units[kind], text.strip())
    if not match or len(text) > 40:
        raise ValueError("Invalid passive value")
    exponent = {
        "p": -12,
        "n": -9,
        "u": -6,
        "µ": -6,
        "μ": -6,
        "m": -3,
        "": 0,
        "k": 3,
        "K": 3,
        "M": 6,
    }
    value = float(Decimal(match[1]).scaleb(exponent[match[2]]))
    if not 0 < value < float("inf"):
        raise ValueError("Non-positive passive value")
    return value
