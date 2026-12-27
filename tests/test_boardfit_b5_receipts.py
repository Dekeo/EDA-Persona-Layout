"""Library facts only. No real catalogue, drawing, server or vendor parts needed."""

import json
from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_intake import (
    blank_sheet,
    decode_sheet,
    inspect_sheet,
    intro_sheet,
)
from eda_persona_layout.boardfit.b5_library_sheet import (
    UnclassifiedPattern,
    curated,
    seed_sheet,
    sheet_components,
)
from eda_persona_layout.boardfit.port_records import PortRecord


def raw(s):
    return json.dumps(s, ensure_ascii=False, allow_nan=False).encode()


def product(code, *, count=10, direction="Right Angle"):
    return {
        "code": code,
        "model": "MODEL-" + code,
        "geometry_sha256": "e" * 64,
        "uuid": "a" * 32,
        "pad_count": count,
        "pads": [
            {
                "id": "test" + str(i),
                "pin": str(i + 1) if i < 6 else "7",
                "x": -100 + i * 10,
                "y": i * 25,
                "w": 30,
                "h": 45,
                "angle": 90 if i % 2 == 0 else 0,
                "shape": "RECT",
                "top": True,
                "plated": False,
                "hole": None,
                "diameter": None,
                "slot": None,
            }
            for i in range(count)
        ],
        "top_only": True,
        "excerpt": False,
        "mount": direction,
        "conflicts": [] if direction == "Right Angle" else ["必须核对安装方向"],
    }


@pytest.fixture
def survey():
    return {
        "full": True,
        "summary": {"catalogue_sha256": "1" * 64},
        "items": [
            product("C101"),
            product("C201"),
            product("C301", direction="Vertical"),
            product("C401", count=8),
            product("C501", count=6),
        ],
        "pairs": [
            {"from": "C101", "to": "C201", "conflicts": []},
            {"from": "C101", "to": "C301", "conflicts": ["目录安装字段不一致"]},
            {"from": "C101", "to": "C501", "conflicts": []},
        ],
    }


def test_only_verified_readings_can_populate_the_sheet(survey):
    assert set(curated(survey)) == {"C101-C201", "C101-C301"}
    current = seed_sheet(survey, "C101", "C201")
    sheet = decode_sheet(raw(current))
    assert sheet.origin == "catalogue"
    for side in (sheet.original, sheet.candidate):
        assert not side.confirmed and not side.drawing_model
        p = side.pattern
        assert isinstance(p, UnclassifiedPattern) and not p.confirmed
        assert p.locators is p.shields is p.slots is p.edge_cutouts is p.insertion_mm is None
        assert p.pads[0].x == pytest.approx(-2.54)
        assert p.pads[0].rotation_deg == 270 and p.pads[0].plated is False
        assert not any((p.face, p.datum, p.mount))
        assert all(row.function is row.role is row.net is None for row in p.pads)
        assert all(
            r.raw is None and r.corrected is None and not r.confirmed for r in side.fields.values()
        )
        with pytest.raises(ValueError):
            PortRecord.decode(raw(side.model_dump()))
    entry = inspect_sheet(raw(current), survey=survey)
    assert entry["catalogue"]["verified"] and entry["status"] == "review"
    assert not entry["writable"] and not entry["states"]
    assert len([r for r in entry["pads"] if r["pin"] == "7"]) == 4
    assert all("x" in r["missing"] and not r["differences"] for r in entry["pads"])
    assert inspect_sheet(raw(current))["catalogue"]["verified"] is False


def test_read_only_picker_uses_original_untransformed_readings_for_both_directions(survey):
    readings = sheet_components(survey)
    assert set(readings) == {"C101", "C201", "C301", "C401"}
    assert not sheet_components({"full": False})
    for a, left in readings.items():
        for b, right in readings.items():
            if a == b:
                continue
            doc = seed_sheet(survey, a, b)
            assert left["record"] == doc["original"]
            assert left["receipt"] == doc["receipts"]["original"]
            assert right["record"] == doc["candidate"]
            assert right["receipt"] == doc["receipts"]["candidate"]
            report = inspect_sheet(raw(doc), survey=survey)
            assert report["catalogue"]["verified"] and not report["writable"]
    assert readings["C101"]["record"]["pattern"]["pads"][0]["rotation_deg"] == 270


