"""Changes arriving during calculation and during a database transaction."""

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import (
    CheckpointDelayed,
    ReviewStorageError,
    ReviewStore,
    StalePlan,
    project_hash,
)
from eda_persona_layout.boardfit.workflow import Studio


@pytest.fixture
def original(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    from boardfit_stress import fixture

    return fixture(tmp_path / "original")


def test_stale_while_planning_does_not_issue_a_reviewable_token(original, tmp_path):
    project, shell = original
    released = Event()
    started = Event()

    def chat(*args, **kwargs):
        started.set()
        assert released.wait(10)
        return SimpleNamespace(parsed_json={})

    model = SimpleNamespace(config=SimpleNamespace(model="delayed-test"), chat=chat)
    studio = Studio(tmp_path / "review", model)
    draft = studio.open_project(project, shell)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(studio.plan, draft, "仅移动 C3", zones=[B_ZONE], model=True)
        assert started.wait(5)
        shell.write_bytes(shell.read_bytes() + b" ")
        released.set()
        with pytest.raises(StalePlan, match="原壳"):
            result.result(timeout=15)
    assert not studio._plans and not studio.root.exists()
    assert project_hash(project) == draft.source_hash


def test_inflight_confirm_cannot_publish_after_another_commit(original, tmp_path, monkeypatch):
    first = Studio(tmp_path / "review")
    second = Studio(first.root)
    source = first.open_project(*original)
    current = first.confirm(first.plan(source, "仅移动 C3", zones=[B_ZONE])["id"])
    other = second.open_project(*original)
    wider = {**B_ZONE, "bbox": {**B_ZONE["bbox"], "min_y": 18}}
    preview = second.plan(other, "仅移动 C3", zones=[wider])
    finished = Event()
    commit = Event()
    publish = second.store.publish

    def after_files(run):
        finished.set()
        assert commit.wait(25)
        return publish(run)

    monkeypatch.setattr(second.store, "publish", after_files)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(second.confirm, preview["id"])
        assert finished.wait(60)
        try:
            chosen = first.review(current["id"], "accept", "local", 0)
        finally:
            commit.set()
        with pytest.raises(StalePlan):
            future.result(timeout=20)
    restored = Studio(first.root)
    assert [r["id"] for r in restored.store.history()] == [current["id"]]
    assert restored.open_project(*original).base_hash == chosen["candidates"]["local"]["hash"]
    assert project_hash(original[0]) == source.source_hash
    assert [e["action"] for e in restored.store.events(source.key)] == ["saved", "accept"]


def test_late_changes_abort_database_writes_before_commit(original, tmp_path, monkeypatch):
    studio = Studio(tmp_path / "review")
    project, shell = original
    draft = studio.open_project(*original)
    profile = shell.read_bytes()

    def change(db, run, action):
        ReviewStore._record(db, run, action)
        shell.write_bytes(profile + b" ")

    with monkeypatch.context() as patch:
        patch.setattr(studio.store, "_record", change)
        with pytest.raises(StalePlan, match="原壳"):
            studio.confirm(studio.plan(draft, "只动 C3", zones=[B_ZONE])["id"])
    assert not studio.store.history()
    shell.write_bytes(profile)
    created = studio.confirm(studio.plan(draft, "只动 C3", zones=[B_ZONE])["id"])
    rid = created["id"]
    for generation, action in enumerate(("accept", "rollback")):
        events = studio.store.events(draft.key)
        mark = studio.store.checkpoint.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(studio.store, "_record", change)
            with pytest.raises(StalePlan, match="原壳"):
                studio.review(rid, action, "local", generation)
        assert studio.store.head(draft.key)[0] == generation
        assert studio.store.events(draft.key) == events
        assert studio.store.checkpoint.read_bytes() == mark
        shell.write_bytes(profile)
        assert studio.review(rid, action, "local", generation)["generation"] == generation + 1
    assert project_hash(project) == draft.source_hash


def test_lagging_checkpoint_reconciles_once_and_legacy_marker_upgrades(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    draft = app.open_template("single")
    row = app.confirm(app.plan(draft, "S1 移到 (31,45)")["id"])
    mark = json.loads(app.store.checkpoint.read_bytes())
    legacy = json.dumps({k: mark[k] for k in ("seq", "digest")}).encode()
    app.store.checkpoint.write_bytes(legacy)
    replace = os.replace

    def denied(source, target):
        if Path(target) == app.store.checkpoint:
            raise PermissionError("checkpoint held by reader")
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", denied)
        with pytest.raises(CheckpointDelayed, match="已提交"):
            app.review(row["id"], "accept", "panel", 0)
    assert not list(tmp_path.glob(".versions-*.tmp"))
    assert app.store.checkpoint.read_bytes() == legacy
    reopened = Studio(tmp_path)
    current = reopened.store.resume(row["id"])
    assert current["checkpoint_warning"] and current["status"] == "accepted"
    assert current["current_hash"] == row["candidates"]["panel"]["hash"]
    with pytest.raises(StalePlan):
        reopened.review(row["id"], "accept", "panel", 0)
    reverted = reopened.review(row["id"], "rollback", generation=1)
    assert reverted["current_hash"] == row["baseline"]["hash"]
    checkpoint = json.loads(app.store.checkpoint.read_bytes())
    assert checkpoint["schema"] == 2 and checkpoint["seq"] == 3
    assert not reopened.store.resume(row["id"]).get("checkpoint_warning")
    with closing(sqlite3.connect(app.store.path)) as db, db:
        db.execute("DELETE FROM templates WHERE workspace=?", (draft.key,))
    with pytest.raises(ReviewStorageError, match="模板基准索引"):
        reopened.open_template("single", key=draft.key)


def test_checkpoint_can_lag_across_workspaces_and_multiple_template_rollbacks(
    tmp_path, monkeypatch
):
    app = Studio(tmp_path / "workspace")
    original = app.open_template("single")
    other = app.open_template("single")
    first = app.confirm(app.plan(original, "S1 移到 (31,45)")["id"])
    mark = app.store.checkpoint.read_bytes()

    def held(_):
        raise PermissionError("held by a reader")

    def delayed(action, rid, operation):
        with pytest.raises(CheckpointDelayed):
            operation()
        assert app.store.checkpoint.read_bytes() == mark
        resumed = ReviewStore(app.root).resume(rid, include_events=True)
        assert resumed["checkpoint_warning"] and not resumed["stale"]
        assert resumed["events"][-1]["action"] == action
        assert project_hash(resumed["current_project"]) == resumed["current_hash"]
        return resumed

    def start(draft, x):
        p = app.plan(draft, f"S1 移到 ({x},45)")
        return delayed("saved", p["id"], lambda: app.confirm(p["id"]))

    def decide(row, action):
        return delayed(action, row["id"], lambda: app.review(row["id"], action, "panel"))

    with monkeypatch.context() as patch:
        patch.setattr(app.store, "_checkpoint", held)
        decide(first, "accept")
        sibling = start(other, 32)
        second = start(app.open_template("single", key=original.key), 32)
        decide(sibling, "reject")
        decide(second, "accept")
        decide(second, "rollback")
        restored = decide(first, "rollback")
        assert restored["current_hash"] == first["baseline"]["hash"]
        last = start(app.open_template("single", key=original.key), 31.5)
        decide(last, "accept")
    fresh = Studio(app.root)
    result = fresh.review(last["id"], "rollback")
    assert result["current_hash"] == first["baseline"]["hash"]
    assert fresh.store.head(original.key) == (6, None)
    assert not fresh.store.resume(last["id"]).get("checkpoint_warning")
    assert json.loads(app.store.checkpoint.read_bytes())["seq"] == 11
