"""Independent dimensional arithmetic; no model, previous output or editor."""

import json
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.b3_examples import demo_record
from eda_persona_layout.boardfit.port_records import PortRecord, inspect_record, millimetres
from eda_persona_layout.mechanical.port import (
    Mouth,
    Placement,
    evaluate_port,
    mating_center,
    solve_pose,
)
from eda_persona_layout.placement.enclosure_handoff import SideCutoutSpec


def test_missing_offset_cannot_hide_a_transposed_height_pair():
    card = demo_record("direct")
    card.fields["offset"].raw = ""
    card.fields["center_z"].raw = "3.28"
    card.fields["mouth_height"].raw = "2.52"
    card.fields["body_z"].raw = "1.64"
    first = inspect_record(card)
    messages = [item["message"] for item in first["issues"]]
    assert any("Z + H/2" in msg and "4.54" in msg and "T 1.64" in msg for msg in messages)
    assert any("沿边" in msg and "缺少" in msg for msg in messages)
    assert "offset" not in first["mm"]
    card.fields["center_z"].corrected = "1.64"
    card.fields["body_z"].corrected = "3.28"
    second = inspect_record(card)
    assert "offset" not in second["mm"] and second["mm"]["center_z"] == 1.64
    assert not any("Z + H/2" in item["message"] for item in second["issues"])
    assert card.fields["center_z"].raw == "3.28"


def test_lateral_conflict_is_not_hidden_by_an_unrelated_missing_height():
    card = demo_record("direct")
    card.fields["body_z"].raw = None
    card.fields["offset"].raw = "0.9"
    report = inspect_record(card)
    assert any("W、D、Y" in s["message"] for s in report["issues"])


# Side wall fixture with a non-default centre.
def slot(edge="left", along=25):
    return SideCutoutSpec(
        designator="J4",
        edge=edge,
        center_along_edge_mm=along,
        width_mm=8.4,
        height_mm=4.2,
        z_bottom_mm=5.3,
        tolerance_mm=0.4,
    )


def shell():
    return SimpleNamespace(
        board_size_mm=(83, 51),
        board_thickness_mm=1.6,
        wall_thickness_mm=2.0,
        standoff_height_mm=2.1,
        xy_fit_per_side_mm=0.2,
        max_bottom_height_mm=3.6,
        max_component_height_mm=6.0,
    )


def connector(offset=0.35, *, z=1.70):
    return Mouth(7, 3, offset, z, 4.1, 0.15, 3.5)


@pytest.mark.parametrize(
    "edge,angle,layer,along,offset,x,y",
    [
        ("left", 0, "top", 25, 0.35, 3.95, 24.65),
        ("left", 0, "top", 35.10, -0.2, 3.95, 35.30),
        ("bottom", 90, "top", 41, 0.35, 41.35, 3.95),
        ("right", 180, "top", 22, 0.35, 79.05, 22.35),
        ("top", 270, "top", 53, -0.4, 53.40, 47.05),
        ("top", -90, "top", 35.10, 0.55, 34.55, 47.05),
        ("right", 0, "bottom", 32, 0.65, 79.05, 31.35),
        ("top", 90, "bottom", 13, 0.45, 13.45, 47.05),
        ("left", 180, "bottom", 21.25, -0.2, 3.95, 21.05),
        ("bottom", 270, "bottom", 11.20, 0.28, 10.92, 3.95),
    ],
)
def test_inverse_uses_local_axes_and_side(edge, angle, layer, along, offset, x, y):
    port = connector(offset)
    cutout = slot(edge, along)
    q = solve_pose(cutout, shell().board_size_mm, Placement(0, 0, angle, layer), port)
    assert (q.x, q.y) == pytest.approx((x, y))
    cx, cy, z = mating_center(q, port, shell())
    assert z == pytest.approx(7.4 if layer == "top" else 2.4)
    assert (cy if edge in ("left", "right") else cx) == pytest.approx(along)
    assert {"left": -cx, "bottom": -cy, "right": cx - 83, "top": cy - 51}[edge] == pytest.approx(
        0.15
    )


