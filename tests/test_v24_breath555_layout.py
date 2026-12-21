from itertools import combinations
from math import atan2, cos, degrees, hypot, radians, sin
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from typer.testing import CliRunner

from eda_persona_layout import cli
from eda_persona_layout.agents import orchestrator
from eda_persona_layout.agents.orchestrator import _build_client
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.core.units import mm_to_sch_unit, oriented_offset
from eda_persona_layout.eda import cli_bridge, native_builder
from eda_persona_layout.eda.cli_bridge import ClientUnavailable, CliExecResult, LcedaCliBridge
from eda_persona_layout.eda.eprj3 import EXT, Eprj3IO, parse_document_blocks
from eda_persona_layout.eda.lcsc_resolver import _suggested_lcsc_id, select_candidate
from eda_persona_layout.eda.library_synth import offline_routing_pads
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.persona.profile import get_builtin_profile
from eda_persona_layout.persona.schematic_restyler import _touch, verify_pin_connections
from eda_persona_layout.placement.autorouter import Pad, route_board
from eda_persona_layout.placement.breath555 import RING_LEDS, RING_RESISTORS
from eda_persona_layout.placement.extractor import ConstraintExtractor
from eda_persona_layout.placement.metrics import evaluate_layout
from eda_persona_layout.placement.solver import PhysicsEnclosurePlacer


def test_compact_native_sheet_keeps_wire_tips_on_grid():
    profile = get_builtin_profile("modular_netlabel")
    assert native_builder._native_stub_units(profile, 1) == 20
    assert native_builder._native_stub_units(profile, 0.6) == 10


def test_switch_drills_use_the_project_footprint_after_catalogue_import():
    switch = breathing_light(None).get_component("S1")
    switch.pcb_rotation = 180
    assert "footprintUuid:fp.uuid" in native_builder._script("import_pcb")
    drills = native_builder._drill_obstacles(
        switch,
        {"x": 1000, "y": 500},
        {"footprintUuid": "project-id"},
        {"catalogue-id": [], "project-id": [["CIRCLE", 59, -22, 18], ["CIRCLE", -59, -22, 18]]},
    )
    a, b = drills
    assert a.center == pytest.approx((941 * 0.0254, 522 * 0.0254))
    assert b.center == pytest.approx((1059 * 0.0254, 522 * 0.0254))
    assert a.drill_diameter == pytest.approx(36 * 0.0254)
    assert all(p.layers == (1, 2) and p.net is None and p.width >= 36 * 0.0254 for p in (a, b))


def test_reference_parts_have_compatible_lookup_when_keyword_search_fails():
    plan = breathing_light(None, ring=True)
    for ref in ("D1", "D2", "D9"):
        assert _suggested_lcsc_id(plan.get_component(ref)) == "C84256"
    cap = plan.get_component("C3")
    assert _suggested_lcsc_id(cap) == "C46550398"
    cap.lcsc_part = "C46550398"
    row = {
        "uuid": "device",
        "symbol": {"uuid": "symbol"},
        "footprint": {"uuid": "fp", "title": "CAP-SMD_L4.3-W4.3"},
        "pins": [{"pinNumber": n} for n in ("1", "2")],
        "attributes": {
            "Supplier Part": cap.lcsc_part,
            "Capacitance": "22uF",
            "Voltage Rating": "16V",
        },
    }
    assert select_candidate(cap, [row], "library", "getByLcscIds", exact=True)
    row["attributes"]["Voltage Rating"] = "6.3V"
    assert not select_candidate(cap, [row], "library", "getByLcscIds", exact=True)
    cap.package = "0805"
    assert _suggested_lcsc_id(cap) != "C46550398"


def test_oblique_footprint_keeps_angle_and_mirrors_before_rotating():
    component = breathing_light(None).components[0]
    component.pcb_rotation = -22.5
    assert component.pcb_rotation == 337.5
    c, s = cos(radians(22.5)), sin(radians(22.5))
    box = component.pcb_bbox()
    assert box.width == pytest.approx(component.width_mm * c + component.footprint_depth_mm * s)
    assert box.height == pytest.approx(component.width_mm * s + component.footprint_depth_mm * c)
    assert oriented_offset(2, 1, 22.5, "bottom") == pytest.approx((-2 * c - s, c - 2 * s))
    component.sch_rotation = 22.5
    assert component.sch_rotation == 0


