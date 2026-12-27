"""A missing drawing entry must not hide an independently provable conflict."""

import json

import pytest

from eda_persona_layout.boardfit.b5_examples import demo_record
from eda_persona_layout.boardfit.b5_intake import blank_sheet, inspect_sheet, intro_sheet


def read(data):
    value = inspect_sheet(json.dumps(data).encode())
    assert value["mode"] == "read_only" and value["writable"] is False and "id" not in value
    return value


def patch(item, fields):
    for k, value in fields.items():
        target = item
        *names, last = k.split(".")
        for part in names:
            target = target[part]
        target[last] = value
    return item


@pytest.mark.parametrize(
    "changed,detail",
    [
        ({"board.board_thickness_mm": None, "opening.width_mm": 7}, "横向"),
        ({"candidate.fields.reach.confirmed": False, "opening.height_mm": 2.1}, "竖向"),
        ({"conditions.min_tip_length_mm": 7.1}, "长度"),
        ({"conditions.min_tip_length_mm": None, "conditions.plug.width_mm": 9.0}, "金属端"),
        (
            {
                "candidate.pattern.insertion_mm": None,
                "candidate.fields.center_z.raw": 2.15,
                "candidate.fields.body_z.raw": 3.55,
            },
            "上沿",
        ),
        ({"candidate.pattern.mount": "vertical", "original.pattern.mount": "vertical"}, "安装"),
        ({"candidate.pattern.face": "+X", "original.pattern.face": "+X"}, "插接面"),
        ({"opening.z_bottom_mm": 0.2, "conditions.plug.height_mm": None}, "上沿"),
        ({"housing.standoff_height_mm": 0, "candidate.fields.offset.raw": None}, "下沿"),
        ({"opening.width_mm": None, "conditions.plug.height_mm": 2.6}, "金属端"),
        (
            {"candidate.fields.offset.tolerance": None, "conditions.tolerances_mm.along": 0.105},
            "对中",
        ),
        ({"board.x_mm": None, "housing.max_component_height_mm": 3.15}, "限高"),
    ],
)
def test_known_conflicts_survive_independent_omissions(changed, detail):
    data = read(patch(intro_sheet(), changed))
    assert data["status"] == "blocked"
    assert any(f["kind"] == "blocked" and detail in f["message"] for f in data["findings"])


@pytest.mark.parametrize(
    "key", ["direct", "negative", "shift", "tall", "shoulder", "unknown", "mismatch"]
)
def test_inverse_height_and_combined_clearances_match_individual_forward_margins(key):
    packet = intro_sheet()
    packet["candidate"] = demo_record(key, reviewed=True).model_dump()
    result = read(packet)
    for side, pose in (("original", "original"), ("candidate", "direct")):
        independent = result["independent"][side]
        forward = result["states"][pose]["margins"]
        for code, terms, scale in [
            ("mouth_width", ["left", "right"], 1),
            ("mouth_height", ["bottom", "top"], 1),
            ("plug_width", ["plug_left", "plug_right"], 1),
            ("plug_height", ["plug_bottom", "plug_top"], 1),
            ("mate_width", ["plug_fit_x"], 2),
            ("mate_height", ["plug_fit_z"], 2),
            ("body", ["body"], 1),
            ("bottom", ["bottom"], 1),
            ("top", ["top"], 1),
            ("plug_bottom", ["plug_bottom"], 1),
            ("plug_top", ["plug_top"], 1),
        ]:
            row = independent["checks"][code]
            assert not row["missing"]
            assert row["remaining_mm"] == pytest.approx(
                sum(forward[k]["remaining_mm"] for k in terms) * scale, abs=1e-8
            )
        h = packet["housing"]["standoff_height_mm"]
        bounds = independent["standoff"]
        assert bounds["low_mm"] == pytest.approx(
            max(0, h - min(forward[k]["remaining_mm"] for k in ("bottom", "plug_bottom")))
        )
        assert bounds["high_mm"] == pytest.approx(
            h + min(forward[k]["remaining_mm"] for k in ("top", "plug_top"))
        )
        assert bounds["status"] == ("within" if key != "tall" or side == "original" else "blocked")


def test_a_missing_uncertainty_is_not_a_zero_tolerance():
    sheet = intro_sheet()
    sheet["conditions"]["tolerances_mm"]["width"] = None
    result = read(sheet)
    assert result["status"] == "review" and not result["states"]
    checks = result["independent"]["candidate"]["checks"]
    assert checks["mouth_width"]["remaining_mm"] is None
    assert checks["plug_width"]["status"] == "review"
    assert checks["mouth_height"]["remaining_mm"] > 0
    assert checks["mouth_width"]["upper_bound_mm"] is not None
    sheet["opening"]["width_mm"] = 7.0
    result = read(sheet)
    row = result["independent"]["candidate"]["checks"]["mouth_width"]
    assert row["upper_bound_mm"] < 0 and row["remaining_mm"] is None
    assert row["status"] == "blocked" and row["missing"]


def test_unmeasured_standoff_is_not_filled_from_the_feasible_interval():
    sheet = intro_sheet()
    sheet["housing"]["standoff_height_mm"] = None
    value = read(sheet)
    assert value["status"] == "review" and not value["states"]
    row = value["independent"]["candidate"]
    assert row["standoff"]["status"] == "review" and row["standoff"]["current_mm"] is None
    assert row["standoff"]["low_mm"] < 2 < row["standoff"]["high_mm"]
    assert row["checks"]["top"]["remaining_mm"] is None
    sheet["conditions"]["tolerances_mm"]["standoff"] = None
    omitted = read(sheet)["independent"]["candidate"]["standoff"]
    assert omitted["low_mm"] is omitted["high_mm"] is None
    assert omitted["missing"]


@pytest.mark.parametrize("name,sign", [("low", -1), ("high", 1)])
def test_boundaries_inclusive_with_micron_excursions(name, sign):
    sheet = intro_sheet()
    bounds = read(sheet)["independent"]["candidate"]["standoff"]
    for step, status in [(0, "within"), (0.001, "blocked"), (-0.001, "within")]:
        sheet["housing"]["standoff_height_mm"] = round(bounds[name + "_mm"] + sign * step, 7)
        data = read(sheet)
        assert data["independent"]["candidate"]["standoff"]["status"] == status
        assert data["states"]["aligned"]["ok"] is (status == "within")


def test_blank_and_unconfirmed_inputs_never_create_a_positive_reading():
    before = read(blank_sheet())
    for s in ("original", "candidate"):
        assert all(v["remaining_mm"] is None for v in before["independent"][s]["checks"].values())
    sheet = intro_sheet()
    sheet["candidate"]["fields"]["mouth_width"].update(raw=20, confirmed=False)
    row = read(sheet)["independent"]["candidate"]["checks"]["mouth_width"]
    assert row["status"] == "review" and row["upper_bound_mm"] is None
