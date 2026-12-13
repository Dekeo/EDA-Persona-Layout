"""Offline protocol, electrical gate, repair and project-delivery acceptance tests."""

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from eda_persona_layout.agents.architect import ArchitectAgent
from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import controller
from eda_persona_layout.cli import app
from eda_persona_layout.core.models import NetConnection, PinDef, Point2D, PowerRailSpec
from eda_persona_layout.critic.critic import DesignCritic
from eda_persona_layout.critic.electrical_audit import run_electrical_audit
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.llm.provider import (
    BUILTIN_PROVIDERS,
    LLMError,
    LLMMessage,
    LLMResponseFormatError,
    UnifiedLLMClient,
    extract_json_object,
    resolve_provider,
)
from eda_persona_layout.persona.profile import get_builtin_profile
from eda_persona_layout.persona.schematic_restyler import verify_pin_connections
from eda_persona_layout.placement.constraints import EnclosureProfile

WISH = "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电"


def workflow():
    return HardwareWorkflowOrchestrator(UnifiedLLMClient(resolve_provider("mock")))


@pytest.fixture(scope="module")
def breathing(tmp_path_factory):
    result = workflow().run_wish(DesignBrief(wish_text=WISH), tmp_path_factory.mktemp("case01"))
    assert result.ok, result.critic_report
    return result


def test_case01_delivery(breathing):
    r = breathing
    assert r.exit_code == 0 and r.repair_rounds == 0
    assert [s.agent for s in r.traces] == [
        "Style Profiler",
        "Architect",
        "Schematic",
        "Placement",
        "Critic",
    ]
    assert all(s.duration_ms >= 0 for s in r.traces)
    expected = {
        "eprj3",
        "design_snapshot",
        "style_profile",
        "sch_preview",
        "pcb_preview",
        "enclosure_preview",
        "enclosure_spec",
        "enclosure_shell",
        "critic_report",
        "workflow_trace",
    }
    assert expected == r.artifacts.keys()
    assert json.loads(Path(r.artifacts["design_snapshot"]).read_bytes()) == r.design.model_dump(
        mode="json"
    )
    assert all(Path(p).stat().st_size > 0 for p in r.artifacts.values())
    project = Eprj3IO.read(Path(r.artifacts["eprj3"]).parent)
    assert len(project.components) >= 14
    assert not project.find_pcb_overlaps() and not verify_pin_connections(project)
    assert DesignCritic.audit(project).passed
    assert not r.critic_report.title_block_intrusions and r.critic_report.layout_metrics.feasible
    assert r.critic_report.layout_metrics.edge_interface_compliance_rate == 1
    assert {w.designator for w in r.enclosure_spec.top_windows} >= {"S1", "D1", "D2"}
    assert "J1" in {w.designator for w in r.enclosure_spec.side_cutouts}
    assert len(r.enclosure_spec.mounting_bosses) == 4
    assert json.loads(Path(r.artifacts["workflow_trace"]).read_text("utf-8"))["exit_code"] == 0


@pytest.mark.skipif(discover_lceda_executable() is None, reason="Official EDA CLI unavailable")
def test_case01_official_format(breathing):
    root = Path(breathing.artifacts["eprj3"]).parent
    bridge = LcedaCliBridge(dry_run=False)
    for ext in ("*.esch2", "*.ecfg", "*.epcb2"):
        validation = bridge.validate_file_official(next(root.rglob(ext)))
        assert validation.ok, validation.stdout
        assert validation.parsed_json["value"]["summary"]["error"] == 0


@pytest.mark.parametrize(
    ("wish", "part", "minimum"),
    [
        ("stm32 最小系统", "STM32F030F4P6", 14),
        ("esp32", "ESP32-WROOM-32E", 14),
        ("Type-C Buck DC-DC 晶振控制板", "TLV62569", 18),
        ("通用项目", "TLV62569", 18),
    ],
)
def test_other_topologies(wish, part, minimum, tmp_path):
    r = workflow().run_wish(DesignBrief(wish_text=wish), tmp_path)
    assert r.ok, r.critic_report
    assert len(r.design.components) >= minimum
    assert part in {c.name for c in r.design.components}
    assert r.critic_report.electrical_findings == []


