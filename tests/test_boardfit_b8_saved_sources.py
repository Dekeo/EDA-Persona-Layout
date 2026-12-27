"""A cached fixture cannot prove the current content of a changed folder."""

from shutil import copytree

import pytest

from eda_persona_layout.boardfit import physical_evidence, verification
from eda_persona_layout.boardfit.physical_evidence import inspect_physical
from eda_persona_layout.boardfit.teaching_fixture import teaching_board
from eda_persona_layout.boardfit.verification import verify_kit_readback
from eda_persona_layout.eda.eprj3 import Eprj3IO


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return Eprj3IO.write(
        teaching_board(layer="bottom", angle=37), tmp_path_factory.mktemp("fresh"), create_only=True
    )


@pytest.fixture
def project(original, tmp_path):
    return copytree(original, tmp_path / original.name)


@pytest.mark.parametrize("suffix", ["epcb2", "esch2", "eprj3", "ecfg"])
@pytest.mark.parametrize("removed", [False, True])
def test_consumed_document_changed_after_import(project, suffix, removed):
    board = Eprj3IO.read(project)
    item = next(project.rglob("*." + suffix))
    if removed:
        item.rename(item.with_suffix(".away"))
    else:
        item.write_bytes(item.read_bytes() + b" ")
    report = inspect_physical(board)
    assert report["status"] == "conflict"
    assert report["checks"]["saved_sources"] == "failed"
    assert not report["physical_verified"]
    assert suffix in " ".join(report["errors"])
    with pytest.raises(ValueError, match=suffix):
        verify_kit_readback(board)
    assert item.is_file() != removed


def test_an_unrelated_note_does_not_replace_a_read_document(project):
    board = Eprj3IO.read(project)
    (project / "note.txt").write_text("This is not a drawing.", encoding="utf-8")
    assert inspect_physical(board)["status"] == "verified_fixture"
    assert verify_kit_readback(board)["saved_pad_count"] == 14


@pytest.mark.parametrize("probe", ["physical", "delivery"])
def test_edit_during_geometry_check_is_detected_before_success(project, monkeypatch, probe):
    board = Eprj3IO.read(project)
    item = next(project.rglob("*.epcb2"))
    original = item.read_bytes()
    module = physical_evidence if probe == "physical" else verification
    check = module.require_clearance

    def edit_after_geometry(*args, **kwargs):
        result = check(*args, **kwargs)
        item.write_bytes(original + b" ")
        return result

    monkeypatch.setattr(module, "require_clearance", edit_after_geometry)
    if probe == "physical":
        report = inspect_physical(board)
        assert report["status"] == "conflict"
        assert report["checks"]["saved_sources"] == "failed"
        assert not any(p["status"] == "verified_fixture" for p in report["parts"].values())
    else:
        with pytest.raises(ValueError, match="epcb2"):
            verify_kit_readback(board)
    assert item.read_bytes() == original + b" "
