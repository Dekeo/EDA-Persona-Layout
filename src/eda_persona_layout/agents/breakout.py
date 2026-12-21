"""Translate a development-board request into explicit connector endpoints."""

import re

from ..core.mcu import F103, chip_in, connector_nodes, is_port, mcu_issues, pinout
from ..core.models import ComponentSpec, NetConnection, PinDef, origin
from ..eda.package_geometry import prepare_package_geometry


def wants_breakout(text):
    if re.search(
        r"(?:不需要|无需|不要|不做|不加|不|只|仅)\s*(?:引出|扩展|排针|GPIO|SWD)|no (?:gpio|headers?|breakout)",
        text,
        re.IGNORECASE,
    ):
        return False
    return bool(
        re.search(
            r"最小系统|核心板|开发板|引出|排针|breakout|dev(?:elopment)? ?board|minim(?:um|al) (?:system|board)",
            text,
            re.IGNORECASE,
        )
    )


def mcu_prompt(text):
    prompt = (
        " For every MCU, enumerate physical package pins including NC (net:null). "
        "Never substitute a different MCU. Check power, grounds, boot straps, reset, "
        "clock loads, bypass per supply pin and a download connector with ground. "
        "For development/minimum boards expose spare GPIO on accessible edge headers "
        "with supply and ground, in physical escape order. SWD alone is not GPIO. "
        "Keep NC, oscillator and power pins out of the GPIO list. Respect explicit exclusions."
    )
    if part := chip_in(text):
        prompt += f" {part.model} {part.package} physical pinout: " + " ".join(
            f"{i}={name}" for i, name in enumerate(part.names, 1)
        )
        if wants_breakout(text):
            prompt += (
                " The local planner adds 2.54 mm edge headers for free GPIO. "
                "Leave free GPIO nets null. Include paired SWDIO and SWCLK on a debug connector. "
                "Unless constrained, reserve 70 x 48 mm for layout. "
                "For smaller fixed boards explicitly split rows into connectors that fit."
            )
            if part == F103:
                prompt += (
                    " For F103, fit one 100nF ceramic per VDD, VDDA and VBAT tied to VDD "
                    "(five separate 100nF total), 1uF on VDDA and bulk capacitance. "
                    "Tie BOOT0 low through a resistor. Use a momentary reset button. "
                    "Use TYPE-C-SMD_TYPE-C-6P_1 for power only, SOT-223 with pin 4 = VOUT tab "
                    "for AMS1117, and CRYSTAL-SMD-4P-5032 for a compatible 4-pad quartz."
                )
    return prompt


def _append(plan, component):
    plan.components.append(component)
    for p in component.pins:
        if p.net:
            _connect(plan, component.designator, p)


def _connect(plan, ref, pin):
    net = next((n for n in plan.nets if n.net_name == pin.net), None)
    if net is None:
        net = NetConnection(net_name=pin.net, nodes=[])
        plan.nets.append(net)
    net.nodes.append((ref, pin.number))


def _ref(plan, prefix):
    index = 1
    while plan.get_component(f"{prefix}{index}"):
        index += 1
    return f"{prefix}{index}"


def _header(plan, edge, nets):
    if 2.54 * len(nets) + 0.8 > plan.board.width_mm:
        raise ValueError(
            f"{len(nets)}-way GPIO header needs {2.54 * len(nets) + 0.8:.1f} mm edge, "
            f"board is {plan.board.width_mm:g} mm. Reserve 70 x 48 mm or supply smaller "
            "split headers explicitly if dimensions are constrained."
        )
    _append(
        plan,
        ComponentSpec(
            designator=_ref(plan, "J"),
            name="GPIO header",
            value=f"1x{len(nets)} 2.54",
            package=f"HDR-1x{len(nets)}",
            role="connector",
            module="GPIO",
            width_mm=len(nets) * 2.54,
            footprint_depth_mm=2.54,
            height_mm=8.5,
            edge_preference=edge,
            sch_pos=origin(),
            pcb_pos=origin(),
            pins=[PinDef(number=str(i), name=net, net=net) for i, net in enumerate(nets, 1)],
        ),
    )


def _breakout(plan, c, part, reserved):
    pins = {p.number: p for p in c.pins}
    external = connector_nodes(plan)
    assigned = {node: n.net_name for n in plan.nets for node in n.nodes}
    used = set(assigned.values())
    pending = []
    required = []
    rails = {r.net_name for r in plan.power_rails}
    for number in part.gpio:
        key = str(number)
        name = part.name(key)
        if name in reserved:
            continue
        if key not in pins:
            pins[key] = PinDef(number=key, name=name)
            c.pins.append(pins[key])
        p = pins[key]
        net = assigned.get((c.designator, key))
        if net:
            if net in rails:
                raise ValueError(f"{c.designator}.{key} {name} tied directly to {net}")
            # Respect occupied peripherals. A label with no peer still needs a pad.
            if not external.get(net) and sum(n == net for n in assigned.values()) > 1:
                continue
        else:
            if name in used:
                raise ValueError(
                    f"{c.designator}.{key}: existing {name} network needs explicit assignment"
                )
            p.net = name
            _connect(plan, c.designator, p)
            net = name
        required.append(key)
        if not external.get(net):
            pending.append(net)
    required.extend(map(str, part.swd))
    plan.metadata.setdefault("mcu_breakout", {})[c.designator] = required
    if not pending:
        return

    def signal(number):
        return assigned.get((c.designator, str(number)))

    vcc, gnd = signal(part.supplies[-1]), signal(part.grounds[-1])
    if not vcc or not gnd:
        raise ValueError(f"{c.designator}: VDD and VSS must be assigned before GPIO fanout")
    if part == F103:
        rst, boot = signal(7), signal(44)
        if not rst or not boot:
            raise ValueError(f"{c.designator}: NRST and BOOT0 must be assigned")
        lower = (len(pending) + 1) // 2
        _header(plan, "bottom", [gnd, vcc, *pending[:lower], gnd])
        _header(plan, "top", [gnd, *pending[lower:], boot, rst, vcc])
    else:
        _header(plan, "bottom", [vcc, *pending, gnd])


def prepare_mcu_plan(plan, text, *, previous=None, reserved=()):
    plan.metadata.pop("mcu_breakout", None)
    if previous is None:
        requested = chip_in(text)
        if requested and not any(pinout(c) == requested for c in plan.components):
            raise ValueError(f"Required MCU {requested.model} {requested.package} is missing")
    elif "mcu_breakout" in previous.metadata:
        plan.metadata["mcu_breakout"] = previous.metadata["mcu_breakout"]
    for c in list(plan.components):
        part = pinout(c)
        if part:
            c.role = "mcu"
        if c.role != "mcu" or previous is not None or not wants_breakout(text):
            continue
        if part:
            _breakout(plan, c, part, reserved)
        else:
            # Do not infer a pinout or package for an unfamiliar part.
            external = connector_nodes(plan)
            ports = [
                p.number
                for p in c.pins
                if is_port(p.name)
                and (
                    not p.net
                    or p.net in external
                    or not any(n.net_name == p.net and len(n.nodes) > 1 for n in plan.nets)
                )
            ]
            plan.metadata.setdefault("mcu_breakout", {})[c.designator] = ports
    if errors := list(mcu_issues(plan)):
        raise ValueError(" | ".join(f"{code} {ref}: {detail}" for code, ref, detail in errors))
    if previous is None and any(c.role == "mcu" for c in plan.components):
        prepare_package_geometry(plan)
