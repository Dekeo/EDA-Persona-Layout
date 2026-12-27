"""Optional reviewer prose never changes the deterministic engineering verdict."""

import json
import shutil

import pytest
from test_boardfit_b7_generation_check import encode, rebuild_index

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider


@pytest.fixture(scope="module")
def reviewed_copy(tmp_path_factory):
    root = tmp_path_factory.mktemp("critic-annotation") / "copy"
    client = UnifiedLLMClient(resolve_provider("mock"))
    reviewer = UnifiedLLMClient(resolve_provider("mock"))
    result = HardwareWorkflowOrchestrator(client, critic_client=reviewer).run_wish(
        DesignBrief(wish_text="555"), root
    )
    assert result.ok, result.critic_report
    assert result.critic_report.llm_review_notes
    report = check_generation(root, "555")
    assert report["passed"] and report["critic_advice"]["count"] == 1
    assert report["critic_advice"]["recomputed"] is False
    return root


@pytest.mark.parametrize("fault", ["notes", "source", "verdict", "metric", "unknown_field"])
def test_reindexed_advice_or_audit_changes_fail(reviewed_copy, tmp_path, fault):
    root = shutil.copytree(reviewed_copy, tmp_path / "copy")
    f = root / ("workflow_trace.json" if fault == "source" else "critic_report.json")
    obj = json.loads(f.read_bytes())
    if fault == "notes":
        obj["llm_review_notes"] = ["altered advice"]
    elif fault == "source":
        obj["delivery"]["critic_advice"]["model"] = "substitution"
    elif fault == "verdict":
        obj["passed"] = False
    elif fault == "metric":
        obj["layout_metrics"]["feasible"] = False
    else:
        obj["extra"] = "unverified"
    encode(f, obj)
    rebuild_index(root)
    report = check_generation(root, "555")
    assert not report["passed"]
    assert report["checks"]["manifest"]
    assert ("评语" if fault in ("notes", "source") else "布局") in report["error"]
