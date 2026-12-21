"""The reproducible crash drill is self-contained and works without any EDA client."""

import json
from pathlib import Path

import pytest


def test_separate_process_commit_crashes_and_lost_responses(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    from boardfit_evidence import recovery_evidence
    from boardfit_recovery import exercise

    folder = tmp_path / "recovery"
    log = exercise(folder)
    assert log == recovery_evidence(tmp_path, "recovery")
    assert [r["generation"] for r in log["checkpoints"]] == [1, 1, 2, 2]
    assert log["checkpoints"][-1]["C3_mm"] == [42, 24]
    assert len(log["faults"]) == 21
    assert len(log["interleave"]["records"]) == 33
    assert all(
        row["before"] == row["after"] and row["original"] != row["modified"]
        for row in log["interleave"]["records"]
    )
    assert log["interleave"]["final"]["events"] == ["saved", "accept", "rollback"]
    assert [r["name"] for r in log["faults"] if not r["blocked"]] == ["delayed-checkpoint"]
    assert not (folder / "faults/missing-db/versions.sqlite3").exists()
    log["faults"][0]["blocked"] = False
    (folder / "recovery.json").write_text(json.dumps(log), encoding="utf8")
    with pytest.raises(ValueError, match="拦截结果"):
        recovery_evidence(tmp_path, "recovery")
    log["faults"][0]["blocked"] = True
    log["checkpoints"][1]["current"] = log["original"]
    (folder / "recovery.json").write_text(json.dumps(log), encoding="utf8")
    with pytest.raises(ValueError, match="before_commit"):
        recovery_evidence(tmp_path, "recovery")
