"""Fill mechanical defaults and recover redundant topology fields before schema validation."""

import re
from collections import defaultdict
from copy import deepcopy

from ..core.passives import passive_kind, passive_value, validate_passive_value
from ..core.pin_identity import check_model_pins, pin_number

_ROLES = {
    "resistor": "passive",
    "capacitor": "passive",
    "inductor": "passive",
    "usb": "connector",
    "header": "connector",
    "port": "connector",
    "switch": "button",
    "key": "button",
    "regulator": "power",
    "ldo": "power",
    "buck": "power",
    "tvs": "protection",
    "esd": "protection",
    "hole": "mounting_hole",
}
_PACKAGES = {
    "0402": (1, 0.5, 0.4),
    "0603": (1.6, 0.8, 0.5),
    "0805": (2, 1.25, 0.8),
    "SOIC8": (5, 6, 1.75),
    "USBC": (9, 7.5, 3.2),
    "TYPEC": (9, 7.5, 3.2),
}
_ENVELOPES = {
    "passive": (1.6, 0.8, 0.5),
    "decoupling": (1.6, 0.8, 0.5),
    "led": (2, 1.25, 1),
    "connector": (8, 5, 4),
    "button": (4, 4, 3),
    "mounting_hole": (3.2, 3.2, 0),
    "crystal": (3.2, 2.5, 0.9),
    "protection": (3, 2, 1),
}


def _ref(value):
    return "".join(value.split()) if isinstance(value, str) else value


def _volts(name):
    label = name.upper()
    if label in {"GND", "VSS", "GROUND"}:
        return 0
    if label == "VBUS":
        return 5
    match = re.fullmatch(r"([+-]?\d+)V(\d*)", label)
    if match:
        return float(match[1] + "." + (match[2] or "0"))
    if re.fullmatch(r"[+-]?\d+\.\d+V", label):
        return float(label[:-1])
    return None


def _normalize_polarity(raw, pins):
    if raw is None or raw is False:
        return "none"
    text = str(raw).strip().lower()
    if text in {"none", "pin1_anode", "pin1_cathode"}:
        return text
    if text in {
        "",
        "false",
        "no",
        "unpolarized",
        "non-polarized",
        "nonpolarized",
        "n/a",
        "null",
        "bi",
        "bidirectional",
    }:
        return "none"
    if any(k in text for k in ("cathode", "pin1_neg", "pin1_k", "neg", "pin2_anode", "pin2_pos")):
        return "pin1_cathode"
    if any(k in text for k in ("anode", "pin1_pos", "pin1_a", "pos", "pin2_cathode", "pin2_neg")):
        return "pin1_anode"
    if raw is True or "polar" in text or text in {"true", "yes", "a/k", "k/a"}:
        if isinstance(pins, list):
            p1 = next(
                (
                    p
                    for p in pins
                    if isinstance(p, dict) and str(p.get("number", "")).strip() == "1"
                ),
                None,
            )
            name = str(p1.get("name", "")).strip().upper() if p1 else ""
            if name in {"K", "CATHODE", "-"}:
                return "pin1_cathode"
            if name in {"A", "ANODE", "+"}:
                return "pin1_anode"
        return "pin1_cathode" if text == "k/a" else "pin1_anode"
    return "none"


def _normalize_part(part):
    if "designator" in part:
        part["designator"] = _ref(part["designator"])
    role = str(part.get("role", "other")).strip().lower()
    ref, name = str(part.get("designator", "")), str(part.get("name", ""))
    if part.get("value", "") == "":
        part["value"] = passive_value(passive_kind(ref, name, role), name)
    if part["value"] != "":
        validate_passive_value(ref, name, role, part["value"])
    role = part["role"] = _ROLES.get(role, role)
    if "polarity" in part:
        part["polarity"] = _normalize_polarity(part["polarity"], part.get("pins"))
    if role == "mounting_hole" and not part.get("pins"):
        part.update(name="M3 mounting hole", package="NPTH-3.2", pins=[])
    package = re.sub("[^A-Z0-9]", "", str(part.get("package", "")).upper())
    size = next(
        (v for k, v in _PACKAGES.items() if k in package), _ENVELOPES.get(role, (5, 5, 1.5))
    )
    for field, default in zip(("width_mm", "footprint_depth_mm", "height_mm"), size):
        if part.get(field) is None:
            part[field] = default
    for field in ("sch_pos", "pcb_pos"):
        if part.get(field) is None:
            part[field] = {"x": 0, "y": 0}
    if isinstance(part.get("pins"), list):
        for pin in part["pins"]:
            if isinstance(pin, dict):
                pin["number"] = pin_number(pin["number"])
                pin.setdefault("name", pin["number"])


