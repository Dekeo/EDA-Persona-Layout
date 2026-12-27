"""No user project, client, older run, binary attachment, or raw vendor archive is needed."""

import json
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.store import file_hash, project_hash


@pytest.fixture(scope="module")
def controls():
    with pytest.MonkeyPatch.context() as m:
        m.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
        import boardfit_b5_controls

        yield boardfit_b5_controls


@pytest.fixture(scope="module")
def outcome(controls, tmp_path_factory):
    root = tmp_path_factory.mktemp("adversarial") / "controls"
    return root, controls.replay(root)


def test_guarded_receipts_and_synthetic_inputs_stay_distinct(outcome):
    root, summary = outcome
    assert not summary["real_exchange"] and not summary["raw_library_compared"]
    assert not summary["receipt_sheets"] and not summary["material_hashes"]
    assert summary["outcome"] == "passed" and summary["no_plan_or_copy"]
    assert summary["before"] == summary["after"]
    assert project_hash(root / summary["synthetic_board"]) == summary["after"]["project"]
    assert file_hash(root / summary["shell"]) == summary["after"]["shell"]
    assert summary == json.loads((root / "summary.json").read_bytes())
    pairs = json.loads((root / "real" / "pairs.json").read_bytes())
    assert pairs["C2688790-C2919646"]["pair"]["status"] == "review"
    assert pairs["C19274013-C42463335"]["pair"]["status"] == "blocked"
    hole = pairs["C2880644-C2686967"]
    assert hole["pair"]["same_pad_records"]
    assert [p["residual_mm"] for p in hole["pair"]["holes"]] == pytest.approx([0.226822] * 2)
    assert not hole["planner"]["approved"] and not hole["planner"]["id"]
    assert hole["planner"]["outcome"] == "blocked"
    assert not any((root / "real").rglob("*.eprj3"))
    blocked = json.loads((root / "synthetic" / "denied.json").read_bytes())
    assert blocked["unknown"]["observed"] == "review"
    assert "失效" in blocked["expired"]["reason"]
    for item in (*pairs.values(), *blocked.values()):
        assert item["before"] == item["after"] == summary["after"]
        assert not item["plans"] and not item["candidate_root_created"]
        assert not item["review_created"]


def test_bad_copies_and_missing_drawing_remain_ineligible(outcome):
    root, summary = outcome
    bad = summary["faults"]
    assert bad == json.loads((root / "faults" / "results.json").read_bytes())
    early = bad["write"]
    quarantine = root / "faults" / "during" / early["trial"]
    assert not (quarantine / "local").exists()
    assert list((quarantine / "quarantine-local").rglob("*.epcb2"))
    assert early["quarantine"]["eligible"] is False
    assert bad["copper"]["good_hash"] == bad["copper"]["fault"]["before"]
    assert any("VIN" in msg for msg in bad["copper"]["issues"])
    for item in (early["fault"], bad["copper"]["fault"]):
        assert item["before"] != item["after"]
        assert item["net"] == "VIN" and item["original_line"] != item["changed_line"]
        assert len(item["changed_files"]) == 1
    for item in (bad["copper"], bad["attachment"]):
        assert item["before_passed"] and item["stale"] and item["evidence_error"]
        assert item["accept_denied"] and item["status"] == "pending"
    assert (
        file_hash(root / "faults" / "attachment" / "held-drawing.svg")
        == (bad["attachment"]["attachment"]["sha256"])
    )


def test_controls_refuse_existing_tree_and_input_subdirectory(controls, tmp_path):
    with pytest.raises(ValueError, match="新输出"):
        controls.replay(tmp_path)
    with pytest.raises(ValueError, match="新输出"):
        controls.replay(tmp_path / "child", library=tmp_path)
    assert not list(tmp_path.iterdir())


def test_fault_injection_cannot_address_a_fixture_itself(controls, outcome):
    root, summary = outcome
    original = root / summary["synthetic_board"]
    with pytest.raises(ValueError, match="本次生成"):
        controls._damage_new_trace(original, original.parent)
    assert project_hash(original) == summary["before"]["project"]
