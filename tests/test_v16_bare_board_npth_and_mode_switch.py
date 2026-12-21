"""Offline regression checks for client modes and mechanical design intent."""

import json
import re
from pathlib import Path
from unittest.mock import Mock

import pytest
from test_v10_routing_workspace_desktop import serving

from eda_persona_layout.agents import orchestrator
from eda_persona_layout.agents.architect import ArchitectAgent
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.core.models import NetLabel, Point2D, WireSegment
from eda_persona_layout.core.units import mm_to_pcb_mil, pcb_mil_to_mm
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
from eda_persona_layout.llm.provider import LLMResponse, UnifiedLLMClient, resolve_provider
from eda_persona_layout.llm.settings import AppSettings, AppSettingsManager
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.persona.profile import get_builtin_profile
from eda_persona_layout.placement.constraints import EnclosureProfile
from eda_persona_layout.placement.extractor import ConstraintExtractor
from eda_persona_layout.placement.metrics import evaluate_layout
from eda_persona_layout.placement.solver import PhysicsEnclosurePlacer
from eda_persona_layout.web import server


def _replay(count=1):
    raw = breathing_light("Fixture").model_dump(mode="json")
    raw["components"] = [p for p in raw["components"] if p["role"] != "mounting_hole"]
    ground = next(n for n in raw["nets"] if n["net_name"] == "GND")
    for i in range(1, count + 1):
        ref = f"H{i}"
        raw["components"].append(
            {
                "role": "mounting_hole",
                "designator": ref,
                "name": "grounded screw",
                "package": "PTH",
                "pins": [{"number": 1, "net": "GND"}],
            }
        )
        ground["nodes"].append([ref, "1"])
    client = Mock(config=resolve_provider("openai"))
    client.chat.return_value = LLMResponse(
        vendor="fixture", model="fixture", content=json.dumps(raw), parsed_json=raw
    )
    return client


def _plan(brief, count=1):
    client = _replay(count)
    plan, design = ArchitectAgent(client).plan_from_wish(
        brief, get_builtin_profile("modular_netlabel")
    )
    client.chat.assert_called_once()
    assert plan.to_design() == design
    assert not design.validate_integrity()
    assert not any(ref.startswith("H") for net in design.nets for ref, _ in net.nodes)
    assert next(n for n in design.nets if n.net_name == "GND").nodes
    return design, "\n".join(m.content for m in client.chat.call_args.args[0])


def test_bare_prompt_and_second_placement_ignore_shell():
    profile = EnclosureProfile(
        fixed_cavity=True,
        board_width_mm=10,
        rail_keepout_mm=6,
        max_internal_height_mm=1,
    )
    _, full = _plan(DesignBrief(wish_text="555", enclosure=profile))
    d, bare = _plan(DesignBrief(wish_text="555", include_enclosure=False, enclosure=profile))
    assert "NPTH-3.2" in full and "GND" in full and "pins: []" in full
    assert "裸板 Demo" in bare and "不要生成机械安装孔" in bare
    assert len(bare) + 100 < len(full)
    assert all(term not in bare for term in ("enclosure", "mounting_hole", "导轨", "开孔", "限高"))
    assert d.board.width_mm == 70 and not any(c.role == "mounting_hole" for c in d.components)
    d.get_component("J1").plug_clearance_mm = 6
    d.get_component("J1").height_mm = 50
    for rules in (
        ConstraintExtractor.extract(d, profile, include_enclosure=False),
        ConstraintExtractor.extract(d),
    ):
        assert not rules.include_enclosure and not rules.enclosure.rail_keepout_mm
        assert not rules.mounting_keepouts and not rules.user_facing_groups
        assert rules.edge_constraints and not any(
            e.plug_clearance_mm for e in rules.edge_constraints
        )
        assert not rules.enclosure.height_keepout_zones and not rules.enclosure.fixed_cavity
        assert PhysicsEnclosurePlacer.solve(d, rules).feasible


@pytest.mark.parametrize("count", [1, 3])
def test_electrical_holes_become_four_symmetric_m3_npth(count):
    d, _ = _plan(DesignBrief(wish_text="555"), count)
    holes = [c for c in d.components if c.role == "mounting_hole"]
    assert [c.designator for c in holes] == ["H1", "H2", "H3", "H4"]
    assert all(c.package == "NPTH-3.2" and not c.pins and c.width_mm == 3.2 for c in holes)
    fit = PhysicsEnclosurePlacer.solve(d)
    assert fit.feasible
    positions = {
        c.designator: c.pcb_pos for c in fit.design.components if c.role == "mounting_hole"
    }
    for a, b in (("H1", "H4"), ("H2", "H3")):
        assert positions[a].x + positions[b].x == pytest.approx(d.board.width_mm)
        assert positions[a].y + positions[b].y == pytest.approx(d.board.height_mm)


