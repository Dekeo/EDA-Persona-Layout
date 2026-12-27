"""A feasible 2-D inverse pose and a feasible signed lateral interval are separate facts."""

import json
from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_intake import inspect_sheet, intro_sheet


def data(sheet):
    return json.dumps(sheet, ensure_ascii=False, allow_nan=False).encode()


@pytest.fixture(scope="module")
def sample():
    return intro_sheet()


@pytest.fixture
def sheet(sample):
    return deepcopy(sample)


def test_lateral_does_not_require_moving_back_to_drawn_projection(sheet):
    fields = sheet["candidate"]["fields"]
    fields["reach"]["raw"] = 3.5
    fields["projection"]["raw"] = 0.17
    report = inspect_sheet(data(sheet), max_shift_mm=0.32)
    # At x=3.4 the true protrusion is .10, within .18 - .04 = .14, and
    # |.17 - .10| + .03 + .04 = .14 <= .18. The inverse pose at x=3.33
    # protrudes .17. Only that independent 2-D assumption must fail.
    states, result = report["states"], report["travel"]
    assert states["alignment_delta_mm"] == [-0.07, -0.35] and not states["aligned"]["ok"]
    assert result["intersection"] == [-0.32, -0.3] and not result["blockers"]
    assert result["best"]["residual_mm"] == 0.03
    assert any(f.get("pose") == "aligned" for f in report["findings"])


def test_perfect_2d_alignment_cannot_rescue_impossible_fixed_depth(sheet):
    sheet["candidate"]["fields"]["reach"]["raw"] = "3.5400000001"
    sheet["candidate"]["fields"]["projection"]["raw"] = 0.1
    report = inspect_sheet(data(sheet), max_shift_mm=1)
    assert report["states"]["aligned"]["ok"]
    travel = report["travel"]
    assert travel["status"] == "blocked" and travel["best"] is None
    assert any("protrusion" in e["field"] for e in travel["blockers"])


@pytest.mark.parametrize("missing", [False, True])
def test_old_mouth_must_itself_fit_even_with_incomplete_candidate(sheet, missing):
    sheet["original"]["fields"]["offset"]["raw"] = "0.0500000001"
    if missing:
        sheet["candidate"]["pattern"]["insertion_mm"] = None
    travel = inspect_sheet(data(sheet), max_shift_mm=1)["travel"]
    assert travel["status"] == "blocked" and travel["geometry"] is None
    assert bool(travel["missing"]) == missing
    assert any(e["field"] == "original.limits.center_position" for e in travel["blockers"])


def test_position_conflicts_independent_of_unrelated_missing(sheet):
    sheet["original"]["fields"]["offset"]["raw"] = 0.049
    sheet["opening"]["width_mm"] = 8.96
    sheet["conditions"]["tolerances_mm"]["height"] = None
    result = inspect_sheet(data(sheet))["travel"]
    assert result["status"] == "blocked" and result["missing"]
    assert any(e["field"] == "original.limits.right" for e in result["blockers"])


def test_old_center_not_claimed_when_unmeasured(sheet):
    sheet["original"]["fields"]["offset"].update(raw=0.6, confirmed=False)
    travel = inspect_sheet(data(sheet))["travel"]
    assert travel["status"] == "missing" and travel["min_mm"] is None
    assert not any(e["field"] == "original.limits.center_position" for e in travel["blockers"])


def test_edge_interval_clipped_without_changing_board_reference(sheet):
    sheet["board"]["y_mm"] = sheet["opening"]["center_along_edge_mm"] = 0.31
    travel = inspect_sheet(data(sheet), max_shift_mm=1)["travel"]
    assert travel["intersection"] == [-0.31, -0.3]
    assert not travel["center_permitted"] and travel["best"]["boundary"]
    assert travel["best"]["active"] == ["board_low"]
    sheet["board"]["y_mm"] = sheet["opening"]["center_along_edge_mm"] = 0.29999999999
    travel = inspect_sheet(data(sheet), max_shift_mm=1)["travel"]
    assert travel["status"] == "blocked" and travel["geometry"] is None


@pytest.mark.parametrize("token", [b"0.350000000000000001", b"1e-5000", b"1e+10000000000"])
def test_raw_numeric_input_must_not_round_to_a_different_measurement(sheet, token):
    raw = data(sheet).replace(b'"raw": 0.35,', b'"raw": ' + token + b",", 1)
    assert token in raw
    with pytest.raises(ValueError):
        inspect_sheet(raw, max_shift_mm=0.3)
    with pytest.raises(ValueError):
        inspect_sheet(data(sheet), before_raw=raw)


def test_replacing_known_conflict_with_gap_is_not_a_fix(sheet):
    previous = data(sheet)
    sheet["candidate"]["fields"]["offset"]["raw"] = None
    result = inspect_sheet(data(sheet), before_raw=previous, max_shift_mm=0.2)
    delta = result["comparison"]
    assert not delta["cleared_blockers"]
    assert "max_shift_mm" in delta["unassessed_blockers"]
    assert "candidate.fields.offset.raw" in delta["added_missing"]
    assert result["travel"]["intersection"] is None and not result["writable"]


def test_unknown_prior_cap_does_not_inherit_a_zero_limit(sheet):
    raw = data(sheet)
    result = inspect_sheet(raw, max_shift_mm=0, before_raw=raw, before_max_shift_mm=None)
    delta = result["comparison"]
    assert delta["previous"]["limit_mm"] is None and delta["previous"]["status"] == "within"
    assert delta["current"]["limit_mm"] == 0 and delta["current"]["status"] == "shortfall"
    assert delta["added_blockers"] == ["max_shift_mm"]
    assert [c["field"] for c in delta["changes"]] == ["max_shift_mm"]


def test_supplement_one_dimension_clears_only_one_location(sheet):
    sheet["candidate"]["pattern"]["insertion_mm"] = None
    result = inspect_sheet(data(sheet))["travel"]
    assert [x["field"] for x in result["missing"]] == ["candidate.pattern.insertion_mm"]


def test_repeated_pin_occurrences_and_manual_sources_have_distinct_locations(sheet):
    record = sheet["candidate"]
    pads = record["pattern"]["pads"]
    indexes = [i for i, pad in enumerate(pads) if pad["role"] == "anchor"]
    for i in indexes:
        pads[i].update(number="7", function=None, role=None, net=None)
    record["pattern"]["shields"] = ["7"] * 4
    record["source"].update(name="", kind="manual")
    record["fields"]["body_y"].update(raw=None, tolerance=None)
    result = inspect_sheet(data(sheet))["travel"]
    fields = {x["field"] for x in result["missing"]}
    for i in indexes:
        for prop in ("function", "role", "net"):
            assert f"candidate.pattern.pads.{i}.{prop}" in fields
    assert {
        "candidate.source.name",
        "candidate.fields.body_y.raw",
        "candidate.fields.body_y.tolerance",
    } <= fields
    assert {x["group"] for x in result["missing"]} >= {"引脚与网络", "图纸与读数", "身份与来源"}


def test_invalid_depth_interval_is_independent_even_if_its_drawing_is_incomplete(sheet):
    sheet["candidate"]["pattern"].update(insertion_mm=0.03, insertion_tolerance_mm=0.04)
    sheet["conditions"]["min_tip_length_mm"] = None
    t = inspect_sheet(data(sheet))["travel"]
    assert t["status"] == "blocked"
    assert "candidate.pattern.insertion_tolerance_mm" in [x["field"] for x in t["blockers"]]
    assert "conditions.min_tip_length_mm" in [x["field"] for x in t["missing"]]
