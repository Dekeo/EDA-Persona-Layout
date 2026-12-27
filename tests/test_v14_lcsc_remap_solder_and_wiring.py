import json
from dataclasses import asdict

import httpx
import pytest
from typer.testing import CliRunner

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import breathing_light, stm32_fixture
from eda_persona_layout.cli import app
from eda_persona_layout.core.models import CircuitDesign, NetConnection, PinDef
from eda_persona_layout.core.units import mm_to_pcb_mil, pcb_mil_to_mm
from eda_persona_layout.critic.electrical_audit import run_electrical_audit
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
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
    # A candidate's exposed pad does not supply the missing circuit instruction.
    assert select_candidate(c, [row], "project", "project-library") is None
    assert all(p.number != "9" for p in c.pins)
    c.pins.append(PinDef(number="9", name="EP", net="GND"))
    netlist(d)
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
    source = breathing_light("spacing").to_design()
    bodies = [source.get_component(r).model_copy(deep=True) for r in ("R1", "R2")]
    for c in bodies:
        c.pins = []
        c.width_mm = c.footprint_depth_mm = 2
    d = CircuitDesign(
        project_name=source.project_name,
        board=source.board.model_copy(deep=True),
        dfm=source.dfm,
        components=bodies,
        nets=[],
    )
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


@pytest.mark.parametrize("variant", ["old", "new"])
def test_fine_pitch_fanout_connects_both_firmware_revisions(variant):
    design = PhysicsEnclosurePlacer.solve(stm32_fixture(variant).to_design()).design
    pads = offline_routing_pads(design)
    route = route_board(design, pads, ground_plane=False)
    assert not route.unrouted_pairs
    assert set(route.routed_nets) == {p.net for p in pads if p.net}
    # Check emitted copper at the actual pin locations, including PA5/PA6.
    for pad in pads:
        if pad.net:
            assert any(
                track.net == pad.net
                and track.layer in pad.layers
                and abs(x - pad.center[0]) <= pad.width / 2
                and abs(y - pad.center[1]) <= pad.height / 2
                for track in route.tracks
                for x, y in (track.start, track.end)
            ), pad


@pytest.mark.parametrize(
    "rotation,layer", [(0, "top"), (90, "top"), (180, "bottom"), (270, "bottom")]
)
@pytest.mark.parametrize("package", ["USB-C-6P", "THT-HEADER"])
def test_connector_copper_stays_in_board_at_all_edges(tmp_path, rotation, layer, package):
    design = breathing_light("Inset").to_design()
    design.dfm.min_copper_to_edge_mm = 0.3
    design.board.origin.x, design.board.origin.y = -8, 3
    connector = design.get_component("J1")
    connector.pcb_rotation, connector.layer, connector.package = rotation, layer, package
    board = design.board.bbox()
    bbox = connector.pcb_bbox()
    connector.pcb_pos.x += board.min_x - bbox.min_x
    connector.pcb_pos.y += board.max_y - bbox.max_y
    edge = design.dfm.min_copper_to_edge_mm
    pads = [p for p in offline_routing_pads(design) if p.ref == "J1"]
    assert len(pads) == 6
    for pad in pads:
        x, y = pad.center
        assert board.min_x + edge - 1e-8 <= x - pad.width / 2
        assert y + pad.height / 2 <= board.max_y - edge + 1e-8
    project = Eprj3IO.write(design, tmp_path)
    blocks = parse_document_blocks(next(project.rglob("*.epcb2")).read_text("utf8"))
    attrs = [b["attrs"] for _, b in blocks[-1].active("COMPONENT")]
    footprint = next(a["Footprint"] for a in attrs if a["Designator"] == "J1")
    stored = next(b for b in blocks if b.uuid == footprint)
    for _, pad in stored.active("PAD"):
        half_w = pcb_mil_to_mm(abs(pad["centerX"]) + pad["defaultPad"]["width"] / 2)
        half_h = pcb_mil_to_mm(abs(pad["centerY"]) + pad["defaultPad"]["height"] / 2)
        assert half_w <= connector.width_mm / 2 - edge + 1e-8
        assert half_h <= connector.footprint_depth_mm / 2 - edge + 1e-8


def test_reroute_updates_synthesized_inset_and_keeps_old_library(offline_board, tmp_path):
    design, _ = offline_board
    connector = design.get_component("R1")
    connector.role = "connector"
    connector.width_mm = 4
    connector.footprint_depth_mm = 2

    def routed_copy(board, folder):
        board.metadata["routing"] = asdict(
            route_board(board, offline_routing_pads(board), ground_plane=False)
        )
        return Eprj3IO.read(Eprj3IO.write(board, tmp_path / folder))

    def footprint(board):
        parts = board._eprj3_source.main("PCB").active("COMPONENT")
        return next(b["attrs"]["Footprint"] for _, b in parts if b["attrs"]["Designator"] == "R1")

    first = routed_copy(design, "initial")
    original = first._eprj3_source.docs["PCB"][:-1]
    first.dfm.min_copper_to_edge_mm = 0.45
    second = routed_copy(first, "inset")
    assert footprint(first) != footprint(second)
    blocks = second._eprj3_source.docs["PCB"]
    assert serialize_document_blocks(blocks[: len(original)]) == serialize_document_blocks(original)
    new_pads = next(b for b in blocks if b.uuid == footprint(second)).active("PAD")
    for _, pad in new_pads:
        outer = pcb_mil_to_mm(abs(pad["centerX"]) + pad["defaultPad"]["width"] / 2)
        assert outer == pytest.approx(2 - 0.45)
    Eprj3IO.verify_offline_routing(second)
    third = routed_copy(second, "again")
    assert footprint(third) == footprint(second)
    assert len(third._eprj3_source.docs["PCB"]) == len(blocks)


