"""An archived choice may be measured without relying on its right to publish."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from test_boardfit_b3_sources import _checked

from eda_persona_layout.boardfit.b3_examples import B3_TEXT
from eda_persona_layout.boardfit.port_audit import recheck
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition, save
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.web.boardfit import PanelWorkspace


@pytest.fixture
def review(tmp_path):
    with format_edition(None):
        panel = PanelWorkspace(tmp_path / "bench")
        draft = panel.handle("b3-open", {})
        body = {"draft": draft["id"], "ref": "J1", "text": B3_TEXT, "approve_scope": True}
        for side, sample in (("old", "original"), ("new", "shift")):
            card = panel.handle("b3-load", {"draft": draft["id"], "side": side, "example": sample})
            body[side] = _checked(card)
        plan = panel.handle("b3-plan", body)
        current = panel.handle("confirm", {k: plan[k] for k in ("id", "approval_digest")})
        studio = panel.studio
        folder = studio.root / current["id"]
        checksum = project_hash(draft["project"])
        yield studio, folder
        assert project_hash(draft["project"]) == checksum


def store_row(studio, row):
    # Simulate an earlier producer with incomplete metadata on this test copy.
    with closing(sqlite3.connect(studio.store.path)) as db, db:
        db.execute("UPDATE reviews SET data=? WHERE id=?", (json.dumps(row), row["id"]))


def change_receipt(studio, folder, field):
    row = studio.store.get(folder.name)
    plan = row["plan"]
    info = plan["replacement"]
    if field == "approved_scope":
        info[field] = False
    elif field in ("preview_only", "file_locked", "user_locked"):
        info["scope"][field] = True
    elif field == "missing":
        del info["scope"]["preview_only"]
    elif field == "issues":
        info[field] = [{"message": "尚未确认换型范围"}]
    elif field == "outcome":
        info[field] = "pending"
    elif field == "tolerance":
        info["threshold_mm"] = 0.9
    elif field == "wrong-id":
        plan["id"] = "2" * 32
    elif field == "narrower":
        plan["instruction"] += "J1 原位换型。"
    elif field == "locked":
        plan["instruction"] += "保护全部走线。锁定J1。"
    elif field == "wrong-model":
        plan["instruction"] += "请将J1换成BF-615。"
    elif field == "wider":
        info["scope"]["allowed"].extend(info["scope"]["protected"])
    elif field == "absent":
        info.pop("authorization", None)
        info.pop("authorization_digest", None)
    elif field == "removed-lock":
        plan["locks"].pop()
    elif field == "original":
        plan["instruction"] = "换型，限于比较。本次授权已经撤回。"
    elif field == "approval_digest":
        plan[field] = "0" * 64
    else:
        raise AssertionError(field)
    if field != "approval_digest":
        plan["approval_digest"] = digest({k: v for k, v in plan.items() if k != "approval_digest"})
    summary = json.loads((folder / "comparison.json").read_bytes())
    summary["plan"] = plan
    row["evidence"]["plan.json"] = save(folder / "plan.json", plan)
    row["evidence"]["comparison.json"] = save(folder / "comparison.json", summary)
    store_row(studio, row)


@pytest.mark.parametrize(
    "file",
    [
        "plan.json",
        "constraints.json",
        "comparison.json",
        "new-connector.json",
        "old-connector.json",
        "old-drawing.svg",
    ],
)
def test_strict_and_writable_paths_require_the_complete_frozen_index(review, file):
    studio, folder = review
    row = studio.store.get(folder.name)
    row["evidence"].pop(file)
    store_row(studio, row)
    report = recheck(folder, strict=True)
    assert not report["review_integrity"]["passed"] and not report["passed"]
    assert file in str(report["review_integrity"]["issues"])
    opened = studio.store.resume(folder.name)
    assert opened["stale"] and opened["evidence_error"]
    with pytest.raises(StalePlan, match="缺少"):
        studio.review(folder.name, "accept", "local", 0)
    assert studio.store.head(row["key"]) == (0, None)


@pytest.mark.parametrize("name", ["plan.json", "constraints.json", "new-connector.json"])
def test_reindexed_sidecar_must_still_agree_with_the_review(review, name):
    studio, folder = review
    row = studio.store.get(folder.name)
    path = folder / name
    doc = json.loads(path.read_bytes())
    if name == "plan.json":
        doc["instruction"] += "本单取消。"
    elif name == "constraints.json":
        doc["protected_nets"] = ["GND", "CC1", "VBUS"]
    else:
        doc["model"] = "BF-UNKNOWN"
    row["evidence"][name] = save(path, doc)
    store_row(studio, row)
    report = recheck(folder, strict=True)
    assert not report["review_integrity"]["passed"] and not report["passed"]
    with pytest.raises(StalePlan, match="不一致"):
        studio.review(folder.name, "accept", "local", 0)


@pytest.mark.parametrize(
    "field",
    [
        "approved_scope",
        "preview_only",
        "missing",
        "file_locked",
        "user_locked",
        "issues",
        "outcome",
        "approval_digest",
        "original",
        "tolerance",
        "narrower",
        "locked",
        "wrong-model",
        "wider",
        "absent",
        "removed-lock",
    ],
)
def test_intact_project_cannot_resurrect_a_contradictory_b3_permission(review, field):
    studio, folder = review
    change_receipt(studio, folder, field)
    result = recheck(folder, strict=True)
    assert result["byte_identical"] and result["review_integrity"]["passed"]
    assert result["electrical_passed"] and not result["passed"]
    assert not result["permission_recheck"]["passed"] and result["permission_recheck"]["next_step"]
    opened = studio.store.resume(folder.name)
    assert opened["historical_only"] and opened["stale"] and not opened.get("evidence_error")
    with pytest.raises(StalePlan):
        studio.review(folder.name, "accept", "local", 0)


@pytest.mark.parametrize("field", ["approved_scope", "preview_only", "approval_digest"])
def test_accepted_historical_b3_cannot_be_copied_after_a_bad_receipt(review, field):
    studio, folder = review
    result = studio.review(folder.name, "accept", "local", 0)
    assert result["status"] == "accepted"
    change_receipt(studio, folder, field)
    with pytest.raises(StalePlan):
        studio.store.editable_copy(folder.name, result["generation"], "local")
    assert not (studio.root / "editable").exists()


def test_unmodified_b3_can_be_rechecked_accepted_copied_and_rolled_back(review):
    studio, folder = review
    assert recheck(folder, strict=True)["passed"]
    result = studio.review(folder.name, "accept", "local", 0)
    studio.store.editable_copy(folder.name, result["generation"], "local")
    assert len(list((studio.root / "editable").rglob("*.eprj3"))) == 1
    again = studio.review(folder.name, "rollback", generation=result["generation"])
    assert again["status"] == "rolled_back" and Path(again["current_project"]).exists()
    assert recheck(folder, strict=True)["passed"]


def test_plan_is_bound_to_the_review_id_even_if_reindexed(review):
    studio, folder = review
    change_receipt(studio, folder, "wrong-id")
    report = recheck(folder, strict=True)
    assert not report["review_integrity"]["passed"] and not report["passed"]
    with pytest.raises(StalePlan, match="编号"):
        studio.review(folder.name, "accept", "local", 0)


@pytest.mark.parametrize("field", ["poses", "pose_origin_mm", "zone_origin", "missing-pose"])
def test_signed_position_constraints_are_binding_after_reindex(review, field):
    studio, folder = review
    path = folder / "constraints.json"
    original = json.loads(path.read_bytes())
    if field == "poses":
        original["poses"]["J1"]["y"] += 0.4
    elif field == "missing-pose":
        original["poses"].pop("J1")
    elif field == "pose_origin_mm":
        original[field]["x"] += 0.3
    else:
        original[field] = "PCB top-right, mil"
    row = studio.store.get(folder.name)
    row["evidence"][path.name] = save(path, original)
    store_row(studio, row)
    result = recheck(folder, strict=True)
    assert not result["passed"]
    opened = studio.store.resume(folder.name)
    assert opened["stale"]
    with pytest.raises(StalePlan):
        studio.review(folder.name, "accept", "local", 0)


@pytest.fixture
def panel_review(tmp_path):
    with format_edition(None):
        studio = Studio(tmp_path / "bench")
        draft = studio.open_template("single")
        plan = studio.plan(draft, "按模板设计，S1 移到 (31,45)。")
        run = studio.confirm(plan["id"])
        yield studio, studio.root / run["id"]


def reindex_panel(studio, folder, change):
    row = studio.store.get(folder.name)
    before = project_hash(row["candidates"]["panel"]["project"])
    summary = json.loads((folder / "comparison.json").read_bytes())
    if change in ("pose", "drop", "ref", "origin"):
        path = folder / "constraints.json"
        constraints = json.loads(path.read_bytes())
        if change == "drop":
            del constraints["poses"]["S1"]
        elif change == "pose":
            constraints["poses"]["S1"]["y"] += 0.5
        elif change == "ref":
            constraints["poses"]["X999"] = constraints["poses"].pop("S1")
        else:
            constraints["pose_origin_mm"]["x"] += 1
        row["evidence"][path.name] = save(path, constraints)
    else:
        if change == "text":
            row["plan"]["instruction"] = "按模板设计，S1 移到 (42,45)。"
            summary["plan"] = row["plan"]
            row["evidence"]["plan.json"] = save(folder / "plan.json", row["plan"])
        elif change == "summary":
            row["candidates"]["panel"]["other_nets"].append("fictional")
            summary["candidates"] = row["candidates"]
        else:
            raise AssertionError(change)
        row["evidence"]["comparison.json"] = save(folder / "comparison.json", summary)
    store_row(studio, row)
    assert project_hash(row["candidates"]["panel"]["project"]) == before
    return row


@pytest.mark.parametrize("change", ["text", "summary", "pose", "ref", "drop", "origin"])
def test_reindexed_panel_with_unchanged_project_is_not_the_saved_decision(panel_review, change):
    studio, folder = panel_review
    row = reindex_panel(studio, folder, change)
    fresh = Studio(studio.root)
    opened = fresh.store.resume(folder.name)
    assert opened["stale"] and opened["warning"]
    assert opened["candidates"]["panel"]["project"] == row["candidates"]["panel"]["project"]
    with pytest.raises(StalePlan):
        fresh.review(folder.name, "accept", "panel", 0)
    assert fresh.store.head(row["key"]) == (0, None)


def test_already_accepted_panel_cannot_export_reindexed_brief(panel_review):
    studio, folder = panel_review
    run = studio.review(folder.name, "accept", "panel", 0)
    reindex_panel(studio, folder, "text")
    fresh = Studio(studio.root)
    with pytest.raises(StalePlan):
        fresh.store.editable_copy(folder.name, run["generation"], "panel")
    assert not (studio.root / "editable").exists()
    restored = fresh.review(folder.name, "rollback", generation=run["generation"])
    assert restored["status"] == "rolled_back"
    assert fresh.store.resume(folder.name)["stale"]