def test_native_ring_allows_for_full_footprints_and_reversed_led_pads():
    design = breathing_light(None, ring=True).to_design()
    design.components = [c for c in design.components if c.role != "mounting_hole"]
    design.metadata.update(
        reference_layout="breath555_ring", lcsc_resolution={"D1": {}}, include_enclosure=False
    )
    sizes = {
        "J1": (9.74, 7.48),
        "J2": (6.16, 8.01),
        "U1": (6, 7.09),
        "U2": (5.25, 7.38),
        "S1": (8.4, 6.12),
        "C3": (6.2, 4.55),
        "Q1": (3.16, 3.2),
        "R": (2.92, 1.47),
        "C": (4.08, 1.96),
        "D": (4.33, 2.16),
    }
    for c in design.components:
        c.width_mm, c.footprint_depth_mm = sizes[
            c.designator if c.designator in sizes else c.designator[0]
        ]
        if c.designator in RING_LEDS:
            c.pins[0].offset.x, c.pins[1].offset.x = 1.16, -1.04
        elif c.designator in RING_RESISTORS:
            c.pins[0].offset.x, c.pins[1].offset.x = -0.75, 0.75
        elif c.designator == "J1":
            for pin in c.pins:
                pin.offset.y = 3
        elif c.designator == "U2":
            for pin in c.pins:
                if pin.number in ("4", "8"):
                    pin.offset.y = -2.7 if pin.number == "4" else 2.7

    result = PhysicsEnclosurePlacer.solve(design)
    assert result.feasible, result.infeasibility_reasons
    assert not result.design.find_pcb_overlaps(0.8)
    assert (
        next(g for g in result.constraints.micro_clusters if g.anchor_designator == "U2").anchor_pin
        == "8"
    )
    for led, res in zip(RING_LEDS, RING_RESISTORS, strict=True):
        d, r = result.design.get_component(led), result.design.get_component(res)
        assert (d.pcb_rotation - r.pcb_rotation) % 360 == pytest.approx(180)
    design.dfm.min_component_clearance_mm = 3
    assert not PhysicsEnclosurePlacer.solve(design).feasible


def test_spoke_detours_around_a_drill():
    design = breathing_light(None, ring=True).to_design()
    design.metadata["reference_layout"] = "breath555_ring"
    pads = [
        Pad("R8", "2", "LED_A1", (20, 10), 1, 1, (1,)),
        Pad("D1", "2", "LED_A1", (28, 14), 1, 1, (1,)),
    ]
    assert len(route_board(design, pads, ground_plane=False).tracks) == 1
    pads.append(Pad("S1", "", None, (24, 12), 2, 2, (1, 2), drill_diameter=1.6))
    route = route_board(design, pads, ground_plane=False)
    assert not route.unrouted_pairs and len(route.tracks) > 1
    for track in route.tracks:
        # Closest point on this track to the hole, including diagonal chamfers.
        x, y = track.start
        dx, dy = track.end[0] - x, track.end[1] - y
        t = min(1, max(0, ((24 - x) * dx + (12 - y) * dy) / (dx**2 + dy**2)))
        assert hypot(x + dx * t - 24, y + dy * t - 12) >= 1 + track.width / 2


def test_locked_timer_keeps_both_rings_concentric():
    design = breathing_light(None, ring=True).to_design()
    design.components = [c for c in design.components if c.role != "mounting_hole"]
    design.metadata.update(reference_layout="breath555_ring", include_enclosure=False)
    result = PhysicsEnclosurePlacer.solve(design, locked_poses={"U2": {"x": 49, "y": 18}})
    assert result.feasible, result.infeasibility_reasons
    for led, res in zip(RING_LEDS, RING_RESISTORS, strict=True):
        d, r = result.design.get_component(led), result.design.get_component(res)
        assert d.pcb_rotation == r.pcb_rotation
        for part, radius in ((d, 15.5), (r, 11.5)):
            a = radians(part.pcb_rotation)
            assert part.pcb_pos.x == pytest.approx(49 + radius * cos(a))
            assert part.pcb_pos.y == pytest.approx(18 + radius * sin(a))


