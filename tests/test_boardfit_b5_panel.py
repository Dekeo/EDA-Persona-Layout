"""A real reference dimension is not evidence of fit to a customer's enclosure."""

import pytest

from eda_persona_layout.boardfit.b5_reference import (
    panel_conditions,
    panel_example,
    panel_measurement,
    panel_sources,
    shoulder_measurement,
)


def test_independent_panel_and_base_datums_even_for_equal_stock():
    c = panel_conditions()
    sample = panel_measurement(c, 6.5)
    assert sample["center_z_mm"] == pytest.approx(11.68)
    base = panel_measurement(dict(c, base_mm=2.1), 6.5)
    wall = panel_measurement(dict(c, wall_mm=2.1), 6.5)
    assert base["center_z_mm"] == pytest.approx(11.78)
    assert wall["center_z_mm"] == pytest.approx(11.68)
    assert base["shoulder_intrusion_mm"] == pytest.approx(0.15)
    assert wall["shoulder_intrusion_mm"] == pytest.approx(0.25)
    assert wall["corner_mm"] == sample["corner_mm"]
    assert base["critical_low_mm"] == pytest.approx(sample["critical_low_mm"] - 0.1)


@pytest.mark.parametrize(
    ("offset", "state"),
    [
        (-1, "outside"),
        (-0.401, "outside"),
        (-0.40, "boundary"),
        (-0.399, "boundary"),
        (-0.15, "boundary"),
        (0, "boundary"),
        (0.099, "boundary"),
        (0.1, "boundary"),
        (0.101, "inside"),
        (1, "inside"),
    ],
)
def test_axial_shoulder_interval_keeps_equality_and_mouth_datum(offset, state):
    m = shoulder_measurement(panel_conditions(), offset)
    assert m["state"] == state
    assert m["low_mm"] == pytest.approx(offset - 0.10, abs=1e-9)
    assert m["high_mm"] == pytest.approx(offset + 0.40, abs=1e-9)
    assert m["shoulder_x_mm"] == pytest.approx(offset + 0.15, abs=1e-9)
    assert m["body_enters_panel"] is (offset < 0)
    assert m["writable"] is False


@pytest.mark.parametrize("invalid", [True, None, "", 1.001, -1.001, float("inf"), float("nan")])
def test_axial_bounds(invalid):
    with pytest.raises(ValueError):
        shoulder_measurement(panel_conditions(), invalid)


def test_panel_provenance_separates_fixture_assumptions_and_rechecked_documents():
    ref = panel_example()
    assert ref["shoulder"]["high_mm"] == ref["nominal"]["partial_worst_intrusion_mm"]
    assert ref["shoulder"]["shoulder_x_mm"] == ref["nominal"]["shoulder_intrusion_mm"]
    records = ref["source_records"]
    assert len(records) == 4 and all(r["local_hash_match"] is None for r in records)
    verified = {r["name"]: r["sha256"] for r in records}
    matches = panel_sources(verified)
    assert all(r["local_hash_match"] for r in matches)
    plug = next(r for r in matches if r["name"] == "USB_IF")
    assert plug["file_pages"] == [53] and "44" in plug["title"]
    assert all("1.60 ±0.16" not in r["dimensions_mm"] for r in records)
    assert any("假设试验板" in entry for entry in ref["conditions"]["conditions"])
    for name in verified:
        with pytest.raises(ValueError, match="摘要不符"):
            panel_example({**verified, name: "f" * 64})
        partial = panel_sources({k: v for k, v in verified.items() if k != name})
        assert [r["name"] for r in partial if r["local_hash_match"] is None] == [name]


