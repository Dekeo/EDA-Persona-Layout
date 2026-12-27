"""Distance constraints are independent of the pose and the planner."""

import csv
from copy import deepcopy
from io import StringIO
from itertools import permutations
from math import dist, hypot

import pytest

from eda_persona_layout.boardfit.b5_span import distances, span_csv, span_packet, witness
from eda_persona_layout.boardfit.port_alignment import SIGNALS


def example(*, repeat=False):
    result = [{"id": f"e{i}", "pin": p, "x": i * 10 - 25, "y": 0} for i, p in enumerate(SIGNALS)]
    for i, point in enumerate([(-35, 5), (35, 5), (35, -40), (-35, -40)]):
        result.append(
            {"id": f"e{i + 6}", "pin": "7" if repeat else str(i + 7), "x": point[0], "y": point[1]}
        )
    return result


@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("repeat", [True, False])
@pytest.mark.parametrize("count", (6, 8, 10))
def test_unrestricted_pose_and_reflections_retain_all_distances_but_do_not_authorize(
    direction, repeat, count
):
    left = example(repeat=repeat)[:count]
    right = deepcopy(left[::-1])
    for p in right:
        x, y = p["x"], p["y"] * direction
        # Build exact hundredths before converting to receipt coordinates.
        p.update(
            x=(20 * (4 * x - 3 * y) - 701) / 100,
            y=(20 * (3 * x + 4 * y) + 2680) / 100,
            id="new-" + p["id"],
        )
    # A reflection is intentionally invisible to distances. This is a one-way exclusion.
    item = witness(distances(left), distances(right))
    assert item["entities"] == count and item["spans"] == count * (count - 1) // 2
    assert not item["different"] and not item["write_allowed"]
    assert item["lower_mm"] == 0


def test_no_superposition_even_if_every_contact_matches():
    a, b = example(), example()
    b[8]["x"] += 1
    b[9]["x"] -= 1
    one = witness(distances(a), distances(b))
    assert one["different"] and one["entities"] == 10
    assert one["lower_mm"] == 0.0254
    assert one["gap_mm"] == 0.0508
    assert sorted(one["pins"]) == ["10", "9"]
    assert one["rank"] == one["group_size"] == 1
    rev = witness(distances(b[::-1]), distances(a[::-1]))
    assert one["lower_mm"] == rev["lower_mm"]
    assert one["before"] == rev["after"] and one["after"] == rev["before"]


@pytest.mark.parametrize("count", (6, 8, 10))
def test_partial_labels_never_gain_synthetic_extra_pad_matches(count):
    a, b = example(), example(repeat=True)[:count]
    if count > 6:
        b[-1]["x"] += 40
    item = witness(distances(a), distances(b))
    assert item["entities"] == 6 and item["spans"] == 15
    assert item["lower_mm"] == 0 and item["coverage"] == "contacts"


def test_masked_change_in_shape_unseen_by_centres_never_means_fit():
    a, b = example(), example()
    b[0].update(width=72, rotation=90)
    item = witness(distances(a), distances(b))
    assert not item["different"] and item["lower_mm"] == 0
    assert not item["write_allowed"]


@pytest.mark.parametrize("h", [-2.45, 0.001, 5, 27])
def test_duplicate_number_bound_valid_under_every_pairing(h):
    a, b = example(repeat=True), example(repeat=True)
    b[6]["x"] += h
    item = witness(distances(a), distances(b))
    assert item["different"] and item["lower_mm"] > 0
    assert item["group_size"] in (4, 6)
    assert item["rank"] <= item["group_size"]
    for perm in permutations(b[6:]):
        r = b[:6] + list(perm)
        worst = max(
            abs(
                dist((a[i]["x"], a[i]["y"]), (a[j]["x"], a[j]["y"]))
                - dist((r[i]["x"], r[i]["y"]), (r[j]["x"], r[j]["y"]))
            )
            * 0.0254
            for i in range(10)
            for j in range(i)
        )
        assert 2 * item["lower_mm"] <= worst + 1e-13
        assert witness(distances(a), distances(r)) == item


def test_unrounded_difference_too_small_to_print_is_not_equality():
    a, b = example(), example()
    b[9]["x"] += 1e-12
    item = witness(distances(a), distances(b))
    assert item["different"] and not item["write_allowed"]
    assert item["lower_mm"] == 0


def test_decimal_receipt_tail_is_retained_even_when_display_is_rounded():
    first = example()[:6]
    second = deepcopy(first)
    for p in second:
        x = p["x"]
        p.update(x=4 * x / 5 - 7.01, y=3 * x / 5 + 26.8)
    assert str(second[0]["x"]) == "-27.009999999999998"
    item = witness(distances(first), distances(second))
    assert item["different"] and not item["write_allowed"]
    assert item["gap_mm"] == item["lower_mm"] == 0


def test_non_axial_bound_is_conservative_after_decimal_conversion():
    a, b = example(), example()
    b[9]["y"] -= 1.5
    item = witness(distances(a), distances(b))

    def length(pads, ids):
        p, q = [next(x for x in pads if x["id"] == e) for e in ids]
        return hypot(q["x"] - p["x"], q["y"] - p["y"]) * 0.0254

    expected = abs(length(a, item["before"]) - length(b, item["after"])) / 2
    assert expected - 1.1e-10 <= item["lower_mm"] <= expected + 1e-14


@pytest.mark.parametrize(
    "field,value",
    [
        ("x", None),
        ("x", True),
        ("y", "18"),
        ("y", float("inf")),
        ("id", "e3"),
        ("pin", "7"),
        ("id", ""),
    ],
)
def test_unknown_or_missing_entity_rejected(field, value):
    one = example()
    one[0][field] = value
    with pytest.raises(ValueError):
        distances(one)


def test_export_checks_exact_pair_coverage_and_recomputes_view():
    a, b = example(), example()
    b[-1]["y"] -= 1
    b[-1]["id"] = "=NOT_A_FORMULA()"
    items = [{"code": key, "top_only": True, "pads": p} for key, p in [("C1", a), ("C2", b)]]
    aligned = [{"from": "C1", "to": "C2", "same_number_multiset": True, "write_allowed": False}]
    spans = span_packet(items, aligned)
    view = {"aligned": aligned, "items": items, "spans": spans}
    exported = list(csv.DictReader(StringIO(span_csv(view).decode("utf-8-sig"))))
    assert len(exported) == 1 and exported[0]["可写"] == "否"
    assert "NOT_A_FORMULA" in str(exported)
    assert not any(v.startswith("=") for v in exported[0].values())
    assert spans["summary"]["nonzero"] == 1
    spans["pairs"]["C1/C2"]["lower_mm"] = 0
    with pytest.raises(ValueError):
        span_csv(view)
    for invalid in (
        [],
        aligned * 2,
        [{**aligned[0], "write_allowed": True}],
        [{**aligned[0], "same_number_multiset": False}],
    ):
        with pytest.raises(ValueError):
            span_packet(items, invalid)
