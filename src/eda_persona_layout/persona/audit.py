"""Verify two saved projects independently of the layout model and PCB net names."""

import os
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel

from ..eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from ..eda.eprj3 import Eprj3IO


class NetlistAuditReport(BaseModel):
    passed: bool
    pin_count: int
    net_count: int
    missing_pins: list[str]
    broken_connections: list[str]
    merged_nets: list[str]
    pcb_hash_unchanged: bool
    original_pcb_sha256: dict[str, str]
    output_pcb_sha256: dict[str, str]
    verification_source: Literal["lceda_cli_netlist", "offline_sch_geometry"]


def pcb_hashes(root):
    return {
        p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*.epcb2"))
    }


def _offline(root):
    design = Eprj3IO.read_schematic(root)
    return {(c.designator, p.number): p.net or "" for c in design.components for p in c.pins}


def _client(root, bridge, parent):
    from ..eda.native_builder import export_schematic_pins

    # The editor may write back even on open. Give each side a fresh private snapshot.
    with TemporaryDirectory(dir=parent) as folder:
        snapshot = Path(folder) / root.name
        for path in root.rglob("*"):
            if path.is_file() and path.suffix.lower() in {
                ".eprj3",
                ".esch2",
                ".ecfg",
                ".epcb2",
                ".epan2",
                ".evar",
            }:
                target = snapshot / path.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
        (index,) = snapshot.glob("*.eprj3")
        return export_schematic_pins(index, bridge)


def bind_automatic_names(design, bridge, workdir):
    """Resolve only client-assigned names, and only by exactly equal pin sets."""
    source = design._eprj3_source
    if (
        not source.anonymous
        or not bridge
        or bridge.dry_run
        or os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1"
    ):
        return
    grouped = defaultdict(set)
    for pin, net in _client(source.root, bridge, workdir).items():
        if net:
            grouped[net].add(pin)
    names = {frozenset(nodes): net for net, nodes in grouped.items()}
    mapping = {}
    for net in design.nets:
        if net.net_name in source.anonymous:
            name = names.get(frozenset(net.nodes))
            if not name:
                raise ValueError(f"Cannot verify anonymous net {net.nodes}")
            mapping[net.net_name] = name
            net.net_name = name
    for wire in design.wires:
        wire.net_name = mapping.get(wire.net_name, wire.net_name)
    for component in design.components:
        for pin in component.pins:
            pin.net = mapping.get(pin.net, pin.net)


def verify_restyle_independent(original_dir, restyled_dir, bridge=None, *, net_rename_map=None):
    original, copy = Path(original_dir).resolve(), Path(restyled_dir).resolve()
    # A bridge provided for 'format validate' does not authorize a headless
    # session. Always report the connectivity source that was actually used.
    offline = os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1"
    if not offline and bridge is None and (exe := discover_lceda_executable()):
        bridge = LcedaCliBridge(exe, dry_run=False)
    live = not offline and bridge is not None and not bridge.dry_run
    before, after = (
        _client(p, bridge, copy.parent) if live else _offline(p) for p in (original, copy)
    )
    missing = []
    broken = []
    origins = defaultdict(set)
    mapping = net_rename_map or {}
    for pin in sorted(before.keys() | after.keys()):
        ref, num = pin
        old, new = before.get(pin), after.get(pin)
        if old is None or new is None:
            missing.append(f"{ref}.{num}: {old!r} → {new!r}")
        elif mapping.get(old, old) != new:
            broken.append(f"{ref}.{num}: {old or 'NC'} → {new or 'NC'}")
        if new and old:
            origins[new].add(old)
    merged = [f"{n}: {sorted(values)}" for n, values in origins.items() if len(values) > 1]
    left, right = pcb_hashes(original), pcb_hashes(copy)
    return NetlistAuditReport(
        passed=bool(before) and not (missing or broken or merged) and left == right,
        pin_count=len(before),
        net_count=len(set(before.values()) - {""}),
        missing_pins=missing,
        broken_connections=broken,
        merged_nets=merged,
        pcb_hash_unchanged=left == right,
        original_pcb_sha256=left,
        output_pcb_sha256=right,
        verification_source="lceda_cli_netlist" if live else "offline_sch_geometry",
    )
