"""Vertical feasibility is shared by both connector drawings at one fixed PCB height."""

import json
from copy import deepcopy

import pytest
from typer.testing import CliRunner

from eda_persona_layout.boardfit.b5_intake import inspect_sheet, intro_sheet
from eda_persona_layout.cli import app


@pytest.fixture(scope="module")
def saved():
    obj = intro_sheet()
    obj["opening"]["z_bottom_mm"] = 5.4
    return obj


@pytest.fixture
def sheet(saved):
    return deepcopy(saved)


def raw(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()


def inspect(obj, **kwargs):
    before = deepcopy(obj)
    data = inspect_sheet(raw(obj), max_shift_mm=0.32, probe_mm=-0.31, **kwargs)
    assert obj == before
    for row in (
        data,
        data["travel"],
        data["travel"]["probe"],
        data["travel"]["vertical"],
        data["checklist"],
    ):
        assert row["writable"] is False
        assert not {"plan", "plan_id", "confirmation", "review_id"}.intersection(row)
    return data


@pytest.mark.parametrize(
    ("z", "high", "gap"),
    [
        (2.009999, 1.785001, 0),
        (2.01, 1.785, 0),
        (2.010001, 1.784999, 0.000001),
        (2.015, 1.78, 0.005),
    ],
)
def test_common_height_is_a_necessary_condition_even_when_unmeasured(sheet, z, high, gap):
    sheet["candidate"]["fields"]["center_z"]["raw"] = z
    sheet["housing"]["standoff_height_mm"] = None
    data = inspect(sheet)
    t = data["travel"]
    h = t["vertical"]
    # Max wall + post + PCB + axis + aperture datum error = 0.09.
    # Mouth half span after clearance is (2.56+0.03+0.4)/2 = 1.495.
    # Original lower post = 5.4-2-1.6-1.6+1.495+0.09 = 1.785.
    # Candidate upper = 5.4+3.6-0.02-2-1.6-z-1.495-0.09.
    assert h["datum_mm"] is None
    assert h["low_mm"] == -0.015
    assert h["gap_mm"] == gap
    assert h["standoff"] == {
        "current_mm": None,
        "low_mm": 1.785,
        "high_mm": high,
        "remaining_mm": None,
    }
    assert h["active_low"] == ["original.bottom"] and h["active_high"] == ["candidate.top"]
    assert h["status"] == t["status"] == ("blocked" if gap else "missing")
    assert not t["geometry"] and not t["probe"]["feasible"]
    assert any(row["field"] == "housing.standoff_height_mm" for row in t["missing"])
    issues = [m for m in data["checklist"]["items"] if m["field"] == "housing.limits.shared_height"]
    if gap:
        assert data["status"] == "blocked"
        assert len(issues) == 1 and issues[0]["group"] == "原板与原壳"
        assert "沿板边" in issues[0]["message"]
        assert "current" not in issues[0]
        assert any(a["field"] == "housing.limits.shared_height" for a in data["findings"])
    else:
        assert not issues


@pytest.mark.parametrize(
    ("key", "field"),
    [("board", "board_thickness_mm"), ("housing", "wall_thickness_mm"), ("opening", "z_bottom_mm")],
)
def test_unmeasured_common_stack_cancels_without_inventing_a_height(sheet, key, field):
    sheet[key][field] = None
    sheet["candidate"]["fields"]["center_z"]["raw"] = 2.015
    t = inspect(sheet)["travel"]
    h = t["vertical"]
    assert t["status"] == h["status"] == "blocked"
    assert h["gap_mm"] == 0.005 and h["datum_mm"] is None
    assert h["standoff"]["low_mm"] is None and h["standoff"]["high_mm"] is None
    assert h["sides"]["original"] == {"low_mm": -0.015, "high_mm": 0.395}
    assert h["sides"]["candidate"] == {"low_mm": -0.43, "high_mm": -0.02}


@pytest.mark.parametrize(
    ("height", "status", "margin"),
    [
        (1.785, "within", 0),
        # Values on the wire use Python's shortest round-tripping decimal.
        (1.7849999999999997, "blocked", -3e-16),
        (1.7850000000000001, "blocked", -1e-16),
    ],
)
def test_fixed_post_against_single_point_does_not_use_display_rounding(
    sheet, height, status, margin
):
    sheet["housing"]["standoff_height_mm"] = height
    sheet["candidate"]["fields"]["center_z"]["raw"] = 2.01
    report = inspect(sheet)
    t = report["travel"]
    h = t["vertical"]
    assert h["gap_mm"] == 0
    assert h["status"] == t["status"] == status
    assert h["standoff"]["remaining_mm"] == margin
    assert t["probe"]["feasible"] == (status == "within")
    rows = report["independent"]
    limiting = rows["original" if height < 1.785 else "candidate"]
    assert limiting["standoff"]["remaining_mm"] == margin
    assert limiting["standoff"]["status"] == status
    assert limiting["checks"]["bottom" if height < 1.785 else "top"]["status"] == status
    if margin < 0:
        assert report["status"] == "blocked"


def test_standoff_may_not_be_negative_even_if_apertures_overlap(sheet):
    sheet["housing"]["standoff_height_mm"] = None
    sheet["opening"]["z_bottom_mm"] = 3.0
    v = inspect(sheet)["travel"]["vertical"]
    assert v["low_mm"] <= v["high_mm"] and v["gap_mm"] == 0.255
    assert v["standoff"]["low_mm"] == 0 and v["standoff"]["high_mm"] == -0.255
    assert v["status"] == "blocked"


def test_missing_uncertainty_and_unconfirmed_readings_do_not_grant_a_band(sheet):
    sheet["conditions"]["tolerances_mm"]["standoff"] = None
    t = inspect(sheet)["travel"]
    assert t["status"] == t["vertical"]["status"] == "missing"
    assert t["vertical"]["low_mm"] is None and t["vertical"]["gap_mm"] is None
    sheet["housing"]["standoff_height_mm"] = None
    sheet["candidate"]["fields"]["center_z"]["confirmed"] = False
    sheet["candidate"]["fields"]["center_z"]["raw"] = 2.015
    v = inspect(sheet)["travel"]["vertical"]
    assert v["gap_mm"] is None and v["high_mm"] is None and v["status"] == "missing"


def test_an_already_impossible_pair_survives_a_missing_nonnegative_loss(sheet):
    sheet["conditions"]["tolerances_mm"]["standoff"] = None
    sheet["housing"]["standoff_height_mm"] = None
    f = sheet["candidate"]["fields"]
    f["center_z"]["raw"] = 2.12
    f["body_z"]["raw"] = 3.6
    h = inspect(sheet)["travel"]["vertical"]
    assert h["gap_mm"] == 0.07 and h["status"] == "blocked"
    assert h["low_mm"] is None and h["standoff"]["low_mm"] is None
    assert h["complete"] is False


def test_shared_envelope_uses_tip_and_explains_active_edges(sheet):
    sheet["opening"]["tolerance_mm"] = 0
    sheet["conditions"]["plug"]["height_mm"] = 2.5
    h = inspect(sheet)["travel"]["vertical"]
    assert h["active_low"] == ["original.plug_bottom"]
    assert h["active_high"] == ["candidate.plug_top"]
    assert h["standoff"]["low_mm"] == 1.64 and h["standoff"]["high_mm"] == 2.29


def test_edit_and_lost_basis_have_different_vertical_deltas(sheet):
    sheet["candidate"]["fields"]["center_z"]["raw"] = 2.015
    old = raw(sheet)
    sheet["candidate"]["fields"]["center_z"]["corrected"] = 1.65
    data = inspect(sheet, before_raw=old)
    diff = data["comparison"]
    assert diff["previous"]["vertical"]["gap_mm"] == 0.005
    assert diff["current"]["vertical"]["status"] == "within"
    assert "housing.limits.shared_height" in diff["cleared_blockers"]
    assert len(diff["changes"]) == 1
    sheet["candidate"]["fields"]["center_z"]["confirmed"] = False
    diff = inspect(sheet, before_raw=old)["comparison"]
    assert "housing.limits.shared_height" in diff["unassessed_blockers"]


def test_height_example_is_self_contained_and_cannot_issue_a_plan():
    sheet = intro_sheet("stack")
    assert sheet["opening"]["z_bottom_mm"] == 5.4
    assert sheet["opening"]["width_mm"] == 11.2
    height = sheet["candidate"]["fields"]["center_z"]
    assert height["raw"] == intro_sheet("shift")["candidate"]["fields"]["center_z"]["raw"]
    assert height["corrected"] == 2.015 and "假设" in height["annotation"]
    data = inspect(sheet)
    assert "0.005 mm" in data["travel"]["vertical"]["conflict"]
    post = data["travel"]["vertical"]["standoff"]
    assert post["low_mm"] == 1.785 and post["high_mm"] == 1.78
    assert sheet["origin"] == "synthetic" and data["travel"]["vertical"]["gap_mm"] == 0.005
    assert data["travel"]["status"] == "blocked"
    result = CliRunner().invoke(app, ["boardfit-inspect", "--example", "stack", "--template"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == sheet
