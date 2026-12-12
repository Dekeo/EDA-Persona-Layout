"""Fill mechanical defaults and recover redundant topology fields before schema validation."""

import re
from collections import defaultdict
from copy import deepcopy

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


def _normalize_part(part):
    if "designator" in part:
        part["designator"] = _ref(part["designator"])
    role = str(part.get("role", "other")).strip().lower()
    role = part["role"] = _ROLES.get(role, role)
    if role == "mounting_hole":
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
            if isinstance(pin, dict) and isinstance(pin.get("number"), (str, int)):
                pin["number"] = str(pin["number"]).strip()
                pin.setdefault("name", pin["number"])


def _normalize_nets(nets, pin_nodes):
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
            for pair in nodes:
                if isinstance(pair, list) and len(pair) == 2:
                    pair[0] = _ref(pair[0])
                    if isinstance(pair[1], int):
                        pair[1] = str(pair[1])
            nodes.extend(node for node in pin_nodes[name] if node not in nodes)
    nets.extend({"net_name": n, "nodes": pins} for n, pins in pin_nodes.items() if n not in seen)
    return nets


def normalize_plan(raw):
    plan = deepcopy(raw)
    parts = plan.get("components")
    if not isinstance(parts, list):
        return plan
    pin_nodes = defaultdict(list)
    unique = []
    by_ref = {}
    for part in parts:
        if isinstance(part, dict):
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
    nets = plan["nets"] = _normalize_nets(plan.get("nets"), pin_nodes)
    if plan.get("power_rails") is None:
        plan["power_rails"] = []
    rails = plan["power_rails"]
    if isinstance(rails, list) and isinstance(nets, list):
        declared = []
        for rail in rails:
            if isinstance(rail, dict):
                declared.append(rail.get("net_name"))
                if "source_designator" in rail:
                    rail["source_designator"] = _ref(rail["source_designator"])
        for net in nets:
            name = net.get("net_name") if isinstance(net, dict) else None
            if isinstance(name, str) and name not in declared and (v := _volts(name)) is not None:
                rails.append({"net_name": name, "nominal_v": v, "is_ground": v == 0})
                declared.append(name)
    return plan
