import json
from dataclasses import asdict
from itertools import combinations
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.eda import native_builder
from eda_persona_layout.eda.eprj3 import EXT
from eda_persona_layout.eda.lcsc_resolver import select_candidate
from eda_persona_layout.eda.svg_preview import render_pcb_svg
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.persona.profile import get_builtin_profile
from eda_persona_layout.persona.schematic_restyler import SchematicRestyler, _place
from eda_persona_layout.placement.autorouter import Pad, route_board
from eda_persona_layout.placement.extractor import ConstraintExtractor


@pytest.mark.parametrize(
    ("ref", "code", "title", "footprint"),
    [
        ("J1", "C165665", "470uF aluminium capacitor", "CAP-SMD"),
        ("U2", "C8471", "Terminal block 5.08mm", "CONN-TH"),
        ("U2", "C12345", "TLC555", "DIP-8"),
        ("R3", "C12345", "10k capacitor", "C0603"),
        ("R3", "C12345", "10k capacitor", "0603"),
    ],
)
def test_exact_part_requires_compatible_identity(ref, code, title, footprint):
    c = breathing_light("strict").get_component(ref)
    c.lcsc_part = code
    row = {
        "uuid": "device",
        "displayTitle": title,
        "attributes": {"Supplier Part": code, "Value": c.value},
        "symbol": {"uuid": "symbol"},
        "footprint": {"uuid": "fp", "title": footprint},
        "pins": [{"pinNumber": p.number, "pinName": p.name} for p in c.pins],
    }
    assert select_candidate(c, [row], "lib", "getByLcscIds", exact=True) is None


def test_native_usb_contact_row_faces_the_board_interior():
    d = breathing_light("connector").to_design()
    d.metadata["lcsc_resolution"] = {"J1": {"lcsc_id": "C456012"}}
    usb = d.get_component("J1")
    usb.edge_preference = "left"
    for index, pin in enumerate(usb.pins):
        pin.offset.x, pin.offset.y = index - 2.5, 3
    edge = next(e for e in ConstraintExtractor.extract(d).edge_constraints if e.designator == "J1")
    assert edge.expected_rotation == 270


def test_partial_manufacturing_export_preserves_verified_files(tmp_path, monkeypatch):
    project = tmp_path / "Demo"
    project.mkdir()
    index = project / "Demo.eprj3"
    resolution = {"R1": {"lcsc_id": "C25804"}}
    index.write_text(
        json.dumps(
            {
                "metadata": {
                    EXT: {"metadata": {"lcsc_resolution": resolution}},
                    "nativeParts": {"R1": {}},
                }
            }
        )
    )

    def manufacture(script, payload, timeout):
        folder = Path(payload["dir"])
        (folder / "bom.csv").write_text("Designator\tSupplier Part\nR1\tC25804\n", "utf-16")
        (folder / "pnp.csv").write_text("Designator,X,Y\nR1,10,20\n")
        # A corrupt archive and an unavailable 3D service fail independently.
        (folder / "gerber.zip").write_bytes(b"damaged")
        return {"scope": "assembly", "errors": {"board.step": "model unavailable"}}

    bridge = MagicMock()
    bridge.headless.return_value.__enter__.return_value.invoke.side_effect = manufacture
    monkeypatch.setattr(native_builder, "LcedaCliBridge", lambda *args, **kwargs: bridge)
    monkeypatch.setattr(native_builder, "_activate", lambda *args: None)
    folder = native_builder.export_mfg(index, "editor")
    manifest = json.loads((folder / "export.json").read_bytes())
    assert set(manifest["files"]) == {"bom.csv", "pnp.csv"}
    assert set(manifest["errors"]) == {"gerber.zip", "board.step"}
    assert manifest["step_scope"] is None and not (folder / "gerber.zip").exists()


