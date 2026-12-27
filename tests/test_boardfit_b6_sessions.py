"""Changing an instruction must revoke even a still-rendered, pending or delayed plan."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from eda_persona_layout.boardfit import workflow
from eda_persona_layout.boardfit.b5_examples import B5_TEXT
from eda_persona_layout.boardfit.b5_review import fixture_pair, rank_fixture, select_fixture
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.web.b5_workspace import B5Workspace


@pytest.fixture
def desk(tmp_path):
    with format_edition(None):
        app = B5Workspace(tmp_path / "workspace")
        start = app.handle("b5-open", {})
        draft = app.sessions[start["session"]].draft
        yield app, start
        assert project_hash(draft.source) == draft.source_hash
        assert not list(app.studio.root.glob("*/local"))
        assert not app.studio._plans
        assert not app.studio._inflight


def sid(view):
    return {field: view[field] for field in ("session", "revision")}


def choose(app, view, old=None):
    return app.handle(
        "b5-preview",
        {
            **sid(view),
            "key": "shift",
            "review_digest": (old or view)["ranking"]["review_digest"],
            "approve_scope": True,
        },
    )


def confirmation(view, plan):
    return {**sid(view), "id": plan["id"], "approval_digest": plan["approval_digest"]}


def rerank(app, view):
    return app.handle(
        "b5-rank", {**sid(view), "text": B5_TEXT, "protected": [], "use_model": False}
    )


def test_first_edit_revokes_before_reranking_and_survives_refresh(desk):
    app, start = desk
    old = choose(app, start)
    changed = app.handle("b5-edit", sid(start))
    assert set(changed) == {"session", "revision", "requires_rank"}
    assert changed["requires_rank"] and changed["revision"] != start["revision"]
    assert not app.studio._plans
    recovered = app.handle("b5-refresh", sid(changed))
    assert recovered["requires_rank"] and recovered["revision"] != changed["revision"]
    assert recovered["ranking"]["scope"]["text"] == B5_TEXT
    for view in (start, changed, recovered):
        with pytest.raises(StalePlan):
            choose(app, view, start)
        with pytest.raises(StalePlan):
            app.handle("b5-save", confirmation(view, old))
        with pytest.raises(StalePlan):
            app.handle(
                "b5-sample",
                {
                    **sid(view),
                    "review_digest": start["ranking"]["review_digest"],
                    "key": "shift",
                    "um": None,
                },
            )
    fresh = rerank(app, recovered)
    assert fresh["ranking"]["scope"]["text"] == B5_TEXT
    assert fresh["ranking"]["review_digest"] != start["ranking"]["review_digest"]
    with pytest.raises(StalePlan):
        choose(app, fresh, start)
    new = choose(app, fresh)
    assert new["id"] != old["id"] and new["approval_digest"] != old["approval_digest"]
    app.handle("b5-discard", {**sid(fresh), "id": new["id"]})


def test_an_unexpected_edit_parameter_revokes_without_granting(desk):
    app, start = desk
    old = choose(app, start)
    with pytest.raises(ValueError, match="字段"):
        app.handle("b5-edit", {**sid(start), "approve_scope": True})
    assert not app.studio._plans
    with pytest.raises(StalePlan):
        choose(app, start)
    with pytest.raises(StalePlan):
        app.handle("b5-save", confirmation(start, old))
    assert rerank(app, start)["revision"] != start["revision"]


@pytest.mark.parametrize("field", ["extra", "missing"])
def test_an_invalid_save_consumes_the_matching_confirmation(desk, field):
    app, start = desk
    body = confirmation(start, choose(app, start))
    bad = dict(body)
    if field == "extra":
        bad["max_shift_mm"] = None
    else:
        del bad["approval_digest"]
    with pytest.raises(ValueError, match="字段"):
        app.handle("b5-save", bad)
    assert not app.studio._plans
    with pytest.raises(StalePlan):
        app.handle("b5-save", body)


def test_same_text_requires_fresh_review_on_every_submit(desk):
    app, start = desk
    fresh = rerank(app, start)
    assert fresh["ranking"]["review_digest"] != start["ranking"]["review_digest"]
    with pytest.raises(StalePlan):
        choose(app, fresh, start)


@pytest.mark.parametrize("change", ["edit", "decline", "new", "invalid", "restart"])
def test_old_workbench_comparison_cannot_be_used_directly_in_studio(desk, change):
    app, start = desk
    draft = app.sessions[start["session"]].draft
    studio = app.studio
    if change == "restart":
        studio = workflow.Studio(studio.root)
    elif change == "new":
        rerank(app, start)
    elif change == "invalid":
        with pytest.raises(ValueError):
            app.handle("b5-rank", {**sid(start), "text": "J1换型，但允许移动0.8cm"})
    else:
        app.handle("b5-" + change, sid(start))
    try:
        with pytest.raises(StalePlan, match="比选"):
            select_fixture(studio, draft, start["ranking"], "shift", approve_scope=True)
        assert not studio._plans
    finally:
        studio.discard_replacements(draft)


def test_a_late_comparison_cannot_reinstate_an_earlier_grant(desk, monkeypatch):
    from eda_persona_layout.boardfit import b5_review

    app, start = desk
    draft = app.sessions[start["session"]].draft
    studio = app.studio
    entered, release = Event(), Event()
    real = b5_review.read_advice

    def delayed(*args, **kwargs):
        result = real(*args, **kwargs)
        if not entered.is_set():
            entered.set()
            assert release.wait(30)
        return result

    monkeypatch.setattr(b5_review, "read_advice", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(rank_fixture, studio, draft, B5_TEXT, comparison_id="older")
        try:
            assert entered.wait(30)
            ranked = rank_fixture(studio, draft, "J1本次只能原位换型", comparison_id="newest")
        finally:
            release.set()
        with pytest.raises(StalePlan, match="比选"):
            waiting.result(timeout=30)
    still_current = select_fixture(studio, draft, ranked, "direct", approve_scope=True)
    studio.discard(still_current["id"])
    assert not studio._plans


@pytest.mark.parametrize("invalidate", ["text", "protection", "empty", "candidate"])
def test_current_digest_cannot_be_presented_with_a_different_submission(desk, invalidate):
    app, start = desk
    draft = app.sessions[start["session"]].draft
    studio = app.studio
    original = {
        "text": "J1换型，允许位移最多0.32毫米",
        "protection": "J1换型",
        "empty": "J1换型，本次只出分析报告",
        "candidate": "J1换型，只接受 BF-1001",
    }[invalidate]
    page = app.handle(
        "b5-rank",
        {
            **sid(start),
            "text": original,
            "protected": ["CC2"] if invalidate == "protection" else [],
            "use_model": False,
        },
    )
    try:
        with pytest.raises(StalePlan, match="比选"):
            studio.plan_replacement(
                draft,
                "J1换型",
                ref="J1",
                **fixture_pair("shift"),
                approve_scope=True,
                comparison_digest=page["ranking"]["review_digest"],
            )
        assert not studio._plans
    finally:
        studio.discard_replacements(draft)


def test_preview_shows_the_signed_basis_and_the_actual_operation(desk):
    app, start = desk
    plan = choose(app, start)
    app.handle("b5-discard", {**sid(start), "id": plan["id"]})
    assert plan["authorization_version"] == 2
    assert plan["basis_digest"] == digest(start["ranking"]["scope"]["basis"])
    operation = plan["operation"]
    assert operation["kind"] == "synthetic_copy"
    assert operation["ref"] == "J1" and len(operation["fixed_refs"]) == 23
    assert set(operation["protected_nets"]) == set(plan["protected"])
    assert set(operation["writable_nets"]).isdisjoint(plan["protected"])


@pytest.mark.parametrize("override", ["edit", "readonly", "newer"])
def test_concurrent_assessment_cannot_reissue_cancelled_authority(desk, monkeypatch, override):
    app, start = desk
    draft = app.sessions[start["session"]].draft
    studio = app.studio
    reached, resume = Event(), Event()
    real = workflow.assess

    def delayed(*args, **kwargs):
        outcome = real(*args, **kwargs)
        if not reached.is_set():
            reached.set()
            assert resume.wait(30)
        return outcome

    def plan(text):
        return studio.plan_replacement(
            draft, text, ref="J1", **fixture_pair("shift"), approve_scope=True
        )

    monkeypatch.setattr(workflow, "assess", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(plan, B5_TEXT)
        try:
            assert reached.wait(30)
            if override == "edit":
                studio.discard_replacements(draft)
            elif override == "readonly":
                assert not plan("J1 停产，先给我报告，本轮只分析，不修改")["id"]
            else:
                newer = plan("J1 允许换型，最多移动0.32 mm")
                assert newer["id"]
        finally:
            resume.set()
        with pytest.raises(StalePlan):
            pending.result(timeout=30)
    if override == "newer":
        assert list(studio._plans) == [newer["id"]]
        studio.discard(newer["id"])
    assert not studio._plans
