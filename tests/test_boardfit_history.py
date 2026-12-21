"""Real revisions with small pages to exercise interleaved history and timeline reads."""

import pytest

from eda_persona_layout.boardfit import store
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.web.boardfit import PanelWorkspace


def test_history_and_events_survive_concurrent_insert_and_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    monkeypatch.setattr(store, "HISTORY_PAGE", 2)
    monkeypatch.setattr(store, "EVENTS_PAGE", 2)
    view = PanelWorkspace(tmp_path)

    def add(x, key=None):
        studio = Studio(tmp_path)
        base = studio.open_template("single", key=key)
        record = studio.confirm(studio.plan(base, f"S1 移到 ({x},45)")["id"])
        return studio.review(record["id"], "accept", "panel", base.generation)

    older = add(31)
    a = add(32)
    b = add(33, a["key"])
    page = view.handle("history", {})
    assert [item["id"] for item in page["reviews"]] == [b["id"], a["id"]]
    assert page["earlier"] == a["id"]
    recent = view.handle("detail", {"id": b["id"], "choice": "panel"})
    assert recent["earlier_seq"] == recent["events"][0]["seq"]
    assert len(recent["events"]) == 2
    all_before = view.studio.store.events(a["key"])
    other = Studio(tmp_path)
    other.review(b["id"], "rollback", generation=2)
    newest = add(34, a["key"])
    fresh = PanelWorkspace(tmp_path)
    assert fresh.handle("history", {})["reviews"][0]["id"] == newest["id"]
    old = view.handle("history", {"before": page["earlier"]})
    assert [r["id"] for r in old["reviews"]] == [older["id"]]
    assert old["earlier"] is None
    assert not fresh.handle("resume", {"id": older["id"]})["stale"]
    prior = fresh.handle("events", {"id": b["id"], "before": recent["earlier_seq"]})
    assert prior["earlier_seq"] is None and prior["events"] + recent["events"] == all_before
    with pytest.raises(ValueError, match="同一工作区"):
        fresh.handle("events", {"id": older["id"], "before": recent["earlier_seq"]})
    result = fresh.handle("resume", {"id": newest["id"]})
    events = result["events"]
    while result["earlier_seq"]:
        result = view.handle("events", {"id": a["id"], "before": result["earlier_seq"]})
        events = result["events"] + events
    assert events == other.store.events(a["key"])
    assert [e["action"] for e in events] == [
        "saved",
        "accept",
        "saved",
        "accept",
        "rollback",
        "saved",
        "accept",
    ]


def test_cursor_validation_is_read_only(tmp_path):
    view = PanelWorkspace(tmp_path / "work")
    assert view.handle("history", {}) == {"reviews": [], "earlier": None}
    for value in (True, -10, 0, 2**63, "123", None):
        with pytest.raises(ValueError, match="时间线"):
            view.handle("events", {"id": "test", "before": value})
    for value in (False, [], {}, 29, ""):
        with pytest.raises(ValueError, match="评审记录"):
            view.handle("history", {"before": value})
    assert not view.studio.root.exists()
