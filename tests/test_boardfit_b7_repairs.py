"""Pin-aware repair reviews, using in-memory transports only."""

import json

import httpx
import pytest

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import AgentStepTrace, DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.llm.provider import ProviderConfig, UnifiedLLMClient


def proposal(*faults):
    data = breathing_light("Delta").model_dump(mode="json")
    data.pop("nets")
    refs = {row["designator"]: row for row in data["components"]}
    for ref, number, net in faults:
        pin = next(p for p in refs[ref]["pins"] if p["number"] == number)
        pin["net"] = net
    return data


def exercise(tmp_path, outputs):
    calls = []

    def reply(request):
        calls.append(len(request.content))
        body = outputs[len(calls) - 1]
        if isinstance(body, Exception):
            raise body
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(body)}}]})

    cfg = ProviderConfig(
        vendor="local-test",
        api_style="openai_compatible",
        model="test",
        base_url="http://127.0.0.1:1/v1",
    )
    flow = HardwareWorkflowOrchestrator(
        UnifiedLLMClient(cfg, httpx.MockTransport(reply)), native_lcsc_build=False
    )
    trace = []
    result = flow.run_wish(
        DesignBrief(wish_text="555", max_repair_rounds=5),
        tmp_path,
        on_trace=lambda item: trace.append(item.model_dump(mode="json")),
    )
    assert trace == json.loads((tmp_path / "workflow_trace.json").read_bytes())["traces"]
    if not result.ok:
        assert not list(tmp_path.rglob("*.eprj3"))
    return result, len(calls)


BROKEN = ("R6", "2", "UNCONNECTED")
ANOTHER = ("R4", "2", "LOST")


@pytest.mark.parametrize(
    ("first", "second", "status"),
    [
        ([BROKEN], [], "repaired"),
        ([BROKEN], [BROKEN], "stalled"),
        ([BROKEN, ANOTHER], [BROKEN], "improved"),
        ([BROKEN], [ANOTHER], "regressed"),
        ([BROKEN], [("R6", "1", "UNCONNECTED")], "regressed"),
        ([BROKEN], [("R6", "2", "CHANGED")], "regressed"),
    ],
)
def test_connection_revision_is_only_repaired_after_an_independent_pass(
    tmp_path, first, second, status
):
    result, calls = exercise(tmp_path, [proposal(*first), proposal(*second)])
    assert calls == 2 and result.repair_rounds == 1
    assert result.ok is result.critic_report.passed is (status == "repaired")
    stages = result.traces
    revision = next(s for s in stages if s.status == "proposed")
    audit = next(s for s in stages if "reassessment" in s.details)
    assert revision.step_index < audit.step_index
    assert revision.details["round"] == audit.details["round"] == 1
    assert audit.status == status
    review = audit.model_dump(mode="json")["details"]["reassessment"]
    assert review["outcome"] == status
    assert review["recheck_passed"] is result.ok
    assert review["same_topology"] is (status == "stalled")
    if not result.ok:
        assert not any(s.status == "repaired" for s in stages)
    if status == "regressed":
        assert review["added"] and review["resolved"]
    elif status == "improved":
        assert review["resolved"] and review["remaining"] and not review["added"]
    elif status == "stalled":
        assert not review["resolved"] and not review["added"]
        assert any(
            row["code"] == "E7_DANGLING_SINGLE_PIN_NET"
            and row["terminals"] == [["R6", "2", "UNCONNECTED"]]
            for row in review["remaining"]
        )


@pytest.mark.parametrize("evasion", ["drop-component", "drop-pin", "fake-nc", "detach"])
def test_defect_cannot_disappear_by_erasing_faulty_terminal(tmp_path, evasion):
    second = proposal()
    comp = next(c for c in second["components"] if c["designator"] == "R6")
    if evasion == "drop-component":
        second["components"].remove(comp)
    elif evasion == "drop-pin":
        comp["pins"].pop()
    elif evasion == "fake-nc":
        comp["pins"][1].update(name="NC", net="NC")
    else:
        comp["pins"][1]["net"] = ""
    result, count = exercise(tmp_path, [proposal(BROKEN), second])
    assert count == 2 and not result.ok
    assert "R6" in str(result.critic_report.findings_by_designator)
    assert not any(t.status == "repaired" for t in result.traces)


def test_legacy_trace_is_readable_without_manufacturing_reverification():
    step = AgentStepTrace(
        step_index=5, duration_ms=2, agent="Critic", status="repaired", summary="revision"
    )
    assert step.status == "repaired"
    assert "reassessment" not in step.details