def test_general_split_and_compact_real_geometry():
    d = breathing_light("sheet").to_design()
    for c in d.components:
        c.module = "general"
    profile = get_builtin_profile("teaching_standard")
    styled = SchematicRestyler.apply(d, profile)
    assert 3 <= len(styled.module_boxes) <= 6
    assert styled.equivalence.is_equivalent and not styled.title_block_intrusions
    # Wide pitch fails at the first tier even with mixed shape packing.
    profile.component_pitch_x_mm = 100
    profile.component_pitch_y_mm = 100
    geometry = styled.design.metadata["sch_pin_layout"]
    boxes = _place(styled.design, profile, geometry, {c.designator: (10, 5) for c in d.components})
    assert styled.design.metadata["schematic_spacing_factor"] < 1
    assert all(b.max_x < 465 * 0.254 or b.min_y > 190 * 0.254 for b in boxes.values())
    assert not any(a.intersects(b) for a, b in combinations(boxes.values(), 2))


def test_two_layer_routing_and_preview(tmp_path):
    d = breathing_light("routing").to_design()
    d.components = []
    d.board.width_mm = d.board.height_mm = 20
    pads = [
        Pad("J1", "1", "A", (2, 9), 1, 1, (1,)),
        Pad("J2", "1", "A", (17, 9), 1, 1, (2,)),
        Pad("J3", "1", "B", (9, 2), 1, 1, (1,)),
        Pad("J4", "1", "B", (9, 17), 1, 1, (1,)),
        Pad("J5", "1", "GND", (9, 9), 3, 3, (1, 2)),
    ]
    result = route_board(d, pads, 0.5)
    assert result == route_board(d, pads, 0.5)
    assert result.routed_nets == ["A", "B"] and not result.unrouted_pairs
    assert result.via_count > 0 and result.total_track_length_mm >= 30
    # Corners must be chamfered into true 45-degree bevels rather than pure 90-degree bends.
    diagonals = [
        t
        for t in result.tracks
        if abs(t.end[0] - t.start[0]) > 0.1
        and abs(t.end[1] - t.start[1]) > 0.1
        and abs(abs(t.end[0] - t.start[0]) - abs(t.end[1] - t.start[1])) < 1e-6
    ]
    assert diagonals

    def overlaps(a, b):
        return all(
            max(min(a.start[i], a.end[i]), min(b.start[i], b.end[i]))
            <= min(max(a.start[i], a.end[i]), max(b.start[i], b.end[i])) + (a.width + b.width) / 2
            for i in (0, 1)
        )

    for a, b in combinations(result.tracks, 2):
        if a.layer == b.layer and a.net != b.net:
            assert not overlaps(a, b)
    for track in result.tracks:
        assert any(
            max(track.start[i], track.end[i]) < 7.5 - track.width / 2
            or min(track.start[i], track.end[i]) > 10.5 + track.width / 2
            for i in (0, 1)
        )
    d.nets = []
    d.metadata["routing"] = asdict(result)
    svg = render_pcb_svg(d, tmp_path / "pcb.svg").read_text("utf8")
    assert 'data-track="A"' in svg and 'data-via="A"' in svg


@pytest.mark.parametrize("repair_succeeds", [True, False])
def test_online_electrical_revision_is_bounded(tmp_path, monkeypatch, repair_succeeds):
    plan = breathing_light("repair").model_dump(mode="json")
    broken = json.loads(json.dumps(plan))
    # Two timing resistors share a rail that has no connected source.
    broken["power_rails"].append({"net_name": "VBAT", "nominal_v": 3.7, "source_designator": "J2"})
    for c in broken["components"]:
        if c["designator"] == "R5":
            c["pins"][0]["net"] = "VBAT"
    broken.pop("nets")
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        body = plan if repair_succeeds and len(calls) > 1 else broken
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(body)}}]})

    cfg = resolve_provider("openai", model="test")
    monkeypatch.setenv(cfg.api_key_env, "test-only-credential")
    workflow = HardwareWorkflowOrchestrator(
        UnifiedLLMClient(cfg, httpx.MockTransport(respond)), native_lcsc_build=False
    )
    events = []
    result = workflow.run_wish(DesignBrief(wish_text="555"), tmp_path, on_event=events.append)
    assert len(calls) == 2 and result.repair_rounds == 1
    assert "E0_UNDRIVEN_RAIL" in str(calls[1]) and "VBAT" in str(calls[1]) and "R5" in str(calls[1])
    assert any(e["type"] == "repair_start" for e in events)
    assert result.ok == repair_succeeds