def test_native_rounding_is_distinct_from_a_moved_mount():
    design, _ = _plan(DesignBrief(wish_text="555"))
    fit = PhysicsEnclosurePlacer.solve(design)
    board = fit.design

    def saved(mm):
        return pcb_mil_to_mm(round(mm_to_pcb_mil(mm), 4))

    board.board.width_mm = saved(board.board.width_mm)
    board.board.height_mm = saved(board.board.height_mm)
    for ref in ("H1", "H2", "H3", "H4", "J1"):
        pos = board.get_component(ref).pcb_pos
        pos.x, pos.y = saved(pos.x), saved(pos.y)
    assert evaluate_layout(board, fit.constraints).feasible
    board.get_component("H2").pcb_pos.x += 0.001
    codes = {v.code for v in evaluate_layout(board, fit.constraints).violations}
    assert {"mounting_position", "mounting_keepout"} <= codes


def test_native_readback_resolves_implicit_ground_only_on_connected_wire(tmp_path):
    design = breathing_light("Flags").to_design()
    a, b, c, d, e = [Point2D(x=x, y=10) for x in (10, 20, 30, 40, 50)]
    design.wires = [
        WireSegment(net_name="GND", start=start, end=end) for start, end in ((a, b), (b, c), (d, e))
    ]
    design.net_labels = [NetLabel(net_name="GND", pos=c, is_global=True)]
    folder = Eprj3IO.write(design, tmp_path)
    sheet = next(folder.rglob("*.esch2"))
    blocks = parse_document_blocks(sheet.read_text("utf-8"))
    for _, attr in blocks[-1].active("ATTR"):
        if attr.get("key") == "NET":
            attr["value"] = ""
    sheet.write_text(serialize_document_blocks(blocks), encoding="utf-8")
    assert [w.net_name for w in Eprj3IO.read(folder).wires] == ["GND", "GND", ""]


def test_narrow_fixed_cavity_only_allows_diagonal_pair():
    d, _ = _plan(
        DesignBrief(
            wish_text="555", enclosure=EnclosureProfile(fixed_cavity=True, board_height_mm=12)
        )
    )
    rules = ConstraintExtractor.extract(d)
    assert [(h.designator, h.corner_hint) for h in rules.mounting_keepouts] == [
        ("H1", "bl"),
        ("H2", "tr"),
    ]


@pytest.mark.parametrize("target", ["half_offline", "offline"])
def test_switch_command_checks_result(monkeypatch, target):
    bridge = LcedaCliBridge("editor")
    run = Mock(
        return_value=Mock(ok=True, parsed_json={"ok": True, "value": {"mode": target.upper()}})
    )
    monkeypatch.setattr(bridge, "run_command", run)
    assert bridge.switch_run_mode(target) == target.upper()
    assert run.call_args.args[0] == ["editor", "mode", "switch", "--target", target]
    with pytest.raises(ValueError):
        bridge.switch_run_mode("online")
    run.assert_called_once()
    run.return_value.parsed_json["value"]["mode"] = "ONLINE"
    with pytest.raises(ValueError):
        bridge.switch_run_mode(target)


@pytest.mark.parametrize("outcome", ["success", "failure", "still_offline"])
def test_auto_switch_and_fallback(tmp_path, monkeypatch, outcome):
    monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY")
    bridge = Mock(spec=LcedaCliBridge)
    bridge.run_mode.side_effect = ["OFFLINE", "HALF_OFFLINE" if outcome == "success" else "OFFLINE"]
    if outcome == "failure":
        bridge.switch_run_mode.side_effect = ValueError("mode unavailable")
    monkeypatch.setattr(orchestrator, "LcedaCliBridge", Mock(return_value=bridge))

    def build(design, parent, profile, enclosure, dual, *, on_progress, evidence):
        evidence.update(erc=[])
        return Eprj3IO.write(design, parent), PhysicsEnclosurePlacer.solve(design)

    builder = Mock()
    builder.build.side_effect = build
    monkeypatch.setattr(orchestrator, "NativeLcedaBuilder", Mock(return_value=builder))
    workflow = orchestrator.HardwareWorkflowOrchestrator(
        UnifiedLLMClient(resolve_provider("mock")), lceda_path="editor"
    )
    events = []
    result = workflow.run_wish(
        DesignBrief(wish_text="555", include_enclosure=False), tmp_path, on_event=events.append
    )
    assert result.ok and Path(result.artifacts["eprj3"]).is_file()
    bridge.switch_run_mode.assert_called_once_with("half_offline")
    assert any("自动切换至半离线" in event.get("message", "") for event in events)
    if outcome == "success":
        builder.build.assert_called_once()
        assert result.delivery["mode"] == "native"
    else:
        builder.build.assert_not_called()
        assert result.delivery["mode"] == "offline"
        reason = result.delivery["fallback_reason"]
        assert "半离线" in reason
        assert ("mode unavailable" if outcome == "failure" else "仍处于全离线") in reason


@pytest.fixture
def workspace(tmp_path):
    return {
        "output_root": tmp_path / "runs",
        "manager": ProviderStoreManager(tmp_path / "providers.json"),
    }


