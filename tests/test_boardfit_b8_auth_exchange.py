"""A deterministic fixture report is not a transferrable write authorization."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event

import pytest

from eda_persona_layout.boardfit import b5_review, workflow
from eda_persona_layout.boardfit.b5_examples import B5_TEXT, make_original
from eda_persona_layout.boardfit.b5_review import rank_fixture, select_fixture
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.web.b5_workspace import B5Workspace


@pytest.fixture(scope="module")
def fixture_source(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("fixture"))


@pytest.fixture
def direct(fixture_source, tmp_path):
    with format_edition(None):
        studio = Studio(tmp_path / "work")
        draft = studio.open_project(*fixture_source)
        ranking = rank_fixture(studio, draft)
        yield studio, draft, ranking
        assert not studio._plans and not studio.root.exists()
        assert project_hash(draft.source) == draft.source_hash


@pytest.mark.parametrize("action", ["withdraw", "protection", "rerank", "restart", "archive"])
def test_direct_comparison_cannot_reissue_an_obsolete_scope(direct, action):
    studio, draft, old = direct
    if action == "withdraw":
        current = rank_fixture(studio, draft, B5_TEXT + "本单已撤销。")
        assert current["scope"]["preview_only"]
    elif action == "protection":
        rank_fixture(studio, draft, protected=["VBUS"])
    elif action == "rerank":
        current = rank_fixture(studio, draft)
        assert current["review_digest"] == old["review_digest"]
    elif action == "restart":
        studio = Studio(studio.root)
    else:
        old = json.loads(json.dumps(old))
    try:
        with pytest.raises(StalePlan, match="比选"):
            select_fixture(studio, draft, old, "shift", approve_scope=True)
    finally:
        studio.discard_replacements(draft)


def test_stale_report_cannot_cancel_a_newer_approved_choice(direct):
    studio, draft, old = direct
    fresh = rank_fixture(studio, draft)
    current = select_fixture(studio, draft, fresh, "direct", approve_scope=True)
    try:
        with pytest.raises(StalePlan, match="比选"):
            select_fixture(studio, draft, old, "shift", approve_scope=True)
        assert current["id"] in studio._plans
    finally:
        studio.discard_replacements(draft)


def test_late_choice_cannot_supersede_another_candidate_of_same_comparison(direct, monkeypatch):
    studio, draft, ranking = direct
    entered, release = Event(), Event()
    validate = b5_review.validate_ranking

    def delayed(*args, **kwargs):
        if not entered.is_set():
            entered.set()
            assert release.wait(30)
        return validate(*args, **kwargs)

    monkeypatch.setattr(b5_review, "validate_ranking", delayed)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            slow = pool.submit(select_fixture, studio, draft, ranking, "shift", approve_scope=True)
            try:
                assert entered.wait(10)
                fresh = select_fixture(studio, draft, ranking, "direct", approve_scope=True)
            finally:
                release.set()
            with pytest.raises(StalePlan):
                slow.result(timeout=20)
        assert list(studio._plans) == [fresh["id"]]
    finally:
        studio.discard_replacements(draft)


def test_stripping_browser_revision_does_not_turn_it_into_a_fresh_comparison(direct):
    studio, draft, _ = direct
    rank = rank_fixture(studio, draft, comparison_id="live-session")
    studio.discard_replacements(draft)
    del rank["comparison_id"]
    rank["review_digest"] = digest(
        {k: v for k, v in rank.items() if k not in ("review_digest", "advice")}
    )
    try:
        with pytest.raises(StalePlan, match="比选"):
            select_fixture(studio, draft, rank, "direct", approve_scope=True)
    finally:
        studio.discard_replacements(draft)


def test_direct_slow_rank_is_rejected_after_a_new_order(direct, monkeypatch):
    studio, draft, _ = direct
    seen, release = Event(), Event()
    real = b5_review.read_advice

    def delayed(text, model):
        if text == B5_TEXT:
            seen.set()
            assert release.wait(20)
        return real(text, model)

    monkeypatch.setattr(b5_review, "read_advice", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        slow = pool.submit(rank_fixture, studio, draft)
        try:
            assert seen.wait(10)
            current = rank_fixture(studio, draft, B5_TEXT + "写入权限为无。")
        finally:
            release.set()
        with pytest.raises(StalePlan, match="比选"):
            slow.result(timeout=20)
    assert current["scope"]["preview_only"]


def _params(view):
    return {k: view[k] for k in ("session", "revision")}


def _rank(desk, start, text):
    return desk.handle(
        "b5-rank", {**_params(start), "text": text, "protected": [], "use_model": False}
    )


def _preview(view, key="direct", request="a"):
    return {
        **_params(view),
        "review_digest": view["ranking"]["review_digest"],
        "key": key,
        "request_id": request * 32,
        "approve_scope": True,
    }


def _save(view, offered):
    return {**_params(view), **{k: offered[k] for k in ("id", "approval_digest")}}


def test_stale_preview_retry_does_not_cancel_a_newer_session_choice(tmp_path):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "desk")
        view = desk.handle("b5-open", {})
        first = desk.handle("b5-preview", _preview(view))
        newer = desk.handle("b5-preview", _preview(view, "shift", "b"))
        with pytest.raises(StalePlan):
            desk.handle("b5-preview", _preview(view))
        assert list(desk.studio._plans) == [newer["id"]]
        with pytest.raises(StalePlan):
            desk.handle("b5-save", _save(view, first))
        assert desk.handle("b5-discard", {**_params(view), "id": newer["id"]})["discarded"]


def test_mismatched_session_must_consume_the_matching_confirmation(tmp_path):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "desk")
        view = desk.handle("b5-open", {})
        offered = desk.handle("b5-preview", _preview(view))
        session = desk.sessions[view["session"]]
        session.review_digest = "0" * 64
        with pytest.raises(StalePlan):
            desk.handle("b5-save", _save(view, offered))
        session.review_digest = view["ranking"]["review_digest"]
        assert not desk.studio._plans and session.preview is None
        with pytest.raises(StalePlan):
            desk.handle("b5-save", _save(view, offered))


def test_duplicate_submission_does_not_displace_a_successful_publication(tmp_path, monkeypatch):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "desk")
        view = desk.handle("b5-open", {})
        offered = desk.handle("b5-preview", _preview(view))
        gate = workflow.require_plan
        entered, release = Event(), Event()

        def delayed(*args, **kwargs):
            entered.set()
            assert release.wait(30)
            return gate(*args, **kwargs)

        monkeypatch.setattr(workflow, "require_plan", delayed)
        with ThreadPoolExecutor(max_workers=2) as pool:
            # Preserve format_edition(None) in the thread that writes the candidate.
            first = pool.submit(copy_context().run, desk.handle, "b5-save", _save(view, offered))
            try:
                assert entered.wait(10)
                duplicate = pool.submit(
                    copy_context().run, desk.handle, "b5-save", _save(view, offered)
                )
                with pytest.raises(StalePlan):
                    duplicate.result(timeout=6)
            finally:
                release.set()
            saved = first.result(timeout=45)
        assert saved["id"] == offered["id"] and saved["status"] == "pending"
        assert len(desk.studio.store.history()) == 1
        assert not desk.studio._plans and not desk.studio._active


@pytest.mark.parametrize("later", ["cancel", "different"])
def test_browser_can_replace_or_cancel_a_preview_during_validation(tmp_path, monkeypatch, later):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "desk")
        view = desk.handle("b5-open", {})
        entered, release = Event(), Event()
        validate = b5_review.validate_ranking

        def delayed(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                assert release.wait(30)
            return validate(*args, **kwargs)

        monkeypatch.setattr(b5_review, "validate_ranking", delayed)
        with ThreadPoolExecutor(max_workers=2) as pool:
            slow = pool.submit(desk.handle, "b5-preview", _preview(view))
            try:
                assert entered.wait(10)
                if later == "cancel":
                    ref = {**_params(view), "request_id": "a" * 32}
                    canceled = pool.submit(desk.handle, "b5-discard", ref)
                    assert canceled.result(timeout=6)["discarded"]
                else:
                    latest = pool.submit(desk.handle, "b5-preview", _preview(view, "shift", "b"))
                    current = latest.result(timeout=6)
            finally:
                release.set()
            with pytest.raises(StalePlan):
                slow.result(timeout=20)
        if later == "different":
            assert list(desk.studio._plans) == [current["id"]]
            desk.handle("b5-discard", {**_params(view), "id": current["id"]})
        assert not desk.studio._plans and not desk.studio._inflight


@pytest.mark.parametrize("later", ["b5-edit", "b5-discard", "b5-decline"])
def test_revocation_during_save_preflight_cannot_publish_a_candidate(tmp_path, monkeypatch, later):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "desk")
        view = desk.handle("b5-open", {})
        offered = desk.handle("b5-preview", _preview(view))
        gate = workflow.require_plan
        entered, release = Event(), Event()

        def delayed(*args, **kwargs):
            entered.set()
            assert release.wait(30)
            return gate(*args, **kwargs)

        monkeypatch.setattr(workflow, "require_plan", delayed)
        with ThreadPoolExecutor(max_workers=2) as pool:
            slow = pool.submit(copy_context().run, desk.handle, "b5-save", _save(view, offered))
            try:
                assert entered.wait(10)
                ref = _params(view)
                if later == "b5-discard":
                    ref["id"] = offered["id"]
                newer = pool.submit(desk.handle, later, ref)
                assert newer.result(timeout=6)
            finally:
                release.set()
            with pytest.raises(StalePlan):
                slow.result(timeout=20)
        assert not desk.studio.store.history()
        assert not (desk.studio.root / offered["id"]).exists()
        assert not desk.studio._plans and not desk.studio._active


def test_malformed_edit_cannot_silently_drop_named_or_documentary_requirements(tmp_path):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "desk")
        start = desk.handle("b5-open", {})
        waiting = _rank(desk, start, "J1 换型。需客户邮件同意后才允许在新副本中更换。")
        assert waiting["ranking"]["scope"]["preview_only"]
        with pytest.raises(ValueError):
            desk.handle("b5-edit", {**_params(waiting), "amend": False})
        with pytest.raises(ValueError, match="依据|条件|审批"):
            _rank(desk, waiting, "J1 换型。现在允许在新副本中更换。")
        assert not desk.studio._plans


def test_standalone_full_order_replaces_an_old_one_without_inheriting_its_authority(tmp_path):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "desk")
        start = desk.handle("b5-open", {})
        old = _rank(desk, start, "J1 换型。需主管邮件同意后再操作。")
        assert old["ranking"]["scope"]["preview_only"]
        current = _rank(desk, old, "J1 原位换型。已批准在合成副本中更换。")
        assert not current["ranking"]["scope"]["preview_only"]
        assert old["revision"] != current["revision"]
        assert old["ranking"]["review_digest"] != current["ranking"]["review_digest"]
        assert not desk.studio._plans


@pytest.mark.parametrize("replacement", ["cancel", "readonly"])
def test_workbench_revokes_while_model_is_still_thinking(tmp_path, monkeypatch, replacement):
    with format_edition(None):
        desk = B5Workspace(tmp_path / "desk")
        start = desk.handle("b5-open", {})
        entered, release = Event(), Event()
        real = b5_review.read_advice

        def delayed(text, model):
            if text == B5_TEXT:
                entered.set()
                assert release.wait(30)
            return real(text, model)

        monkeypatch.setattr(b5_review, "read_advice", delayed)
        with ThreadPoolExecutor(max_workers=2) as pool:
            old = pool.submit(_rank, desk, start, B5_TEXT)
            try:
                assert entered.wait(15)
                if replacement == "cancel":
                    newer = pool.submit(desk.handle, "b5-decline", _params(start))
                    assert newer.result(timeout=10)["declined"]
                else:
                    newer = pool.submit(_rank, desk, start, "J1 换型。本单已撤销。")
                    view = newer.result(timeout=10)
                    assert view["ranking"]["scope"]["preview_only"]
            finally:
                release.set()
            with pytest.raises(StalePlan, match="比选|失效|重启|更新"):
                old.result(timeout=30)
        assert not desk.studio._plans and not desk.studio._inflight
