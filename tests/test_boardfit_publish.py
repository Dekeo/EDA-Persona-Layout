"""Failure injection for Windows new-directory installs. Never use a real open project."""

import json
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda import eprj3
from eda_persona_layout.eda.eprj3 import Eprj3IO, install_new_directory


def denied(code):
    error = PermissionError("transient directory lock")
    error.winerror = code
    return error


@pytest.mark.parametrize(
    ("folder", "name"),
    [
        ("baseline", "enclosure_spec.json"),
        ("panel", "diff.json"),
        ("panel", "checks.json"),
        ("panel", "pcb_preview.svg"),
        ("panel", ".epcb2"),
    ],
)
def test_bytes_edited_after_writing_are_not_certified_by_publication(
    tmp_path, monkeypatch, folder, name
):
    studio = Studio(tmp_path)
    draft = studio.open_template("single")
    plan = studio.plan(draft, "S1 移到 (31,45)")
    directory = tmp_path / plan["id"] / folder
    write = Path.write_bytes
    touched = []

    def edited(path, content):
        result = write(path, content)
        if path.is_relative_to(directory) and name in (path.name, path.suffix):
            if name == "diff.json":
                data = json.loads(content)
                assert data["routing"]["changed_nets"]
                data["routing"]["changed_nets"] = []
                content = json.dumps(data).encode()
            elif name == "checks.json":
                data = json.loads(content)
                assert data["native_erc"] == "not_run"
                data["native_erc"] = "passed"
                content = json.dumps(data).encode()
            else:
                content += b" "
            write(path, content)
            touched.append(path)
        return result

    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    monkeypatch.setattr(Path, "write_bytes", edited)
    with pytest.raises(StalePlan):
        studio.confirm(plan["id"])
    assert len(touched) == 1 and not studio.store.history()
    assert studio.store.head(draft.key) == (0, None)


def test_retry_rename_only_and_verify_the_new_copy(tmp_path, monkeypatch):
    original = Path.rename
    attempts = []

    def locked(self, dest):
        if dest.parent.name == "panel":
            attempts.append((self, project_hash(self)))
            if len(attempts) <= 2:
                raise denied(5 if len(attempts) == 1 else 32)
        return original(self, dest)

    monkeypatch.setattr(Path, "rename", locked)
    studio = Studio(tmp_path)
    draft = studio.open_template("single")
    plan = studio.plan(draft, "D2 移到 (14,45)")
    run = studio.confirm(plan["id"])
    assert len(attempts) == 3 and len(set(attempts)) == 1
    result = run["candidates"]["panel"]
    assert result["hash"] == attempts[0][1]
    assert result["moved"] == ["D2", "R4"]
    assert result["other_nets"] == []
    assert not result["checks"]["unrouted_pairs"]
    dest = Path(result["project"])
    readback = Eprj3IO.read(dest)
    assert readback.get_component("D2").pcb_pos.x == 14
    with pytest.raises(FileExistsError, match="拒绝覆盖"):
        Eprj3IO.write(draft.design, dest.parent, create_only=True)
    assert project_hash(dest) == result["hash"]


def test_another_writer_claims_destination_during_retry(tmp_path, monkeypatch):
    src, dest = tmp_path / "stage", tmp_path / "claimed"
    src.mkdir()
    (src / "source").write_bytes(b"original")

    def claimed(self, target):
        target.mkdir()
        (target / "existing").write_bytes(b"untouched")
        raise denied(5)

    monkeypatch.setattr(Path, "rename", claimed)
    with pytest.raises(FileExistsError, match="拒绝覆盖"):
        install_new_directory(src, dest)
    assert (dest / "existing").read_bytes() == b"untouched"
    assert not (dest / "source").exists()
    assert (src / "source").read_bytes() == b"original"


@pytest.mark.parametrize(("code", "expected"), [(33, 6), (1314, 1)])
def test_sharing_retries_are_bounded_and_no_privileges_are_requested(
    tmp_path, monkeypatch, code, expected
):
    src, dest = tmp_path / "stage", tmp_path / "blocked"
    src.mkdir()
    attempts = []

    def permanent(self, target):
        attempts.append(target)
        raise denied(code)

    monkeypatch.setattr(Path, "rename", permanent)
    monkeypatch.setattr(eprj3.time, "sleep", lambda _seconds: None)
    with pytest.raises(PermissionError):
        install_new_directory(src, dest)
    assert attempts == [dest] * expected
    assert src.is_dir() and not dest.exists()
