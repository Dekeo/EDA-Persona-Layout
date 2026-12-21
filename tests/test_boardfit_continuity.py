"""Respect each copper layer when a trace crosses a pad or another trace."""

from types import SimpleNamespace

import pytest

from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.placement.autorouter import DisconnectedNet, Pad, verify_copper_paths
from eda_persona_layout.placement.continuity import crosses_pad


def wire(a, b, layer=1, net="X"):
    return {"net": net, "start": a, "end": b, "layer": layer, "width": 0.2}


def via(point):
    return {"net": "X", "center": point, "diameter": 0.65, "drill": 0.3}


def verify(first, second, tracks, vias=()):
    design = SimpleNamespace(nets=[SimpleNamespace(net_name="X", nodes=[("A", "1"), ("B", "1")])])
    pads = [
        Pad(ref, "1", "X", (x, y), 0.6, 0.6, (layer,))
        for ref, (x, y, layer) in zip("AB", (first, second), strict=True)
    ]
    verify_copper_paths(design, pads, {"tracks": tracks, "vias": vias})


def test_same_layer_crossing_and_plated_connection_only():
    a = (0, 5, 1)
    b = (5, 0, 1)
    horizontal = wire((0, 5), (10, 5))
    vertical = wire((5, 0), (5, 10))
    verify(a, b, [horizontal, vertical])
    verify(a, (5, 5, 1), [horizontal])
    vertical["layer"] = 2
    with pytest.raises(DisconnectedNet, match="B.1"):
        verify(a, (5, 0, 2), [horizontal, vertical])
    verify(a, (5, 0, 2), [horizontal, vertical], [via((5, 5))])
    with pytest.raises(DisconnectedNet):
        verify(a, (5, 0, 2), [horizontal, vertical], [via((5, 5.0127))])


@pytest.mark.parametrize("shape", ["OVAL", "RECT", "ELLIPSE"])
def test_pass_through_uses_real_rotated_land(shape):
    pad = Pad.from_footprint("A", "1", "X", (7, 9), 4, 1, (1,), 45, shape=shape)
    assert crosses_pad((3, 5), (11, 13), pad, 45)
    # This segment crosses the AABB near a corner, missing the oblique pad.
    assert not crosses_pad((5, 10), (6, 11), pad, 45)
    assert crosses_pad((5, 10), (9, 8), pad, 45)


@pytest.mark.parametrize("orphan", ["via", "track"])
def test_disconnected_objects_are_reported_even_with_reachable_pads(orphan):
    lines = [wire((0, 5), (10, 5))]
    vias = []
    if orphan == "via":
        vias.append(via((2, 3)))
    else:
        lines.append(wire((2, 3), (7, 3)))
    with pytest.raises(DisconnectedNet) as info:
        verify((0, 5, 1), (10, 5, 1), lines, vias)
    (issue,) = info.value.failures
    assert issue["net"] == "X" and issue["missing"] == []
    assert issue["orphan_count"] == 1
    assert issue["orphan_examples_mm"][0]["kind"] == orphan


def test_simultaneous_failures_cannot_certify_a_broken_unchanged_net():
    a = wire((0, 0), (3, 4))
    b = wire((3, 4), (3, 7), net="Y")
    base = {"tracks": [a, b], "vias": []}
    after = {
        "tracks": [dict(a, width=0.25), b],
        "vias": [],
        "connectivity_failed": True,
        "disconnected_net": "X",
        "continuity_issues": [{"net": "X"}, {"net": "Y"}],
    }
    assert compare_copper(base, after)["status"] == "unverified"
    after["tracks"][1] = dict(b, width=0.3)
    diff = compare_copper(base, after)
    assert diff["changed_nets"] == ["X", "Y"]
    assert diff["preserved_nets"] == []


@pytest.mark.parametrize("vertical", [False, True])
def test_large_chain_works_in_either_axis(vertical):
    n = 3600

    def point(i):
        return (0, i * 0.05) if vertical else (i * 0.05, 0)

    line = [wire(point(i), point(i + 1)) for i in reversed(range(n))]
    verify((*point(0), 1), (*point(n), 1), line)
    line.pop(n // 2)
    with pytest.raises(DisconnectedNet):
        verify((*point(0), 1), (*point(n), 1), line)
