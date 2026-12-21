"""Resolve requested functions at the physical endpoints actually wired in the design."""

import re
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, Field, computed_field

from ..core.models import CircuitDesign
from ..core.revision_meta import digest
from .part_db import PACKAGE, PART, PART_DB

I2C = {"SCL": "I2C1_SCL", "SDA": "I2C1_SDA", "I2C1_SCL": "I2C1_SCL", "I2C1_SDA": "I2C1_SDA"}
RESERVED_NETS = {
    "SWDIO": {"SWDIO", "SWD"},
    "SWCLK": {"SWCLK", "CLK"},
    "OSC_IN": {"OSC_IN", "XI"},
    "OSC_OUT": {"OSC_OUT", "XO"},
    "NRST": {"NRST", "RST", "RESET"},
    "BOOT0": {"BOOT0", "BOOT"},
}


class PinMapping(BaseModel):
    signal: str
    mcu_ref: str
    physical_pin: str
    port_pin: str
    function: str
    alternate_function: str | None
    peer_endpoints: list[str]
    passive_endpoints: list[str]
    source: str
    confidence: Literal["verified_datasheet", "snapshot_only"] = "snapshot_only"
    reserved: bool = False


class PinIssue(BaseModel):
    code: str
    message: str
    endpoint: str = ""
    signals: list[str] = Field(default_factory=list)


class PadMismatch(BaseModel):
    endpoint: str
    sch_net: str | None
    pcb_net: str | None


class PinmapReport(BaseModel):
    source_rev: int | None = None
    source_hash: str | None = None
    mcu_ref: str = ""
    part: str = ""
    package: str = ""
    status: Literal["supported", "unsupported_mcu", "not_applicable"] = "supported"
    mappings: list[PinMapping] = Field(default_factory=list)
    errors: list[PinIssue] = Field(default_factory=list)
    pcb_mismatches: list[PadMismatch] = Field(default_factory=list)
    unrouted_pairs: list[tuple[str, str, str]] = Field(default_factory=list)
    pcb_sync_status: Literal["not_verified", "mismatch", "verified"] = "not_verified"
    clock: dict = Field(default_factory=dict)

    @computed_field
    @property
    def pcb_verified(self) -> bool:
        return self.pcb_sync_status == "verified"

    @computed_field
    @property
    def can_generate(self) -> bool:
        return self.status == "supported" and not self.errors and not self.pcb_mismatches

    @computed_field
    @property
    def can_deliver(self) -> bool:
        return self.can_generate and self.pcb_verified and not self.unrouted_pairs

    @computed_field
    @property
    def pinmap_hash(self) -> str:
        # A new revision or newly available evidence alone does not change the wiring.
        return digest(
            [
                self.part,
                self.package,
                self.mcu_ref,
                [m.model_dump(exclude={"confidence"}) for m in self.mappings],
            ]
        )

    def error(self, code, message, endpoint="", signals=()):
        self.errors.append(
            PinIssue(code=code, message=message, endpoint=endpoint, signals=list(signals))
        )


def _readback(data):
    """Accept endpoint -> net (including tuple keys) or exported ref/pin/net rows."""
    result = {}
    if isinstance(data, dict):
        items = data.items()
    elif isinstance(data, list):
        items = (((row["ref"], row["pin"]), row["net"]) for row in data)
    else:
        raise TypeError("引脚回读数据格式无效")
    for key, net in items:
        endpoint = ".".join(map(str, key)) if isinstance(key, tuple) else key
        if not isinstance(endpoint, str) or not re.fullmatch(r"[^.]+[.][^.]+", endpoint):
            raise ValueError("回读端点必须包含位号和实体脚")
        if net is not None and not isinstance(net, str):
            raise ValueError("回读网络名必须为字符串或 null")
        if endpoint in result and result[endpoint] != (net or None):
            raise ValueError(f"回读端点重复且网络矛盾 {endpoint}")
        result[endpoint] = net or None
    return result


