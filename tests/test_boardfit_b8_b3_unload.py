"""A B3 sheet is a separate preview owner until it hands confirmation to the panel."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from test_boardfit_b3_sources import _checked

from eda_persona_layout.boardfit.b3_examples import B3_TEXT
from eda_persona_layout.boardfit.store import StalePlan
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.web.boardfit import PanelWorkspace


def ticket(body, seq=1):
    return {"draft": body["draft"], "request_id": f"{seq:032x}"}


def confirm(panel, offer):
    return panel.handle("confirm", {k: offer[k] for k in ("id", "approval_digest")})


@pytest.fixture
def b3(tmp_path):
    with format_edition(None):
        panel = PanelWorkspace(tmp_path / "desk")
        draft = panel.handle("b3-open", {})["id"]
        body = {"draft": draft, "ref": "J1", "text": B3_TEXT, "approve_scope": True}
        for side, sample in (("old", "original"), ("new", "shift")):
            card = panel.handle("b3-load", {"draft": draft, "side": side, "example": sample})
            body[side] = _checked(card)
        yield panel, body


def assert_unchanged(panel):
    assert not panel.studio._plans
    # Opening the B3 case creates only the synthetic source.
    assert {p.name for p in panel.studio.root.iterdir()} == {"sources"}


def test_b3_navigation_revokes_the_issued_preview_before_confirm(b3):
    panel, body = b3
    marker = ticket(body)
    offered = panel.handle("b3-plan", body | marker)
    assert offered["id"] and offered["approval_digest"]
    assert panel.handle("discard", marker)["discarded"]
    with pytest.raises(ValueError, match="失效"):
        confirm(panel, offered)
    assert_unchanged(panel)


def test_preemptive_and_repeat_cancellation_of_b3_cannot_consume_a_newer_plan(b3):
    panel, body = b3
    first = ticket(body)
    panel.handle("discard", first)
    with pytest.raises(StalePlan):
        panel.handle("b3-plan", body | first)
    second = ticket(body, 2)
    plan = panel.handle("b3-plan", body | second)
    assert not panel.handle("discard", first)["discarded"]
    other = second | {"draft": "b" * 32}
    assert not panel.handle("discard", other)["discarded"]
    assert plan["id"] in panel.studio._plans
    assert panel.handle("discard", second)["discarded"]
    with pytest.raises(StalePlan):
        panel.handle("b3-plan", body | second)
    assert_unchanged(panel)


@pytest.mark.parametrize("phase", ["before_issue", "after_issue"])
def test_b3_cancel_during_material_checks_keeps_no_writable_handle(b3, monkeypatch, phase):
    panel, body = b3
    start, go = Event(), Event()
    original = panel.ports._plan
    issued = []

    def wait():
        start.set()
        assert go.wait(20)

    def gated(*args, **kwargs):
        if phase == "before_issue":
            wait()
        ready = original(*args, **kwargs)
        issued.append(ready)
        if phase == "after_issue":
            wait()
        return ready

    monkeypatch.setattr(panel.ports, "_plan", gated)
    marker = ticket(body)
    with ThreadPoolExecutor(2) as pool:
        job = pool.submit(panel.handle, "b3-plan", body | marker)
        try:
            assert start.wait(30)
            cancelled = pool.submit(panel.handle, "discard", marker).result(timeout=5)
        finally:
            go.set()
        assert cancelled["discarded"]
        with pytest.raises(StalePlan, match="取消|离开"):
            job.result(timeout=30)
    assert len(issued) == 1 and issued[0]["id"]
    with pytest.raises(ValueError, match="失效"):
        confirm(panel, issued[0])
    assert_unchanged(panel)


def test_b3_cannot_bind_two_offers_to_one_handle(b3):
    panel, body = b3
    marker = ticket(body)
    first = panel.handle("b3-plan", body | marker)
    with pytest.raises(StalePlan):
        panel.handle("b3-plan", body | marker)
    with pytest.raises(ValueError, match="失效"):
        confirm(panel, first)
    assert_unchanged(panel)


def test_preemptive_b3_cancel_only_targets_that_request_on_the_draft(b3):
    panel, body = b3
    marker = ticket(body)
    panel.handle("discard", marker)
    fresh = panel.handle("b3-plan", body | ticket(body, 2))
    with pytest.raises(StalePlan):
        panel.handle("b3-plan", body | marker)
    # Cancellation of a stale request cannot void another tab's later comparison.
    assert fresh["id"] in panel.studio._plans
    assert panel.handle("discard", ticket(body, 2))["discarded"]
    assert_unchanged(panel)
