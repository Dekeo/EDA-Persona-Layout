import json
import os
from unittest.mock import Mock

import pytest

from eda_persona_layout.agents import orchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks
from eda_persona_layout.eda.lcsc_resolver import (
    ResolvedPart,
    resolve_parts,
    search_terms,
    select_candidate,
)
from eda_persona_layout.eda.native_builder import (
    NativeLcedaBuilder,
    _schematic_input,
    _script,
    export_mfg,
)
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.persona.profile import get_builtin_profile
from eda_persona_layout.persona.schematic_restyler import SchematicRestyler


def design():
    return breathing_light("Case01").to_design()


def test_offline_coordinate_domains(tmp_path):
    styled = SchematicRestyler.apply(design(), get_builtin_profile("modular_netlabel")).design
    root = Eprj3IO.write(styled, tmp_path)
    seen = set()
    for path in [*root.rglob("*.esch2"), *root.rglob("*.epcb2")]:
        for doc in parse_document_blocks(path.read_text(encoding="utf-8")):
            for rec in doc.records:
                body = rec.body
                if body is None:
                    continue
                kind = rec.header["type"]
                if doc.doc_type in {"PCB", "FOOTPRINT"}:
                    assert "yAxisDirection" not in body
                elif doc.doc_type in {"SYMBOL", "SCH_PAGE"} and kind in {
                    "ATTR",
                    "TEXT",
                    "COMPONENT",
                    "LINE",
                    "PIN",
                    "RECT",
                    "CANVAS",
                }:
                    assert body["yAxisDirection"] == "up"
                    if doc.doc_type == "SCH_PAGE":
                        seen.add(kind)
                        assert all(
                            body[k] >= 0 for k in ("y", "startY", "endY") if body.get(k) is not None
                        )
    assert {"ATTR", "TEXT", "COMPONENT", "LINE"} <= seen


def device(code, value="10k", **fields):
    return {
        "uuid": "d" + code,
        "symbol": {"uuid": "s"},
        "footprint": {"uuid": "f", "title": "R0603"},
        "displayTitle": "resistor",
        "pins": [{"pinNumber": n, "pinName": n} for n in ("1", "2")],
        "attributes": {"Supplier Part": code, "Value": value},
        **fields,
    }


def test_resolver_selection_and_search():
    c = design().get_component("R3")
    assert search_terms(c) == ["10k 0603 基础", "10k 0603"]
    c.value = "10kΩ"
    assert search_terms(c)[0] == "10k 0603 基础"
    bad = [
        device("C99999999"),
        device("C1001", footprint=None),
        device("C1002", symbol=None),
        device("C3003", value="100k"),
        device("C4004", footprint={"uuid": "f", "title": "R0402"}),
    ]
    assert select_candidate(c, bad, "library", "10k 0603") is None
    basic = device("C2002")
    basic["attributes"]["JLCPCB Part Class"] = "Basic"
    hit = select_candidate(c, [device("C2001"), basic], "library", "10k 0603")
    assert hit.is_basic and hit.lcsc_id == "C2002"


def test_batch_fallback_dedup_and_exact_lookup():
    d = design()
    d.components = [d.get_component(r) for r in ("R3", "R5", "R6", "H1")]
    d.components[2].lcsc_part = "C1003"
    session = Mock(spec=LcedaCliBridge)
    session.invoke.side_effect = [
        "system",
        [device("C1003", "100k")],
        [],
        [{"wd": "10k 0603", "devices": [device("C1004")]}],
    ]
    hits = resolve_parts(d, session)
    assert hits["R6"].matched_by == "getByLcscIds"
    assert hits["R3"].fallback_used and hits["R5"].lcsc_id == "C1004"
    assert set(d.metadata["lcsc_resolution"]) == {"R3", "R5", "R6"}
    assert d.get_component("R5").lcsc_part == "C1004"
    calls = session.invoke.call_args_list
    assert calls[2].args[1]["terms"] == ["10k 0603 基础"]
    assert calls[3].args[1]["terms"] == ["10k 0603"]


def test_native_schematic_uses_real_pin_geometry():
    d = design()
    d.components = [d.get_component("R3")]
    for net in d.nets:
        net.nodes = [node for node in net.nodes if node[0] == "R3"]
    part = ResolvedPart(
        "R3",
        "C1004",
        "device",
        "library",
        "resistor",
        "R0603",
        "symbol",
        "footprint",
        True,
        "basic",
        False,
    )
    session = Mock(spec=LcedaCliBridge)
    session.invoke.return_value = {
        "symbol": {
            "bbox": {"minX": -12, "maxX": 12, "minY": -4, "maxY": 4},
            "pins": [
                {"pinNumber": "1", "pinName": "1", "side": "left", "x": -12.5, "y": 0.5},
                {"pinNumber": "2", "pinName": "2", "side": "right", "x": 12.5, "y": 0.5},
            ],
        }
    }
    payload = _schematic_input(d, get_builtin_profile("modular_netlabel"), {"R3": part}, session)
    assert payload["parts"][0]["device"] == {"uuid": "device", "libraryUuid": "library"}
    assert payload["parts"][0]["terminals"]["1"] == {"net": "PROG", "dx": -1, "dy": 0}
    assert d.metadata["sch_pin_layout"]["R3"]["1"][:2] == (-3.175, 0.127)
    assert payload["rails"]["GND"] == "Ground"
    assert "getAllPinsByPrimitiveId" in _script("schematic")
    assert "importChanges(undefined, true)" in _script("import_pcb")


