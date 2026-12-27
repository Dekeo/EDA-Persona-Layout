"""Continuous necessary conditions are distinct from checks of a routing grid."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_axis_bound import axis_lower_bound, verify_bound
from eda_persona_layout.placement.autorouter import Pad


def pad(**changes):
    values = {
        "ref": "J1",
        "number": "1",
        "net": "CC",
        "layers": (1,),
        "width": 2,
        "height": 2,
        "center": (0, 0),
    }
    return Pad(**(values | changes))


def line(a, b, net="CC", *, layer=1, width=0.2):
    return {"start": a, "end": b, "layer": layer, "width": width, "net": net}


def scan(*tracks, axis="Y", lo=-1, hi=1, lands=None, vias=None, **opts):
    return axis_lower_bound(
        [pad()] if lands is None else lands,
        {"tracks": list(tracks), "vias": vias or []},
        {"axis": axis, "low_mm": lo, "high_mm": hi},
        ref="J1",
        spacing_mm=0.26,
        **opts,
    )


@pytest.mark.parametrize("axis", ["X", "Y"])
def test_two_different_end_segments_do_not_imply_a_bound(axis):
    def across(y, net):
        return line(*(((x, y) if axis == "Y" else (y, x)) for x in (-3, 3)), net)

    bottom = across(-2.3, "BAT")
    top = across(2.3, "BAT")
    # A different old trace would be too close at each end. Neither
    # constrains the opposite end. The middle position clears both.
    data = scan(bottom, top, across(0, "CC"), axis=axis)
    assert data["required_nets"] == [] and data["witnesses"] == []
    assert data["lower_bound"] == 0 and data["writable"] is False


@pytest.mark.parametrize("axis", ["X", "Y"])
def test_same_primitive_proves_both_endpoints_and_interior(axis):
    def orientation(x, y):
        return (x, y) if axis == "Y" else (y, x)

    old = line(orientation(-4, 1.31), orientation(4, 1.31), "BAT")
    own = line(orientation(-4, 0), orientation(4, 0))
    args = {"lo": 0, "hi": 0.10, "axis": axis, "protected": ["BAT", "SAFE"]}
    answer = scan(own, old, **args)
    assert answer["required_nets"] == answer["protected_conflicts"] == ["BAT"]
    (witness,) = answer["witnesses"]
    assert witness["reason"] == "spacing" and witness["kind"] == "track"
    assert witness["net"] == "BAT" and witness["pad"] == "J1.1"
    assert witness["gaps_mm"] == [0.21, 0.11] and witness["gap_upper_bound_mm"] == 0.21
    assert witness["centers_mm"] == [list(orientation(0, u)) for u in (0, 0.1)]
    assert witness["pad_net"] == "CC"
    assert scan({**old, "start": old["end"], "end": old["start"]}, own, **args) == answer


def test_do_not_round_a_permitted_equality_into_a_conflict():
    own = line((-2, 0), (2, 0))

    def offset(x):
        return scan(own, line((x, -4), (x, 4), "BAT"))["required_nets"]

    assert offset(1.36) == offset(1.360002) == []
    assert offset(1.359998) == ["BAT"]


def test_swept_contact_uses_open_interior_and_all_top_tracks():
    edge = line((-5, 2), (5, 2))
    other_net = line((-5, 0), (5, 0), "BAT")
    wrong_layer = line((-5, 0), (5, 0), layer=2)
    data = scan(edge, wrong_layer, other_net)
    entry = next(p for p in data["witnesses"] if p["net"] == "CC")
    assert entry["reason"] == "contact" and entry["max_swept_inset_mm"] == 0
    assert entry["tested"] == 1 and entry["swept_mm"] == [[-1, -2], [1, 2]]
    assert entry["insets_mm"] == [-2, 0]
    assert entry["centers_mm"] == [[0, -1], [0, 1]]
    assert entry["start_mm"] == [-5, 2] and entry["end_mm"] == [5, 2]
    assert scan(edge, line((-5, 1.999999), (5, 1.999999)))["required_nets"] == []
    assert scan(line((0, 3), (2, 1)))["required_nets"] == ["CC"]
    assert scan(line((0, 3), (2, 0.99)))["required_nets"] == []
    assert scan(wrong_layer)["witnesses"][0]["max_swept_inset_mm"] is None


def test_via_can_block_another_net_but_does_not_replace_a_trace_witness():
    via = {"center": (1.29, 0), "net": "X", "diameter": 0.4}
    data = scan(vias=[via, {**via, "net": "CC"}])
    assert data["required_nets"] == ["CC", "X"]
    blocker = next(p for p in data["witnesses"] if p["net"] == "X")
    assert blocker["kind"] == "via" and blocker["gaps_mm"] == [0.09, 0.09]


def test_diagonal_corner_and_single_position_preserve_physical_pads():
    far = line((0, 2.6), (2.6, 0), "BAT")
    near = line((0, 2.4), (2.4, 0), "BAT")
    own = line((-2, 0), (2, 0))
    assert not scan(far, own, hi=0, lo=0)["witnesses"]
    lands = [pad(), pad(number="2", center=(-0.01, 0))]
    before = deepcopy(lands)
    proof = scan(near, own, hi=0, lo=0, lands=lands)
    assert {x["pad"] for x in proof["witnesses"]} == {"J1.1", "J1.2"}
    assert proof["lower_bound"] == 1 and lands == before


@pytest.mark.parametrize(
    "options",
    [
        {"axis": "Z"},
        {"lo": 2},
        {"hi": float("nan")},
        {"lands": []},
        {"lands": [pad(layers=(2,))]},
        {"lands": [pad(shape="OVAL")]},
        {"lands": [pad(local_size=(1, 2))]},
        {"lands": [pad(net=None)]},
        {"lands": [pad(width=0)]},
        {"lands": [pad(drill_diameter=0.2)]},
    ],
)
def test_no_claim_with_unsupported_geometry(options):
    with pytest.raises(ValueError):
        scan(**options)


def test_checked_point_must_account_for_each_unavoidable_change():
    bound = scan(line((-4, 2), (4, 2)))
    value = {"status": "checked", "changed_nets": []}
    with pytest.raises(ValueError, match="下界"):
        verify_bound(bound, value)
    verify_bound(bound, {"status": "review", "changed_nets": []})
    verify_bound(bound, {"status": "blocked"})
    verify_bound(bound, {**value, "changed_nets": ["X", "CC"]})
