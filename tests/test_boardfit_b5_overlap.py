"""Independent measures of the straight portion of a pad/trace intersection."""

from itertools import product
from math import cos, hypot, radians, sin, sqrt
from types import SimpleNamespace as NS

import pytest

from eda_persona_layout.boardfit.b5_impact import contact_review, pending_evidence, trace_contacts
from eda_persona_layout.boardfit.b5_overlap import strip_overlap


def area(size, a, b, width, center=(0, 0)):
    result = strip_overlap(center, size, a, b, width)
    for x, y in result["polygon_mm"]:
        assert abs(x - center[0]) <= size[0] / 2 + 1e-8
        assert abs(y - center[1]) <= size[1] / 2 + 1e-8
        u, v = b[0] - a[0], b[1] - a[1]
        assert abs((x - a[0]) * v - (y - a[1]) * u) <= hypot(u, v) * (width / 2 + 1e-8)
        param = (x - a[0]) * u + (y - a[1]) * v
        assert -1e-7 <= param <= u * u + v * v + 1e-7
    assert 0 <= result["area_mm2"] <= size[0] * size[1] + 1e-9
    assert result["area_mm2"] <= width * hypot(a[0] - b[0], a[1] - b[1]) + 1e-9
    assert len(result["polygon_mm"]) <= 8
    assert bool(result["polygon_mm"]) == (result["area_mm2"] > 0)
    return result


@pytest.mark.parametrize(
    "start,end,width,expected",
    [
        ((-2, 0), (2, 0), 1, 2),
        ((-1, 0), (1, 0), 2, 4),
        ((-2, 0), (2, 0), 3, 4),
        ((0, 0), (0, 0.25), 0.2, 0.05),
        ((1, -2), (1, 2), 0.25, 0.25),
        ((-2, 1.125), (2, 1.125), 0.25, 0),
        ((-2, 1.124), (2, 1.124), 0.25, 0.002),
        ((-2, 1.126), (2, 1.126), 0.25, 0),
        ((0, 2), (0, 1), 0.5, 0),
        ((-2, -2), (2, 2), sqrt(2), 3),
        ((-2, 2), (2, -2), sqrt(2), 3),
        ((-1, 1), (1, -1), 0.1, 4 - 0.5 * (2 - 0.1 / sqrt(2)) ** 2 * 2),
        ((0, 0), (1, 1), sqrt(2), 1.5),
        ((-4, 3), (-2, 4), 1, 0),
    ],
)
def test_strip_is_clipped_to_the_four_sides_without_rounded_endcaps(start, end, width, expected):
    first = area((2, 2), start, end, width)
    assert first["area_mm2"] == pytest.approx(expected, abs=1e-9)
    assert area((2, 2), end, start, width) == first


@pytest.mark.parametrize("angle", [0, 1, 15, 27, 45, 67, 89, 90, 127, 135, 179, 180, 235, 270, 356])
def test_rotating_an_interior_strip_preserves_area_about_a_remote_board_origin(angle):
    w = 0.21
    for cx, cy in product([-92.25, 1.08], [1.2, 42.25]):
        u, v = cos(radians(angle)) * 0.3, sin(radians(angle)) * 0.3
        a, b = (cx - u, cy - v), (cx + u, cy + v)
        result = area((0.8, 0.8), a, b, w, (cx, cy))
        assert result["area_mm2"] == pytest.approx(0.6 * w, abs=1e-9)


@pytest.mark.parametrize(
    "parameter", ["width", "height", "start", "end", "nan", "zero", "negative"]
)
def test_false_or_missing_dimensions_never_turn_into_overlap(parameter):
    args = [(0, 0), (1, 2), (1, 2), (2, 3), 0.5]
    if parameter == "width":
        args[1] = (0, 1)
    elif parameter == "height":
        args[1] = (1, False)
    elif parameter == "start":
        args[2] = (None, 0)
    elif parameter == "end":
        args[3] = (float("inf"), 0)
    elif parameter == "zero":
        args[3] = args[2]
    elif parameter == "negative":
        args[4] = -0.2
    else:
        args[4] = float("nan")
    with pytest.raises(ValueError):
        strip_overlap(*args)


def test_positive_area_cannot_resolve_an_edge_or_off_pad_trace():
    board = NS(board=NS(origin=NS(x=15, y=-3)))
    pad = NS(
        shape="RECT",
        ref="J1",
        number="B5",
        center=(20.85, 23.15),
        width=1.2,
        height=0.6,
        layers={1},
        net="CC2",
        local_size=None,
    )

    def route(y):
        return {
            "tracks": [
                {
                    "start": (20.75, y - 3),
                    "end": (21.75, y - 3),
                    "width": 0.25,
                    "layer": 1,
                    "net": "CC2",
                }
            ]
        }

    for center, expected, overlap in [
        (26.5, -0.05, 0.0525),
        (26.45, 0, 0.0875),
        (26.25, 0.2, 0.175),
    ]:
        rows = trace_contacts(board, [pad], route(26.5), route(center), "J1", ["CC2"])
        proof = {"contacts": rows, "unresolved": [], "additional_nets": []}
        now = rows[0]["current"]
        assert now["inset_mm"] == expected
        assert now["strip"]["area_mm2"] == pytest.approx(overlap, abs=1e-9)
        assert bool(contact_review(proof)) == bool(pending_evidence(proof)) == (expected <= 0)
        assert rows[0]["prior"]["strip"]["area_mm2"] == pytest.approx(0.0525)
    empty = trace_contacts(board, [pad], {"tracks": []}, {"tracks": []}, "J1", [])[0]
    assert empty["prior"]["strip"] is None and empty["current"]["strip"] is None
