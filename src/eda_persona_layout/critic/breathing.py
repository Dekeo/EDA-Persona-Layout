"""Terminal-level evidence for the supported 1S, USB-C and TLC555 circuit.

This reader deliberately has no dependency on any topology builder or generated
annotations. It uses the reviewed pinouts of the supported component families.
Unsupported parts need an engineering review, never an inferred pin mapping.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache

from ..core.passives import nominal_si
from .electrical_audit import ElectricalFinding

_PATHS = ("charge", "supply", "timer", "drive")
_OPEN = re.compile(r"(?:NC|NO[_ -]?CONNECT|SHELL|SHIELD|MECH(?:ANICAL)?)[_ -]?\d*", re.IGNORECASE)
_NEGATED = re.compile(r"\b(?:not|fake|unprotected|without)\b|不带保护|无保护|未保护", re.IGNORECASE)
_PASSIVES = {"resistor": "resistor|电阻", "capacitor": "MLCC|capacitor|电容"}
_ALIASES = {
    "VDD": "VCC",
    "GND": "GND",
    "VSS": "GND",
    "THRESHOLD": "THR",
    "TRIGGER": "TRIG",
    "DISCHARGE": "DIS",
    "OUTPUT": "OUT",
    "ANODE": "A",
    "CATHODE": "K",
    "BASE": "B",
    "COLLECTOR": "C",
    "EMITTER": "E",
}


def _part_matches(part, pattern, *, package=False):
    # A package string alone cannot establish the device's electrical type.
    label = f"{part.name} {part.value}"
    if package:
        label += " " + part.package
    return not _NEGATED.search(label) and bool(re.search(pattern, label, re.IGNORECASE))


def _pin_labels(names):
    return {str(i): name for i, name in enumerate(names.split(), start=1)}


def requests_breathing(text):
    """Resolve the functional obligation from the actual brief, never the project name."""
    normalized = re.sub(r"[\s_‐‑–-]", "", unicodedata.normalize("NFKC", text).casefold())
    return all(
        re.search(term, normalized)
        for term in (
            "555",
            "呼吸|breath|渐亮渐暗",
            "锂|liion|lipo|lithium",
            "typec|usbc",
            "充电|charg",
        )
    )


@lru_cache(maxsize=32)
def _allowed(kind, options):
    return {nominal_si(kind, text) for text in options}


def _matches_value(part, kind, options):
    try:
        actual = nominal_si(kind, part.value)
    except ValueError:
        return False
    return actual in _allowed(kind, frozenset(options))


class _Graph:
    def __init__(self, design):
        self.parts = design.components
        self.nets = {}
        self.rails = design.power_rails
        self.rows = []
        self.labels = {}
        self.values = {}
        self.errors = []
        self.exclusive = defaultdict(list)
        self.isolated = []

    def part(self, pattern, roles, *, package=False):
        found = [
            c for c in self.parts if c.role in roles and _part_matches(c, pattern, package=package)
        ]
        return found[0] if len(found) == 1 else None

    def net(self, part, number):
        if part:
            pin = next((p for p in part.pins if p.number == number), None)
            net = self.nets.get((part.designator, number))
            if pin and net and not (_OPEN.fullmatch(pin.name) or _OPEN.fullmatch(net)):
                return net
        return None

    def check(self, path, function, points, ok):
        # A claimed NC cannot conduct for the functional proof. Retain its
        # actual net assignment in the finding so it can still be located.
        terms = {
            f"{c.designator if c else '?'}.{p}": self.nets.get((c.designator, p)) if c else None
            for c, p in points
        }
        row = {
            "path": path,
            "function": function,
            "terminals": terms,
            "passed": bool(terms and ok and all(self.net(c, p) for c, p in points)),
        }
        self.rows.append(row)
        if not row["passed"]:
            self.errors.append(row)
        return row

    def join(self, path, label, *points, voltage=None):
        """All terminals in a junction must agree, different junctions cannot collapse."""
        names = [self.net(*p) for p in points]
        net = names[0]
        valid = bool(net and len(set(names)) == 1)
        if voltage is not None:
            sources = [r for r in self.rails if r.net_name == net]
            valid = (
                valid
                and len(sources) == 1
                and sources[0].nominal_v == voltage
                and sources[0].is_ground == (voltage == 0)
                and (not voltage or sources[0].source_designator == points[0][0].designator)
            )
        self.labels[label] = net
        row = self.check(path, label, points, valid)
        if net:
            self.exclusive[net].append(row)
        return net

    def bridge(self, path, description, kind, a, b, options, *, polarized=False, supply=None):
        """Require a concrete part spanning the two distinct nodes, with an approved value."""
        candidates, matches = [], []
        for part in self.parts:
            if (
                part.role not in {"passive", "decoupling", "other"}
                or not _part_matches(part, _PASSIVES[kind])
                or len(part.pins) != 2
            ):
                continue
            ends = self.net(part, "1"), self.net(part, "2")
            value_ok = _matches_value(part, kind, options)
            if value_ok or (a and b and set(ends) == {a, b}):
                candidates.append(part)
            if not a or not b or a == b or set(ends) != {a, b} or not value_ok:
                continue
            if polarized and (ends != (a, b) or part.polarity != "pin1_anode"):
                continue
            if supply and part.rated_voltage is not None and part.rated_voltage < supply:
                continue
            matches.append(part)
        if len(matches) == 1:
            part = matches[0]
            self.values[part.designator] = part.value
        row = self.check(
            path,
            description,
            [(c, p) for c in matches or candidates for p in ("1", "2")],
            len(matches) == 1,
        )
        if not row["passed"]:
            row["values"] = {part.designator: part.value for part in candidates}

    def charge_indicator(self, vbus, sink, leds, resistors):
        # Either order of the resistor and LED can be verified by tracing
        # the internal node. The LED's anode must face the supply in both.
        found, candidates = [], []
        for led in leds:
            plus, minus = self.net(led, "2"), self.net(led, "1")
            for part in resistors:
                ends = self.net(part, "1"), self.net(part, "2")
                if not (vbus and sink and all(ends) and plus and minus):
                    continue
                if minus == sink and {vbus, plus} == set(ends):
                    middle = plus
                elif plus == vbus and {minus, sink} == set(ends):
                    middle = minus
                else:
                    continue
                candidates.append(part)
                if _matches_value(part, "resistor", {"1k", "2.2k"}):
                    found.append((led, part, middle))
        pair = found[0][:2] if len(found) == 1 else []
        ok = bool(pair and pair[0].polarity == "pin1_cathode")
        row = self.check(
            "charge",
            "充电指示与限流",
            [(c, p) for c in pair or leds + candidates for p in ("1", "2")],
            ok,
        )
        if not row["passed"]:
            row["values"] = {part.designator: part.value for part in candidates}
        if pair:
            led, resistor, middle = found[0]
            self.exclusive[middle].append(row)
            self.values[resistor.designator] = resistor.value
            return led
        return None

    def terminal_labels(self, path, part, roles):
        """Reject a contradictory *known* label. A number is not a guessed function."""
        if not part:
            return
        for pin in part.pins:
            raw = pin.name.strip().upper()
            label = _ALIASES.get(raw, raw)
            if label in roles.values() and label != roles.get(pin.number):
                self.check(
                    path,
                    f"{part.designator}.{pin.number} 标注为 {raw}，与功能脚号冲突",
                    [(part, pin.number)],
                    False,
                )

    def check_extras(self, outputs, supplies):
        """Prove that the graph has no unaccounted conductive branch on a checked net."""
        inspected = {name for r in self.rows for name in r["terminals"]}
        count = Counter(self.nets.values())
        for part in self.parts:
            extra = []
            for pin in part.pins:
                ref = part.designator
                address = f"{ref}.{pin.number}"
                if address in inspected:
                    continue
                net = self.nets.get((ref, pin.number))
                if (ref, pin.number) in outputs and (
                    net is None or (_OPEN.fullmatch(net) and count[net] == 1)
                ):
                    self.isolated.append(address)
                    continue
                if net is not None:
                    extra.append((part, pin.number))
            if extra:
                path = next(
                    (
                        outputs[part.designator, p]
                        for _, p in extra
                        if (part.designator, p) in outputs
                    ),
                    "supply",
                )
                self.check(path, "存在未核对的额外接线或旁路", extra, False)
        for rail in self.rails:
            if rail.net_name not in supplies:
                points = [
                    (c, p.number)
                    for c in self.parts
                    for p in c.pins
                    if self.nets.get((c.designator, p.number)) == rail.net_name
                ]
                self.check("supply", f"电源定义未核实 {rail.net_name}", points, False)

    def evaluate(self):
        usb = self.part(r"(?:USB|TYPE)[ -]?C\b", {"connector"})
        chip = self.part(r"(?<![a-z0-9])TP4056(?![a-z0-9])", {"power", "ic"})
        battery = self.part(r"\bprotected\b.*\b1S\b|带保护.*(?:锂|1S)", {"connector"})
        switch = self.part(r"\bSPST\b", {"button", "other"}, package=True)
        timer = self.part(r"(?<![a-z0-9])TLC555(?![a-z0-9])", {"ic", "analog"})
        driver = self.part(r"(?<![a-z0-9])BCV47(?![a-z0-9])", {"other", "ic", "analog"})
        resistor, cap = "resistor", "capacitor"
        ground = self.join(
            "charge",
            "公共回路",
            (usb, "A12"),
            (usb, "B12"),
            (chip, "1"),
            (chip, "3"),
            (chip, "9"),
            (battery, "2"),
            (timer, "1"),
            voltage=0,
        )
        vbus = self.join(
            "charge",
            "充电输入与使能",
            (usb, "A9"),
            (usb, "B9"),
            (chip, "4"),
            (chip, "8"),
            voltage=5,
        )
        for number in ("A5", "B5"):
            cc = self.join("charge", "CC " + number, (usb, number))
            self.bridge("charge", "独立下拉 " + number, resistor, cc, ground, {"5.1k", "5100"})
        prog = self.join("charge", "充电设定脚", (chip, "2"))
        self.bridge("charge", "充电设定电阻", resistor, prog, ground, {"10k", "12k", "15k"})
        cell = self.join(
            "charge",
            "充电输出与电池端",
            (battery, "1"),
            (chip, "5"),
            (switch, "1"),
            voltage=3.7,
        )
        self.bridge("charge", "输入旁路", cap, vbus, ground, {"10uf"}, supply=5)
        self.bridge("charge", "电池旁路", cap, cell, ground, {"10uf"}, supply=3.7)
        sink = self.join("charge", "充电状态脚", (chip, "7"))
        leds = [c for c in self.parts if c.role == "led"]
        resistors = [
            c for c in self.parts if len(c.pins) == 2 and _part_matches(c, _PASSIVES[resistor])
        ]
        status = self.charge_indicator(vbus, sink, leds, resistors)
        power = self.join(
            "supply",
            "开关输出与定时器电源、复位",
            (switch, "2"),
            (timer, "8"),
            (timer, "4"),
            voltage=3.7,
        )
        self.check(
            "supply",
            "电池经负载开关供电",
            [(battery, "1"), (switch, "1"), (switch, "2"), (timer, "1")],
            power and cell and power != cell and self.net(switch, "1") == cell,
        )
        self.bridge("supply", "电源去耦", cap, power, ground, {"100nf", "0.1uf"}, supply=3.7)
        ramp = self.join("timer", "触发与阈值", (timer, "2"), (timer, "6"), (driver, "1"))
        control = self.join("timer", "控制电压", (timer, "5"))
        dis = self.join("timer", "放电端", (timer, "7"))
        self.bridge("timer", "控制旁路", cap, control, ground, {"10nf", "0.01uf"}, supply=3.7)
        self.bridge("timer", "充电支路", resistor, power, dis, {"10k"})
        self.bridge(
            "timer", "放电支路", resistor, dis, ramp, {"68k", "82k", "100k", "120k", "150k"}
        )
        self.bridge(
            "timer", "定时电容", cap, ramp, ground, {"10uf", "22uf"}, polarized=True, supply=3.7
        )
        emit = self.join("drive", "发射极", (driver, "2"))
        collector = self.join("drive", "集电极", (driver, "3"))
        self.check(
            "drive",
            "斜坡驱动",
            [(timer, "2"), (timer, "6"), (driver, "1")],
            self.net(driver, "1") == ramp == self.net(timer, "6"),
        )
        self.bridge("drive", "发射极回路", resistor, emit, ground, {"220", "270", "330"})
        loads = [c for c in leds if c is not status]
        self.check("drive", "呼吸灯支路数", [(c, "2") for c in loads], len(loads) in {1, 8})
        for led in loads:
            plus = self.net(led, "2")
            if len(loads) == 8:
                self.join("drive", led.designator + " 独立阳极", (led, "2"))
                self.bridge("drive", led.designator + " 均流", resistor, power, plus, {"51"})
            self.check(
                "drive",
                led.designator + " 极性与驱动回路",
                [(led, "2"), (led, "1"), (driver, "3")],
                (len(loads) == 8 or plus == power)
                and self.net(led, "1") == collector
                and led.polarity == "pin1_cathode",
            )
        self.terminal_labels(
            "charge",
            usb,
            {"A5": "CC1", "B5": "CC2", "A9": "VBUS", "B9": "VBUS", "A12": "GND", "B12": "GND"},
        )
        self.terminal_labels(
            "charge",
            chip,
            _pin_labels("TEMP PROG GND VCC BAT STDBY CHRG CE EP"),
        )
        self.terminal_labels("supply", battery, {"1": "BAT", "2": "GND"})
        self.terminal_labels("timer", timer, _pin_labels("GND TRIG OUT RESET CTRL THR DIS VCC"))
        self.terminal_labels("drive", driver, {"1": "B", "2": "E", "3": "C"})
        for led in leds:
            self.terminal_labels("charge" if led is status else "drive", led, {"1": "K", "2": "A"})
        isolated = {
            (c.designator, p): path
            for c, p, path in [(timer, "3", "timer"), (chip, "6", "charge")]
            if c
        }
        self.check_extras(isolated, {ground, vbus, cell, power})
        for rows in self.exclusive.values():
            if len(rows) > 1:
                for row in rows:
                    row["shared_with"] = [r["function"] for r in rows if r is not row]
                    if row["passed"]:
                        self.errors.append(row)
                        row["passed"] = False


def review_breathing(design):
    """Recompute the four required functions without relying on a builder's labels."""
    graph = _Graph(design)
    if integrity := design.validate_integrity():
        for error in integrity:
            ref, marker, _ = error.partition(".value:")
            part = design.get_component(ref) if marker else None
            graph.errors.append(
                {
                    "path": "integrity",
                    "passed": False,
                    "function": error,
                    "terminals": {f"{ref}.{p.number}": p.net for p in part.pins} if part else {},
                }
            )
    else:
        graph.nets = {node: net.net_name for net in design.nets for node in net.nodes}
        graph.evaluate()
    paths = {}
    for path in _PATHS:
        rows = [r for r in graph.rows if r["path"] == path]
        paths[path] = {
            "passed": bool(rows and all(r["passed"] for r in rows)),
            "terminals": sorted({p for row in rows for p in row["terminals"]}),
        }
    return {
        "version": 1,
        "passed": all(p["passed"] for p in paths.values()) and not graph.errors,
        "paths": paths,
        "checks": graph.rows,
        "errors": graph.errors,
        "nodes": graph.labels,
        "values": graph.values,
        "isolated": sorted(graph.isolated),
        "scope": "核对受支持的器件、标称参数和逻辑连接。未核实实物、封装库、时域或电池安全。",
    }


def function_findings(review):
    for item in review["errors"]:
        if item["path"] == "integrity":
            continue
        pins = sorted(tuple(k.rsplit(".", 1)) for k in item["terminals"] if not k.startswith("?."))
        yield ElectricalFinding(
            code="E9_PATH_" + item["path"].upper(),
            severity="P1",
            designators=sorted({r for r, _ in pins}),
            terminals=pins,
            net_names=sorted(set(filter(None, item["terminals"].values()))),
            message=f"{item['function']} 缺少有效连接或器件依据 {item['terminals']}",
            repair_hint="核对编号、引脚功能、元件值、极性和连接，缺证时保留待核状态",
        )