def test_headless_closes_owned_session_on_failure(tmp_path, monkeypatch):
    cli = LcedaCliBridge("lceda-pro", dry_run=False)
    run = Mock(
        side_effect=[
            Mock(ok=True, parsed_json={"ok": True, "value": {"sessionId": "owned"}}),
            Mock(ok=True),
        ]
    )
    monkeypatch.setattr(cli, "run_command", run)
    with (
        pytest.raises(ValueError, match="lost connection"),
        cli.headless(tmp_path / "test.eprj3") as session,
    ):
        assert session.session_id == "owned"
        raise ValueError("lost connection")
    assert run.call_args.args[0][1:] == [
        "session",
        "close",
        "--session",
        "owned",
        "--destroy",
        "true",
    ]


@pytest.mark.parametrize("installed", [False, True])
def test_transactional_offline_fallback(tmp_path, monkeypatch, installed):
    monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY", raising=False)
    monkeypatch.setattr(
        orchestrator, "discover_lceda_executable", lambda: "editor" if installed else None
    )
    bridge = Mock()
    bridge.run_mode.return_value = "HALF_OFFLINE"
    bridge.headless.side_effect = ValueError("UNSUPPORTED catalogue")
    monkeypatch.setattr(orchestrator, "LcedaCliBridge", lambda *a, **kw: bridge)
    events = []
    workflow = orchestrator.HardwareWorkflowOrchestrator(UnifiedLLMClient(resolve_provider("mock")))
    result = workflow.run_wish(DesignBrief(wish_text="555"), tmp_path, on_event=events.append)
    assert result.ok and result.delivery["mode"] == "offline"
    assert ("UNSUPPORTED" if installed else "未检测") in result.delivery["fallback_reason"]
    assert result.delivery["fallback_reason"] in result.warnings[0]
    assert result.delivery["track_segments"] > 0
    assert (
        json.loads((tmp_path / "workflow_trace.json").read_bytes())["warnings"] == result.warnings
    )
    assert any(e["type"] == "delivery_progress" for e in events)
    assert len(list(tmp_path.rglob("*.eprj3"))) == 1
    with pytest.raises(ValueError, match="原生"):
        export_mfg(next(tmp_path.rglob("*.eprj3")), executable="editor")


@pytest.mark.skipif(
    discover_lceda_executable() is None or os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1",
    reason="Requires local EDA client and online catalogue",
)
@pytest.mark.live_catalogue
def test_case01_live_native(tmp_path):
    bridge = LcedaCliBridge(dry_run=False)
    if bridge.run_mode() == "OFFLINE":
        pytest.skip("Client is configured for fully offline operation")
    profile = get_builtin_profile("modular_netlabel")
    d = SchematicRestyler.apply(design(), profile).design
    evidence = {}
    project, fit = NativeLcedaBuilder(bridge).build(d, tmp_path, profile, evidence=evidence)
    refs = {c.designator for c in d.components if c.role != "mounting_hole"}
    assert evidence["footprint_count"] == len(refs)
    assert set(evidence["lcsc_resolution"]) == refs
    assert all(p["lcsc_id"].startswith("C") for p in evidence["lcsc_resolution"].values())
    assert evidence["format_errors"] == 0 and isinstance(evidence["erc"], list)
    assert not evidence["erc"]
    assert 4 <= evidence["module_count"] <= 6 and evidence["direct_links"] > 0
    assert evidence["nc_pins"] > 0 and evidence["official_svg"]
    assert evidence["track_segments"] > 0 and evidence["via_count"] > 0
    assert evidence["total_track_length_mm"] > 0 and not evidence["unrouted_pairs"]
    assert evidence["pour_layers"] == [1, 2] and evidence["poured_regions"] >= 2
    assert not evidence["pcb_warnings"] and not evidence["pcb_drc"]
    assert evidence["ratline_count"] == 0
    assert fit.feasible and not fit.metrics.overlap_pairs
    saved = Eprj3IO.read(project)
    assert {c.designator for c in saved.components} == {c.designator for c in d.components}
    assert not saved.find_pcb_overlaps()
    pcb = parse_document_blocks(next(project.rglob("*.epcb2")).read_text("utf8"))[-1]
    assert any(
        line["layerId"] in (1, 2)
        and abs(line["endX"] - line["startX"]) > 0.01
        and abs(line["endX"] - line["startX"]) == pytest.approx(abs(line["endY"] - line["startY"]))
        for _, line in pcb.active("LINE")
    )
    colors = {b["layerType"]: b["activeColor"] for _, b in pcb.active("LAYER")}
    assert [colors[k] for k in ("TOP", "BOTTOM", "TOP_SILK", "OUTLINE")] == [
        "#FF0000",
        "#0055FF",
        "#FFFF00",
        "#FF00FF",
    ]
