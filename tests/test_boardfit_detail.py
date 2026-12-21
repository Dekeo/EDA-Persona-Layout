"""Review drawings must use the approved byte sequence and the current transaction."""

import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit import store
from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import StalePlan, verify_artifact
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
from eda_persona_layout.web.boardfit import PanelWorkspace


@pytest.fixture(scope="module")
def record(tmp_path_factory):
    studio = Studio(tmp_path_factory.mktemp("copies"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
        )
        draft = studio.open_template("single", reuse=True)
        run = studio.confirm(studio.plan(draft, "避开横梁", zones=[B_ZONE])["id"])
    return studio.root, run


@pytest.fixture
def review(record):
    root, run = record
    return PanelWorkspace(root), {"id": run["id"], "choice": "local"}, run


def changed_width(document):
    docs = parse_document_blocks(document.decode("utf-8"))
    wire = next(docs[-1].active("LINE"))[1]
    wire["width"] += 1
    return serialize_document_blocks(docs).encode()


@pytest.mark.parametrize("which", ["before", "after", "diff", "comparison", "index"])
def test_transient_file_replacement_cannot_enter_the_drawing_cache(review, monkeypatch, which):
    app, params, run = review
    target = Path(run["candidates"]["local"]["project"])
    base = Path(run["baseline"]["project"])
    path = {
        "before": next(base.rglob("*.epcb2")),
        "after": next(target.rglob("*.epcb2")),
        "index": next(target.glob("*.eprj3")),
        "diff": target.parent / "diff.json",
        "comparison": target.parent.parent / "comparison.json",
    }[which]
    original = path.read_bytes()
    alternate = changed_width(original) if path.suffix == ".epcb2" else original + b" "
    read = Path.read_bytes

    def temporary(file):
        if file != path:
            return read(file)
        file.write_bytes(alternate)
        try:
            return read(file)
        finally:
            file.write_bytes(original)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", temporary)
        with pytest.raises(StalePlan):
            app.handle("detail", params)
    assert path.read_bytes() == original
    assert app.handle("detail", params) == PanelWorkspace(app.studio.root).handle("detail", params)


def test_warm_drawings_are_independent_and_every_request_rechecks_the_disk(review, monkeypatch):
    app, params, run = review
    first = app.handle("detail", params)
    key = first["after"]["copper"]["tracks"][0]
    expected = key["width"]
    key["width"] = -3
    candidate = Path(run["candidates"]["local"]["project"])
    paths = [next(candidate.rglob("*.epcb2")), candidate.parent / "diff.json"]
    monkeypatch.setattr(Eprj3IO, "read", staticmethod(lambda *a, **kw: pytest.fail("reparsed")))
    for path in paths:
        original = path.read_bytes()
        try:
            path.write_bytes(original + b" ")
            with pytest.raises(StalePlan):
                app.handle("detail", params)
        finally:
            path.write_bytes(original)
    with ThreadPoolExecutor(max_workers=3) as pool:
        repeated = list(pool.map(lambda _: app.handle("detail", params), range(6)))
    assert all(v["after"]["copper"]["tracks"][0]["width"] == expected for v in repeated)
    assert repeated[0]["after"] is not repeated[1]["after"]


@pytest.mark.parametrize("kind", ["full", "keep"])
@pytest.mark.parametrize("damage", ["missing", "trace"])
def test_valid_local_cannot_mask_a_damaged_alternative(review, kind, damage):
    app, params, run = review
    before = app.handle("detail", params)
    other = Path(run["candidates"][kind]["project"])
    path = other.parent / "diff.json" if damage == "missing" else next(other.rglob("*.epcb2"))
    content = path.read_bytes()
    try:
        if damage == "missing":
            path.unlink()
        else:
            path.write_bytes(changed_width(content))
        with pytest.raises(StalePlan, match=kind):
            app.handle("detail", params)
        archived = PanelWorkspace(app.studio.root).handle("resume", params)
        assert archived["stale"] and kind in archived["evidence_error"]
        with pytest.raises(StalePlan, match=kind):
            app.handle("review", dict(params, action="accept", generation=run["generation"]))
    finally:
        path.write_bytes(content)
    assert app.handle("detail", params) == before
    record = app.handle("resume", params)
    assert not record.get("evidence_error") and not record["stale"]


def test_legacy_measurements_and_bounded_eviction(review):
    app, _, run = review
    base = run["baseline"]
    manifest = verify_artifact(base)

    def source(label):
        data = app._drawing(base, manifest, {"C3": {"height_mm": 5.5, "source": label}})
        return next(p["height_source"] for p in data["parts"] if p["ref"] == "C3")

    assert source("装配清单") == "装配清单"
    app._drawing_limit = sum(map(len, app._drawings.values())) + 100
    assert source("现场实测") == "现场实测"
    assert len(app._drawings) == 1
    assert source("装配清单") == "装配清单"


def test_evidence_is_flat_local_and_cannot_read_an_alternate_stream(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    spec = folder / "spec"
    outer = tmp_path / "diff.json"
    outer.write_bytes(b"{}")
    for name in ("../diff.json", r"..\diff.json", str(outer), "diff.json:stream", "x\x00", "."):
        with pytest.raises(StalePlan, match="同一目录"):
            store._verify_sidecars(spec, {name: store.file_hash(outer)})


def test_directory_replacement_even_with_identical_evidence_is_rejected(tmp_path, monkeypatch):
    folder = tmp_path / "proof"
    folder.mkdir()
    target = folder / "report.json"
    target.write_bytes(b"{}")
    expected = {target.name: store.file_hash(target)}
    original = store.file_hash

    def switch(path):
        result = original(path)
        folder.rename(tmp_path / "original")
        folder.mkdir()
        target.write_bytes(b"{}")
        return result

    monkeypatch.setattr(store, "file_hash", switch)
    with pytest.raises(StalePlan, match="评审目录"):
        store._verify_sidecars(folder / "spec", expected)


def test_no_reads_via_reparse_points(tmp_path, monkeypatch):
    original = Path.lstat
    target = tmp_path / "diff.json"
    target.write_bytes(b"{}")

    def info(path):
        data = original(path)
        if path == target:
            return SimpleNamespace(
                st_mode=data.st_mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
        return data

    monkeypatch.setattr(Path, "lstat", info)
    monkeypatch.setattr(store, "file_hash", lambda p: pytest.fail("followed a reparse point"))
    with pytest.raises(StalePlan, match="diff.json"):
        store._verify_sidecars(tmp_path / "spec", {target.name: "unknown"})


def test_single_read_drives_saved_checks_and_does_not_leak_io_metadata(review, monkeypatch):
    _, _, run = review
    count = 0
    read = Eprj3IO.read

    def observe(*a, **kw):
        nonlocal count
        count += 1
        return read(*a, **kw)

    monkeypatch.setattr(Eprj3IO, "read", staticmethod(observe))
    design, copper = read_verified(run["candidates"]["local"]["project"])
    assert count == 1 and not copper["unrouted_pairs"]
    assert "read_hashes" not in design.model_dump_json()
    assert {p.suffix for p in design._eprj3_source.read_hashes} >= {
        ".eprj3",
        ".ecfg",
        ".esch2",
        ".epcb2",
    }


def test_commit_during_drawing_has_one_consistent_status_and_timeline(review, monkeypatch):
    app, params, run = review
    other = Studio(app.studio.root)
    draw = app._drawing
    committed = False

    def interleave(*args):
        nonlocal committed
        result = draw(*args)
        if not committed:
            other.review(run["id"], "accept", "full", 0)
            committed = True
        return result

    with monkeypatch.context() as patch:
        patch.setattr(app, "_drawing", interleave)
        snapshot = app.handle("detail", params)
    assert snapshot["review"] == {
        "status": "accepted",
        "choice": "full",
        "generation": 1,
        "stale": False,
    }
    assert snapshot["events"][-1]["action"] == "accept"
    other.review(run["id"], "rollback", generation=1)
    restored = app.handle("detail", params)
    assert restored["review"] == {
        "status": "rolled_back",
        "choice": "full",
        "generation": 2,
        "stale": False,
    }
    assert restored["events"][-1]["action"] == "rollback"
    assert restored["after"] == snapshot["after"]