def test_ring_round_trip_and_drawing(tmp_path):
    out = tmp_path / "ring"
    result = CliRunner().invoke(
        cli.app, ["wish", "555 八灯环呼吸灯", "--bare-board", "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    root = out / "BREATH-555"
    design = Eprj3IO.read(root)
    assert (len(design.components), len(design.nets)) == (35, 22)
    assert not design.metadata["include_enclosure"]
    assert not design.find_pcb_overlaps()
    assert not verify_pin_connections(design)
    assert not design.metadata["routing"]["unrouted_pairs"]
    Eprj3IO.verify_offline_routing(design)
    boxes = design.metadata["module_boxes"]
    assert len(boxes) == 6
    assert all(mm_to_sch_unit(b["min_y"]) > 190 for b in boxes.values())
    for w in design.wires:
        assert w.start.x == w.end.x or w.start.y == w.end.y
        assert all(mm_to_sch_unit(v) % 10 == 0 for p in (w.start, w.end) for v in (p.x, p.y))
    for a, b in combinations(design.wires, 2):
        if a.net_name != b.net_name:
            assert not _touch(*[(p.x, p.y) for p in (a.start, a.end, b.start, b.end)])

    assert design.get_component("J1").pcb_bbox().min_x == pytest.approx(0)
    center = design.get_component("U2").pcb_pos
    nets = {net.net_name: set(net.nodes) for net in design.nets}
    pads = {(p.ref, p.number): p for p in offline_routing_pads(design)}
    silk = {s["ref"]: s for s in design.metadata["silkscreen"] if s["kind"] == "designator"}
    angles = []
    for i, ref in enumerate(("D1", "D3", "D4", "D5", "D6", "D7", "D8", "D9")):
        series = f"R{i + 8}"
        assert nets[f"LED_A{i + 1}"] == {(series, "2"), (ref, "2")}
        assert (series, "1") in nets["VIN"] and (ref, "1") in nets["LEDK"]
        for name, radius in ((ref, 15.5), (series, 11.5)):
            p = design.get_component(name).pcb_pos
            x, y = p.x - center.x, p.y - center.y
            assert hypot(x, y) == pytest.approx(radius)
            angles.append(degrees(atan2(x, y)) % 360)
            angle = (90 - angles[-1]) % 360
            assert design.get_component(name).pcb_rotation == pytest.approx(angle)
            assert silk[name]["angle"] == pytest.approx((angle + 90) % 180 - 90)
            for number in ("1", "2"):
                px, py = pads[name, number].center
                assert (px - center.x) * y == pytest.approx((py - center.y) * x)
        # Anode and series output face one another on the same spoke.
        branch = [t for t in design.metadata["routing"]["tracks"] if t["net"] == f"LED_A{i + 1}"]
        assert len(branch) == 1 and branch[0]["layer"] == 1
        assert branch[0]["start"] == pytest.approx(pads[series, "2"].center)
        assert branch[0]["end"] == pytest.approx(pads[ref, "2"].center)
        assert angles[-2:] == pytest.approx([((i - 0.5) * 45) % 360] * 2)
    rules = ConstraintExtractor.extract(design, include_enclosure=False)
    assert evaluate_layout(design, rules).feasible
    # The client independently rounds both X and Y to 0.0001 mil on save.
    design.get_component("D1").pcb_pos.x += 0.000002
    design.get_component("D1").pcb_pos.y += 0.000002
    assert evaluate_layout(design, rules).feasible
    design.get_component("D1").pcb_pos.y -= 0.15
    assert not evaluate_layout(design, rules).feasible

    # Attributes in the electrical netlist must be consistent with the schematic.
    pcb = parse_document_blocks(next(root.rglob("*.epcb2")).read_text("utf8"))[-1]
    saved = native_builder._saved_copper(pcb)
    routed = design.metadata["routing"]
    for key in ("tracks", "vias"):
        assert len(saved[key]) == len(routed[key]) > 0
    led = next(t for t in saved["tracks"] if t["net"] == "LED_A1")
    assert led["layer"] == 1
    assert led["start"] == pytest.approx(pads["R8", "2"].center)
    assert led["end"] == pytest.approx(pads["D1", "2"].center)
    assert saved["vias"][0]["center"] == pytest.approx(routed["vias"][0]["center"])
    assert saved["vias"][0]["drill"] == pytest.approx(routed["vias"][0]["drill"])
    outline = next(b["path"] for _, b in pcb.active("POLY") if b["layerId"] == 11)
    assert outline[6] * 0.0254 == pytest.approx(1.0)
    for _, body in pcb.active("COMPONENT"):
        attrs = body["attrs"]
        assert EXT not in attrs and EXT in body["metadata"]
        assert attrs.get("Value") != ""
        assert attrs["Channel ID"] == "$1I" + attrs["Unique ID"].removeprefix("gge")
    assert {b["text"] for _, b in pcb.active("STRING")} == {
        "BREATH-555",
        "USB-C 5V",
        "BAT 1S",
        "CHG",
        "POWER",
    }
    preview = (out / "pcb_preview.svg").read_text("utf8")
    assert preview.count("data-pad=") == 86
    assert preview.count('data-silk="designator"') == 35
    svg = ET.fromstring(preview)
    for selector in ('rect[@data-pad="D1.1"]', 'text[@data-ref="R8"]'):
        assert "rotate(" in svg.find(f".//{{*}}{selector}").attrib["transform"]
    assert "06   LED 驱动与八灯阵列" in (out / "sch_preview.svg").read_text("utf8")


def test_single_led_preserves_original_nets_and_mounts(tmp_path):
    out = tmp_path / "single"
    result = CliRunner().invoke(cli.app, ["wish", "555 呼吸灯", "--out", str(out)])
    assert result.exit_code == 0, result.output
    design = Eprj3IO.read(out / "555-Breathing-Light")
    original = breathing_light(None)
    assert {n.net_name: set(n.nodes) for n in design.nets} == {
        n.net_name: set(n.nodes) for n in original.nets
    }
    assert len(design.components) == 24
    assert sum(c.role == "mounting_hole" for c in design.components) == 4
    assert len(design.metadata["module_boxes"]) == 7
    assert not design.metadata["routing"]["unrouted_pairs"]
    assert not verify_pin_connections(design)


@pytest.mark.parametrize("main_mode", [None, "OFFLINE", "HALF_OFFLINE"])
def test_client_selection_respects_manual_choice(monkeypatch, main_mode):
    monkeypatch.delenv("LCEDA_PRO_PATH", raising=False)
    monkeypatch.setattr(cli_bridge, "discover_lceda_executable", lambda edition: "easyeda-pro")

    def mode(self):
        if self.edition == "international":
            return "HALF_OFFLINE"
        if not main_mode:
            raise ValueError("unavailable")
        return main_mode

    monkeypatch.setattr(LcedaCliBridge, "run_mode", mode)
    messages = []
    bridge, actual = _build_client("lceda-pro", True, messages.append)
    assert actual == "HALF_OFFLINE"
    assert bridge.edition == ("mainland" if main_mode == "HALF_OFFLINE" else "international")
    if main_mode is None:
        with pytest.raises(ValueError, match="unavailable"):
            _build_client("lceda-pro", False, messages.append)
    else:
        assert _build_client("lceda-pro", False, messages.append)[1] == main_mode


def test_headless_failure_retries_in_fresh_international_project(tmp_path, monkeypatch):
    monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY", raising=False)
    monkeypatch.delenv("LCEDA_PRO_PATH", raising=False)
    monkeypatch.setattr(orchestrator, "discover_lceda_executable", lambda: "lceda-pro")
    monkeypatch.setattr(cli_bridge, "discover_lceda_executable", lambda edition: "easyeda-pro")
    monkeypatch.setattr(LcedaCliBridge, "run_mode", lambda self: "HALF_OFFLINE")
    attempts = []

    def build(self, design, parent, *args, evidence, **kwargs):
        attempts.append((self.bridge.edition, parent))
        if self.bridge.edition == "mainland":
            (parent / "partial").touch()
            raise ClientUnavailable("open failed")
        assert not list(parent.iterdir())
        evidence["erc"] = []
        return Eprj3IO.write(design, parent), PhysicsEnclosurePlacer.solve(design)

    monkeypatch.setattr(orchestrator.NativeLcedaBuilder, "build", build)
    flow = orchestrator.HardwareWorkflowOrchestrator(UnifiedLLMClient(resolve_provider("mock")))
    result = flow.run_wish(DesignBrief(wish_text="555", include_enclosure=False), tmp_path)
    assert result.ok and result.delivery["edition"] == "international"
    assert [e for e, _ in attempts] == ["mainland", "international"]
    assert attempts[0][1] != attempts[1][1]
    assert not list(tmp_path.rglob("partial"))


def test_official_validation_does_not_mask_bad_data(tmp_path, monkeypatch):
    monkeypatch.delenv("LCEDA_PRO_PATH", raising=False)

    def lookup(edition="auto"):
        return "easyeda-pro" if edition == "international" else "lceda-pro"

    monkeypatch.setattr(cli_bridge, "discover_lceda_executable", lookup)
    monkeypatch.setattr(cli, "discover_lceda_executable", lookup)
    calls = []
    broken = True

    def run(self, cmd):
        calls.append((self.edition, Path(cmd[-1]).suffix))
        if self.edition == "mainland" and broken:
            return CliExecResult(False, cmd, 127, "", "unavailable", False)
        bad = self.edition == "mainland"
        data = {"ok": not bad, "value": {"summary": {"error": int(bad)}}}
        return CliExecResult(not bad, cmd, int(bad), "", "", False, data)

    monkeypatch.setattr(LcedaCliBridge, "run_command", run)
    for filename in ("p.esch2", "p.epcb2"):
        (tmp_path / filename).touch()
    reports = LcedaCliBridge(dry_run=False).validate_project_official(tmp_path)
    assert all(r.ok for _, r in reports)
    assert [edition for edition, _ in calls] == ["mainland", "international", "international"]
    calls.clear()
    broken = False
    reports = LcedaCliBridge(dry_run=False).validate_project_official(tmp_path)
    assert not any(r.ok for _, r in reports)
    assert [edition for edition, _ in calls] == ["mainland", "mainland"]
    calls.clear()
    result = CliRunner().invoke(cli.app, ["format-check", str(tmp_path), "--edition", "both"])
    assert result.exit_code == 1
    assert set(calls) == {
        (name, ext) for name in ("mainland", "international") for ext in (".esch2", ".epcb2")
    }
