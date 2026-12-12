"""Passive identity and unit-bearing values shared by the planner and catalogue."""

import re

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
