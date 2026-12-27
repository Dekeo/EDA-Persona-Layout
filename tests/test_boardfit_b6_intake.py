"""Signed travel on an external worksheet is a read-only necessary condition."""

import json
from copy import deepcopy
from hashlib import sha256

import pytest

from eda_persona_layout.boardfit.b5_examples import fixture_profile
from eda_persona_layout.boardfit.b5_intake import _teaching_sheet, blank_sheet, inspect_sheet


@pytest.fixture(scope="module")
def examples():
    design, _, fields = fixture_profile()
    return {
        k: _teaching_sheet(design, fields, k, "验证用合成量测，不绑定工程")
        for k in ("shift", "direct", "negative", "tall", "unknown", "mismatch", "shoulder")
    }


def encoded(sheet):
    return json.dumps(sheet, ensure_ascii=False, allow_nan=False).encode()


def trial(sheet, limit=None):
    raw = encoded(sheet)
    whole = inspect_sheet(raw, max_shift_mm=limit)
    result = whole["travel"]
    assert whole["input_sha256"] == sha256(raw).hexdigest()
    assert whole["mode"] == "read_only"
    for item in (whole, result):
        assert item["writable"] is False and item["unit"] == "mm"
        assert not item.keys() & {"plan", "id", "approval_digest", "session", "review_digest"}
    assert result["unverified"]
    return result


@pytest.mark.parametrize(
    "limit,intersection,selected,residual,margin,shortfall",
    [
        (None, [-0.400, -0.300], -0.350, 0, 0.050, 0),
        (0, None, None, None, None, 0.300),
        ("0.000", None, None, None, None, 0.300),
        ("0.299", None, None, None, None, 0.001),
        (0.2999999999, None, None, None, None, 0.0000000001),
        ("0.300", [-0.300, -0.300], -0.300, 0.050, 0, 0),
        (".320", [-0.320, -0.300], -0.320, 0.030, 0.020, 0),
        ("0.350", [-0.350, -0.300], -0.350, 0, 0.050, 0),
        (2, [-0.400, -0.300], -0.350, 0, 0.050, 0),
    ],
)
def test_analytic_intersection_and_two_distinct_margins(
    examples, limit, intersection, selected, residual, margin, shortfall
):
    t = trial(examples["shift"], limit)
    assert t["limit_mm"] == (float(limit) if limit is not None else None)
    assert t["min_mm"] == 0.3 and t["axis"] == "Y"
    assert t["geometry"]["center_mm"] == -0.35
    assert t["geometry"]["low_mm"] == -0.4
    assert t["geometry"]["high_mm"] == -0.3
    assert t["geometry"]["low_constraints"].keys() >= {"left", "plug_left", "center"}
    assert t["geometry"]["high_constraints"].keys() >= {"right", "plug_right", "center"}
    assert t["closest"]["shift_mm"] == -0.3 and t["closest"]["remaining_mm"] == 0
    assert t["center_permitted"] is (limit is None or float(limit) >= 0.35)
    assert t["shortfall_mm"] == shortfall and t["intersection"] == intersection
    if selected is None:
        assert t["status"] == "shortfall" and t["best"] is None
        assert not t["closest"]["within_limit"]
    else:
        assert t["status"] == "within"
        point = t["best"]
        assert point["shift_mm"] == selected
        assert point["residual_mm"] == residual
        assert point["remaining_mm"] == margin
        assert point["boundary"] is (margin == 0)
        assert point["limit_remaining_mm"] == (
            None if limit is None else round(float(limit) - abs(selected), 10)
        )
    assert "CC2" not in json.dumps(t["unverified"])


@pytest.mark.parametrize(
    "key,expected,why",
    [
        ("direct", "within", None),
        ("negative", "within", None),
        ("unknown", "missing", "pad"),
        ("tall", "blocked", "top"),
        ("mismatch", "blocked", "pad"),
        ("shoulder", "blocked", "plug_shoulder"),
    ],
)
def test_distinct_teaching_parts(examples, key, expected, why):
    t = trial(examples[key], 0 if key == "direct" else 1)
    assert t["status"] == expected
    if why:
        assert any(why in m["field"] for m in t["missing"] + t["blockers"])
        assert t["best"] is None
    elif key == "negative":
        assert t["geometry"]["low_mm"] == 0.2 and t["geometry"]["high_mm"] == 0.3
        assert t["best"]["shift_mm"] == 0.25 and t["min_mm"] == 0.2
    else:
        assert t["best"]["shift_mm"] == t["min_mm"] == 0