def connect(d, ref, number, net):
    c = d.get_component(ref)
    p = next(p for p in c.pins if p.number == number)
    p.net = net
    for n in d.nets:
        n.nodes = [node for node in n.nodes if node != (ref, number)]
    target = next((n for n in d.nets if n.net_name == net), None)
    if target is None:
        target = NetConnection(net_name=net, nodes=[])
        d.nets.append(target)
    target.nodes.append((ref, number))


def remove(d, ref):
    d.components = [c for c in d.components if c.designator != ref]
    for n in d.nets:
        n.nodes = [node for node in n.nodes if node[0] != ref]


def test_e0_e6_and_negative_topology_exception():
    d = controller(None).to_design()
    assert run_electrical_audit(d) == []
    d.power_rails.append(PowerRailSpec(net_name="-5V", nominal_v=-5, source_designator="missing"))
    c = d.get_component("C2")
    c.rated_voltage = 6.3
    c.polarity = "pin1_anode"
    c.pins.reverse()  # Pin number, not list order, determines polarity.
    connect(d, "C2", "1", "-5V")
    connect(d, "C2", "2", "3V3")
    d.get_component("C1").rated_voltage = 6
    connect(d, "R1", "1", "GND")
    d.get_component("R1").is_series_passive = False
    remove(d, "R6")
    d.get_component("R7").role = "protection"
    d.get_component("R7").name = "TVS clamp"  # Inject an ungrounded shunt protection device.
    other = d.get_component("U2").model_copy(deep=True)
    other.designator, other.role = "U3", "ic"
    other.pins = [PinDef(number="1", name="VCC"), PinDef(number="2", name="IO")]
    d.components.append(other)
    connect(d, "U3", "1", "VBUS")
    connect(d, "U3", "2", "SDA")
    f = run_electrical_audit(d)
    assert {(i.code, i.severity) for i in f} == {
        ("E0_UNDRIVEN_RAIL", "P1"),
        ("E1_OVERVOLTAGE", "P0"),
        ("E1_LOW_VOLTAGE_MARGIN", "P2"),
        ("E2_SERIES_SHORT", "P1"),
        ("E3_I2C_MISSING_PULLUP", "P1"),
        ("E4_LOGIC_LEVEL_MISMATCH", "P1"),
        ("E5_PROTECTION_NO_GND", "P1"),
        ("E6_REVERSE_POLARITY", "P0"),
        ("E7_DANGLING_SINGLE_PIN_NET", "P1"),
    }
    level = next(i for i in f if i.code.startswith("E4"))
    assert level.net_names == ["SDA"] and level.designators == ["U2", "U3"]
    assert all(i.auto_fixable for i in f if i.code.startswith(("E3", "E6")))
    for arg in ({"-5V"}, None):
        if arg is None:
            d.metadata["intentional_inverted_rails"] = ["-5V"]
        exempt = run_electrical_audit(d, arg)
        assert {i.code for i in exempt if i.code.startswith("E6")} == {"E6_INVERTED_RAIL_EXEMPT"}
        assert any(i.code == "E1_OVERVOLTAGE" for i in exempt)


def test_thresholds_unrelated_nets_and_ambiguous_repair():
    d = controller(None).to_design()
    d.get_component("C1").rated_voltage = 6.25  # exactly 80%
    d.get_component("C2").rated_voltage = 3.3  # exactly 100%
    remove(d, "R7")
    assert [f.code for f in run_electrical_audit(d)] == [
        "E1_LOW_VOLTAGE_MARGIN",
        "E3_I2C_MISSING_PULLUP",
    ]
    n = next(n for n in d.nets if n.net_name == "SCL")
    n.net_name = "SCLAMP"
    for c in d.components:
        for p in c.pins:
            if p.net == "SCL":
                p.net = n.net_name
    assert [f.code for f in run_electrical_audit(d)] == ["E1_LOW_VOLTAGE_MARGIN"]


@pytest.fixture
def faulty(tmp_path):
    baseline = workflow().run_wish(DesignBrief(wish_text="STM32"), tmp_path / "baseline")
    d = Eprj3IO.read(Path(baseline.artifacts["eprj3"]).parent)
    supply = d.get_component("C6").pins[0].net
    d.get_component("C6").polarity = "pin1_anode"
    connect(d, "C6", "1", "GND")
    connect(d, "C6", "2", supply)
    remove(d, "R6")
    d.get_component("J1").pcb_pos = Point2D(x=30, y=20)
    d.get_component("C6").pcb_pos = Point2D(x=58, y=35)
    return Eprj3IO.write(d, tmp_path / "faulty")