def test_front_axis_dimension_is_not_half_the_outer_envelope_or_a_solder_height():
    data = panel_example()
    direct = data["direct_axis"]
    c = direct["conditions"]
    assert data["conditions"]["axis_basis"] == "half_assumed"
    assert c["axis_basis"] == "feet_to_center" and c["receiver"] == "USB4135"
    assert c["axis_mm"] == 1.68 and c["axis_uncertainty_mm"] == 0.25
    assert c["axis_mm"] != 3.25 / 2
    m = direct["nominal"]
    assert m["center_z_mm"] == 11.78 and m["z_error_mm"] == -0.02
    assert m["span_mm"] == pytest.approx(0.41)
    assert m["remaining_mm"] == pytest.approx(1.48097745)
    assert m["overmold_side_mm"] == -0.175
    assert m["partial_worst_intrusion_mm"] == 0.40
    assert not direct["writable"] and not c["measured_legacy_shell"]
    assert any("贴平" in s for s in c["conditions"])
    for r in direct["source_records"]:
        assert r["name"] != "USB4125" and r["local_hash_match"] is None
    verified = {r["name"]: r["sha256"] for r in direct["source_records"]}
    assert "USB4135" in verified
    assert all(
        r["local_hash_match"] for r in panel_example(verified)["direct_axis"]["source_records"]
    )
    with pytest.raises(ValueError, match="USB4135"):
        panel_example({**verified, "USB4135": "a" * 64})
    with pytest.raises(ValueError):
        panel_conditions(receiver="unverified")


def test_changing_which_dimension_is_known_can_change_the_conditional_result():
    base = panel_conditions()
    direct = panel_conditions(receiver="USB4135")
    for x in [-1.64, 1.64]:
        a = panel_measurement(base, 6.5, x)
        b = panel_measurement(direct, 6.5, x)
        assert a["clear"] and not b["clear"]
        assert a["lateral_limit_mm"] > abs(x) > b["lateral_limit_mm"]
        assert a["overmold_side_mm"] == b["overmold_side_mm"] == -1.815
        assert b["critical_low_mm"] > 6.5
        assert panel_measurement(direct, b["centered_mm"], x)["clear"]


@pytest.mark.parametrize("model", ["USB4125", "USB4135"])
@pytest.mark.parametrize("shift", [-2.5, -1.7, -1.64, -1, 0, 1.4, 1.61, 1.64, 1.76, 2.5])
def test_inverse_support_limits_and_nominal_height_match_an_independent_circle(model, shift):
    c = panel_conditions(receiver=model)
    sample = panel_measurement(c, 6.5, shift)
    center = 6.62 if model == "USB4125" else 6.52
    span = 0.285 if model == "USB4125" else 0.41
    assert sample["lateral_mm"] == shift

    # Upper right of a 12 x 7.6 R3 has centre (3,.8). Every tip corner
    # outside its straight portions must lie inside the clearance circle.
    def fits(z):
        return (4.14 + abs(shift) - 3) ** 2 + (1.215 + abs(z - center) + span - 0.8) ** 2 <= 2.9**2

    for z in (4, 5.4, 6.5, center, 7, 8.5, 9.6):
        m = panel_measurement(c, z, shift)
        assert m["clear"] is fits(z)
        assert m["clear"] is (
            m["lateral_limit_mm"] is not None and abs(shift) <= m["lateral_limit_mm"]
        )
        assert m["critical_low_mm"] == sample["critical_low_mm"]
        assert m["critical_high_mm"] == sample["critical_high_mm"]
    if not fits(center):
        assert sample["critical_low_mm"] is sample["critical_high_mm"] is None
        return
    for sign, k in ((-1, "critical_low_mm"), (1, "critical_high_mm")):
        z = sample[k]
        assert panel_measurement(c, z, shift)["clear"]
        for change in (-0.001, -1e-9, 1e-9, 0.001):
            step = z + sign * change
            assert fits(step) is (change <= 0)
            assert panel_measurement(c, step, shift)["clear"] is fits(step)


@pytest.mark.parametrize("bad", [True, False, None, "0", float("nan"), float("inf"), -2.501, 2.501])
def test_lateral_bounds_are_explicit(bad):
    with pytest.raises(ValueError):
        panel_measurement(panel_conditions(), 6.5, bad)