def _compare_readbacks(report, snapshot, sch_pins, pcb_pads):
    schematic = snapshot if sch_pins is None else _readback(sch_pins)
    if sch_pins is not None:
        for key, net in sorted(schematic.items()):
            if snapshot.get(key) != net:
                report.error(
                    "schematic_mismatch", f"{key} 原理图 {net} 与快照 {snapshot.get(key)} 不符", key
                )
    if pcb_pads is None:
        return
    pads = _readback(pcb_pads)
    for key in sorted(schematic.keys() | pads.keys()):
        a, b = schematic.get(key), pads.get(key)
        if a != b:
            report.pcb_mismatches.append(PadMismatch(endpoint=key, sch_net=a, pcb_net=b))
            report.error("pcb_mismatch", f"{key} 原理图 {a or '未连接'}，PCB {b or '未连接'}", key)
    if report.pcb_mismatches:
        report.pcb_sync_status = "mismatch"
    elif snapshot and all(pads.get(k) == net for k, net in snapshot.items()):
        report.pcb_sync_status = "verified"
        for row in report.mappings:
            row.confidence = "verified_datasheet"


def _peers(report, parts, nodes, signal):
    peers, passive = [], []
    for ref, number in sorted(nodes):
        part = parts.get(ref)
        endpoint = f"{ref}.{number}"
        if not part or not any(p.number == number and p.net in (signal, None) for p in part.pins):
            report.error("peer_mismatch", f"{endpoint} 与 {signal} 连接不符", endpoint)
        target = passive if part and part.role in {"passive", "decoupling"} else peers
        target.append(endpoint)
    # Keep pull-ups for provenance without obscuring the device on the other end.
    return (peers, passive) if peers else (passive, [])


def _function(report, pin, signal, outputs, crystals):
    endpoint = f"{report.mcu_ref}.{pin.pin_number}"
    if reason := pin.reserved_reason:
        if signal in RESERVED_NETS.get(reason, set()) and signal not in outputs:
            return reason, None
        detail = " 晶振 " + "/".join(sorted(crystals)) if crystals else ""
        report.error(
            "reserved_pin",
            f"{endpoint} {pin.port_pin} 保留给 {reason}{detail}，禁止分配 {signal}",
            endpoint,
            [reason, signal],
        )
    if signal in I2C:
        function = I2C[signal]
        if signal in outputs:
            report.error(
                "pin_conflict",
                f"{endpoint} 同时分配给 {function} 和 GPIO_OUT",
                endpoint,
                [function, "GPIO_OUT"],
            )
        af = next((key for key, value in pin.af_map.items() if value == function), None)
        if not af:
            report.error(
                "af_mismatch", f"{endpoint} {pin.port_pin} 不支持 {function}", endpoint, [signal]
            )
        return function, af
    # Only explicitly declared outputs may drive a pin. Reject unsafe C identifiers too.
    if not reason and (signal not in outputs or not re.fullmatch(r"[A-Z][A-Z0-9_]*", signal)):
        report.error(
            "unsupported_signal",
            f"{endpoint} {signal} 不是有效的 GPIO 输出（*_OUT 或 gpio_outputs）或 I2C1 信号",
            endpoint,
        )
    return "GPIO_OUT", None


