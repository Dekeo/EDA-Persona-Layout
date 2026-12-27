"""The public output must be the intact, approved private delivery."""

import json

import pytest
from test_boardfit_b7_modules import SELECTION, WISH, client_for
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents import orchestrator
from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief


@pytest.mark.parametrize(
    "part",
    [
        "generation_requirements.json",
        "generation_review.json",
        "module_bom.csv",
        "module_origin.json",
        "pcb",
    ],
)
def test_late_stage_failure_never_promotes_unverified_files(monkeypatch, tmp_path, part):
    target = tmp_path / "result"
    original = orchestrator._check_staged_intent

    def replace_attachment(record, result, stage, project, written):
        original(record, result, stage, project, written)
        # Outside the intent function and before the content hashes are frozen.
        path = next(project.rglob("*.epcb2")) if part == "pcb" else stage / part
        assert path.is_file()
        if path.name.endswith(".json"):
            path.write_text("{}", encoding="utf-8")
        elif part == "pcb":
            with path.open("ab") as stream:
                stream.write(b"!")
        else:
            path.write_bytes(path.read_bytes().replace(b"5.1k", b"1k", 1))

    monkeypatch.setattr(orchestrator, "_check_staged_intent", replace_attachment)
    result, calls = generate(target, WISH, "modules")
    assert not result.ok and calls == 1 and not native(tmp_path)
    assert not result.provider_info["generation"]["adopted"]
    failure = result.critic_report.findings_by_designator["project"][0]
    assert failure["code"] == "EXPORT_MISMATCH"
    trace = json.loads((target / "workflow_trace.json").read_bytes())
    assert trace["ok"] is False
    assert not trace["provider_info"]["generation"]["adopted"]
    assert "evidence_files" not in trace["delivery"]


@pytest.mark.parametrize("stage", ["Schematic", "Placement", "Critic", "Delivery"])
@pytest.mark.parametrize("field", ["wish_text", "include_enclosure"])
def test_mid_flight_edits_do_not_authorize_an_old_delivery(tmp_path, stage, field):
    brief = DesignBrief(wish_text=WISH)

    def edit(event):
        if event.get("type") == "phase_start" and event["agent"] == stage:
            if field == "wish_text":
                brief.wish_text = WISH + "。撤销许可，禁止生成"
            else:
                brief.include_enclosure = False

    with client_for(SELECTION) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(
            brief, tmp_path / "review", on_event=edit
        )
    assert not result.ok and not native(tmp_path)
    assert not result.provider_info["generation"]["adopted"]
    error = result.critic_report.findings_by_designator["project"][0]
    assert error["code"] in {"STALE_REQUIREMENTS", "WRITE_RESTRICTED"}


def test_directory_created_while_busy_stays_untouched(tmp_path):
    target = tmp_path / "new"

    def race(event):
        if event.get("type") == "phase_start" and event["agent"] == "Delivery":
            target.mkdir()
            (target / "user.txt").write_text("retain", encoding="utf-8")

    result, _ = generate(target, WISH, "modules", callback=race)
    assert not result.ok and not native(tmp_path)
    assert {p.name: p.read_bytes() for p in target.iterdir()} == {"user.txt": b"retain"}
