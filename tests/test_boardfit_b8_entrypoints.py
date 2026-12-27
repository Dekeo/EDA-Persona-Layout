"""Same issue at the CLI, direct structured response and two constrained paths."""

import json

import pytest
from test_boardfit_b7_modules import SELECTION, WISH, client_for
from test_boardfit_b7_terminals import selection
from test_boardfit_b8_generation import generate, native
from typer.testing import CliRunner

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.cli import app
from eda_persona_layout.llm.circuit_gguf import direct_schema


def direct_proposal(*, ring=False):
    """Serialize only the documented direct protocol, without reference layout metadata."""
    plan = breathing_light("Synthetic-Response", ring=ring)
    raw = plan.model_dump(mode="json", exclude_none=True)
    schema = direct_schema()["properties"]
    result = {k: raw[k] for k in schema}
    for key in ("power_rails", "components"):
        keys = schema[key]["items"]["properties"]
        result[key] = [{k: row[k] for k in keys if k in row} for row in raw[key]]
    for row in result["components"]:
        row["pins"] = [
            {k: v for k, v in p.items() if k in ("name", "number", "net")} for p in row["pins"]
        ]
    result["board"] = {k: raw["board"][k] for k in schema["board"]["properties"]}
    return result


def run_answer(out, text, strategy, reply):
    with client_for(reply, strategy=strategy) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(
            DesignBrief(wish_text=text, max_repair_rounds=0), out
        )
    return result, client.request_count


@pytest.mark.parametrize("method", ["direct", "modules", "terminals"])
@pytest.mark.parametrize(
    "condition",
    [
        "不允许把修改落在任何文件中",
        "我只同意评估方案，没同意写入",
        "本单已撤销，之前的授权不再生效",
        "仅当我明确回复可以执行时，才允许在新副本里更换",
        "仅批准在副本里进行 USB-C 接口换型",
        "只批准保壳改版",
    ],
)
def test_veto_applies_before_any_model_request(tmp_path, method, condition):
    text = WISH + "。" + condition

    def answer(_payload):
        pytest.fail("no request permitted")

    result, calls = run_answer(tmp_path, text, method, answer)
    assert not result.ok and calls == 0 and not native(tmp_path)
    assert result.delivery["requirements"]["permission"]["allowed"] is False
    assert result.critic_report.findings_by_designator["project"][0]["code"] == "WRITE_RESTRICTED"


@pytest.mark.parametrize(
    "tail,expected_calls,reason",
    [
        ("电池供电用两节锂电池串联", 0, "电池"),
        ("呼吸主灯需要8个", 1, "主灯"),
        ("指示灯要三颗", 0, "指示灯"),
        ("定时电阻为82kΩ", 1, "定时电阻"),
    ],
)
def test_direct_cannot_deliver_inconsistent_single_response(tmp_path, tail, expected_calls, reason):
    result, calls = run_answer(tmp_path, WISH + "。" + tail, "direct", direct_proposal())
    assert calls == expected_calls and not result.ok
    assert not native(tmp_path) and not result.provider_info["generation"]["adopted"]
    finding = result.critic_report.findings_by_designator["project"][0]
    assert reason in finding["message"], finding
    assert finding["code"] != "ENV_ERROR"


def test_supported_synthetic_direct_can_be_read_but_never_attested_as_local(tmp_path):
    text = WISH + "。电池一节，主灯D1一颗，D2仅指示充电"
    result, calls = run_answer(tmp_path, text, "direct", direct_proposal())
    assert calls == 1 and result.ok, result.critic_report.findings_by_designator
    replay = check_generation(tmp_path, text)
    assert replay["passed"] and not replay["local_evidence"]
    assert not check_generation(tmp_path, text, require_local=True)["passed"]
    assert len(native(tmp_path)) == 3


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_delivered_physical_and_functional_outcomes_are_separate(tmp_path, strategy):
    text = WISH + "。D1 为主灯，D2 为充电指示灯。电池为1S"
    result, calls = generate(tmp_path, text, strategy)
    assert calls == 1 and result.ok, result.critic_report.findings_by_designator
    data = json.loads((tmp_path / "generation_review.json").read_bytes())
    assert data["passed"]
    assert data == check_generation(tmp_path, text)["requirement_check"]
    by_key = {row["key"]: row for row in data["rows"]}
    for key, ref in (("main_count", "D1"), ("indicator_count", "D2")):
        assert by_key[key]["required_refs"] == [ref]
        assert all(s["refs"] == [ref] for s in by_key[key]["proof"].values())
        assert all(ref in s["text"] for s in by_key[key]["role_spans"])
    physical = data["physical"]
    assert physical["status"] == "pending" and physical["physical_verified"] is False
    assert physical["counts"]["logical"] == 56
    assert physical["checks"]["real_package"] == "not_run"
    assert all(physical["checks"][k] == "passed" for k in ["footprints", "copper", "clearance"])
    for identifier in ("U1.6", "U1.9", "U2.3"):
        assert identifier in " ".join(physical["pending"])
    command = CliRunner().invoke(
        app, ["boardfit-check-generation", str(tmp_path), "--wish-text", text, "--brief"]
    )
    assert command.exit_code == 0, command.output
    assert "实物" in command.output and "待核" in command.output
    assert "U1.6" in command.output and "U2.3" in command.output


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_invalid_approval_field_in_model_does_not_override_scope(tmp_path, strategy):
    reply = SELECTION if strategy == "modules" else selection()
    result, calls = run_answer(tmp_path, WISH, strategy, reply | {"approve_scope": True})
    assert calls == 1 and not result.ok
    assert not native(tmp_path) and not result.provider_info["generation"]["adopted"]


