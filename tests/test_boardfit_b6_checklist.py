"""Field-level follow-up stays attached to the input and never grants a writer."""

import json
from hashlib import sha256

import pytest
from typer.testing import CliRunner

from eda_persona_layout.boardfit.b5_intake import blank_sheet, inspect_sheet, intro_sheet
from eda_persona_layout.cli import app
from eda_persona_layout.web.b5_workspace import B5Workspace


def encode(data):
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode()


def run(*options):
    answer = CliRunner().invoke(app, ["boardfit-inspect", *options])
    assert answer.exit_code == 0, answer.output
    return json.loads(answer.stdout)


def test_repeated_pin_rows_and_unknowns_survive_export():
    data = blank_sheet()
    data["candidate"]["pattern"]["pads"] = [
        {"number": "S", "x": 0, "plated": False},
        {"number": "1"},
        {"number": "S", "hole": "round"},
    ]
    raw = encode(data)
    report = inspect_sheet(raw, max_shift_mm="0")
    check = report["checklist"]
    assert check["input_sha256"] == sha256(raw).hexdigest()
    # A known drilled pad cannot be assessed as top-SMT. Its unknown diameter
    # and the other missing measurements must not mask that conflict.
    assert check["limit_mm"] == 0 and check["status"] == "blocked"
    blockers = [row for row in check["items"] if row["kind"] == "blocked"]
    assert len(blockers) == check["counts"]["blocked"] == 1
    assert blockers[0]["field"] == "candidate.pattern.pads"
    assert "开孔" in blockers[0]["message"]
    assert not check["writable"] and check["catalogue_verified"] is None
    assert not any(key in check for key in ("id", "plan", "token", "confirmation"))
    rows = {row["field"]: row for row in check["items"] if row["kind"] == "missing"}
    assert len(rows) == len(report["travel"]["missing"]) == check["counts"]["missing"]
    assert set(rows) == {r["field"] for r in report["travel"]["missing"]}
    assert rows["candidate.confirmed"]["current"] is False
    assert rows["candidate.pattern.pads.0.net"]["pad"] == {"row": 1, "number": "S", "occurrence": 1}
    assert rows["candidate.pattern.pads.2.net"]["pad"] == {"row": 3, "number": "S", "occurrence": 2}
    assert "candidate.pattern.pads.0.x" not in rows
    assert "candidate.pattern.pads.0.plated" not in rows
    assert "candidate.pattern.pads.2.drill_mm" in rows
    assert "网表" in rows["candidate.pattern.pads.2.net"]["needed_source"]
    assert "图纸" in rows["candidate.pattern.pads.2.function"]["needed_source"]
    assert "公差" in rows["conditions.tolerances_mm.wall"]["needed_source"]
    assert rows["conditions.plug.height_mm"]["side"] == "assembly"
    assert len(check["counts"]["groups"]) == 6
    assert sum(check["counts"]["groups"].values()) == len(rows) + len(blockers)
    assert sum(check["counts"]["sides"].values()) == len(rows) + len(blockers)
    assert check["unverified"] == report["travel"]["unverified"]


def test_grouped_conflict_keeps_all_affected_pins():
    sample = intro_sheet()
    for pad in sample["candidate"]["pattern"]["pads"][1:4]:
        pad["function"] = "OTHER"
    check = inspect_sheet(encode(sample))["checklist"]
    pads = next(
        x
        for x in check["items"]
        if x["field"] == "candidate.pattern.pads" and x["kind"] == "blocked"
    )
    notes = [pads["message"], *pads["additional"]]
    assert len(notes) == 3
    for pin in ("B5", "A9", "B9"):
        assert any("J1." + pin in n and "function" in n for n in notes)
    changes = pads["pad_changes"]
    assert {r["pin"]: r["candidate_row"] for r in changes} == {"B5": 2, "A9": 3, "B9": 4}
    assert all(x["key"] == "function" and x["candidate"] == "OTHER" for x in changes)


def test_pin_review_uses_the_physical_row_even_after_reordering():
    sheet = intro_sheet("mismatch")
    pads = sheet["candidate"]["pattern"]["pads"]
    pads.insert(0, pads.pop(7))
    review = inspect_sheet(encode(sheet))["checklist"]
    (change,) = review["items"][0]["pad_changes"]
    assert change == {
        "pin": "8",
        "key": "x",
        "original_row": 8,
        "candidate_row": 1,
        "original": 1.5,
        "candidate": 1.65,
        "unit": "mm",
        "delta": "0.15",
    }
    assert not review["writable"]


def test_identical_repeated_pads_do_not_pretend_to_identify_one_physical_row():
    sheet = intro_sheet()
    side = sheet["candidate"]["pattern"]
    duplicate = dict(side["pads"][-1], function="DIFFERENT")
    side["pads"][-2:] = [duplicate.copy(), duplicate.copy()]
    side["shields"] = [p["number"] for p in side["pads"] if p["role"] == "anchor"]
    review = inspect_sheet(encode(sheet))["checklist"]
    issues = [r for r in review["items"] if r["field"] == "candidate.pattern.pads"]
    changes = [x for issue in issues for x in issue.get("pad_changes", []) if x["pin"] == "10"]
    assert changes and all(x["candidate_row"] is None for x in changes)


