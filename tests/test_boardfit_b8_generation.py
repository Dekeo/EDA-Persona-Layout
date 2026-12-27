"""End-to-end tests with fixed, in-memory proposals. No weights or client required."""

import json

import pytest
from test_boardfit_b7_modules import SELECTION, WISH, client_for
from test_boardfit_b7_terminals import selection
from typer.testing import CliRunner

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.cli import app
from eda_persona_layout.core.revision_meta import sha256


def native(path):
    return [p for p in path.rglob("*") if p.suffix in {".eprj3", ".esch2", ".epcb2"}]


def generate(out, text, strategy, *, values=None, callback=None):
    fixed = SELECTION.copy() if strategy == "modules" else selection()
    fixed.update(values or {})
    with client_for(fixed, strategy=strategy) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(
            DesignBrief(wish_text=text), out, on_event=callback
        )
    return result, client.request_count


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
@pytest.mark.parametrize(
    "sentence,subject,actual",
    [
        ("供电采用两块串联的锂电池", "电池", "1S"),
        ("锂电池为2S", "电池", "1S"),
        ("呼吸灯需要8颗", "主灯", "1"),
        ("主灯数量为8颗", "主灯", "1"),
        ("呼吸主灯请用８只", "主灯", "1"),
        ("锂电芯一共有两节，串联供电", "电池", "1S"),
    ],
)
def test_fixed_single_lamp_answer_never_writes_a_mismatch(
    tmp_path, strategy, sentence, subject, actual
):
    text = WISH + "。" + sentence
    result, calls = generate(tmp_path, text, strategy)
    assert not result.ok and not native(tmp_path)
    assert not result.provider_info["generation"]["adopted"]
    assert calls == int(subject == "主灯" and strategy == "modules")
    finding = result.critic_report.findings_by_designator["project"][0]
    assert finding["code"] != "ENV_ERROR"
    assert subject in finding["message"] and actual in finding["message"]
    assert sentence.split("，")[0] in finding["message"]
    trace = json.loads((tmp_path / "workflow_trace.json").read_bytes())
    assert trace["traces"][-1]["details"]["findings"]["project"][0] == finding


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
@pytest.mark.parametrize(
    "tail", ["", "主灯数量为1颗", "锂电池为1S", "一颗主灯，另设一颗充电指示灯"]
)
def test_one_cell_and_main_vs_status_are_bound_to_disk(tmp_path, strategy, tail):
    text = WISH + ("。" + tail if tail else "")
    result, calls = generate(tmp_path, text, strategy)
    assert result.ok and calls == 1 and len(native(tmp_path)) == 3, result.critic_report
    report = check_generation(tmp_path, text)
    assert report["passed"], report
    proof = report["requirement_check"]
    assert proof["passed"] and proof["input_sha256"] == sha256(text.encode())
    rows = {r["key"]: r for r in proof["rows"]}
    for key, ref, value in [
        ("main_count", "D1", 1),
        ("indicator_count", "D2", 1),
        ("battery", "J2", "1S"),
    ]:
        row = rows[key]
        assert row["actual"] == row["expected"] == value and row["status"] == "pass"
        assert ref in row["refs"]
        assert {"logical", "schematic", "pcb", "bom"} <= row["proof"].keys()
        assert all(row["proof"].values())
        for span in row["spans"]:
            assert text[span["start"] : span["end"]] == span["text"]
    assert "D2" not in rows["main_count"]["refs"] and "D1" not in rows["indicator_count"]["refs"]
    assert "BAT" in rows["battery"]["nets"]
    assert rows["main_count"]["source"] == ("explicit" if "主灯" in tail else "default")
    assert rows["battery"]["source"] == ("explicit" if "1S" in tail else "default")
    assert (tmp_path / "generation_requirements.json").is_file()


def test_eight_verified_driven_branches_exclude_the_charge_indicator(tmp_path):
    text = WISH + "。呼吸灯需要八颗，另有一个充电指示灯"
    result, calls = generate(tmp_path, text, "modules", values={"light": "ring8_red"})
    assert result.ok and calls == 1, result.critic_report
    report = check_generation(tmp_path, text)
    assert report["passed"], report
    rows = {r["key"]: r for r in report["requirement_check"]["rows"]}
    assert rows["main_count"]["actual"] == 8
    assert len(rows["main_count"]["refs"]) == 8
    assert "D2" not in rows["main_count"]["refs"]
    assert rows["indicator_count"]["actual"] == 1


@pytest.mark.parametrize("strategy", ["modules", "terminals", "direct"])
def test_two_cells_blocked_before_opening_a_local_model(tmp_path, monkeypatch, strategy):
    import eda_persona_layout.llm.circuit_gguf as gguf

    monkeypatch.setattr(gguf, "offline_model", lambda *a, **kw: pytest.fail("must not start"))
    out = tmp_path / "new"
    params = ["--local-model", "never-open", "--generation", strategy]
    result = CliRunner().invoke(
        app, ["wish", WISH + "。电池用两节串联", "--out", str(out), *params]
    )
    assert result.exit_code != 0 and "电池" in result.output and "1S" in result.output
    assert not out.exists()


@pytest.mark.parametrize("clause", ["两块锂电池串联", "电池为2S", "仅供分析", "主灯须为三只"])
def test_mock_wish_cannot_bypass_hard_requirements(tmp_path, clause):
    out = tmp_path / "mock"
    result = CliRunner().invoke(app, ["wish", WISH + "。" + clause, "--out", str(out)])
    assert result.exit_code != 0 and not native(tmp_path)
