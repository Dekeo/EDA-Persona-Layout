import json
from dataclasses import asdict

import httpx
import pytest

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.core.models import NetConnection, PinDef
from eda_persona_layout.critic.electrical_audit import run_electrical_audit
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks
from eda_persona_layout.eda.lcsc_resolver import apply_pin_remaps, search_terms, select_candidate
from eda_persona_layout.eda.library_synth import offline_routing_pads
from eda_persona_layout.eda.svg_preview import render_pcb_svg
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.placement.autorouter import route_board
from eda_persona_layout.placement.constraints import EnclosureProfile
from eda_persona_layout.placement.solver import PhysicsEnclosurePlacer


def symbol(title, pkg, pins, **attrs):
    return {
        "uuid": "d",
        "displayTitle": title,
        "footprint": {"title": pkg, "uuid": "f"},
        "symbol": {"uuid": "s"},
        "attributes": {"Supplier Part": "C12345", **attrs},
        "pins": [{"pinNumber": n, "pinName": name} for n, name in pins],
    }


def netlist(d):
    nodes = {}
    for c in d.components:
        for p in c.pins:
            if p.net:
                nodes.setdefault(p.net, []).append((c.designator, p.number))
    d.nets = [NetConnection(net_name=k, nodes=v) for k, v in nodes.items()]


def test_usb_family_pin_count_and_parallel_contacts():
    d = breathing_light("USB").to_design()
    c = d.get_component("J1")
    d.components = [c]
    row = symbol(
        "Type-C connector",
        "USB-C",
        [
            ("A4B9", "VBUS"),
            ("B4A9", "VBUS"),
            ("A1B12", "GND"),
            ("B1A12", "GND"),
            ("A5", "CC1"),
            ("B5", "CC2"),
            ("A6", "DP1"),
            ("B6", "DP2"),
            ("B7", "DN2"),
            ("A7", "DN1"),
            ("S1", "EH"),
            ("EH2", "EH"),
            ("B8", "SBU2"),
        ],
    )
    c.package = c.name = "HDR-2"
    c.pins = c.pins[:2]
    assert select_candidate(c, [row], "project", "project-library") is None
    many = symbol("HDR header", "HDR-TH", [(str(i), str(i)) for i in range(1, 17)])
    assert select_candidate(c, [many], "project", "project-library") is None
    assert "1x2P" in search_terms(c)[0]
    c.name = "USB-C power breakout"
    assert "1x2P" in search_terms(c)[0]
    assert select_candidate(c, [row], "project", "project-library") is None
    c.package = "XH2.54"
    pins = [("1", "1"), ("2", "2")]
    c.pins = [PinDef(number=n, name=name) for n, name in pins]
    assert select_candidate(c, [symbol("XH2.54", "XH", pins, Pitch="2.5mm")], "lib", "XH") is None
    assert select_candidate(c, [symbol("XH2.54", "XH", pins, Pitch="2.54mm")], "lib", "XH")
    c.package = "TYPE-C-16P"
    c.name = "USB-C"
    names = [
        "VBUS1",
        "VBUS2",
        "VBUS3",
        "VBUS4",
        "CC1",
        "CC2",
        "GND1",
        "GND2",
        "GND3",
        "GND4",
        "SHIELD",
        "SHIELD2",
        "D+",
        "D-",
        "NC1",
        "NC2",
    ]
    nets = ["5V"] * 4 + ["C1", "C2"] + ["GND"] * 6 + ["P", "N", None, None]
    c.pins = [PinDef(number=str(i + 1), name=n, net=v) for i, (n, v) in enumerate(zip(names, nets))]
    netlist(d)
    hit = select_candidate(c, [row], "system", "usb")
    apply_pin_remaps(d, {"J1": hit})
    assert {p.number: p.net for p in c.pins} == {
        "A4B9": "5V",
        "B4A9": "5V",
        "A1B12": "GND",
        "B1A12": "GND",
        "A5": "C1",
        "B5": "C2",
        "A6": "P",
        "B6": "P",
        "B7": "N",
        "A7": "N",
        "S1": "GND",
        "EH2": "GND",
        "B8": None,
    }
    assert not d.validate_integrity()


def test_charger_ep_and_swapped_function_numbers():
    d = breathing_light("charger").to_design()
    c = d.get_component("U1")
    d.components = [c]
    c.package = "SOIC-8"
    c.pins = [p for p in c.pins if p.name != "EP"]
    for pin in c.pins:
        pin.number = {"2": "3", "3": "2"}.get(pin.number, pin.number)
    netlist(d)
    row = symbol(
        "TP4056",
        "ESOP-8-L4.9",
        [
            (str(i + 1), n)
            for i, n in enumerate(
                ["TEMP", "PROG", "GND", "VCC", "BAT", "STDBY#", "CHRG#", "CE", "EP"]
            )
        ],
    )
    hit = select_candidate(c, [row], "project", "project-library")
    assert hit.pin_remap["2"] == "3" and hit.pin_remap["3"] == "2"
    apply_pin_remaps(d, {"U1": hit})
    assert {p.number: p.net for p in c.pins}["9"] == "GND"
    assert ("U1", "9") in next(n.nodes for n in d.nets if n.net_name == "GND")
    assert not d.validate_integrity()


