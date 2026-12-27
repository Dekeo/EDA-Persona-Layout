"""Protect original projects and neighbours up to the actual directory install."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents import orchestrator
from eda_persona_layout.boardfit import store
from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.boardfit.store import output_path

NOTE = b"independent prior content"


@pytest.mark.parametrize("change", ["sibling", "link", "project", "other", "unstable", "network"])
def test_output_path_rechecks_a_transient_windows_extended_prefix(tmp_path, monkeypatch, change):
    # With two writers, the common parent can appear during Path.resolve().
    # On Windows this can leave a one-off extended prefix (error 3 then 2).
    folder = tmp_path / "runs"
    out = folder / "future"
    original = Path.resolve
    linked = store._linked
    samples = []

    def resolve(value, *args, **kwargs):
        if value != out:
            return original(value, *args, **kwargs)
        samples.append(value)
        if len(samples) == 1:
            (folder / "sibling").mkdir(parents=True)
            if change == "project":
                (folder / "runs.eprj3").write_bytes(NOTE)
            if change == "network":
                return Path(r"\\server\share")
            path = folder / "changed" if change == "other" else out
            return Path("\\\\?\\" + str(path))
        if change == "unstable":
            return Path("\\\\?\\" + str(out))
        return original(value, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(
        store,
        "_linked",
        lambda p: (change == "link" and bool(samples) and p == folder) or linked(p),
    )
    if change == "sibling":
        assert output_path(out) == out and len(samples) == 2
    else:
        with pytest.raises(ValueError):
            if change == "project":
                output_path(out)
            else:
                store.local_path(out, must_exist=False)
    assert (folder / "sibling").is_dir() and not out.exists()
    if change == "project":
        assert (folder / "runs.eprj3").read_bytes() == NOTE


@pytest.mark.parametrize("target", ["generation_review.json", "workflow_trace.json", "project"])
def test_no_file_or_directory_merge_after_the_final_check(tmp_path, monkeypatch, target):
    original = orchestrator.publish_files
    out = tmp_path / "chosen"
    out.mkdir()
    note = out / "readme.txt"
    note.write_bytes(NOTE)
    landed = []

    def claim(root, files, **kwargs):
        if root == out and not landed:
            if target == "project":
                part = next(p.parts[0] for p in files if p.suffix == ".eprj3")
                (out / part).mkdir()
                file = out / part / "note.txt"
            else:
                file = out / target
            file.write_bytes(NOTE)
            landed.append(file)
        return original(root, files, **kwargs)

    monkeypatch.setattr(orchestrator, "publish_files", claim)
    result, calls = generate(out, WISH, "modules")
    assert calls == 1 and len(landed) == 1
    assert landed[0].read_bytes() == note.read_bytes() == NOTE
    assert not result.ok and not native(out)
    assert not result.provider_info["generation"]["adopted"]


def test_old_project_with_nonmatching_index_stays_outside_output_tree(tmp_path):
    folder = tmp_path / "renamed_project"
    (folder / "sch").mkdir(parents=True)
    (folder / "pcb").mkdir()
    original = folder / "different.eprj3"
    original.write_bytes(NOTE)
    with pytest.raises(ValueError, match="工程"):
        output_path(folder / "reports" / "wish")
    assert original.read_bytes() == NOTE and not (folder / "reports").exists()


@pytest.mark.parametrize("existing", [False, True])
def test_check_copied_bytes_before_the_public_rename(tmp_path, monkeypatch, existing):
    out = tmp_path / "output"
    if existing:
        out.mkdir()
    write = Path.write_bytes
    faults = []

    def inject(path, data):
        count = write(path, data)
        if path.parent.name == "new" and path.name == "generation_review.json":
            write(path, data + b"!")
            faults.append(path)
        return count

    monkeypatch.setattr(Path, "write_bytes", inject)
    result, calls = generate(out, WISH, "modules")
    assert faults and calls == 1
    assert not result.ok and not native(out)
    assert not result.provider_info["generation"]["adopted"]


def test_preserve_unrelated_file_in_chosen_parent(tmp_path):
    note = tmp_path / "notes.txt"
    note.write_bytes(NOTE)
    result, calls = generate(tmp_path, WISH, "modules")
    assert result.ok and calls == 1, result.critic_report
    assert note.read_bytes() == NOTE and len(native(tmp_path)) == 3
    assert check_generation(tmp_path, WISH)["passed"]


def test_two_publishers_cannot_mix_evidence(tmp_path, monkeypatch):
    target = tmp_path / "chosen"
    target.mkdir()
    rendezvous = Barrier(2)
    original = orchestrator.publish_files

    def interleave(root, files, **kwargs):
        if root == target and any(x.suffix == ".eprj3" for x in files):
            rendezvous.wait(20)
        return original(root, files, **kwargs)

    monkeypatch.setattr(orchestrator, "publish_files", interleave)
    wishes = [WISH + "。定时电阻取" + v + "kΩ" for v in ("82", "100")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(generate, target, text, "modules", values={"timing_r": value})
            for text, value in zip(wishes, ("82k", "100k"), strict=True)
        ]
        results = [f.result()[0] for f in futures]
    passed = [r.ok for r in results]
    assert sum(passed) == 1 and len(native(target)) == 3
    assert check_generation(target, wishes[passed.index(True)])["passed"]
    assert not check_generation(target, wishes[passed.index(False)])["passed"]


def _during_install(monkeypatch, target, before):
    """Observe one atomic file install without patching the guard or rollback."""
    import os

    def callback(source, destination, *args, **kwargs):
        path = Path(destination)
        if path.is_relative_to(target):
            before(path)
        return original(source, destination, *args, **kwargs)

    if os.name == "nt":
        original = Path.rename
        monkeypatch.setattr(Path, "rename", callback)
    else:
        original = os.link
        monkeypatch.setattr(os, "link", callback)


@pytest.mark.parametrize("time", ["fresh", "existing", "midway"])
@pytest.mark.parametrize("field", ["wish_text", "include_enclosure"])
def test_changes_during_the_final_copy_cannot_commit_a_revision(tmp_path, monkeypatch, time, field):
    from test_boardfit_b7_modules import SELECTION, client_for

    from eda_persona_layout.agents.schemas import DesignBrief

    target = tmp_path / "approved"
    if time != "fresh":
        target.mkdir()
    brief = DesignBrief(wish_text=WISH)
    events = []

    def change(path):
        if not events:
            events.append(path)
            if field == "wish_text":
                brief.wish_text += "。撤回刚才的生成许可"
            else:
                brief.include_enclosure = False

    if time == "midway":
        _during_install(monkeypatch, target, change)
    else:
        write = Path.write_bytes

        def edit(path, data):
            count = write(path, data)
            if path.parent.name == "new" and path.name == "generation_review.json":
                change(path)
            return count

        monkeypatch.setattr(Path, "write_bytes", edit)

    with client_for(SELECTION) as client:
        result = orchestrator.HardwareWorkflowOrchestrator(client).run_wish(brief, target)
    assert events and not result.ok
    assert not native(target) and not result.provider_info["generation"]["adopted"]
    assert result.critic_report.findings_by_designator["project"][0]["code"] == "STALE_REQUIREMENTS"


@pytest.mark.parametrize("replace_our_note", [False, True])
def test_last_file_collision_rolls_back_only_our_files(tmp_path, monkeypatch, replace_our_note):
    folder = tmp_path / "chosen"
    folder.mkdir()
    user_file = folder / "readme.txt"
    user_file.write_bytes(NOTE)
    marker = folder / "revision_meta.json"
    changed = []

    def writer(path):
        if path == marker and not changed:
            assert len(native(folder)) == 3
            marker.write_bytes(NOTE)
            changed.append(marker)
            if replace_our_note:
                file = folder / "generation_review.json"
                assert file.exists()
                file.write_bytes(NOTE)
                changed.append(file)

    _during_install(monkeypatch, folder, writer)
    result, calls = generate(folder, WISH, "modules")
    assert not result.ok and not native(folder) and calls == 1
    assert marker in changed and not result.provider_info["generation"]["adopted"]
    assert set(folder.iterdir()) == {user_file, *changed}
    assert all(p.read_bytes() == NOTE for p in folder.iterdir())
