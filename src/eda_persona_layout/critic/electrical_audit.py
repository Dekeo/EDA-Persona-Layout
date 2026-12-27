"""Deterministic electrical checks over the actual pin-to-net connectivity."""

import re
from collections import defaultdict
from itertools import product
from typing import Literal

from pydantic import Field

from ..core.mcu import mcu_issues
from ..core.models import CircuitDesign, ComponentSpec, Model
from ..core.passives import passive_issues


class ElectricalFinding(Model):
    code: str
    severity: Literal["P0", "P1", "P2", "P3"]
    designators: list[str]
    net_names: list[str]
    terminals: list[tuple[str, str]] = Field(default_factory=list)
    message: str
    repair_hint: str
    auto_fixable: bool = False


def _resistor(c: ComponentSpec) -> bool:
    return c.role in ("passive", "other") and bool(
        re.fullmatch(r"R\d+[A-Z]?", c.designator, re.IGNORECASE)
        or re.search(r"\bresistor\b|电阻", c.name, re.IGNORECASE)
    )


def _is_series_protection(c: ComponentSpec) -> bool:
    if re.search(r"tvs|esd|zener|varistor|mov|clamp|瞬态|稳压|压敏", c.name, re.IGNORECASE):
        return False
    return bool(
        c.is_series_passive
        or re.fullmatch(r"(?:F|FU|PTC|FB)\d+[A-Z]?", c.designator, re.IGNORECASE)
        or (
            len(c.pins) == 2
            and re.search(
                r"fuse|ptc|ferrite|保险丝|自恢复|熔断器|磁珠|防反接", c.name, re.IGNORECASE
            )
        )
    )


class Connectivity:
    def __init__(self, design):
        self.volts = {r.net_name: r.nominal_v for r in design.power_rails}
        self.parts = {c.designator: c for c in design.components}
        self.pins = {c.designator: {p.number: p.net for p in c.pins} for c in design.components}
        for n in design.nets:
            if n.net_name.upper() == "GND":
                self.volts.setdefault(n.net_name, 0)
            for ref, number in n.nodes:
                if ref in self.parts:
                    self.pins[ref][number] = n.net_name
        self.refs = defaultdict(set)
        for ref, pins in self.pins.items():
            for name in pins.values():
                if name:
                    self.refs[name].add(ref)

    def supplies(self, c):
        pins = self.pins[c.designator]
        positive = {n for n in pins.values() if self.volts.get(n, 0) > 0}
        named = {
            pins[p.number]
            for p in c.pins
            if re.fullmatch(r"(?:VDDIO|VCCIO|IOVDD)\d*", p.name, re.IGNORECASE)
        }
        if not named:
            named = {
                pins[p.number]
                for p in c.pins
                if re.fullmatch(r"(?:VDD|VCC|VIN|V\+)\d*", p.name, re.IGNORECASE)
            }
        return positive & named if named else positive

    def pullup_rail(self, net):
        domains = set()
        for ref in self.refs[net]:
            c = self.parts[ref]
            if c.role in {"mcu", "ic", "sensor"}:
                domains.update(self.supplies(c))
        choices = domains or {n for n, v in self.volts.items() if v > 0}
        return next(iter(choices)) if len(choices) == 1 else None

    def driven(self, rail):
        refs = self.refs[rail.net_name]
        if rail.source_designator in refs or any(
            self.parts[r].role in {"connector", "power"} for r in refs
        ):
            return True
        # A buck's regulated rail starts on the far side of the output inductor.
        source_pins = self.pins.get(rail.source_designator, {})
        for ref in refs:
            if self.parts[ref].role == "passive" and re.fullmatch(
                r"(?:L|FB)\d+", ref, re.IGNORECASE
            ):
                upstream = {
                    n
                    for n in self.pins[ref].values()
                    if n and n != rail.net_name and self.volts.get(n) != 0
                }
                if len(self.pins[ref]) == 2 and upstream.intersection(source_pins.values()):
                    return True
        return False