def resolve_pins(
    design: CircuitDesign,
    *,
    part_db=PART_DB,
    sch_pins=None,
    pcb_pads=None,
    source_rev=None,
    source_hash=None,
) -> PinmapReport:
    report = PinmapReport(source_rev=source_rev, source_hash=source_hash)
    candidates = [c for c in design.components if c.role == "mcu" or c.name == PART]
    if not candidates:
        report.status = "not_applicable"
        return report
    mcu = candidates[0]
    ref = mcu.designator
    report.part, report.package, report.mcu_ref = mcu.name, mcu.package, ref
    table = part_db.get((mcu.name, mcu.package))
    if len(candidates) != 1 or mcu.name != PART or mcu.package != PACKAGE or not table:
        report.status = "unsupported_mcu"
        if len(candidates) != 1:
            report.error("ambiguous_mcu", "首版仅支持一颗 STM32F030F4P6")
        elif mcu.name == PART and mcu.package != PACKAGE:
            report.error("unsupported_package", f"{ref} 缺少封装映射 {mcu.package}")
        else:
            report.error("missing_part_db", f"{ref} 缺少型号映射 {mcu.name}")
        return report

    parts = {c.designator: c for c in design.components}
    routing = design.metadata.get("routing")
    if isinstance(routing, dict):
        report.unrouted_pairs = sorted(
            tuple(pair) for pair in (routing.get("unrouted_pairs") or [])
        )
    if len(parts) != len(design.components):
        report.error("duplicate_designator", "存在重复位号")
    report.clock = {
        "source": "HSI",
        "hz": 8_000_000,
        "crystals": sorted(
            [c.designator, c.name, c.value] for c in parts.values() if c.role == "crystal"
        ),
        "project_hz": design.metadata.get("clock_hz", 8_000_000),
    }
    if report.clock["project_hz"] != 8_000_000:
        report.error("unsupported_clock", "模板仅支持复位默认 HSI 8 MHz")
    rails = {r.net_name for r in design.power_rails}
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND", "VSS"}
    rails |= grounds | {"VDD", "VDDA", "3V3", "+3V3"}
    gpio_outputs = design.metadata.get("gpio_outputs", [])
    if not isinstance(gpio_outputs, list) or not all(isinstance(s, str) for s in gpio_outputs):
        report.error("invalid_outputs", "gpio_outputs 必须是输出网络名列表")
        gpio_outputs = []
    nets = defaultdict(set)
    assigned = defaultdict(set)
    for net in design.nets:
        for node in net.nodes:
            nets[net.net_name].add(node)
            assigned[node].add(net.net_name)
    snapshot = {f"{r}.{p}": net for net in sorted(nets) for r, p in nets[net]}
    outputs = (set(gpio_outputs) | {s for s in nets if s.endswith("_OUT")}) - rails
    crystals = defaultdict(set)
    for c in parts.values():
        if c.role == "crystal":
            for terminal in c.pins:
                if terminal.net:
                    crystals[terminal.net].add(c.designator)
    names = defaultdict(set)
    for pin in mcu.pins:
        names[pin.number].add(pin.name)
        if pin.net:
            assigned[ref, pin.number].add(pin.net)
    for (r, n), signals in sorted(assigned.items()):
        if len(signals) > 1:
            report.error(
                "pin_conflict",
                f"{r}.{n} 同时分配给 {' / '.join(sorted(signals))}",
                f"{r}.{n}",
                sorted(signals),
            )
    for number in sorted(
        names.keys() | {n for r, n in assigned if r == ref}, key=lambda n: (len(n), n)
    ):
        pin = table.get(number)
        endpoint = f"{ref}.{number}"
        if not pin:
            report.error("unknown_pin", f"{endpoint} 无封装引脚", endpoint)
            continue
        if names[number] != {pin.port_pin}:
            report.error(
                "pin_name_mismatch",
                f"{endpoint} 器件脚名 {'/'.join(sorted(names[number])) or '缺失'} 应为 {pin.port_pin}",
                endpoint,
            )
        signals = assigned[ref, number]
        oscillators = {r for s in signals for r in crystals[s]}
        for signal in sorted(signals):
            if (ref, number) not in nets[signal]:
                report.error("missing_endpoint", f"{endpoint} 不在 {signal} 网络中", endpoint)
            if signal in rails and (
                pin.kind == "boot"
                or (pin.kind == "ground" and signal in grounds)
                or (pin.kind == "power" and signal not in grounds)
            ):
                continue
            others = nets[signal] - {(ref, number)}
            peers, passive = _peers(report, parts, others, signal)
            # A bare header makes the port accessible without authorising
            # firmware to drive it. Keep the endpoints in the PCB comparison.
            if (
                pin.kind == "gpio"
                and number in design.metadata.get("mcu_breakout", {}).get(ref, [])
                and signal == pin.port_pin
                and signal not in outputs
                and others
                and all(r in parts and parts[r].role == "connector" for r, _ in others)
            ):
                continue
            function, af = _function(report, pin, signal, outputs, oscillators)
            report.mappings.append(
                PinMapping(
                    signal=signal,
                    mcu_ref=ref,
                    physical_pin=number,
                    port_pin=pin.port_pin,
                    function=function,
                    alternate_function=af,
                    peer_endpoints=peers,
                    passive_endpoints=passive,
                    source=f"{pin.doc_ref} · {pin.table_ref}",
                    reserved=bool(pin.reserved_reason),
                )
            )
    for error in sorted(design.validate_integrity()):
        report.error("invalid_design", error)
    functions = [
        m.signal if m.function == "GPIO_OUT" else m.function
        for m in report.mappings
        if not m.reserved
    ]
    if len(set(functions)) != len(functions):
        report.error("duplicate_function", "同一输出功能分配到多个实体脚")
    if not functions:
        report.error("no_signals", "未找到可生成的 GPIO 输出或 I2C1 信号")
    if set(functions) & set(I2C.values()) and not set(I2C.values()) <= set(functions):
        report.error("incomplete_i2c", "I2C1 需要同时连接 SCL 和 SDA")
    _compare_readbacks(report, snapshot, sch_pins, pcb_pads)
    return report
