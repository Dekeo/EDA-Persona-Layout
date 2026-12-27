"""Approval, disk integrity and the head version are independently required."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event

import pytest

from eda_persona_layout.boardfit import port_brief, store
from eda_persona_layout.boardfit.port_audit import recheck
from eda_persona_layout.boardfit.store import StalePlan, verify_review
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.web.b5_workspace import B5Workspace, review_view


def test_optional_explanatory_spans_do_not_rewrite_or_invalidate_prior_decisions():
    text = "原件请勿修改，现允许改动合成副本。"
    original = port_brief.write_permission(text, operation="reuse")
    assert original["allowed"]
    saved = {k: v for k, v in original.items() if k != "context"}
    snapshot = dict(saved)
    plan = {"mode": "reuse", "instruction": text, "write_permission": saved}
    store.require_write_instruction(plan)
    assert saved == snapshot
    with pytest.raises(StalePlan):
        store.require_write_instruction({**plan, "instruction": text + "刚才的授权已撤回。"})
    with pytest.raises(StalePlan):
        store.require_write_instruction({**plan, "write_permission": {**saved, "allowed": False}})


@pytest.fixture
def ordinary(tmp_path):
    with format_edition(None):
        studio = Studio(tmp_path / "ordinary")
        draft = studio.open_template("single")
        plan = studio.plan(draft, "按模板设计，S1 移到 (31,45)。")
        yield studio, draft, plan


def revoke_on_change(monkeypatch):
    blocked = Event()
    current = port_brief.write_permission

    def read(text, **options):
        return current(text + "本单已撤销。" if blocked.is_set() else text, **options)

    monkeypatch.setattr(port_brief, "write_permission", read)
    return blocked


def test_recheck_after_event_and_before_editable_handoff(ordinary, monkeypatch):
    studio, draft, plan = ordinary
    rid = plan["id"]
    studio.confirm(rid)
    ledger = studio.store
    actual = ledger._record
    blocked = revoke_on_change(monkeypatch)

    def revoke_after_staging(db, run, action):
        actual(db, run, action)
        if action == "accept":
            blocked.set()

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "_record", revoke_after_staging)
        with pytest.raises(StalePlan, match="撤销|失效"):
            studio.review(rid, "accept", "panel", 0)
    view = Studio(studio.root).store.resume(rid)
    assert view["historical_only"] and view["status"] == "pending"
    assert view["stale"] and "evidence_error" not in view
    assert [e["action"] for e in ledger.events(draft.key)] == ["saved"]
    verify_review(view)

    # The fixture now models a legitimate current acceptance. Policy changes
    # mid-copy, after the first check but before installation of the handoff.
    blocked.clear()
    accepted = studio.review(rid, "accept", "panel", 0)
    copyfile = store.copyfile

    def revoke_during_copy(*args, **kwargs):
        result = copyfile(*args, **kwargs)
        blocked.set()
        return result

    monkeypatch.setattr(store, "copyfile", revoke_during_copy)
    with pytest.raises(StalePlan, match="撤销|失效"):
        ledger.editable_copy(rid, accepted["generation"], "panel")
    assert not list((studio.root / "editable").iterdir())
    with pytest.raises(StalePlan, match="撤销|失效"):
        Studio(studio.root).store.editable_copy(rid, accepted["generation"], "panel")
    assert (
        studio.review(rid, "rollback", generation=accepted["generation"])["status"] == "rolled_back"
    )


def test_cancel_after_solve_before_database_publication(ordinary, monkeypatch):
    studio, draft, plan = ordinary
    rid = plan["id"]
    started, release = Event(), Event()
    original = studio.store.publish

    def delayed(run):
        started.set()
        assert release.wait(20)
        return original(run)

    monkeypatch.setattr(studio.store, "publish", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(copy_context().run, studio.confirm, rid)
        try:
            assert started.wait(90)
            later = studio.plan(draft, "仅分析，停止写入。")
            assert later["preview_only"] and "id" not in later
        finally:
            release.set()
        with pytest.raises(StalePlan, match="失效|取消"):
            future.result(timeout=30)
    assert not studio.store.history()
    assert not studio._plans
    assert not (studio.root / rid / "panel").exists()
    with pytest.raises(ValueError):
        studio.confirm(rid)


def test_strict_distinguishes_an_intact_exchange_from_an_expired_order(tmp_path, monkeypatch):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "b5")
        start = desk.handle("b5-open", {})
        handle = {key: start[key] for key in ("session", "revision")}
        rank = desk.handle(
            "b5-rank",
            {
                **handle,
                "text": "J1 沿板边最多可挪 0.320 mm。已批准在新副本里换型。",
                "protected": [],
                "use_model": False,
            },
        )
        handle["revision"] = rank["revision"]
        preview = desk.handle(
            "b5-preview",
            {
                **handle,
                "key": "direct",
                "review_digest": rank["ranking"]["review_digest"],
                "approve_scope": True,
            },
        )
        rid = preview["id"]
        saved = desk.handle(
            "b5-save",
            {**handle, "id": rid, "approval_digest": preview["approval_digest"]},
        )
        path = desk.studio.root / rid
        before = recheck(path, strict=True)
        assert before["review_integrity"]["passed"] and before["permission_recheck"]["passed"]
        assert before["passed"] and not saved["historical_only"]
        blocked = revoke_on_change(monkeypatch)
        blocked.set()
        later = recheck(path, strict=True)
        assert later["review_integrity"]["passed"] and later["byte_identical"]
        assert not later["permission_recheck"]["passed"] and not later["passed"]
        assert "重新比选" in later["permission_recheck"]["next_step"]
        view = review_view(desk.studio, rid)
        assert view["historical_only"] and view["stale"] and view["instruction"]
        assert "重新比选" in view["warning"]
        with pytest.raises(StalePlan):
            desk.studio.review(rid, "accept", "local", saved["generation"])
        assert desk.studio.store.get(rid)["status"] == "pending"
