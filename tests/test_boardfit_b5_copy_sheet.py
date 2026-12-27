"""Closed test copies only. Opening a worksheet never authorizes a write."""

import json
from shutil import copytree

import pytest
from typer.testing import CliRunner

from eda_persona_layout.boardfit import b5_copy_sheet as copies
from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_intake import blank_sheet, inspect_sheet, intro_sheet
from eda_persona_layout.boardfit.store import StalePlan, file_hash, project_hash
from eda_persona_layout.cli import app


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("inspect-copy"))


def raw(item):
    return json.dumps(item, ensure_ascii=False, allow_nan=False).encode()


def inspect(item, board, shell=None):
    report = inspect_sheet(raw(item), project=board, shell=shell)
    assert not report["writable"] and report["mode"] == "read_only" and "id" not in report
    assert report["copy"]["before"] == report["copy"]["after"] == project_hash(board)
    return report


@pytest.mark.parametrize("teaching", [True, False])
@pytest.mark.parametrize("housing", [True, False])
def test_values_explicit_scope_and_no_paths(original, housing, teaching):
    board, source = original
    before = project_hash(board), file_hash(source)
    shell = source if housing else None
    template = intro_sheet() if teaching else blank_sheet()
    old = raw(template)
    result = copies.fill_from_copy(template, board, shell)
    binding = result["copy_binding"]
    assert raw(template) == old
    assert binding["ref"] == "J1" and binding["synthetic_fixture"]
    assert binding["project_sha256"] == before[0]
    assert binding["shell_sha256"] == (before[1] if shell else None)
    assert str(board.parent).encode() not in raw(result)
    assert result["board"]["angle_deg"] == 0 and result["board"]["x_mm"] == pytest.approx(3.4)
    if not teaching:
        assert result["board"]["board_thickness_mm"] == (1.6 if shell else None)
        assert result["opening"]["edge"] == ("left" if shell else None)
        assert result["housing"]["standoff_height_mm"] == (2 if shell else None)
        assert result["original"]["model"] == "BF-1000"
        assert not result["candidate"]["model"] and not result["original"]["pattern"]["pads"]
    report = inspect(result, board, shell)
    evidence = report["copy"]
    assert evidence["binding_match"] and report["origin"] == "synthetic"
    assert len(evidence["comparisons"]) == (30 if shell else 6)
    assert all(r["match"] is True for r in evidence["comparisons"])
    assert evidence["schematic"]["connected_pins"] == 60
    assert evidence["attributes"]["SCH_PAGE"]["Device"] == evidence["attributes"]["PCB"]["Device"]
    if shell:
        assert evidence["shell_complete"]
        scene = evidence["installation"]
        assert not scene["issues"] and len(scene["fixed"]) == 7
    else:
        assert "installation" not in evidence
    assert report["status"] == "review"
    assert len(evidence["patterns"]["original"]) == (10 if teaching else 0)
    assert before == (project_hash(board), file_hash(source))


def test_opening_list_does_not_become_a_measured_enclosure(original, tmp_path):
    board, _ = original
    shell = tmp_path / "partial.json"
    row = {"designator": "J1", "x_mm": 0, "y_mm": 27, "edge": "left", "width_mm": 11.2}
    shell.write_bytes(raw({"board_thickness_mm": 1.6, "openings": [row]}))
    filled = copies.fill_from_copy(blank_sheet(), board, shell)
    assert filled["board"]["board_thickness_mm"] == 1.6
    assert filled["opening"] == {
        "edge": "left",
        "width_mm": 11.2,
        "center_along_edge_mm": 27,
        "z_bottom_mm": None,
        "height_mm": None,
        "tolerance_mm": None,
    }
    assert all(v is None for k, v in filled["housing"].items() if k != "evidence")
    assert filled["conditions"] is None
    report = inspect(filled, board, shell)
    assert report["status"] == "review" and report["copy"]["shell_complete"] is False
    assert "installation" not in report["copy"]
    assert len(report["copy"]["comparisons"]) == 10