def test_upgrade_repairs_and_rechecks_disk(faulty, tmp_path):
    before = {p: p.read_bytes() for p in faulty.rglob("*") if p.is_file()}
    r = workflow().run_upgrade(faulty, tmp_path / "fixed")
    assert r.exit_code == 0 and r.critic_report.passed and r.repair_rounds == 1, r.critic_report
    trace = json.loads(Path(r.artifacts["workflow_trace"]).read_text("utf-8"))
    initial = next(
        t["details"]["findings"] for t in trace["traces"] if t["summary"] == "Input project audit"
    )
    assert any(f["code"] == "decoupling_distance" for f in initial["C6"])
    assert any(f["code"].startswith("edge_") for f in initial["J1"])
    repairs = [a for t in trace["traces"] for a in t["details"].get("actions", [])]
    assert {a["action_type"] for a in repairs} == {
        "swap_polarity_pins",
        "add_i2c_pullup",
        "re_solve_placement",
    }
    assert trace["traces"][-1]["details"]["findings"] == {}
    assert all(p.read_bytes() == v for p, v in before.items())
    written = Eprj3IO.read(Path(r.artifacts["eprj3"]).parent)
    assert DesignCritic.audit(written).exit_code == 0 and not verify_pin_connections(written)
    capped = workflow().run_upgrade(faulty, tmp_path / "capped", max_repair_rounds=0)
    assert capped.exit_code == 1 and capped.repair_rounds == 0
    assert not list(capped.output_dir.rglob("*.eprj3"))