def test_status_switch_selected_client_and_offline_guard(workspace, monkeypatch):
    manager = AppSettingsManager(workspace["manager"].config_path.with_name("settings.json"))
    manager.save(AppSettings(lceda_edition="international"))
    monkeypatch.setattr(
        server, "discover_lceda_executable", lambda edition: edition + "/easyeda-pro"
    )
    bridge = Mock(spec=LcedaCliBridge)
    factory = Mock(return_value=bridge)
    monkeypatch.setattr(server, "LcedaCliBridge", factory)
    url = "/api/eda/switch-mode"
    with serving(**workspace) as client:
        status = client.get("/api/status").json()
        assert status["lceda_offline_only"] is True
        assert status["lceda_run_mode"] is None
        assert client.post(url, json={"target": "offline"}).status_code == 503
        factory.assert_not_called()
        monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY")
        bridge.run_mode.side_effect = [TimeoutError(), "OFFLINE"]
        status = client.get("/api/status").json()
        assert status["lceda_offline_only"] is False
        assert status["lceda_run_mode"] is None
        assert client.get("/api/status").json()["lceda_run_mode"] == "OFFLINE"
        assert bridge.run_mode.call_args.kwargs["timeout"] <= 3
        assert client.post(url, json={"target": "online"}).status_code == 400
        bridge.switch_run_mode.return_value = "HALF_OFFLINE"
        assert client.post(url, json={"target": "half_offline"}).json() == {
            "ok": True,
            "mode": "HALF_OFFLINE",
        }
        factory.assert_called_with("international/easyeda-pro", dry_run=False)
        bridge.switch_run_mode.assert_called_once_with("half_offline")
        bridge.switch_run_mode.side_effect = ValueError("switch failed")
        assert client.post(url, json={"target": "offline"}).status_code == 502


def test_wish_chat_and_restored_revision_modes(workspace):
    with serving(**workspace) as client:
        for flag in (False, True):
            r = client.post(
                "/api/wish", json={"wish_text": "555", "include_enclosure": flag}
            ).json()
            assert r["ok"] and r["delivery"]["include_enclosure"] is flag
            root = Path(r["output_dir"])
            assert (root / "enclosure_shell.scad").exists() is flag
            assert ("enclosure_preview" in r["previews"]) is flag
            if not flag:
                assert (
                    json.loads((root / "enclosure_spec.json").read_bytes())["mode"] == "bare_board"
                )
        url = "/api/runs/" + r["run_id"]
        assert (
            client.post(
                url + "/chat", json={"message": "改板", "include_enclosure": "false"}
            ).status_code
            == 400
        )
        revised = client.post(
            url + "/chat", json={"message": "改板", "include_enclosure": False}
        ).json()
        assert revised["ok"] and "enclosure_shell" not in revised["artifacts"]
        assert not any(
            c.role == "mounting_hole" for c in Eprj3IO.read(revised["project_dir"]).components
        )
        for suffix in ("*.esch2", "*.epcb2"):
            original = next(Path(r["project_dir"]).rglob(suffix)).read_bytes().decode()
            updated = next(Path(revised["project_dir"]).rglob(suffix)).read_bytes().decode()
            prefix = serialize_document_blocks(parse_document_blocks(original)[:-1])
            assert prefix and updated.startswith(prefix)
        latest = client.post(url + "/chat", json={"message": "改板"}).json()
        assert latest["ok"] and latest["delivery"]["include_enclosure"]
        spec = json.loads(Path(latest["artifacts"]["enclosure_spec"]).read_bytes())
        assert len(spec["mounting_bosses"]) == 4
    with serving(**workspace) as client:
        revs = client.get(url).json()["revisions"]
        assert [r["delivery"]["include_enclosure"] for r in revs] == [True, False, True]
        assert all(r["delivery"]["fallback_reason"] for r in revs)


def test_static_composers_and_csp(workspace):
    with serving(**workspace) as client:
        response = client.get("/")
        html, js = response.text, client.get("/app.js").text
        assert "default-src 'self'" in response.headers["content-security-policy"]
        assert "许愿式硬件工作台" in html
        for dom_id in ("lightbox", "close-wish-result", "model-picker", "ping-status", "side-eda"):
            assert f'id="{dom_id}"' in html
        assert html.count("data-reasoning-trigger") == 2
        for retired in (
            "data-persona-toggle",
            "data-enclosure-toggle",
            'data-view="persona"',
            "考虑外壳装配",
        ):
            assert retired not in html + js
        assert "target.use_personal_style = false" in js
        assert "include_enclosure:" not in js and "enclosureUse" not in js
        assert "/api/eda/switch-mode" in js and "当前为离线降级工程" in js
        assert "innerHTML" not in html + js
        assert not re.search(
            r'<script(?![^>]*\bsrc=)|\son\w+\s*=|(?:src|href)="https?://', html, re.IGNORECASE
        )
