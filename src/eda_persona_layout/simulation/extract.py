"""Map the two passive devices and their original pin/net provenance to fixed nodes."""

from math import isfinite

from pydantic import Field

from ..core.models import CircuitDesign
from ..core.passives import passive_si
from ..core.revision_meta import RevisionError, StrictModel, assembly_status

MODELS = {
    "resistor": {"r", "resistor", "resistance", "电阻", "ideal_resistor"},
    "capacitor": {"c", "mlcc", "capacitor", "电容", "ideal_capacitor"},
}


class SubcircuitSpec(StrictModel):
    r_ref: str
    c_ref: str
    r_ohm: float = Field(gt=0)
    c_f: float = Field(gt=0)
    load_ohm: float | None = Field(default=None, gt=0)
    input_net: str
    output_net: str
    ground_net: str
    nodes: dict[str, list[tuple[str, str]]]
    external_input: list[tuple[str, str]]
    external_load: list[tuple[str, str]]


def _model(part, design):
    if part and part.role in ("passive", "decoupling", "other") and len(part.pins) == 2:
        declared = design.metadata.get("spice_models", {})
        extra = part.model_extra or {}
        names = [part.name, extra.get("spice_model", part.name), extra.get("model", part.name)]
        if isinstance(declared, dict):
            names.append(declared.get(part.designator, part.name))
        else:
            return None
        for kind, aliases in MODELS.items():
            if (
                all(isinstance(n, str) and n.strip().lower() in aliases for n in names)
                and assembly_status(part, design.metadata) == "fitted"
            ):
                return kind
    return None


def extract_subcircuit(
    design: CircuitDesign,
    *,
    refs: list[str],
    input_net: str,
    output_net: str,
    ground_net: str = "GND",
    load_confirmed: bool = True,
    load_ohm: float | None = None,
) -> SubcircuitSpec:
    names = (input_net, output_net, ground_net)
    if not ground_net.strip():
        raise RevisionError("missing_ground", "请指定电容连接的参考地。")
    if len(set(names)) != 3 or not all(n.strip() for n in names):
        raise RevisionError("invalid_topology", "输入、输出和参考地须为三个不同的网络。")
    parts = {}
    for ref in refs:
        part = design.get_component(ref)
        kind = _model(part, design)
        if not kind:
            raise RevisionError("unregistered_model", f"{ref} 缺少已登记的理想阻容模型。")
        parts[kind] = part
    if len(refs) != 2 or len(parts) != 2:
        raise RevisionError("invalid_topology", "请选择一个串联电阻和一个对地电容。")
    r, c = parts["resistor"], parts["capacitor"]
    nets = {net.net_name: net.nodes for net in design.nets}
    nodes = {name: sorted(nets.get(name, [])) for name in names}
    if not any(ref == c.designator for ref, _ in nodes[ground_net]) or not any(
        pin.net == ground_net for pin in c.pins
    ):
        raise RevisionError("missing_ground", f"{c.designator} 未接到参考地 {ground_net}。")
    for part, ends in ((r, {input_net, output_net}), (c, {output_net, ground_net})):
        pins = {(p.net, p.number) for p in part.pins}
        connected = [
            (net.net_name, pin)
            for net in design.nets
            for ref, pin in net.nodes
            if ref == part.designator
        ]
        if (
            {p.net for p in part.pins} != ends
            or len({p.number for p in part.pins}) != 2
            or len(connected) != 2
            or set(connected) != pins
        ):
            raise RevisionError("invalid_topology", f"{part.designator} 网络端点不符合单极点低通。")
    values = {}
    for kind, part in parts.items():
        try:
            values[kind] = passive_si(kind, part.value)
        except ValueError as exc:
            raise RevisionError("unparseable_value", f"{part.designator} 标称值无法解析。") from exc
    external = [node for node in nodes[output_net] if node[0] not in refs]
    if (external or load_ohm is not None) and load_confirmed is not True:
        peers = "、".join(f"{ref}.{pin}" for ref, pin in external)
        raise RevisionError(
            "load_unconfirmed", f"请确认输出负载 {peers} 为空载或填写等效纯电阻 (Ω)。"
        )
    if load_ohm is not None and (
        type(load_ohm) not in (int, float) or not isfinite(load_ohm) or load_ohm <= 0
    ):
        raise RevisionError("invalid_load", "负载必须是正的有限电阻值。")
    return SubcircuitSpec(
        r_ref=r.designator,
        c_ref=c.designator,
        r_ohm=values["resistor"],
        c_f=values["capacitor"],
        load_ohm=load_ohm,
        input_net=input_net,
        output_net=output_net,
        ground_net=ground_net,
        nodes=nodes,
        external_input=[node for node in nodes[input_net] if node[0] not in refs],
        external_load=external,
    )


def find_rc_branches(design: CircuitDesign) -> list[dict]:
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND"}
    resistors = {}
    capacitors = []
    for part in design.components:
        kind = _model(part, design)
        if kind == "resistor":
            for pin in part.pins:
                resistors.setdefault(pin.net, []).append(part)
        elif kind == "capacitor":
            capacitors.append(part)
    found = []
    for c in capacitors:
        ends = {p.net for p in c.pins}
        if None in ends or len(ends) != 2 or len(ends & grounds) != 1:
            continue
        ground, output = next(iter(ends & grounds)), next(iter(ends - grounds))
        for r in resistors.get(output, []):
            source = next((p.net for p in r.pins if p.net != output), None)
            if not source or source in grounds:
                continue
            try:
                spec = extract_subcircuit(
                    design,
                    refs=[r.designator, c.designator],
                    input_net=source,
                    output_net=output,
                    ground_net=ground,
                )
            except RevisionError:
                continue
            found.append(spec.model_dump(mode="json"))
    return found
