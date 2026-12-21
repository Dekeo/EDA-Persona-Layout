"""Regression coverage for physically omitted MCU pins and missing downstream connectors."""

import csv
import json
from pathlib import Path

import httpx
import pytest

from eda_persona_layout.agents.architect import ArchitectAgent
from eda_persona_layout.agents.breakout import prepare_mcu_plan
from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import stm32f103
from eda_persona_layout.core.mcu import mcu_issues, verify_breakout_routing
from eda_persona_layout.core.units import mm_to_sch_unit
from eda_persona_layout.critic.electrical_audit import run_electrical_audit
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.library_synth import offline_routing_pads
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.persona.profile import get_builtin_profile
from eda_persona_layout.persona.schematic_restyler import SchematicRestyler, verify_pin_connections
from eda_persona_layout.placement.autorouter import verify_copper_paths
from eda_persona_layout.web.workspace import project_download

WISH = "STM32F103C8T6 最小系统板，Type-C 供电，AMS1117-3.3，8MHz 晶振，SWD，复位键和电源灯"
GPIO = {f"P{bank}{i}" for bank in "AB" for i in range(16)} - {"PA13", "PA14"}
GPIO |= {"PC13", "PC14", "PC15"}
PROFILE = get_builtin_profile("modular_netlabel")


def mock():
    return UnifiedLLMClient(resolve_provider("mock"))


def plan_for(wish=WISH, client=None):
    return ArchitectAgent(client or mock(), skill_context="").plan_from_wish(
        DesignBrief(wish_text=wish, include_enclosure=False), PROFILE
    )[1]


def check_gpio(design):
    cpu = next(c for c in design.components if c.role == "mcu")
    assert cpu.name == "STM32F103C8T6"
    assert {p.number for p in cpu.pins} == {str(i) for i in range(1, 49)}
    assert all(p.net for p in cpu.pins)
    ports = {p.name: p.net for p in cpu.pins if p.name in GPIO}
    assert set(ports) == GPIO and len(set(ports.values())) == 33
    external = {p.net for c in design.components if c.role == "connector" for p in c.pins}
    assert set(ports.values()) | {"SWDIO", "SWCLK"} <= external
    assert not design.validate_integrity()
    assert not run_electrical_audit(design)


def test_mock_uses_requested_chip_and_full_breakout():
    check_gpio(plan_for())
    f0 = plan_for("STM32F030F4P6 最小系统板")
    assert len(f0.get_component("U2").pins) == 20
    assert all(p.net for p in f0.get_component("U2").pins)
    assert f0.dfm.min_copper_to_edge_mm >= 0.35


def test_prior_15_pin_plan_is_not_a_pass_and_model_can_recover(monkeypatch):
    design = plan_for()
    cpu = next(c for c in design.components if c.role == "mcu")
    cpu.pins = [p for p in cpu.pins if p.name not in GPIO]
    design.components = [c for c in design.components if not any(p.net in GPIO for p in c.pins)]
    design.nets = [n for n in design.nets if n.net_name not in GPIO]
    for n in design.nets:
        n.nodes = [node for node in n.nodes if design.get_component(node[0])]
    design.metadata.clear()
    assert len(cpu.pins) == 15
    assert not design.validate_integrity()
    assert any(f.code == "E9_MCU_PINOUT" for f in run_electrical_audit(design))
    raw = design.model_dump(exclude={"nets", "metadata"})
    calls = []

    def handle(req):
        calls.append(json.loads(req.content)["messages"])
        if len(calls) == 1:
            raw["components"].append(cpu.model_copy(update={"designator": "U9"}).model_dump())
            raw["components"][-1]["pins"][0]["net"] = "GND"
        else:
            raw["components"].pop()
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(raw)}}]})

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    client = UnifiedLLMClient(resolve_provider("openai"), httpx.MockTransport(handle))
    recovered = plan_for(client=client)
    check_gpio(recovered)
    # Non-template output must still pack symbols and route stubs on the
    # editor's electrical grid. Off-grid ends trigger NETOBJECTONGRID.
    assert "reference_layout" not in recovered.metadata
    schematic = SchematicRestyler.apply(recovered, PROFILE).design
    assert not verify_pin_connections(schematic)
    for wire in schematic.wires:
        for point in (wire.start, wire.end):
            for value in (point.x, point.y):
                steps = mm_to_sch_unit(value) / 5
                assert steps == pytest.approx(round(steps))
    assert len(calls) == 2
    assert "PA15" in calls[0][0]["content"] and "U9" in calls[1][-1]["content"]


