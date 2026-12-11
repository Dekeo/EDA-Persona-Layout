from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from typer.testing import CliRunner

from eda_persona_layout.cli import app, demo_design
from eda_persona_layout.core.models import (
    BoardOutline,
    CircuitDesign,
    ComponentSpec,
    NetConnection,
    PinDef,
    Point2D,
    PowerRailSpec,
    Role,
)
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
from eda_persona_layout.persona.profile import (
    get_builtin_profile,
    list_builtin_profiles,
    load_profile,
    load_profile_safe,
    save_profile,
)
from eda_persona_layout.persona.profiler import StyleProfiler
from eda_persona_layout.persona.schematic_restyler import (
    SchematicRestyler,
    verify_netlist_equivalence,
    verify_pin_connections,
)


def mcu_system() -> CircuitDesign:
    """Case 02. Logical STM32 minimum system; footprints are placement envelopes."""
    parts: list[ComponentSpec] = []
    nets: dict[str, list[tuple[str, str]]] = {}

    def part(ref: str, name: str, role: Role, module: str, pins: str, value: str = "") -> None:
        index = len(parts)
        definitions = []
        for i, net in enumerate(pins.split(), 1):
            definitions.append(PinDef(number=str(i), name=net, net=net))
            nets.setdefault(net, []).append((ref, str(i)))
        parts.append(
            ComponentSpec(
                designator=ref,
                name=name,
                value=value,
                role=role,
                module=module,
                package="0603" if role in ("passive", "decoupling") else name,
                sch_pos=Point2D(x=10 + 5 * index, y=100),
                sch_rotation=0,
                pcb_pos=Point2D(x=8 + 10 * (index % 7), y=10 + 15 * (index // 7)),
                width_mm=5,
                height_mm=4,
                pins=definitions,
            )
        )

    part("J1", "Type-C", "connector", "Supply", "VBUS GND")
    part("U1", "LDO", "power", "Supply", "VBUS +3V3 GND")
    part("C1", "Input cap", "decoupling", "Supply", "VBUS GND", "1uF")
    part("U2", "STM32F103", "mcu", "MCU", "+3V3 GND OSC_IN OSC_OUT NRST SWDIO SWCLK UART_TX LED")
    part("C2", "Bypass", "decoupling", "MCU", "+3V3 GND", "100nF")
    part("Y1", "8 MHz", "crystal", "Clock", "OSC_IN OSC_OUT")
    part("C3", "Load cap", "passive", "Clock", "OSC_IN GND", "18pF")
    part("C4", "Load cap", "passive", "Clock", "OSC_OUT GND", "18pF")
    part("R1", "Pull-up", "passive", "Reset", "+3V3 NRST", "10k")
    part("S1", "Reset button", "button", "Reset", "NRST GND")
    part("J2", "SWD", "connector", "Debug", "SWDIO SWCLK NRST +3V3 GND")
    part("J3", "UART", "connector", "Debug", "UART_TX GND")
    part("R2", "Limit", "passive", "Indicator", "LED LED_A", "1k")
    part("D1", "Status", "led", "Indicator", "LED_A GND")
    parts[-2].is_series_passive = True
    return CircuitDesign(
        project_name="STM32-Minimum",
        board=BoardOutline(width_mm=80, height_mm=40),
        components=parts,
        nets=[NetConnection(net_name=n, nodes=v) for n, v in nets.items()],
        power_rails=[
            PowerRailSpec(net_name="VBUS", nominal_v=5),
            PowerRailSpec(net_name="+3V3", nominal_v=3.3),
            PowerRailSpec(net_name="GND", nominal_v=0, is_ground=True),
        ],
    )


def test_discover_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    override = tmp_path / "custom.exe"
    override.touch()
    monkeypatch.setenv("LCEDA_PRO_PATH", str(override))
    assert discover_lceda_executable() == str(override)
    assert LcedaCliBridge(dry_run=False).executable == str(override)


@pytest.mark.parametrize(
    ("preset", "power", "package"),
    [("modular_netlabel", "+3V3", "0603"), ("compact_signal_flow", "3V3", "0402")],
)
def test_extract_projects(tmp_path: Path, preset: str, power: str, package: str) -> None:
    d = mcu_system()
    style = get_builtin_profile(preset)
    styled = SchematicRestyler.apply(d, style).design
    for c in styled.components:
        if c.role in ("passive", "decoupling"):
            c.package = package
            c.lcsc_part = "C14663" if c.value == "100nF" else "C25804"
    root = Eprj3IO.write(styled, tmp_path)
    report = StyleProfiler.extract_from_projects([root])
    assert report.profile.wiring_style == style.wiring_style
    assert power in {r.net_name for r in styled.power_rails}
    assert report.profile.power_rail_style == style.power_rail_style
    assert report.profile.preferred_passive_package == package
    assert report.profile.preferred_lcsc_parts[f"100nF:{package}"] == "C14663"
    assert report.stats["wire_count"] == len(styled.wires)
    assert report.source_projects == [str(root)]


def test_sparse_inputs(tmp_path: Path) -> None:
    d = demo_design()
    d.net_labels.clear()
    for c in d.components:
        c.package = ""
    report = StyleProfiler.extract_from_projects([Eprj3IO.write(d, tmp_path), tmp_path / "missing"])
    assert {
        "net_labels",
        "preferred_lcsc_parts",
        "preferred_passive_package",
        "source_projects",
    } <= set(report.fallback_fields)
    assert report.warnings and report.profile.preferred_passive_package == "0603"
    path = tmp_path / "partial.json"
    path.write_text('{"profile_name":"kept","grid_mm":0,"gnd_name":"VSS"}')
    p, warnings = load_profile_safe(path)
    assert warnings and p.grid_mm == 2.54 and p.gnd_name == "VSS" and p.profile_name == "kept"
    path.write_text("{")
    assert load_profile_safe(path)[1]
    assert StyleProfiler.extract_from_designs([]).fallback_fields
    save_profile(p, path)
    assert load_profile(path) == p and not load_profile_safe(path)[1]


def test_infer_vertical_flow() -> None:
    d = demo_design()
    for c in d.components:
        c.sch_pos.x = 10
        c.sch_pos.y = 100 if c.role in ("connector", "power") else 40
    assert StyleProfiler.extract_from_designs([d]).profile.signal_flow == "top_to_bottom"


def test_mcu_comparison(tmp_path: Path) -> None:
    original = mcu_system()
    initial = original.model_dump()
    results = []
    for preset in list_builtin_profiles():
        profile = get_builtin_profile(preset)
        profile.preferred_lcsc_parts = {"100nF:" + profile.preferred_passive_package: "C14663"}
        result = SchematicRestyler.apply(original, profile)
        results.append(result)
        assert result.equivalence.is_equivalent and not result.title_block_intrusions
        assert bool(result.module_boxes) == profile.use_module_boxes
        assert not result.design.validate_integrity()
        assert result.design.metadata["bom_recommendations"]["C2"]["lcsc_part"] == "C14663"
        assert all(
            abs(v / profile.grid_mm - round(v / profile.grid_mm)) < 1e-8
            for c in result.design.components
            for v in (c.sch_pos.x, c.sch_pos.y)
        )
        assert all(w.start.x == w.end.x or w.start.y == w.end.y for w in result.design.wires)
        root = Eprj3IO.write(result.design, tmp_path / preset)
        report = Eprj3IO.validate(root)
        assert report.is_valid, report.errors
        back = Eprj3IO.read(root)
        assert verify_netlist_equivalence(original, back, result.net_rename_map).is_equivalent
        assert all(
            a.pcb_pos == b.pcb_pos and a.package == b.package
            for a, b in zip(original.components, back.components, strict=True)
        )
        assert back.wires == result.design.wires and back.net_labels == result.design.net_labels
    modular, compact, teaching = results
    assert len(modular.design.net_labels) == sum(len(n.nodes) for n in original.nets)
    assert all(
        abs(w.end.x - w.start.x) + abs(w.end.y - w.start.y)
        >= modular.profile.min_pin_stub_mm - 1e-9
        for w in modular.design.wires
    )
    assert len(compact.design.net_labels) < len(modular.design.net_labels)
    assert len(compact.design.wires) > len(modular.design.wires)
    assert compact.net_rename_map["+3V3"] == "3V3"
    assert teaching.net_rename_map["+3V3"] == "VCC_3V3"
    assert original.model_dump() == initial


def test_rejects_broken_equivalence() -> None:
    a = demo_design()
    b = a.model_copy(deep=True)
    b.nets[0].nodes.pop()
    assert not verify_netlist_equivalence(a, b, {}).is_equivalent
    b = a.model_copy(deep=True)
    b.components.pop()
    assert not verify_netlist_equivalence(a, b, {}).is_equivalent
    a.nets.append(NetConnection(net_name="+3V3", nodes=[]))
    with pytest.raises(ValueError, match="collision"):
        SchematicRestyler.apply(a, get_builtin_profile("modular_netlabel"))


def test_preserves_distinct_semantic_power_rails_with_same_voltage() -> None:
    d = demo_design()
    d.power_rails.extend(
        [
            PowerRailSpec(net_name="VBAT", nominal_v=3.7, source_designator="J1"),
            PowerRailSpec(net_name="VCC_SW", nominal_v=3.7, source_designator="U1"),
        ]
    )
    d.nets.extend(
        [
            NetConnection(net_name="VBAT", nodes=[]),
            NetConnection(net_name="VCC_SW", nodes=[]),
        ]
    )
    report = SchematicRestyler.apply(d, get_builtin_profile("teaching_standard"))
    names = {n.net_name for n in report.design.nets}
    assert {"VBAT", "VCC_SW"} <= names
    assert report.equivalence.is_equivalent


def test_pin_gate_checks_generated_drawing() -> None:
    r = SchematicRestyler.apply(demo_design(), get_builtin_profile("modular_netlabel"))
    d = r.design
    assert not verify_pin_connections(d)
    d.net_labels.pop()
    assert any("disconnected" in e for e in verify_pin_connections(d))
    d.wires.pop(0)
    assert any("J1." in e for e in verify_pin_connections(d))


def test_vertical_placement_and_a4_capacity(tmp_path: Path) -> None:
    style = get_builtin_profile("teaching_standard")
    style.signal_flow = "top_to_bottom"
    d = SchematicRestyler.apply(demo_design(), style).design
    assert d.get_component("J1").sch_pos.y > d.get_component("U1").sch_pos.y
    assert d.metadata["module_notes"]
    style.grid_mm = 500
    with pytest.raises(ValueError, match="A4"):
        SchematicRestyler.apply(demo_design(), style)


def test_preserves_native_symbols_and_renames_existing_copper(tmp_path: Path) -> None:
    first = SchematicRestyler.apply(demo_design(), get_builtin_profile("modular_netlabel")).design
    source = Eprj3IO.write(first, tmp_path / "first")
    pcb = next(source.rglob("*.epcb2"))
    with pcb.open("a", encoding="utf-8") as stream:
        stream.write(
            '{"type":"LINE","id":"copper","ticket":1000}||'
            '{"netName":"+3V3","layerId":1,"startX":1,"endX":2,"startY":3,"endY":3}|\n'
        )
    before = next(source.rglob("*.esch2")).read_bytes()
    # A native preamble may have heterogeneous formatting and CRLF.
    prefix = serialize_document_blocks(parse_document_blocks(before.decode())[:-1]).encode()
    crlf = prefix.replace(b"\n", b"\r\n")
    next(source.rglob("*.esch2")).write_bytes(crlf + before[len(prefix) :])
    original = Eprj3IO.read(source)
    second = SchematicRestyler.apply(original, get_builtin_profile("compact_signal_flow"))
    other = Eprj3IO.write(second.design, tmp_path / "second")
    restored = Eprj3IO.read(other)
    assert not verify_pin_connections(restored)
    assert next(other.rglob("*.esch2")).read_bytes().startswith(crlf)
    copper = dict(
        parse_document_blocks(next(other.rglob("*.epcb2")).read_text("utf-8"))[-1].active("LINE")
    )
    assert copper["copper"] == {
        "netName": "3V3",
        "layerId": 1,
        "startX": 1,
        "endX": 2,
        "startY": 3,
        "endY": 3,
    }
    assert next(source.rglob("*.esch2")).read_bytes() == crlf + before[len(prefix) :]


def test_cli(tmp_path: Path) -> None:
    runner = CliRunner()
    assert "modular_netlabel" in runner.invoke(app, ["profile-list"]).output
    root = Eprj3IO.write(demo_design(), tmp_path / "source")
    profile = tmp_path / "profile.json"
    assert (
        runner.invoke(
            app, ["profile-extract", str(root), str(root), "--out", str(profile)]
        ).exit_code
        == 0
    )
    for choice in ("modular_netlabel", str(profile)):
        out = tmp_path / "restyled"
        result = runner.invoke(app, ["restyle", str(root), "--profile", choice, "--out", str(out)])
        assert result.exit_code == 0, result.output
        assert "100% equivalent" in result.output and "intrusions: 0" in result.output
        assert (out / "sch_before.svg").exists()
        after = ET.parse(out / "sch_after.svg").getroot()
        assert after.find(".//*[@id='schematic-style']") is not None
        if choice == "modular_netlabel":
            assert after.findall(".//*[@data-module-box]")
    assert (
        runner.invoke(
            app, ["restyle", str(root), "--profile", "unknown", "--out", str(out)]
        ).exit_code
        != 0
    )


@pytest.mark.skipif(discover_lceda_executable() is None, reason="Official EasyEDA CLI unavailable")
def test_official_format(tmp_path: Path) -> None:
    bridge = LcedaCliBridge(dry_run=False)
    runner = CliRunner()
    out = tmp_path / "demo"
    assert runner.invoke(app, ["demo-eprj3", "--out", str(out)]).exit_code == 0
    projects = [out / "TypeC-Status"]
    source = Eprj3IO.write(mcu_system(), tmp_path / "input")
    for preset in list_builtin_profiles():
        dest = tmp_path / preset
        result = runner.invoke(
            app, ["restyle", str(source), "--profile", preset, "--out", str(dest)]
        )
        assert result.exit_code == 0, result.output
        projects.append(dest / source.name)
    for project in projects:
        for suffix in ("esch2", "ecfg", "epcb2"):
            result = bridge.validate_file_official(next(project.rglob("*." + suffix)))
            value = result.parsed_json["value"]
            assert value["summary"]["error"] == 0, value["problems"][:5]
            assert result.ok and not result.dry_run