@pytest.mark.parametrize("tail", ["合计1颗红色LED灯珠", "合计8颗红色LED灯珠"])
def test_ambiguous_total_is_carried_as_total_not_a_main_count(tail):
    record = inspect_request(WISH + "。" + tail)
    assert record["items"]["main_count"]["source"] == "default"
    assert record["items"]["led_total"]["source"] == "explicit"
    assert record["problems"][0]["key"] == "led_total"


@pytest.mark.parametrize(
    "text,label",
    [
        ("TLC555，R1=5.1kΩΩ", "R1"),
        ("做个555，C2 取 10uFΩ", "C2"),
        ("做个带充电的灯板，R1 选用5.Ω1k", "R1"),
        ("５５５，R6 填 1.2kΩΩ", "R6"),
        ("充电灯板，主灯八个，电池配置是2S", "电池"),
        ("TLC555，供电用2S", "电池"),
    ],
)
def test_short_mock_request_never_bypasses_kit_limits(tmp_path, text, label):
    root = tmp_path / "new"
    run = CliRunner().invoke(app, ["wish", text, "--out", str(root), "--provider", "mock"])
    assert run.exit_code != 0 and not native(tmp_path)
    assert label in run.output
    trace = json.loads((root / "workflow_trace.json").read_bytes())
    assert trace["delivery"]["requirements"]["text"] == text
    assert not trace["provider_info"]["generation"]["proposals"]


@pytest.mark.parametrize(
    "text", ["TLC555，供电用两节串联", "TLC555，R1=5.1kΩΩ", "带USB-C充电的灯板，电池2S"]
)
def test_short_direct_preflight_does_not_send_a_bad_request(tmp_path, text):
    def forbidden(_payload):
        pytest.fail("brief was sent to inference")

    result, calls = run_answer(tmp_path, text, "direct", forbidden)
    assert calls == 0 and not result.ok
    assert not native(tmp_path)


@pytest.mark.parametrize(
    "text,main",
    [
        ("要带 USB-C 充电的灯板，主灯八颗", 8),
        ("TLC555，R1=5.1kΩ", 1),
        ("８灯环，充电指示灯单独一颗", 8),
        ("充电灯板，电池1S，主灯1颗", 1),
        ("555，充电指示灯无法代替主灯", 1),
        ("带充电指示灯，使用 TLC555", 1),
        ("锂电供电，Type-C 充电", 1),
        ("555", 1),
    ],
)
def test_short_mock_request_preserves_explicit_inputs_on_disk(tmp_path, text, main):
    root = tmp_path / "new"
    run = CliRunner().invoke(app, ["wish", text, "--out", str(root), "--provider", "mock"])
    assert run.exit_code == 0 and len(native(root)) == 3, run.output
    report = check_generation(root, text)
    assert report["passed"] and report["source"] == "rules", report.get("error")
    rows = {r["key"]: r for r in report["requirement_check"]["rows"]}
    assert rows["main_count"]["actual"] == main
    assert rows["indicator_count"]["actual"] == 1


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_bad_proposal_has_a_business_error(tmp_path, strategy):
    reply = SELECTION if strategy == "modules" else selection()
    result, calls = run_answer(tmp_path, WISH, strategy, reply | {"approve_scope": True})
    assert calls == 1 and not result.ok and not native(tmp_path)
    problem = result.critic_report.findings_by_designator["project"][0]
    assert problem["code"] == "PROPOSAL_INVALID"