def test_saved_board_has_four_real_pad_rows_and_connected_headers(tmp_path):
    result = HardwareWorkflowOrchestrator(mock(), native_lcsc_build=False).run_wish(
        DesignBrief(wish_text=WISH, include_enclosure=False), tmp_path / "build"
    )
    assert result.ok, result.critic_report
    design = Eprj3IO.read(Path(result.artifacts["eprj3"]).parent)
    check_gpio(design)
    assert not verify_pin_connections(design)
    assert not design.find_pcb_overlaps()
    assert not result.critic_report.title_block_intrusions
    cpu = design.get_component("U2")
    pads = offline_routing_pads(design)
    leads = [p for p in pads if p.ref == "U2"]
    assert len(leads) == 48
    for axis, center in enumerate((cpu.pcb_pos.x, cpu.pcb_pos.y)):
        for side in (-1, 1):
            row = [p for p in leads if side * (p.center[axis] - center) > 4]
            assert len(row) == 12
            coords = sorted(p.center[1 - axis] for p in row)
            assert coords[-1] - coords[0] == pytest.approx(5.5)
    for ref in ("J3", "J4"):
        row = [p for p in pads if p.ref == ref]
        assert len(row) == 20 and all(len(p.layers) == 2 for p in row)
        assert abs(row[0].center[0] - row[1].center[0]) == pytest.approx(2.54)
        assert len({round(p.center[1], 4) for p in row}) == 1
    assert not result.delivery["unrouted_pairs"]
    assert GPIO <= set(design.metadata["routing"]["routed_nets"])
    assert result.delivery["mcu_pinout"][0]["external_gpio"] == 33
    csv_path = Path(result.artifacts["mcu_pinout"])
    with csv_path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.reader(file))
    assert len(rows) == 49
    assert rows[38] == ["U2", "38", "PA15", "PA15", "J4.10"]
    _, files = project_download(Path(result.artifacts["eprj3"]).parent, csv_path.parent)
    assert (csv_path, Path(csv_path.name)) in files
    silk = {
        (item["ref"], item["pin"]): item
        for item in design.metadata["silkscreen"]
        if item["kind"] == "pin"
    }
    assert len(silk) == 45
    for pad in pads:
        if pad.ref in {"J2", "J3", "J4"}:
            label = silk[pad.ref, pad.number]
            assert label["text"] == pad.net.lstrip("+")
            assert label["angle"] == (0 if pad.ref == "J2" else 90)
    route = design.metadata["routing"]
    assert not any(v["net"] in {"OSC_IN", "OSC_OUT"} for v in route["vias"])
    assert any(t["width"] >= 0.35 and t["net"] == "+3V3" for t in route["tracks"])
    for t in route["tracks"]:
        dx, dy = [abs(a - b) for a, b in zip(t["start"], t["end"])]
        assert (dx or dy) and (not dx or not dy or dx == pytest.approx(dy))
    # A successful router status cannot mask missing physical copper.
    route["tracks"] = [t for t in route["tracks"] if t["net"] != "PA15"]
    with pytest.raises(ValueError, match="PA15"):
        verify_copper_paths(design, pads, route)


def test_preserve_peripheral_and_explicit_no_breakout():
    excluded = plan_for(WISH + "，不要排针")
    assert not excluded.get_component("J3")
    assert not excluded.metadata.get("mcu_breakout")
    d = stm32f103(None)
    cpu = d.get_component("U2")
    pa0 = next(p for p in cpu.pins if p.name == "PA0")
    pa0.net = "LED_A"
    next(n for n in d.nets if n.net_name == "LED_A").nodes.append(("U2", pa0.number))
    prepare_mcu_plan(d, WISH)
    assert not d.validate_integrity()
    assert pa0.net == "LED_A"
    assert not any(p.net == "LED_A" for c in d.components if c.role == "connector" for p in c.pins)
    assert pa0.number not in d.metadata["mcu_breakout"]["U2"]


def test_audit_lost_pin_wrong_package_and_missing_bypass_after_generation():
    d = plan_for()
    cpu = d.get_component("U2")
    cpu.package = "TQFP-48"
    next(p for p in cpu.pins if p.name == "PA1").name = "PA10"
    d.get_component("C3").value = "10uF"
    net = next(n for n in d.nets if n.net_name == "PA15")
    net.nodes.remove(("J4", "10"))
    errors = list(mcu_issues(d))
    assert {code for code, _, _ in errors} == {
        "E9_MCU_PINOUT",
        "E10_MCU_BREAKOUT",
        "E11_MCU_SUPPORT",
    }
    assert "PA15" in str(errors) and "expected PA1" in str(errors) and "100nF" in str(errors)


def test_declared_package_and_too_small_board_do_not_pass():
    d = stm32f103(None)
    d.board.width_mm = 45
    with pytest.raises(ValueError, match="51.6 mm"):
        prepare_mcu_plan(d, WISH)
    c = d.get_component("U2")
    c.name = c.value = "OTHER"
    c.pins.pop()
    assert any("missing pins" in detail for _, _, detail in mcu_issues(d))


def test_missing_copper_and_persisted_airwire_block_delivery():
    d = plan_for()
    d.metadata["routing"] = {"routed_nets": [n.net_name for n in d.nets if n.net_name != "PB3"]}
    with pytest.raises(ValueError, match="PB3"):
        verify_breakout_routing(d, {"mode": "offline"})
    with pytest.raises(ValueError, match="焊盘"):
        verify_breakout_routing(d, {"mode": "native", "ratline_count": 1})
    with pytest.raises(ValueError, match="飞线"):
        verify_breakout_routing(d, {"mode": "native", "ratline_count": None})