def test_revised_copper_matches_new_route_and_preserves_silkscreen(offline_board, tmp_path):
    _, root = offline_board
    path = next(root.rglob("*.epcb2"))
    blocks = parse_document_blocks(path.read_text("utf8"))
    silk = dict(next(blocks[-1].active("LINE"))[1], layerId=3, netName="")
    original = (
        path.read_bytes() + (f'{{"type":"LINE","id":"silk"}}||{json.dumps(silk)}|\n').encode()
    )
    path.write_bytes(original)
    d = Eprj3IO.read(root)
    d.get_component("R3").pcb_pos.x += 4
    route = route_board(d, offline_routing_pads(d), ground_plane=False)
    d.metadata["routing"] = asdict(route)
    revised = Eprj3IO.write(d, tmp_path / "rev2")
    assert path.read_bytes() == original
    pcb = Eprj3IO.read(revised)._eprj3_source.main("PCB")
    lines = dict(pcb.active("LINE"))
    assert lines.pop("silk") == silk
    for body, track in zip(lines.values(), route.tracks, strict=True):
        assert (body["netName"], body["layerId"]) == (track.net, track.layer)
        actual = [body[k] for k in ("startX", "startY", "endX", "endY", "width")]
        assert actual == [mm_to_pcb_mil(x) for x in (*track.start, *track.end, track.width)]
    for (_, body), via in zip(pcb.active("VIA"), route.vias, strict=True):
        assert body["netName"] == via.net
        actual = [body[k] for k in ("centerX", "centerY", "holeDiameter", "viaDiameter")]
        assert actual == [mm_to_pcb_mil(x) for x in (*via.center, via.drill, via.diameter)]

    cleared = Eprj3IO.read(revised)
    cleared.metadata["routing"] = {"tracks": [], "vias": []}
    empty = Eprj3IO.read(Eprj3IO.write(cleared, tmp_path / "rev3"))._eprj3_source.main("PCB")
    assert dict(empty.active("LINE")) == {"silk": silk}
    assert not list(empty.active("VIA"))


def test_place_recomputes_existing_offline_route(offline_board, tmp_path):
    _, root = offline_board
    out = tmp_path / "placed"
    result = CliRunner().invoke(app, ["place", str(root), "--out", str(out)])
    assert result.exit_code == 0, (result.output, result.exception)
    placed = Eprj3IO.read(out / root.name)
    expected = route_board(placed, offline_routing_pads(placed), ground_plane=False)
    assert placed.metadata["routing"] == json.loads(json.dumps(asdict(expected)))
    Eprj3IO.verify_offline_routing(placed, asdict(expected))


@pytest.mark.parametrize("defect", ["stale", "invalid"])
def test_cli_reports_mismatched_route_without_rendering_stale_preview(
    offline_board, tmp_path, defect
):
    _, root = offline_board
    index = next(root.glob("*.eprj3"))
    doc = json.loads(index.read_bytes())
    route = doc["metadata"]["edaPersonaLayout"]["metadata"]["routing"]
    if defect == "stale":
        route["tracks"][0]["start"][0] += 1
    else:
        route["vias"] = None
    index.write_text(json.dumps(doc), encoding="utf8")
    runner = CliRunner()
    checked = runner.invoke(app, ["validate", str(index)])
    assert checked.exit_code == 1 and "FAIL" in checked.output and "布线" in checked.output
    for command in ("preview", "place"):
        out = tmp_path / command
        rejected = runner.invoke(app, [command, str(index), "--out", str(out)])
        assert rejected.exit_code != 0 and "布线" in rejected.output
        assert not out.exists()


@pytest.mark.parametrize(("kind", "field"), [("LINE", "startX"), ("VIA", "locked")])
def test_reroute_does_not_overwrite_edited_copper(offline_board, tmp_path, kind, field):
    _, root = offline_board
    path = next(root.rglob("*.epcb2"))
    blocks = parse_document_blocks(path.read_text("utf8"))
    next(blocks[-1].active(kind))[1][field] = True if field == "locked" else 123.45
    path.write_text(serialize_document_blocks(blocks), "utf8")
    source = path.read_bytes()
    design = Eprj3IO.read(root)
    design.get_component("R2").value = "47k"
    unchanged = Eprj3IO.read(Eprj3IO.write(design, tmp_path / "value"))
    assert list(unchanged._eprj3_source.main("PCB").active(kind)) == list(blocks[-1].active(kind))
    design.metadata["routing"] = {"tracks": [], "vias": []}
    with pytest.raises(ValueError, match="布线"):
        Eprj3IO.write(design, tmp_path / "changed")
    assert path.read_bytes() == source and not (tmp_path / "changed").exists()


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