def test_custom_pairs_cannot_use_an_alternative_physical_assignment_to_rewrite_roles(survey):
    survey["aligned"] = [
        {"from": "C101", "to": "C401", "different_assignment": True, "raw_equal_except_id": False}
    ]
    for a, b in (("C101", "C401"), ("C401", "C101")):
        sheet = seed_sheet(survey, a, b)
        report = inspect_sheet(raw(sheet), survey=survey)
        assert report["status"] == "blocked"
        assert any(f["field"] == "receipts.pad_records" for f in report["findings"])
        assert not report["writable"]
        assert all(r["net"] is None for r in sheet["original"]["pattern"]["pads"])
        assert sheet["candidate"]["pattern"]["datum"] == ""


def test_order_change_and_new_electrical_information_leave_source_geometry_intact(survey):
    sheet = seed_sheet(survey, "C101", "C201")
    edited = sheet["candidate"]["pattern"]["pads"]
    edited.reverse()
    edited[0].update(net="CHASSIS", role="anchor", function="SHIELD")
    out = inspect_sheet(raw(sheet), survey=survey)
    assert out["catalogue"]["verified"] and not out["writable"]


@pytest.mark.parametrize(
    "field", ["angle", "delete", "duplicate", "id", "x", "receipt", "wrong_part"]
)
def test_cannot_change_a_catalogue_receipt_or_pad_under_a_measured_name(survey, field):
    sheet = seed_sheet(survey, "C101", "C201")
    sheet["origin"] = "measured"
    pads = sheet["candidate"]["pattern"]["pads"]
    if field == "angle":
        pads[-1]["rotation_deg"] = 180
    elif field == "delete":
        pads.pop()
    elif field == "duplicate":
        pads[-1] = deepcopy(pads[-2])
    elif field == "id":
        sheet["receipts"]["original"]["pad_ids"][2] = "different"
    elif field == "receipt":
        sheet["receipts"]["candidate"]["geometry_sha256"] = "f" * 64
    elif field == "x":
        pads[-1]["x"] += 0.000001
    else:
        sheet["original"]["model"] = "unrelated"
    result = inspect_sheet(raw(sheet), survey=survey)
    assert result["status"] == "blocked" and not result["writable"]
    assert not result["catalogue"]["verified"]


def test_conflicting_mount_is_blocked_even_with_a_shared_footprint(survey):
    current = seed_sheet(survey, "C101", "C301")
    r = inspect_sheet(raw(current), survey=survey)
    assert r["catalogue"]["verified"] and r["status"] == "blocked"
    assert any(f["kind"] == "blocked" and "安装" in f["message"] for f in r["findings"])
    current = seed_sheet(survey, "C401", "C301")
    assert len(current["original"]["pattern"]["pads"]) == 8
    assert inspect_sheet(raw(current), survey=survey)["status"] == "blocked"


@pytest.mark.parametrize(
    "change",
    [
        {"diameter": 1},
        {"slot": [2, 3]},
        {"plated": None},
        {"shape": "POLYGON"},
        {"top": False},
        {"id": "test3"},
    ],
)
def test_unconfirmed_or_other_shapes_cannot_be_prefilled_as_top_smt(survey, change):
    survey["items"][1]["pads"][0].update(change)
    with pytest.raises(ValueError, match="矩形"):
        seed_sheet(survey, "C101", "C201")
    with pytest.raises(ValueError, match="不同"):
        seed_sheet(survey, "C101", "C101")
    with pytest.raises(ValueError, match="完整"):
        seed_sheet({"full": False}, "C101", "C201")


def test_partial_evidence_does_not_hide_known_conflicts():
    sheet = blank_sheet()
    sheet["board"].update(width_mm=30, x_mm=31, layer="top", angle_deg=180)
    sheet["opening"]["edge"] = "left"
    sheet["candidate"].update(model="PART-A", drawing_model="PART-B")
    result = inspect_sheet(raw(sheet))
    known = {row["field"] for row in result["findings"] if row["kind"] == "blocked"}
    assert {"candidate.drawing_model", "opening.edge", "board"} <= known
    assert not result["states"] and not result["writable"]


def test_partial_tip_or_tolerance_is_not_silently_zero_filled():
    packet = intro_sheet()
    packet["conditions"]["plug"]["height_mm"] = None
    packet["conditions"]["tolerances_mm"]["z_bottom"] = None
    report = inspect_sheet(raw(packet))
    assert report["status"] == "review" and not report["states"]
    assert any(f["field"] == "conditions.plug.height_mm" for f in report["findings"])
    assert any("z_bottom" in f["message"] for f in report["findings"])
    packet["conditions"]["tolerances_mm"]["edge"] = -0.1
    with pytest.raises(ValueError, match="edge"):
        inspect_sheet(raw(packet))
