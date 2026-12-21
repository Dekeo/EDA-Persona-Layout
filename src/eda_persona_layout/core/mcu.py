"""Package-specific physical pin numbers, independent of model output and net names."""

import csv
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from ..firmware.part_db import PINS as F030_PINS


@dataclass(frozen=True)
class Pinout:
    model: str
    package: str
    names: tuple[str, ...]
    gpio: tuple[int, ...]
    supplies: tuple[int, ...]
    grounds: tuple[int, ...]
    swd: tuple[int, int]

    def name(self, number):
        return self.names[int(number) - 1]


# ST DS5319 Rev 20, Fig. 8 (LQFP48), AN2586 Rev 8 §2.2.
# PD0/PD1 are reserved here for HSE, PA13/PA14 for SWD.
F103 = Pinout(
    "STM32F103C8T6",
    "LQFP-48",
    (
        "VBAT",
        "PC13",
        "PC14",
        "PC15",
        "PD0",
        "PD1",
        "NRST",
        "VSSA",
        "VDDA",
        "PA0",
        "PA1",
        "PA2",
        "PA3",
        "PA4",
        "PA5",
        "PA6",
        "PA7",
        "PB0",
        "PB1",
        "PB2",
        "PB10",
        "PB11",
        "VSS_1",
        "VDD_1",
        "PB12",
        "PB13",
        "PB14",
        "PB15",
        "PA8",
        "PA9",
        "PA10",
        "PA11",
        "PA12",
        "PA13",
        "VSS_2",
        "VDD_2",
        "PA14",
        "PA15",
        "PB3",
        "PB4",
        "PB5",
        "PB6",
        "PB7",
        "BOOT0",
        "PB8",
        "PB9",
        "VSS_3",
        "VDD_3",
    ),
    (2, 3, 4, *range(10, 23), *range(25, 34), *range(38, 44), 45, 46),
    (1, 9, 24, 36, 48),
    (8, 23, 35, 47),
    (34, 37),
)
F030 = Pinout(
    "STM32F030F4P6",
    "TSSOP-20",
    tuple(p.port_pin for p in F030_PINS),
    tuple(p.pin_number for p in F030_PINS if p.kind == "gpio"),
    (5, 16),
    (15,),
    (19, 20),
)


def chip_in(text):
    return next(
        (
            part
            for part in (F103, F030)
            if re.search(rf"(?<![A-Z0-9]){part.model}(?![A-Z0-9])", text.upper())
        ),
        None,
    )


def pinout(c):
    if c.role == "mcu" or (c.role in {"ic", "other"} and c.designator.startswith("U")):
        return chip_in(f"{c.name} {c.value}")
    return None


def package_count(package):
    match = re.search(
        r"(?:LQFP|TQFP|QFP|QFN|TSSOP|SSOP|SOIC|SOP|DIP|BGA)[- _]?(\d+)", package.upper()
    )
    return int(match[1]) if match else None


def pin_matches(part, number, label):
    """Accept multifunction aliases, but never treat PA10 as PA1 or VSSA as VSS."""
    name = part.name(number)
    if label == number:
        return True
    tokens = re.findall(r"[A-Z]+\d*", label.upper())
    if name.split("_")[0] in tokens or name.replace("_", "") in tokens:
        return True
    aliases = {
        "PA13": {"SWDIO", "JTMS"},
        "PA14": {"SWCLK", "JTCK"},
        "PD0": {"OSC_IN"},
        "PD1": {"OSC_OUT"},
        "NRST": {"RESET"},
        "PF0": {"OSC_IN"},
        "PF1": {"OSC_OUT"},
    }
    return label.upper() in aliases.get(name, ())


def connector_nodes(design):
    refs = {c.designator for c in design.components if c.role == "connector"}
    result = defaultdict(list)
    for n in design.nets:
        for ref, num in n.nodes:
            if ref in refs:
                result[n.net_name].append((ref, num))
    return result


def _support_issues(design, part, ref, nets, volts, external):
    def net(i):
        return nets.get((ref, str(i)))

    grounds = {name for name, v in volts.items() if v == 0}
    debug = [*(net(i) for i in part.swd), net(part.grounds[0])]
    if not set.intersection(*({r for r, _ in external.get(n, ())} for n in debug)):
        yield "SWDIO, SWCLK and ground need a common debug connector"
    if part != F103:
        return
    if not net(7) or net(7) in grounds:
        yield "check NRST on pin 7"
    if (
        not net(44)
        or not any(
            c.designator.startswith("R")
            and net(44) in {p.net for p in c.pins}
            and any(p.net in grounds for p in c.pins)
            for c in design.components
        )
        and net(44) not in grounds
    ):
        yield "BOOT0 on pin 44 needs a defined low level at startup"
    demand = Counter(net(i) for i in part.supplies if net(i))
    for c in design.components:
        if not c.designator.startswith("C") or len(c.pins) != 2:
            continue
        if not re.fullmatch(r"(?:100\s*n|0?\.10*\s*[uµμ])f?", c.value.strip(), re.IGNORECASE):
            continue
        if any(p.net in grounds for p in c.pins):
            for p in c.pins:
                if p.net in demand:
                    demand[p.net] -= 1
    for rail, missing in demand.items():
        if missing > 0:
            yield f"add {missing} separate 100nF bypass capacitor(s) between {rail} and ground"