def _short_references(parts):
    """Reserve existing numbers before assigning the first unused number per family."""
    aliases = {"LED": "D", "RES": "R", "CAP": "C", "IND": "L", "IC": "U"}
    refs = {
        _ref(p["designator"]): p
        for p in parts
        if isinstance(p, dict) and isinstance(p.get("designator"), str)
    }
    used = {r.upper() for r in refs}
    renamed = {}
    for ref, part in refs.items():
        if re.fullmatch(r"[A-Za-z]{1,3}\d+", ref):
            continue
        role = str(part.get("role", "")).lower()
        match = re.match(r"(LED|RES|CAP|IND|IC|SW|TP|[RCLDUQJH])(?=[_\d-])", ref.upper())
        kind = passive_kind(ref, str(part.get("name", "")), role)
        prefix = (
            aliases.get(match[1], match[1])
            if match
            else {
                "resistor": "R",
                "capacitor": "C",
                "inductor": "L",
                "led": "D",
                "connector": "J",
                "button": "SW",
                "switch": "SW",
                "ic": "U",
            }.get(kind or role)
        )
        if not prefix and (
            match := re.match(r"(LED|RES|CAP|IND|IC|SW|TP|[RCLDUQJH])", ref.upper())
        ):
            prefix = aliases.get(match[1], match[1])
        if prefix:
            index = 1
            while f"{prefix}{index}" in used:
                index += 1
            renamed[ref] = f"{prefix}{index}"
            used.add(renamed[ref])
    return renamed


def _normalize_nets(nets, pin_nodes, renamed):
    """Supplement missing nodes but retain contradictory declarations for the integrity gate."""
    if nets is None:
        nets = []
    if not isinstance(nets, list):
        return nets
    seen = set()
    for net in nets:
        if not isinstance(net, dict) or not isinstance(net.get("net_name"), str):
            continue
        name = net["net_name"]
        seen.add(name)
        nodes = net.setdefault("nodes", [])
        if isinstance(nodes, list):
            for i, pair in enumerate(nodes):
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise ValueError(
                        f"Net {name}.nodes[{i}]: expected [designator, pin], got {pair!r}"
                    )
                ref, pin = _ref(pair[0]), pair[1]
                number = pin_number(pin)
                if not isinstance(ref, str) or not ref or number is None:
                    raise ValueError(f"Net {name}.nodes[{i}]: invalid pin {ref}.{pin!r}")
                nodes[i] = [renamed.get(ref, ref), number]
            nodes.extend(node for node in pin_nodes[name] if node not in nodes)
    nets.extend({"net_name": n, "nodes": pins} for n, pins in pin_nodes.items() if n not in seen)
    return nets


def normalize_plan(raw):
    if not isinstance(raw, dict):
        raise TypeError("Expected a circuit topology object")
    plan = deepcopy(raw)
    parts = plan.get("components")
    if not isinstance(parts, list):
        return plan
    check_model_pins(parts)
    pin_nodes = defaultdict(list)
    renamed = _short_references(parts)
    unique = []
    by_ref = {}
    for part in parts:
        if isinstance(part, dict):
            raw_ref = _ref(part.get("designator"))
            if isinstance(raw_ref, str) and raw_ref in renamed:
                part["designator"] = renamed[raw_ref]
                if not part.get("name"):
                    part["name"] = raw_ref
            _normalize_part(part)
            ref = part.get("designator")
            if isinstance(ref, str):
                if ref in by_ref:
                    if by_ref[ref] == part:
                        continue
                    raise ValueError(
                        f"Conflicting components share designator {ref!r}; assign unique references"
                    )
                by_ref[ref] = part
                if isinstance(part.get("pins"), list):
                    for pin in part["pins"]:
                        if isinstance(pin, dict) and isinstance(pin.get("net"), str) and pin["net"]:
                            pin_nodes[pin["net"]].append([ref, pin.get("number")])
        unique.append(part)
    plan["components"] = unique
    nets = plan["nets"] = _normalize_nets(plan.get("nets"), pin_nodes, renamed)
    if plan.get("power_rails") is None:
        plan["power_rails"] = []
    rails = plan["power_rails"]
    if isinstance(rails, list) and isinstance(nets, list):
        declared = []
        for rail in rails:
            if isinstance(rail, dict):
                declared.append(rail.get("net_name"))
                if "source_designator" in rail:
                    source = _ref(rail["source_designator"])
                    if isinstance(source, str):
                        rail["source_designator"] = renamed.get(source, source)
        for net in nets:
            name = net.get("net_name") if isinstance(net, dict) else None
            if isinstance(name, str) and name not in declared and (v := _volts(name)) is not None:
                rails.append({"net_name": name, "nominal_v": v, "is_ground": v == 0})
                declared.append(name)
    return plan