def test_white_led_remap_and_size():
    d = breathing_light("led").to_design()
    c = d.get_component("D1")
    d.components = [c]
    c.package = "LED-0805"
    c.name = "white LED"
    c.pins = [PinDef(number="1", name="A", net="5V"), PinDef(number="2", name="K", net="SINK")]
    netlist(d)
    assert "0805 白光" in search_terms(c)[0]
    wrong = symbol("Red LED", "LED0805", [("1", "K"), ("2", "A")])
    small = symbol("White LED", "LED0402", [("1", "K"), ("2", "A")])
    assert select_candidate(c, [wrong, small], "project", "project-library") is None
    row = symbol("White LED", "LED0805", [("1", "-"), ("2", "+")])
    hit = select_candidate(c, [row], "project", "project-library")
    assert hit.pin_remap == {"1": "2", "2": "1"}
    apply_pin_remaps(d, {"D1": hit})
    assert c.polarity == "pin1_cathode" and {p.number: p.net for p in c.pins} == {
        "2": "5V",
        "1": "SINK",
    }
    assert not d.validate_integrity()


def test_compact_clearance_fallback():
    d = breathing_light("spacing").to_design()
    d.components = [d.get_component(r) for r in ("R1", "R2")]
    d.power_rails = []
    d.nets = []
    for c in d.components:
        c.pins = []
        c.width_mm = c.footprint_depth_mm = 2
    room = PhysicsEnclosurePlacer.solve(d)
    assert room.feasible and room.solver_stats["effective_clearance_mm"] >= 1.5
    d.board.width_mm = 7.3
    d.board.height_mm = 4.2
    tight = PhysicsEnclosurePlacer.solve(d, enclosure=EnclosureProfile(fixed_cavity=True))
    assert tight.feasible and 0.25 <= tight.solver_stats["effective_clearance_mm"] < 1.5


@pytest.fixture
def offline_board(tmp_path):
    d = breathing_light("Offline").to_design()
    # A common signal must cross layers between offset footprints.
    d.components = [d.get_component(r) for r in ("R1", "R2", "R3")]
    for c, x, y, layer in zip(d.components, (6, 15, 24), (7, 19, 11), ("top", "top", "bottom")):
        c.pcb_pos.x, c.pcb_pos.y, c.layer = x, y, layer
        c.pins[0].net = "SIG"
        c.pins[1].net = "GND"
    netlist(d)
    d.power_rails = []
    d.metadata["routing"] = asdict(route_board(d, offline_routing_pads(d), ground_plane=False))
    return d, Eprj3IO.write(d, tmp_path)


def test_offline_copper_and_preview(offline_board, tmp_path):
    d, root = offline_board
    b = parse_document_blocks(next(root.rglob("*.epcb2")).read_text("utf8"))[-1]
    lines = list(b.active("LINE"))
    vias = list(b.active("VIA"))
    r = d.metadata["routing"]
    assert (
        len(lines) == len(r["tracks"]) > 0
        and len(vias) == len(r["vias"]) > 0
        and not r["unrouted_pairs"]
    )
    assert any(
        abs(t["endX"] - t["startX"]) > 0.01
        and abs(t["endX"] - t["startX"]) == pytest.approx(abs(t["endY"] - t["startY"]))
        for _, t in lines
    )
    svg = render_pcb_svg(d, tmp_path / "board.svg").read_text("utf8")
    assert 'data-track="SIG"' in svg and 'data-via="SIG"' in svg


@pytest.mark.skipif(
    discover_lceda_executable() is None, reason="Requires official format validator"
)
def test_offline_copper_validates(offline_board):
    _, root = offline_board
    for _, report in LcedaCliBridge(dry_run=False).validate_project_official(root):
        summary = report.parsed_json["value"]["summary"]
        assert report.ok and summary["error"] == summary["warning"] == 0


def test_e7_e8_trigger_one_architect_revision(tmp_path, monkeypatch):
    good = breathing_light("repair")
    broken = good.to_design()
    broken.get_component("U1").pins[0].net = "TEMP"
    indicator = broken.get_component("D2")
    indicator.pins[0].net, indicator.pins[1].net = indicator.pins[1].net, indicator.pins[0].net
    led = broken.get_component("D1")
    led.pins[0].net, led.pins[1].net = "VIN", "LED_K"
    r = broken.get_component("R7")
    r.pins[0].net, r.pins[1].net = "VIN", "LED_K"
    netlist(broken)
    findings = run_electrical_audit(broken)
    assert sum(f.code.startswith("E8") for f in findings) == 2
    assert any(f.code.startswith("E7") and "TEMP" in f.repair_hint for f in findings)
    calls = []

    def respond(request):
        calls.append(request.content.decode())
        plan = good.model_dump(mode="json")
        if len(calls) == 1:
            plan["components"] = broken.model_dump(mode="json")["components"]
            plan.pop("nets")
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(plan)}}]})

    cfg = resolve_provider("openai", model="test")
    monkeypatch.setenv(cfg.api_key_env, "test-only")
    flow = HardwareWorkflowOrchestrator(
        UnifiedLLMClient(cfg, httpx.MockTransport(respond)), native_lcsc_build=False
    )
    result = flow.run_wish(DesignBrief(wish_text="555"), tmp_path)
    assert result.ok and result.repair_rounds == 1 and len(calls) == 2
    assert all(
        code in calls[1] for code in ["E7_DANGLING_SINGLE_PIN_NET", "E8_LED_LOOP_OR_POLARITY"]
    )