def run_electrical_audit(
    design: CircuitDesign, intentional_inverted_rails: set[str] | None = None
) -> list[ElectricalFinding]:
    circuit = Connectivity(design)
    volts = circuit.volts
    exempt = set(design.metadata.get("intentional_inverted_rails", [])) | (
        intentional_inverted_rails or set()
    )
    grounds = {r.net_name for r in design.power_rails if r.is_ground}
    findings = []

    def flag(code, level, refs, nets, msg, hint, fix=False):
        terminals = sorted(
            (ref, number)
            for ref in refs
            for number, net in circuit.pins.get(ref, {}).items()
            if net in nets or code == "E5_PROTECTION_NO_GND"
        )
        findings.append(
            ElectricalFinding(
                code=code,
                severity=level,
                designators=sorted(refs),
                net_names=list(dict.fromkeys(nets)),
                terminals=terminals,
                message=msg,
                repair_hint=hint,
                auto_fixable=fix,
            )
        )

    for code, ref, message in mcu_issues(design):
        flag(code, "P1", [ref], [], message, "逐脚核对数据手册、供电、调试和 GPIO 排针")

    for ref, message in passive_issues(design.components):
        flag(
            "E10_INVALID_VALUE",
            "P1",
            [ref],
            [n for n in circuit.pins[ref].values() if n],
            message,
            "请按器件量纲填写完整标称值，保留原始输入供复核。",
        )

    electrical_pins = {
        (c.designator, p.number): (c, p)
        for c in design.components
        if c.role != "mounting_hole" and not re.fullmatch(r"H\d+", c.designator, re.IGNORECASE)
        for p in c.pins
        if not re.fullmatch(
            r"NC\d*|NO[_ -]?CONNECT|MECH(?:ANICAL)?|SHELL|SHIELD", p.name, re.IGNORECASE
        )
    }
    for net in design.nets:
        if re.fullmatch(r"(?:NC|NO[_ -]?CONNECT|TP|H)[_ -]?\d*", net.net_name, re.IGNORECASE):
            continue
        nodes = electrical_pins.keys() & net.nodes
        if len(nodes) != 1:
            continue
        ref, number = nodes.pop()
        if re.fullmatch(r"TP\d+", ref, re.IGNORECASE):
            continue
        c, pin = electrical_pins[ref, number]
        hint = "Connect the intended return or signal, or explicitly mark the pin NC"
        if pin.name.upper() == "TEMP" and "TP4056" in c.name.upper():
            hint = "无 NTC 热敏电阻时，将 TP4056 的 TEMP 接到 GND"
        flag(
            "E7_DANGLING_SINGLE_PIN_NET",
            "P1",
            [ref],
            [net.net_name],
            f"{ref}.{number} is the only terminal on {net.net_name}",
            hint,
        )

    sink_nets = {
        circuit.pins[c.designator][p.number]
        for c in design.components
        if c.role in {"power", "ic"}
        for p in c.pins
        if p.name.upper().strip("~/#") in {"CHRG", "STDBY"}
    }
    for led in (c for c in design.components if c.role == "led"):
        polar = {p.name.upper(): circuit.pins[led.designator][p.number] for p in led.pins}
        anode = next((polar[k] for k in ("A", "ANODE", "+") if k in polar), None)
        cathode = next((polar[k] for k in ("K", "CATHODE", "-") if k in polar), None)
        if not anode or not cathode or anode == cathode:
            continue
        for ref in sorted(circuit.refs[cathode]):
            if not _resistor(circuit.parts[ref]):
                continue
            ends = set(circuit.pins[ref].values())
            refs = {led.designator, ref}
            if ends == {anode, cathode} and any(
                circuit.refs[n] == refs and n not in volts for n in ends
            ):
                flag(
                    "E8_LED_LOOP_OR_POLARITY",
                    "P1",
                    refs,
                    [anode, cathode],
                    "LED and resistor form a parallel loop with a floating junction",
                    "Wire the current-limiting resistor in series and connect the return",
                )
            elif anode in sink_nets and any(
                volts.get(n, 0) > 0 or n in {"VBUS", "VCC"} for n in ends - {cathode}
            ):
                flag(
                    "E8_LED_LOOP_OR_POLARITY",
                    "P1",
                    refs,
                    [anode, cathode],
                    "LED anode is on an active-low sink and cathode is pulled up",
                    "Connect the cathode to CHRG/STDBY and feed the anode through the resistor",
                )

    for rail in design.power_rails:
        refs = circuit.refs[rail.net_name]
        if rail.nominal_v and not rail.is_ground and not circuit.driven(rail):
            flag(
                "E0_UNDRIVEN_RAIL",
                "P1",
                refs,
                [rail.net_name],
                "Rail has no connected source",
                "Connect the input or regulator output and declare its designator",
            )

    for c in design.components:
        ref = c.designator
        pins = circuit.pins[ref]
        connected = [n for n in pins.values() if n]
        series_protection = _is_series_protection(c)
        if (
            c.role == "protection"
            and not series_protection
            and not any(n in grounds or n.upper() == "GND" for n in connected)
        ):
            flag(
                "E5_PROTECTION_NO_GND",
                "P1",
                [ref],
                connected,
                "Protection return is ungrounded",
                "Connect the protection reference to ground",
            )
        if len(pins) != 2 or len(connected) != 2:
            continue
        a, b = connected
        series = (
            series_protection
            or c.is_series_passive
            or _resistor(c)
            or (
                c.role in ("passive", "other")
                and (
                    re.fullmatch(r"(FB|F|L)\d+", ref, re.IGNORECASE)
                    or re.search(r"ferrite|fuse|磁珠|保险丝", c.name, re.IGNORECASE)
                )
            )
        )
        if series and a == b:
            flag(
                "E2_SERIES_SHORT",
                "P1",
                [ref],
                [a],
                "Both series terminals share one net",
                "Restore the intended downstream net",
            )
        if a not in volts or b not in volts:
            continue
        delta = abs(volts[a] - volts[b])
        if c.rated_voltage is not None and delta > 0.8 * c.rated_voltage:
            over = delta > c.rated_voltage
            flag(
                "E1_OVERVOLTAGE" if over else "E1_LOW_VOLTAGE_MARGIN",
                "P0" if over else "P2",
                [ref],
                [a, b],
                f"{delta:g} V across {c.rated_voltage:g} V part",
                "Select a part with adequate voltage margin",
            )
        if c.polarity != "none" and "1" in pins:
            first = pins["1"]
            second = next(net for num, net in pins.items() if num != "1")
            anode, cathode = (first, second) if c.polarity == "pin1_anode" else (second, first)
            if volts[anode] < volts[cathode]:
                if any(n in exempt and volts[n] < 0 for n in (anode, cathode)):
                    flag(
                        "E6_INVERTED_RAIL_EXEMPT",
                        "P3",
                        [ref],
                        [anode, cathode],
                        "Intentional inverted rail exemption",
                        "Documented topology",
                    )
                else:
                    flag(
                        "E6_REVERSE_POLARITY",
                        "P0",
                        [ref],
                        [anode, cathode],
                        f"Anode {volts[anode]:g} V below cathode {volts[cathode]:g} V",
                        "Swap the two pin connections",
                        True,
                    )

    for name, refs in sorted(circuit.refs.items()):
        if name in volts:
            continue
        parts = [circuit.parts[r] for r in sorted(refs)]
        if re.search(r"(?:^|[^A-Z]|I2C)(SDA|SCL)(?:\d*$|[^A-Z])", name.upper()):
            pulled = any(
                _resistor(c)
                and len(circuit.pins[c.designator]) == 2
                and any(volts.get(n, 0) > 0 for n in circuit.pins[c.designator].values())
                for c in parts
            )
            if not pulled:
                flag(
                    "E3_I2C_MISSING_PULLUP",
                    "P1",
                    refs,
                    [name],
                    "I2C line has no pull-up",
                    "Add a pull-up resistor to the bus supply; identify the domain before applying",
                    True,
                )
        # A real series resistor or level shifter splits the two signal nets.
        for low, high in product(
            (c for c in parts if c.role == "mcu"), (c for c in parts if c.role == "ic")
        ):
            lo, hi = circuit.supplies(low), circuit.supplies(high)
            if len(lo) != 1 or len(hi) != 1:
                continue
            vl, vh = volts[next(iter(lo))], volts[next(iter(hi))]
            if 0.7 * vh > vl + 1e-9:
                flag(
                    "E4_LOGIC_LEVEL_MISMATCH",
                    "P1",
                    [low.designator, high.designator],
                    [name],
                    f"Estimated VIH {0.7 * vh:g} V exceeds MCU domain {vl:g} V",
                    "Verify VIH or insert a level translator between separate nets",
                )
    return findings
