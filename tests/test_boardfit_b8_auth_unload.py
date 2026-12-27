"""A tab may disappear after submission and before it learns the server's plan ID."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from eda_persona_layout.boardfit import workflow
from eda_persona_layout.boardfit.store import StalePlan
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.web.boardfit import PanelWorkspace


@pytest.fixture
def panel(tmp_path):
    with format_edition(None):
        desk = PanelWorkspace(tmp_path / "web")
        draft = desk.handle("open", {"mode": "reuse", "template": "single"})
        yield desk, {"draft": draft["id"], "request_id": "a" * 32}


def test_panel_cancel_by_client_request_does_not_need_response_id(panel):
    desk, ref = panel
    data = {**ref, "text": "保留原壳，仅允许移动 C3。"}
    offered = desk.handle("plan", data)
    assert desk.handle("discard", ref)["discarded"]
    with pytest.raises(ValueError, match="失效"):
        desk.handle("confirm", {"id": offered["id"]})
    with pytest.raises(StalePlan):
        desk.handle("plan", data)
    assert not desk.studio._plans and not desk.studio.root.exists()


def test_panel_preemptive_cancel_and_late_cancel_do_not_target_other_submissions(panel):
    desk, ref = panel
    desk.handle("discard", ref)
    with pytest.raises(StalePlan):
        desk.handle("plan", {**ref, "text": "保留原壳。"})
    other = {**ref, "request_id": "b" * 32}
    latest = desk.handle("plan", {**other, "text": "保持原壳。"})
    assert not desk.handle("discard", ref)["discarded"]
    assert latest["id"] in desk.studio._plans
    assert desk.handle("discard", other)["discarded"]


def test_preview_handle_exhaustion_cannot_leave_an_unrevocable_plan(panel):
    desk, ref = panel
    offered = desk.handle("plan", {**ref, "text": "保持原壳。"})
    for i in range(300):
        desk.handle("discard", {"draft": ref["draft"], "request_id": f"{i:032x}"})
    desk.handle("discard", ref)
    assert offered["id"] not in desk.studio._plans
    assert len(desk._previews._entries) <= 256


def test_duplicate_client_handle_revokes_only_its_own_outstanding_preview(panel):
    desk, ref = panel
    prior = desk.handle("plan", {**ref, "text": "保留原壳。"})
    with pytest.raises(StalePlan):
        desk.handle("plan", {**ref, "text": "写入权限为无。"})
    assert prior["id"] not in desk.studio._plans
    newer = desk.handle("plan", {**ref, "request_id": "b" * 32, "text": "保持原壳。"})
    with pytest.raises(StalePlan):
        desk.handle("plan", {**ref, "text": "保留原壳。"})
    assert newer["id"] in desk.studio._plans
    desk.studio.discard(newer["id"])


def test_evicted_delayed_worker_cannot_bind_to_a_new_reservation(panel):
    desk, ref = panel
    requests = desk._previews
    owner = ref["draft"]
    stale = requests.reserve(owner, ref)
    for i in range(300):
        requests.cancel(owner, f"{i:032x}")
    current = requests.reserve(owner, ref)
    with pytest.raises(StalePlan):
        requests.bind(stale, "1" * 32)
    requests.bind(current, "2" * 32)
    assert requests.cancel(owner, ref["request_id"]) == (False, "2" * 32)


def test_panel_unload_during_model_preflight(panel, monkeypatch):
    desk, ref = panel
    entered, release = Event(), Event()
    read = workflow.extract

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(20)
        return read(*args, **kwargs)

    monkeypatch.setattr(workflow, "extract", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        slow = pool.submit(desk.handle, "plan", {**ref, "text": "只动 C3。"})
        try:
            assert entered.wait(10)
            desk.handle("discard", ref)
        finally:
            release.set()
        with pytest.raises(StalePlan):
            slow.result(timeout=20)
    assert not desk.studio._plans and not desk.studio.root.exists()


def test_exchange_unload_cancels_only_the_bound_session_and_revision(tmp_path):
    with format_edition(None):
        desk = PanelWorkspace(tmp_path / "web")
        start = desk.handle("b5-open", {})
        ref = {k: start[k] for k in ("session", "revision")}
        ref["request_id"] = "a" * 32
        request = {
            **ref,
            "review_digest": start["ranking"]["review_digest"],
            "key": "direct",
            "approve_scope": True,
        }
        offered = desk.handle("b5-preview", request)
        saved = {
            "session": ref["session"],
            "revision": ref["revision"],
            "id": offered["id"],
            "approval_digest": offered["approval_digest"],
        }
        assert desk.handle("b5-discard", ref)["discarded"]
        assert not desk.handle("b5-discard", ref)["discarded"]
        with pytest.raises(StalePlan):
            desk.handle("b5-save", saved)
        with pytest.raises(StalePlan):
            desk.handle("b5-preview", request)
        current = desk.handle("b5-preview", {**request, "request_id": "b" * 32})
        assert not desk.handle("b5-discard", ref)["discarded"]
        assert current["id"] in desk.b5.studio._plans
        assert desk.handle("b5-discard", {**ref, "request_id": "b" * 32})["discarded"]
        assert not desk.b5.studio._plans and not list(tmp_path.rglob("comparison.json"))