@pytest.mark.parametrize(
    "edge,x,y,angle,axis,compensation",
    [
        ("left", 3.4, 27, 0, "Y", -0.32),
        ("right", 66.6, 27, 180, "Y", 0.32),
        ("top", 27, 44.6, 270, "X", -0.32),
        ("bottom", 27, 3.4, 90, "X", 0.32),
    ],
)
def test_rotation_maps_the_declared_datum_to_the_board(
    examples, edge, x, y, angle, axis, compensation
):
    s = deepcopy(examples["shift"])
    s["board"].update(x_mm=x, y_mm=y, angle_deg=angle)
    s["opening"]["edge"] = edge
    s["candidate"].update(model="CUSTOM-A", drawing_model="CUSTOM-A")
    t = trial(s, 0.32)
    assert t["axis"] == axis and t["edge"] == edge
    assert t["best"]["shift_mm"] == compensation
    assert t["best"]["residual_mm"] == (0.03 if compensation < 0 else -0.03)


@pytest.mark.parametrize(
    "path,new,status,field",
    [
        ("board.angle_deg", 90, "blocked", "opening.edge"),
        ("board.layer", "bottom", "blocked", "board"),
        ("board.y_mm", 49, "blocked", "board"),
        ("candidate.drawing_model", "BF-1001", "blocked", "drawing_model"),
        ("candidate.pattern.insertion_mm", None, "missing", "pattern.insertion_mm"),
        ("candidate.pattern.insertion_tolerance_mm", None, "missing", "insertion_tolerance_mm"),
        ("candidate.pattern.face", "+X", "blocked", "pattern.face"),
        ("conditions.tolerances_mm.along", None, "missing", "conditions.tolerances_mm.along"),
        ("conditions.plug.width_mm", None, "missing", "conditions.plug.width_mm"),
        ("candidate.fields.offset.tolerance", None, "missing", "fields.offset.tolerance"),
        ("candidate.fields.offset.confirmed", False, "missing", "fields.offset.confirmed"),
        ("candidate.fields.offset.unit", "um", "missing", "fields.offset.unit"),
        ("candidate.fields.reach.corrected", "3.65", "blocked", "protrusion"),
        ("candidate.fields.body_z.raw", 6.1, "blocked", "body"),
    ],
)
def test_scope_blockers_remain_actionable_without_a_solution(examples, path, new, status, field):
    sheet = deepcopy(examples["shift"])
    obj = sheet
    *parts, tail = path.split(".")
    for part in parts:
        obj = obj[part]
    obj[tail] = new
    t = trial(sheet, 2)
    assert t["status"] == status and t["best"] is None and t["intersection"] is None
    reasons = t["blockers"] if status == "blocked" else t["missing"]
    assert any(field in row["field"] and row["message"] for row in reasons)


def test_empty_fields_and_certain_conflict_are_not_conflated(examples):
    empty = trial(blank_sheet(), 0)
    assert empty["status"] == "missing"
    assert empty["min_mm"] is None and empty["geometry"] is None
    sheet = deepcopy(examples["tall"])
    sheet["candidate"]["pattern"]["insertion_mm"] = None
    t = trial(sheet, "1.0")
    assert t["status"] == "blocked"
    assert any("top" in x["field"] for x in t["blockers"])
    assert any("insertion_mm" in x["field"] for x in t["missing"])


def test_width_and_plug_change_the_active_boundary_independently(examples):
    sheet = deepcopy(examples["shift"])
    sheet["opening"]["width_mm"] = 8.96
    t = trial(sheet, "0.315")
    assert t["min_mm"] == 0.315
    assert t["geometry"]["high_constraints"]["right"] == -0.315
    assert t["best"]["boundary"] and t["best"]["clearance"]["right"] == 0
    sheet["opening"].update(width_mm=8.68, tolerance_mm=0.02)
    sheet["conditions"]["plug"]["width_mm"] = 8.30
    t = trial(sheet, "0.319")
    assert t["status"] == "shortfall" and t["min_mm"] == 0.32
    assert t["geometry"]["high_constraints"]["plug_right"] == -0.32
    assert t["shortfall_mm"] == 0.001


def test_narrower_than_displayed_precision_does_not_pass(examples):
    sheet = deepcopy(examples["shift"])
    sheet["candidate"]["fields"]["offset"]["corrected"] = "0.3500000001"
    t = trial(sheet, "0.3")
    assert t["status"] == "shortfall" and t["shortfall_mm"] == 1e-10
    assert t["min_mm"] == 0.3000000001
    sheet["candidate"]["fields"]["offset"]["tolerance"] = 0.08
    p = trial(sheet)
    assert p["intersection"] == [-0.3500000001] * 2 and p["best"]["boundary"]
    sheet["candidate"]["fields"]["offset"]["tolerance"] = "0.0800000001"
    assert trial(sheet, 1)["status"] == "blocked"


@pytest.mark.parametrize(
    "limit",
    [
        "",
        " ",
        "-0.1",
        -0.1,
        "1e4",
        "NaN",
        float("nan"),
        float("inf"),
        "-Infinity",
        "0,32",
        "0.32mm",
        "9mil",
        "+1",
        "0x00",
        "1/3",
        "0 32",
        True,
        False,
        [],
        {},
        "0.2999999999999999999999999",
        "1" * 256,
    ],
)
def test_limit_is_strict_finite_and_unambiguous(examples, limit):
    with pytest.raises(ValueError, match="上限"):
        trial(examples["direct"], limit)