@pytest.mark.parametrize(
    ("vendor", "path"),
    [
        ("openai", "/v1/chat/completions"),
        ("anthropic", "/v1/messages"),
        ("google", "/v1beta/models/test:generateContent"),
        ("ollama", "/api/chat"),
    ],
)
def test_protocol_shapes_retry_and_response(vendor, path, monkeypatch):
    cfg = resolve_provider(vendor, model="test")
    calls = []
    waits = []
    monkeypatch.setattr("eda_persona_layout.llm.provider.time.sleep", waits.append)
    if cfg.api_key_env:
        monkeypatch.setenv(cfg.api_key_env, "test-only-credential")
    answer = '说明\n```json\n{"answer": "嵌套 } {"}\n```\nDone'

    def handle(request):
        calls.append(request)
        assert request.url.path == path
        if len(calls) == 1:
            return httpx.Response(429)
        if len(calls) == 2:
            raise httpx.ConnectError("temporary")
        body = json.loads(request.content)
        if vendor == "google":
            assert request.headers["x-goog-api-key"] == "test-only-credential"
            assert body["systemInstruction"]["parts"][0]["text"] == "rules"
            assert [t["role"] for t in body["contents"]] == ["user", "model", "user"]
            assert body["generationConfig"]["maxOutputTokens"] == cfg.max_tokens
            data = {
                "candidates": [{"content": {"parts": [{"text": answer}]}}],
                "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
            }
        elif vendor == "anthropic":
            assert (
                request.headers["x-api-key"] == "test-only-credential"
                and request.headers["anthropic-version"]
            )
            assert body["system"] == "rules" and len(body["messages"]) == 3
            assert body["max_tokens"] == cfg.max_tokens
            data = {
                "content": [{"type": "text", "text": answer}],
                "usage": {"input_tokens": 7, "output_tokens": 3},
            }
        elif vendor == "ollama":
            assert not body["stream"] and body["options"]["num_predict"] == cfg.max_tokens
            assert body["messages"][0]["role"] == "system"
            data = {"message": {"content": answer}, "prompt_eval_count": 7, "eval_count": 3}
        else:
            assert request.headers["authorization"] == "Bearer test-only-credential"
            assert body["messages"][0]["role"] == "system" and body["model"] == "test"
            data = {
                "choices": [{"message": {"content": answer}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            }
        return httpx.Response(200, json=data)

    messages = [
        LLMMessage(role=role, content=text)
        for role, text in [
            ("system", "rules"),
            ("user", "hi"),
            ("assistant", "hello"),
            ("user", "question"),
        ]
    ]
    response = UnifiedLLMClient(cfg, httpx.MockTransport(handle)).chat(messages, expect_json=True)
    assert response.parsed_json == {"answer": "嵌套 } {"}
    assert response.prompt_tokens == 7 and response.completion_tokens == 3
    assert len(calls) == 3 and waits == [0.25, 0.5]


def test_error_redaction_overrides_and_mock(monkeypatch):
    cfg = resolve_provider("openai", "other", "https://example.invalid/relay", "PROVIDER_TEST_KEY")
    assert cfg.model != BUILTIN_PROVIDERS["openai"].model
    monkeypatch.setenv(cfg.api_key_env, "do-not-print-this")
    waits = []
    monkeypatch.setattr("eda_persona_layout.llm.provider.time.sleep", waits.append)
    for status, retries in [(401, 0), (503, 2)]:
        waits.clear()
        client = UnifiedLLMClient(
            cfg,
            httpx.MockTransport(
                lambda r, code=status: httpx.Response(code, text=r.headers["authorization"])
            ),
        )
        with pytest.raises(LLMError) as error:
            client.chat([])
        assert "do-not-print-this" not in str(error.value) and len(waits) == retries
    monkeypatch.delenv(cfg.api_key_env)
    with pytest.raises(LLMError, match="PROVIDER_TEST_KEY"):
        client.chat([])
    with pytest.raises(LLMResponseFormatError):
        extract_json_object("before {not-json} after")
    assert UnifiedLLMClient(resolve_provider("mock"), handler=lambda _: '{"v":4}').chat(
        [], True
    ).parsed_json == {"v": 4}


def test_architect_feedback_and_reviewer_failure(monkeypatch, breathing):
    calls = []

    def handle(req):
        calls.append(json.loads(req.content))
        content = ["bad JSON", '{"board":{}}', controller("example").model_dump_json()][
            len(calls) - 1
        ]
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setenv("OPENAI_API_KEY", "temporary-test")
    cfg = resolve_provider("openai")
    client = UnifiedLLMClient(cfg, httpx.MockTransport(handle))
    plan, design = ArchitectAgent(client).plan_from_wish(
        DesignBrief(wish_text="test"), get_builtin_profile("modular_netlabel")
    )
    assert len(calls) == 3 and plan.model_dump() == design.model_dump()
    assert (
        "Validation" in calls[1]["messages"][-1]["content"]
        and "missing" in calls[2]["messages"][-1]["content"]
    )
    reviewer = UnifiedLLMClient(cfg, httpx.MockTransport(lambda r: httpx.Response(401)))
    report = DesignCritic.audit(breathing.design, reviewer_client=reviewer)
    assert report.exit_code == 0 and report.llm_review_notes


def test_contract_conflict_and_env_error(tmp_path):
    r = workflow().run_wish(
        DesignBrief(
            wish_text="555",
            enclosure=EnclosureProfile(fixed_cavity=True, board_width_mm=7, board_height_mm=5),
        ),
        tmp_path / "blocked",
    )
    assert r.exit_code == 2 and not r.ok and not r.placement_result.feasible
    assert r.placement_result.recommended_min_board_mm[0] > 7
    assert "Recommended" in Path(r.artifacts["critic_report"]).read_text("utf-8")
    assert not list(r.output_dir.rglob("*.eprj3"))
    missing = workflow().run_upgrade(tmp_path / "missing", tmp_path / "error")
    assert missing.exit_code == 3
    assert (
        json.loads(Path(missing.artifacts["workflow_trace"]).read_text("utf-8"))["exit_code"] == 3
    )


def test_cli_all_exit_codes_and_credentials(monkeypatch, tmp_path, faulty):
    runner = CliRunner()
    monkeypatch.setenv("OPENAI_API_KEY", "never-print-the-test-value")
    listed = runner.invoke(app, ["providers"], terminal_width=180)
    assert listed.exit_code == 0 and "never-print-the-test-value" not in listed.output
    assert all(v in listed.output for v in BUILTIN_PROVIDERS)
    out = tmp_path / "cli"
    generated = runner.invoke(app, ["wish", WISH, "--provider", "mock", "--out", str(out)])
    assert generated.exit_code == 0, (generated.output, generated.exception)
    assert "offline" in generated.output and "未布通" in generated.output
    assert str(next(out.rglob("*.eprj3"))) in generated.output
    project = next(out.rglob("*.eprj3"))
    config = tmp_path / "tiny.json"
    config.write_text('{"fixed_cavity":true,"board_width_mm":4}')
    for code, args in [
        (0, [str(project)]),
        (1, [str(faulty)]),
        (2, [str(project), "--enclosure", str(config)]),
        (3, [str(tmp_path / "absent")]),
    ]:
        report = tmp_path / f"audit-{code}.json"
        cmd = runner.invoke(app, ["audit", *args, "--json-out", str(report)])
        assert cmd.exit_code == code, (cmd.output, cmd.exception)
        assert json.loads(report.read_text("utf-8"))["exit_code"] == code


def test_style_reference_and_fallback(breathing, tmp_path):
    r = workflow().run_wish(
        DesignBrief(wish_text="555", reference_projects=[Path(breathing.artifacts["eprj3"])]),
        tmp_path / "ref",
    )
    assert r.style_profile.profile_name == "extracted" and r.ok, r.critic_report
    fallback = workflow().run_wish(
        DesignBrief(wish_text="555", reference_projects=[tmp_path / "absent"]),
        tmp_path / "fallback",
    )
    assert fallback.traces[0].status == "warning" and fallback.ok


def test_title_block_and_compact_upgrade(breathing, tmp_path):
    d = breathing.design.model_copy(deep=True)
    d.get_component("J1").sch_pos = Point2D(x=160, y=30)
    report = DesignCritic.audit(d)
    assert report.exit_code == 1 and report.title_block_intrusions == ["J1"]
    assert [a.action_type for a in report.repair_actions] == ["restyle_schematic"]
    source = Eprj3IO.write(d, tmp_path / "bad-sheet")
    result = workflow().run_upgrade(source, tmp_path / "fixed", "compact_signal_flow")
    assert result.ok, result.critic_report
    assert not verify_pin_connections(Eprj3IO.read(Path(result.artifacts["eprj3"]).parent))
    assert any(s.agent == "Schematic" and s.status == "repaired" for s in result.traces)


def test_unambiguous_bus_supply_required_and_advisory_does_not_block(breathing):
    design = controller(None).to_design()
    remove(design, "R6")
    connect(design, "U2", "18", "OTHER")
    report = DesignCritic.audit(design)
    assert any(f.code == "E3_I2C_MISSING_PULLUP" for f in report.electrical_findings)
    assert not any(a.action_type == "add_i2c_pullup" for a in report.repair_actions)
    d = breathing.design.model_copy(deep=True)
    c = d.get_component("C1")
    c.rated_voltage = 6
    report = DesignCritic.audit(d)
    assert report.passed and report.summary_by_severity == {"P0": 0, "P1": 0, "P2": 1, "P3": 0}
    c.polarity = "pin1_cathode"
    assert any(f.code == "E6_REVERSE_POLARITY" for f in run_electrical_audit(d))


def test_cloud_schema_retry_budget_and_transport_error(tmp_path, monkeypatch):
    calls = []

    def invalid(req):
        calls.append(req)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    monkeypatch.setenv("OPENAI_API_KEY", "temporary-test")
    cfg = resolve_provider("openai")
    w = HardwareWorkflowOrchestrator(UnifiedLLMClient(cfg, httpx.MockTransport(invalid)))
    assert w.run_wish(DesignBrief(wish_text="controller"), tmp_path / "invalid").exit_code == 2
    assert len(calls) == 3
    monkeypatch.delenv("OPENAI_API_KEY")
    assert w.run_wish(DesignBrief(wish_text="controller"), tmp_path / "no-key").exit_code == 3
    assert len(calls) == 3


def test_json_object_with_prose_and_reject_arrays():
    assert extract_json_object('[INFO] output {"data":{"v":4}} done') == {"data": {"v": 4}}
    assert extract_json_object('example {prose}\n```json\n{"ok":true}\n```') == {"ok": True}
    for value in ('[{"ok":true}]', '{"nested":{"ok":true},}', "no object"):
        with pytest.raises(LLMResponseFormatError):
            extract_json_object(value)