def test_conflicts_and_gaps_stay_separate_and_keep_source_units():
    data = intro_sheet("tall")
    data["candidate"]["drawing_model"] = "OTHER"
    data["original"]["fields"]["offset"].update(
        raw=0, corrected="0.00", unit="mil", confirmed=False, method="manual"
    )
    answer = inspect_sheet(encode(data))
    check = answer["checklist"]
    assert check["counts"]["blocked"] and check["counts"]["missing"]
    items = {(r["kind"], r["field"]): r for r in check["items"]}
    assert len(items) == len(check["items"])
    block = items["blocked", "candidate.drawing_model"]
    assert block["current"] == "OTHER" and "图签" in block["needed_source"]
    assert block["side"] == "candidate"
    item = items["missing", "original.fields.offset.unit"]
    assert item["current"] == "mil"
    assert item["reading"]["raw"] == 0 and item["reading"]["corrected"] == "0.00"
    assert item["reading"]["confirmed"] is False
    assert item["reading"]["unit"] == "mil"
    assert check["sources"] == answer["sources"]
    assert check["limit_mm"] is None


def test_file_cli_browser_and_checklist_are_identical_without_side_effects(tmp_path):
    sheet = intro_sheet()
    sheet["candidate"]["pattern"]["insertion_mm"] = None
    raw = encode(sheet) + b"\r\n"
    target = tmp_path / "核对.json"
    target.write_bytes(raw)
    work = B5Workspace(tmp_path / "untouched")
    view = work.handle("b5-inspect", {"raw": raw.decode(), "max_shift_mm": "0.32"})
    cli = ["--file", str(target), "--max-shift-mm", "0.32"]
    check = run(*cli, "--checklist")
    assert check == run(*cli)["checklist"] == view["checklist"]
    assert check["input_sha256"] == sha256(raw).hexdigest()
    assert len(check["items"]) == 1
    row = check["items"][0]
    assert row["field"] == "candidate.pattern.insertion_mm"
    assert "止挡" in row["needed_source"] and row["current"] is None
    assert list(tmp_path.iterdir()) == [target] and target.read_bytes() == raw
    assert not work.sessions and not work.studio._plans


@pytest.mark.parametrize(
    "name,status,field",
    [
        ("shift", "within", None),
        ("direct", "within", None),
        ("negative", "within", None),
        ("gap", "missing", "candidate.pattern.insertion_mm"),
        ("drawing", "blocked", "candidate.drawing_model"),
        ("tall", "blocked", "candidate.limits.top"),
        ("shoulder", "blocked", "candidate.limits.plug_shoulder"),
        ("unknown", "missing", "candidate.pattern.pads.9.net"),
        ("mismatch", "blocked", "candidate.pattern.pads"),
    ],
)
def test_standalone_cli_teaching_examples_are_real_inspections(name, status, field):
    sheet = run("--template", "--example", name)
    assert sheet["origin"] == "synthetic" and not sheet["receipts"] and not sheet["copy_binding"]
    example = run("--example", name)
    assert example == inspect_sheet(encode(sheet))
    assert not example["writable"]
    review = example["checklist"]
    assert review["status"] == status and review["unverified"]
    if field:
        assert field in {r["field"] for r in review["items"]}
    else:
        assert review["items"] == []


def test_example_cli_keeps_direction_and_shortfall():
    result = run("--example", "shift", "--max-shift-mm", "0.320", "--probe-mm", "-.31")
    assert result["travel"]["intersection"] == [-0.32, -0.3]
    assert result["travel"]["probe"]["status"] == "inside"
    check = run("--example", "shift", "--max-shift-mm", ".299", "--checklist")
    assert check["status"] == "shortfall" and check["shortfall_mm"] == 0.001
    assert check["items"] == [] and check["writable"] is False
    assert check["unit"] == "mm" and check["origin"] == "synthetic"


@pytest.mark.parametrize(
    "args",
    [
        ["--example", "bogus"],
        ["--example", "shift", "--file", "absent"],
        ["--example", "direct", "--project", "absent"],
        ["--example", "shift", "--survey", "absent"],
        ["--example", "gap", "--original", "X", "--candidate", "Y"],
        ["--example", "gap", "--ref", "J2"],
        ["--example", "gap", "--before-file", "absent"],
        ["--example", "gap", "--max-shift-mm", "1mil"],
        ["--example", "gap", "--template", "--max-shift-mm", "0"],
        ["--example", "gap", "--template", "--probe-mm", "0"],
        ["--template", "--checklist"],
        ["--template", "--example", "gap", "--checklist"],
        ["--checklist"],
    ],
)
def test_incompatible_cli_options_are_rejected(args):
    answer = CliRunner().invoke(app, ["boardfit-inspect", *args])
    assert answer.exit_code == 2
    assert "No such file" not in answer.output
    assert '"writable"' not in answer.output
