"""The teaching command publishes new synthetic copies only. Rechecks are read-only."""

import json
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.eda.eprj3 import Eprj3IO


@pytest.fixture
def command(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import boardfit_b8_pads

    return boardfit_b8_pads


def _json(command, capsys, action, destination, *extra, code=0):
    option = "--out" if action == "build" else "--project"
    exit_code = command.main([action, option, str(destination), "--json", *extra])
    streams = capsys.readouterr()
    assert exit_code == code, streams
    return json.loads(streams.out)


@pytest.mark.parametrize("angle", [90, 37])
def test_build_and_verify_both_native_streams(command, tmp_path, capsys, angle):
    dest = tmp_path / "教学分接片"
    saved = _json(command, capsys, "build", dest, "--angle", str(angle), "--layer", "bottom")
    assert saved["status"] == "verified_fixture" and not saved["physical_verified"]
    assert saved["parts"]["X1"]["layer"] == "bottom"
    assert saved["parts"]["X1"]["rotation_deg"] == angle
    assert saved["counts"]["pads"] == 14 and saved["counts"]["unconnected"] == 2
    assert saved["checks"]["real_package"] == "not_run"
    assert saved["saved"] is True
    index = dest / (dest.name + ".eprj3")
    assert index.is_file()
    before = project_hash(dest)
    result = _json(command, capsys, "verify", index)
    assert not result["saved"] and result["checks"] == saved["checks"]
    assert result["parts"] == saved["parts"]
    assert project_hash(dest) == result["project_sha256"] == before == saved["project_sha256"]
    assert list(tmp_path.iterdir()) == [dest]


def test_refuse_existing_empty_or_occupied_destinations_before_planning(
    command, tmp_path, capsys, monkeypatch
):
    empty = tmp_path / "empty"
    empty.mkdir()
    project = Eprj3IO.write(template("single"), tmp_path)
    before = project_hash(project)
    monkeypatch.setattr(
        command, "teaching_board", lambda **kw: pytest.fail("planning is too early")
    )
    for path in (empty, project, project / "pcb" / "new"):
        result = _json(command, capsys, "build", path, code=1)
        assert not result["saved"] and result["errors"]
    assert not list(empty.iterdir())
    assert project_hash(project) == before


def test_only_confirmed_writes_survive_new_output_race(command, tmp_path, capsys, monkeypatch):
    dest = tmp_path / "collision"
    original = command.teaching_board

    def appeared(**kwargs):
        board = original(**kwargs)
        dest.mkdir()
        (dest / "user.txt").write_text("保留", encoding="utf8")
        return board

    monkeypatch.setattr(command, "teaching_board", appeared)
    row = _json(command, capsys, "build", dest, code=1)
    assert not row["saved"] and not row["physical_verified"]
    assert [p.name for p in dest.iterdir()] == ["user.txt"]
    assert (dest / "user.txt").read_text(encoding="utf8") == "保留"
    assert list(tmp_path.iterdir()) == [dest]


def test_recheck_declares_missing_sources_and_never_modifies_a_foreign_copy(
    command, tmp_path, capsys
):
    project = Eprj3IO.write(template("single"), tmp_path)
    before = project_hash(project)
    result = _json(command, capsys, "verify", project, code=3)
    assert result["status"] == "pending" and not result["physical_verified"]
    assert not result["saved"] and "U2.3" in str(result["pending"])
    assert project_hash(project) == before


def test_failed_post_export_verification_keeps_no_partial_project(
    command, tmp_path, capsys, monkeypatch
):
    def fail(_design):
        raise ValueError("复核故障")

    monkeypatch.setattr(command, "inspect_physical", fail)
    row = _json(command, capsys, "build", tmp_path / "not-saved", code=1)
    assert not row["saved"] and "复核故障" in str(row["errors"])
    assert not list(tmp_path.iterdir())


def test_recheck_refuses_malformed_external_input_without_side_files(command, tmp_path, capsys):
    path = tmp_path / (tmp_path.name + ".eprj3")
    path.write_bytes(b"{not-json")
    saved = project_hash(tmp_path)
    row = _json(command, capsys, "verify", tmp_path, code=1)
    assert not row["saved"] and not row["physical_verified"] and row["errors"]
    assert project_hash(tmp_path) == saved


def test_relocated_project_with_an_old_index_name_remains_read_only(
    command, tmp_path, capsys, monkeypatch
):
    parent = tmp_path / "relocated"
    for name in ("sch", "pcb"):
        (parent / name).mkdir(parents=True)
    index = parent / "old.eprj3"
    index.write_bytes(b"{}")
    monkeypatch.setattr(command, "teaching_board", lambda **kw: pytest.fail("unsafe destination"))
    for target in (parent / "fresh", parent / "pcb" / "fresh"):
        row = _json(command, capsys, "build", target, code=1)
        assert not row["saved"] and "工程" in str(row["errors"])
    assert index.read_bytes() == b"{}"
    assert {p.name for p in parent.rglob("*")} == {"sch", "pcb", "old.eprj3"}


@pytest.mark.parametrize("suffix", [".eprj3", ".epcb2", ".esch2"])
def test_extra_native_documents_cannot_issue_a_single_board_receipt(
    command, tmp_path, capsys, suffix
):
    root = tmp_path / "board"
    _json(command, capsys, "build", root)
    extra = root / ("extra" + suffix)
    extra.write_bytes(b"unread native document")
    saved = project_hash(root)
    row = _json(command, capsys, "verify", root, code=1)
    assert not row["saved"] and "extra" in str(row["errors"])
    assert project_hash(root) == saved


def test_verify_refuses_a_raced_document_even_if_the_bytes_are_restored(
    command, tmp_path, capsys, monkeypatch
):
    root = tmp_path / "board"
    _json(command, capsys, "build", root)
    saved = project_hash(root)
    read = Eprj3IO.read

    def changed(project):
        pcb = next(project.rglob("*.epcb2"))
        data = pcb.read_bytes()
        try:
            pcb.write_bytes(data + b"\n")
            return read(project)
        finally:
            pcb.write_bytes(data)

    monkeypatch.setattr(Eprj3IO, "read", changed)
    row = _json(command, capsys, "verify", root, code=1)
    assert not row["saved"] and row["errors"]
    assert project_hash(root) == saved