@pytest.mark.parametrize("mode", ["no-shell", "opening", "no-datum"])
def test_rebinding_teaching_form_cannot_inherit_dimensions_or_evidence(original, tmp_path, mode):
    board, old = original
    path = tmp_path / "replacement.json"
    if mode == "no-shell":
        path = None
    elif mode == "no-datum":
        data = json.loads(old.read_bytes())
        del data["coordinate_system"]
        path.write_bytes(raw(data))
    else:
        path.write_bytes(
            raw({"openings": [{"designator": "J1", "edge": "left", "x_mm": 0, "y_mm": 27}]})
        )
    seed = copies.fill_from_copy(intro_sheet(), board, old)
    result = copies.fill_from_copy(seed, board, path)
    assert seed["housing"]["standoff_height_mm"] == 2
    assert result["copy_binding"]["shell_sha256"] != seed["copy_binding"]["shell_sha256"]
    if mode != "no-datum":
        assert result["board"]["board_thickness_mm"] is None
        assert result["housing"]["standoff_height_mm"] is None
        assert result["opening"]["width_mm"] is None
        assert result["opening"]["tolerance_mm"] is None
        assert result["conditions"] is None
        assert file_hash(old) not in result["housing"]["evidence"]
    report = inspect(result, board, path)
    assert report["copy"]["binding_match"] and not report["writable"]
    assert not report["copy"].get("shell_complete") and "installation" not in report["copy"]
    if mode == "no-datum":
        assert any("坐标" in q["message"] for q in report["findings"])


@pytest.mark.parametrize(
    ("scope", "key", "value"),
    [
        ("board", "width_mm", 71),
        ("board", "y_mm", 27.001),
        ("board", "layer", "bottom"),
        ("board", "angle_deg", 90),
        ("board", "board_thickness_mm", 1.55),
        ("housing", "standoff_height_mm", 2.01),
        ("housing", "wall_thickness_mm", 2.015),
        ("opening", "edge", "top"),
        ("opening", "width_mm", 12),
        ("opening", "z_bottom_mm", 5.25),
        ("conditions", "projection_limit_mm", 0.1),
        ("conditions.plug", "width_mm", 8.02),
        ("conditions.tolerances_mm", "height", 0.1),
        ("conditions.plug", "depth_mm", None),
    ],
)
def test_field_differences_even_when_pattern_is_unknown(original, scope, key, value):
    data = copies.fill_from_copy(blank_sheet(), *original)
    part = data
    for name in scope.split("."):
        part = part[name]
    part[key] = value
    result = inspect(data, *original)
    mismatch = [r for r in result["copy"]["comparisons"] if r["match"] is not True]
    assert [entry["field"] for entry in mismatch] == [scope + "." + key]
    assert mismatch[0]["match"] is (False if value is not None else None)
    assert result["status"] == ("blocked" if value is not None else "review")


def test_explicit_synthetic_conflict_survives_an_empty_other_record(original):
    item = copies.fill_from_copy(intro_sheet(), *original)
    item["candidate"] = blank_sheet()["candidate"]
    item["original"]["pattern"]["pads"][-1]["net"] = "GND"
    result = inspect(item, *original)
    assert result["status"] == "blocked"
    assert any("SHIELD" in r["message"] and "GND" in r["message"] for r in result["findings"])
    assert not any(
        r["kind"] == "blocked" and r["field"].startswith("candidate") for r in result["findings"]
    )