def mcu_issues(design):
    """Yield actionable errors for the architect and for independently loaded snapshots."""
    external = connector_nodes(design)
    volts = {r.net_name: r.nominal_v for r in design.power_rails}
    rails = set(volts)
    nets = {node: n.net_name for n in design.nets for node in n.nodes}
    breakout = design.metadata.get("mcu_breakout", {})
    for ref in breakout.keys() - {c.designator for c in design.components if c.role == "mcu"}:
        yield "E9_MCU_PINOUT", ref, "required MCU is missing"
    for c in design.components:
        part = pinout(c)
        ref = c.designator
        if c.role != "mcu":
            continue
        pins = {p.number: p for p in c.pins}
        count = len(part.names) if part else package_count(c.package)
        problems = []
        if part and not re.search(
            part.package.replace("-", "[- _]?") + r"(?!\d)", c.package.upper()
        ):
            problems.append(f"{part.model} requires {part.package}, got {c.package}")
        if len(pins) != len(c.pins):
            problems.append("duplicate physical pin number")
        if count and (part or all(k.isdigit() for k in pins) and "BGA" not in c.package.upper()):
            expected = {str(i) for i in range(1, count + 1)}
            if expected != pins.keys():
                missing = [str(i) for i in range(1, count + 1) if str(i) not in pins]
                problems.append(
                    f"{c.package} missing pins {','.join(missing)}, extra {sorted(pins.keys() - expected)}"
                )
        elif count and len(pins) < count:
            problems.append(f"only {len(pins)} of {count} pins declared")
        if part:
            for i in range(1, count + 1):
                k = str(i)
                if k in pins and not pin_matches(part, k, pins[k].name):
                    problems.append(f"{k}={pins[k].name}, expected {part.name(k)}")
                net = nets.get((ref, k))
                minimum = 1.8 if part == F103 and i == 1 else 2.0 if part == F103 else 2.4
                if i in part.supplies and not (minimum <= volts.get(net, 0) <= 3.6):
                    problems.append(f"{k} {part.name(k)} needs a valid supply")
                if i in part.grounds and volts.get(net) != 0:
                    problems.append(f"{k} {part.name(k)} needs ground")
        if problems:
            yield "E9_MCU_PINOUT", ref, "; ".join(problems)
        if ref not in breakout:
            continue
        required = breakout[ref]
        signal_nets = [nets.get((ref, k)) for k in required]
        counts = Counter(signal_nets)
        bad = [
            f"{ref}.{k}({pins[k].name if k in pins else '?'})"
            for k, net in zip(required, signal_nets)
            if not net or not external.get(net) or net in rails or counts[net] > 1
        ]
        if not required or bad:
            yield (
                "E10_MCU_BREAKOUT",
                ref,
                "missing or shared external signals: " + ", ".join(bad or ["GPIO"]),
            )
        if part:
            for issue in _support_issues(design, part, ref, nets, volts, external):
                yield "E11_MCU_SUPPORT", ref, issue


def write_pinout(design, path):
    """Report actual netlist endpoints. SWD, VDD, ground and reset don't count as GPIO."""
    nets = {node: n.net_name for n in design.nets for node in n.nodes}
    external = connector_nodes(design)
    rows, summaries = [], []
    for c in design.components:
        if c.role != "mcu":
            continue
        part = pinout(c)
        ref = c.designator
        ports, headers = [], set()
        connected = 0
        for p in sorted(
            c.pins,
            key=lambda p: (
                not p.number.isdigit(),
                int(p.number) if p.number.isdigit() else p.number,
            ),
        ):
            net = nets.get((ref, p.number))
            ends = external.get(net, [])
            connected += int(bool(net))
            name = part.name(p.number) if part else p.name
            gpio = int(p.number) in part.gpio if part else is_port(name)
            if gpio and ends:
                ports.append(name)
                headers.update(r for r, _ in ends)
            rows.append([ref, p.number, name, net or "NC", " ".join(f"{r}.{k}" for r, k in ends)])
        summaries.append(
            {
                "designator": ref,
                "declared": len(c.pins),
                "connected": connected,
                "external_gpio": len(ports),
                "gpio_names": ports,
                "headers": sorted(headers),
            }
        )
    if rows:
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["MCU", "物理脚号", "引脚名", "网络", "连接器.针脚"])
            for row in rows:
                writer.writerow(
                    ["'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s for s in row]
                )
    return summaries


def is_port(name):
    return bool(re.match(r"(?:P[A-Z]\d+|GPIO_?\d+|IO\d+)(?:$|[/_ -])", name, re.IGNORECASE))


def verify_breakout_routing(design, delivery):
    """A high placement score cannot substitute for evidence of routed copper."""
    if not design.metadata.get("mcu_breakout"):
        return
    route = design.metadata.get("routing", {})
    failed = delivery.get("unrouted_pairs") or route.get("unrouted_pairs")
    air = delivery.get("ratline_count", route.get("ratline_count"))
    if failed or air:
        raise ValueError(f"MCU 扩展板仍有未连接焊盘 {failed[:5] if failed else air}")
    if delivery.get("mode") == "native":
        if air != 0:
            raise ValueError("MCU 扩展板未能从编辑器确认飞线为零")
        return
    missing = {n.net_name for n in design.nets if len(n.nodes) > 1} - set(
        route.get("routed_nets", [])
    )
    if missing:
        raise ValueError("MCU 扩展板缺少布线记录 " + ", ".join(sorted(missing)))