def test_upper_edge_remains_negative_after_translation_and_has_explicit_stack():
    spec, opening = shell(), slot()
    port = connector(0.42, z=2.5)
    q = solve_pose(opening, spec.board_size_mm, Placement(4, 25, 0, "top"), port)
    result = evaluate_port(
        spec,
        opening,
        q,
        port,
        {"mouth_height": 0.04, "center_z": 0.03},
        center_limit=0.1,
        reference_projection=0.15,
        shell_tolerances={
            "board": 0.01,
            "height": 0.02,
            "wall": 0.02,
            "standoff": 0.01,
            "z_bottom": 0.01,
        },
    )
    assert result["along_error_mm"] == 0
    assert result["center_mm"] == [-0.15, 25, 8.2]
    assert not result["ok"]
    assert result["margins"]["top"]["nominal_mm"] == -0.2
    assert result["margins"]["top"]["worst_mm"] == -0.32
    assert result["conflicts"][0]["shortfall_mm"] == 0.52


def test_critical_tolerances_zero_offset_is_not_a_default():
    spec, opening = shell(), slot()
    port = connector(0)
    q = solve_pose(opening, spec.board_size_mm, Placement(3.95, 25, 0, "top"), port)

    def fit(tol):
        return evaluate_port(
            spec,
            opening,
            q,
            port,
            {"offset": tol, "mouth_width": 0.8},
            center_limit=0.1,
            reference_projection=0.15,
        )

    assert fit(0.10)["ok"]
    just_out = fit(0.1001)
    assert not just_out["ok"]
    assert {x["direction"] for x in just_out["conflicts"]} == {"left", "right", "center"}
    assert just_out["margins"]["right"]["remaining_mm"] == -0.0001
    with pytest.raises(ValueError, match="非负"):
        fit(-0.01)
    with pytest.raises(ValueError, match="方向"):
        solve_pose(opening, spec.board_size_mm, Placement(4, 25, 180, "top"), port)
    with pytest.raises(ValueError, match="正交"):
        solve_pose(opening, spec.board_size_mm, Placement(4, 25, 45, "top"), port)


@pytest.mark.parametrize("x,direction", [(4.4, "recess"), (3.49, "protrusion")])
def test_normal_displacement_and_lateral_displacement_are_separate(x, direction):
    result = evaluate_port(
        shell(),
        slot(),
        Placement(x, 24.65, 0, "top"),
        connector(),
        {},
        center_limit=0.1,
        reference_projection=0.15,
    )
    assert result["along_error_mm"] == 0
    assert {c["direction"] for c in result["conflicts"]} == {direction, "datum"}


@pytest.mark.parametrize(
    "raw,unit,expected",
    [("+0.35 mm", "mm", 0.35), ("−5", "mil", -0.127), (0.25, "in", 6.35), ("0.0", "毫米", 0)],
)
def test_measurement_unit_roundtrip(raw, unit, expected):
    assert millimetres(raw, unit) == pytest.approx(expected)


@pytest.mark.parametrize(
    "raw,unit",
    [
        ("", "mm"),
        (None, "mm"),
        ("0", ""),
        ("35 mil", "mm"),
        ("2-3", "mm"),
        ("1.6 ± 0.2", "mm"),
        ("nan", "mm"),
        (float("inf"), "mm"),
        (True, "mm"),
    ],
)
def test_ambiguous_or_empty_readings_are_not_numbers(raw, unit):
    with pytest.raises(ValueError):
        millimetres(raw, unit)


def test_missing_center_and_unsubstantiated_zero_need_confirmation(tmp_path):
    data = demo_record("missing").model_dump(mode="json")
    data["fields"]["offset"].update(raw=0, region=None, annotation="", confirmed=True)
    data["fields"]["body_z"]["unit"] = "in"
    data["fields"]["center_z"]["confirmed"] = True
    data["drawing_model"] = "other"
    path = tmp_path / "dimensions.json"
    path.write_text(json.dumps(data), encoding="utf8")
    record, checksum = PortRecord.load(path)
    assert len(checksum) == 64
    result = inspect_record(record)
    assert "center_z" not in result["mm"]
    assert any(x["field"] == "offset" and "来源" in x["message"] for x in result["issues"])
    assert any(x["field"] == "body_z" and "矛盾" in x["message"] for x in result["issues"])
    assert any(x["field"] == "model" and "不符" in x["message"] for x in result["issues"])
    record.fields["center_z"].corrected = "1.58"
    resolved = inspect_record(record)
    assert resolved["mm"]["center_z"] == 1.58
    assert resolved["record"]["fields"]["center_z"]["raw"] is None
    path.write_text('{"unit":"in","unit":"mm"}', encoding="utf8")
    with pytest.raises(ValueError, match="重复"):
        PortRecord.load(path)
