"""A design opened for editing must never become mutable review evidence."""

import json
import stat
from pathlib import Path
from shutil import copytree

import pytest

from eda_persona_layout.boardfit import store
from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import StalePlan, file_hash, project_hash, verify_review
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.web.boardfit import PanelWorkspace


@pytest.fixture(scope="module")
def origin(tmp_path_factory):
    studio = Studio(tmp_path_factory.mktemp("initial") / "template")
    draft = studio.open_template("single", reuse=True)
    plan = studio.plan(draft, "保留原壳")
    result = studio.confirm(plan["id"])
    return Path(result["baseline"]["project"]).parent


@pytest.fixture
def chosen(origin, tmp_path):
    initial = copytree(origin, tmp_path / "原板 留样")
    index = next(initial.rglob("*.eprj3"))
    source = index.parent
    attachment = source / "装配 备注" / "尺寸.bin"
    attachment.parent.mkdir()
    attachment.write_bytes(b"opaque-head\xff\x00")
    shell = initial / "enclosure_spec.json"
    shell.write_text(shell.read_text(encoding="utf8"), encoding="utf-16")
    sheet = next(source.rglob("*.esch2"))
    sheet.chmod(stat.S_IREAD)
    hashes = project_hash(source), file_hash(shell)
    ws = PanelWorkspace(tmp_path / "评审")
    app = ws.studio
    draft = app.open_project(index, shell)
    plan = app.plan(draft, "仅允许移动 C3", zones=[B_ZONE])
    preview = app.confirm(plan["id"])
    request = {"id": preview["id"], "generation": preview["generation"], "choice": "local"}
    with pytest.raises(StalePlan):
        ws.handle("editable-copy", request)
    assert not (app.root / "editable").exists()
    accepted = app.review(preview["id"], "accept", "local")
    request["generation"] = accepted["generation"]
    yield ws, request, accepted
    assert hashes == (project_hash(source), file_hash(shell))
    assert not sheet.stat().st_mode & stat.S_IWRITE
    # Read-only flags must not prevent cleanup of the disposable test tree.
    for path in tmp_path.rglob("*.esch2"):
        path.chmod(stat.S_IWRITE | stat.S_IREAD)


def test_editable_copy_keeps_archive_and_rollback_independent(chosen, monkeypatch):
    ws, request, review = chosen
    app = ws.studio
    with pytest.raises(StalePlan):
        ws.handle("editable-copy", dict(request, choice="full"))
    with pytest.raises(ValueError):
        ws.handle("editable-copy", dict(request, path=review["current_project"]))
    events = app.store.events(review["key"])
    new = ws.handle("editable-copy", request)
    index = Path(new["project"])
    assert index.suffix == ".eprj3" and index.is_relative_to(app.root / "editable")
    assert project_hash(index) == review["current_hash"] == new["hash"]
    design, copper = read_verified(index)
    assert not copper["unrouted_pairs"] and len(design.components) == 24
    bundle = index.parent.parent
    receipt = json.loads((bundle / "handoff.json").read_bytes())
    assert bundle / receipt["index"] == index
    assert file_hash(bundle / "original-shell.json") == receipt["shell_hash"]
    assert set(receipt["attachments"]) == {
        "constraints.json",
        "original-shell.json",
        "enclosure_spec.json",
    }
    for name, expected in receipt["attachments"].items():
        assert file_hash(bundle / name) == expected
    assert (index.parent / "装配 备注/尺寸.bin").read_bytes() == b"opaque-head\xff\x00"
    for path in (index, next(index.parent.rglob("*.esch2")), next(index.parent.rglob("*.epcb2"))):
        assert path.stat().st_mode & stat.S_IWRITE
        path.write_bytes(path.read_bytes() + b"\n")
    edited = project_hash(index)
    assert edited != new["hash"]
    another = PanelWorkspace(app.root).handle("editable-copy", request)
    assert another["project"] != new["project"]
    assert project_hash(another["project"]) == review["current_hash"]
    occupied = []
    install = store.install_new_directory

    def collision(stage, destination):
        destination.mkdir()
        marker = destination / "already-open"
        marker.write_bytes(b"preserve")
        occupied.append(marker)
        install(stage, destination)

    with monkeypatch.context() as rollback:
        rollback.setattr(store, "install_new_directory", collision)
        with pytest.raises(FileExistsError):
            ws.handle("editable-copy", request)
    assert occupied[0].read_bytes() == b"preserve"
    assert list(occupied[0].parent.iterdir()) == occupied
    assert not list((app.root / "editable").glob(".stage-*"))
    assert app.store.events(review["key"]) == events
    verify_review(app.store.get(review["id"]))
    state = app.review(review["id"], "rollback")
    assert state["current_hash"] == review["inputs"]["source_hash"]
    with pytest.raises(StalePlan):
        ws.handle("editable-copy", request)
    assert project_hash(index) == edited


def test_copy_io_failure_and_rollback_during_staging_never_publish(chosen, monkeypatch):
    ws, request, review = chosen
    app = ws.studio

    def failed(*args):
        raise OSError("full")

    real = store.copyfile
    monkeypatch.setattr(store, "copyfile", failed)
    with pytest.raises(OSError, match="full"):
        ws.handle("editable-copy", request)
    assert not list((app.root / "editable").iterdir())

    def intervened(*args):
        monkeypatch.setattr(store, "copyfile", real)
        Studio(app.root).review(review["id"], "rollback")
        return real(*args)

    monkeypatch.setattr(store, "copyfile", intervened)
    with pytest.raises(StalePlan):
        ws.handle("editable-copy", request)
    assert not list((app.root / "editable").iterdir())
    assert app.store.get(review["id"])["status"] == "rolled_back"