@pytest.mark.parametrize("kind", ["attachment", "shell", "flag"])
def test_matching_values_do_not_replace_copy_binding(original, tmp_path, kind):
    template = copies.fill_from_copy(intro_sheet(), *original)
    board, source = original
    new = copytree(board, tmp_path / board.name)
    shell = tmp_path / "shell.json"
    shell.write_bytes(source.read_bytes())
    assert inspect(template, new, shell)["copy"]["binding_match"]
    if kind == "attachment":
        (new / "fixture.txt").write_bytes(b"altered")
    elif kind == "shell":
        shell.write_bytes(source.read_bytes() + b" ")
    else:
        template["copy_binding"]["synthetic_fixture"] = False
        template["origin"] = "measured"
    outcome = inspect(template, new, shell)
    assert all(r["match"] is True for r in outcome["copy"]["comparisons"])
    assert not outcome["copy"]["binding_match"] and outcome["status"] == "blocked"
    assert any(f["field"].startswith("copy_binding.") for f in outcome["findings"])
    if kind == "flag":
        assert outcome["origin"] == "mixed"


def test_binding_without_file_is_only_a_reminder(original):
    data = copies.fill_from_copy(intro_sheet(), *original)
    report = inspect_sheet(raw(data))
    assert report["copy"] is None and report["status"] == "review"
    assert any(f["field"] == "copy_binding" for f in report["findings"])
    without_shell = inspect(data, original[0])
    assert without_shell["status"] == "review" and not without_shell["copy"]["binding_match"]
    data["copy_binding"]["ref"] = "J2"
    assert inspect_sheet(raw(data))["status"] == "blocked"
    data["copy_binding"]["path"] = "not-allowed"
    with pytest.raises(ValueError, match="copy_binding"):
        inspect_sheet(raw(data))


@pytest.mark.parametrize("update", ["shell", "project"])
@pytest.mark.parametrize("step", ["fill", "inspect"])
def test_mid_read_change_aborts_every_path(original, tmp_path, monkeypatch, update, step):
    board, source = original
    copy = copytree(board, tmp_path / board.name)
    shell = tmp_path / "spec.json"
    shell.write_bytes(source.read_bytes())
    observe = copies.observed_fields

    def altered(data):
        info = observe(data)
        target = shell if update == "shell" else copy / "fixture.txt"
        target.write_bytes(target.read_bytes() + b" ")
        return info

    monkeypatch.setattr(copies, "observed_fields", altered)
    with pytest.raises(StalePlan, match="原壳" if update == "shell" else "工程"):
        (copies.fill_from_copy if step == "fill" else inspect)(blank_sheet(), copy, shell)


@pytest.mark.parametrize(
    "bad",
    [
        b'{"openings":[],"openings":[]}',
        b"[]",
        b"null",
        b'{"openings":[{}]}',
        b" " * (1024**2 + 1),
    ],
)
def test_invalid_shell_is_not_inferred(original, tmp_path, bad):
    shell = tmp_path / "case.json"
    shell.write_bytes(bad)
    with pytest.raises((TypeError, ValueError)):
        copies.fill_from_copy(blank_sheet(), original[0], shell)


def test_cli_closed_copy_and_invalid_refs(original, tmp_path):
    board, shell = original
    runner = CliRunner()
    cmd = ["boardfit-inspect", "--project", str(next(board.glob("*.eprj3"))), "--shell", str(shell)]
    result = runner.invoke(app, [*cmd, "--template", "--ref", "J1"])
    assert result.exit_code == 0, result.output
    path = tmp_path / "measure.json"
    path.write_bytes(raw(json.loads(result.stdout)))
    response = runner.invoke(app, [*cmd, "--file", str(path)])
    assert response.exit_code == 0
    assert json.loads(response.stdout)["copy"]["binding_match"]
    assert list(tmp_path.iterdir()) == [path]
    for suffix in [
        ["--ref", "U1", "--template"],
        ["--ref", "J5", "--template"],
        ["--ref", "J2", "--file", str(path)],
    ]:
        assert runner.invoke(app, [*cmd, *suffix]).exit_code == 2
    assert (
        runner.invoke(app, ["boardfit-inspect", "--shell", str(shell), "--template"]).exit_code == 2
    )
