"""Check the fine routing mask independently of the search's path choices."""

from itertools import pairwise, product
from math import dist, hypot

import pytest

from eda_persona_layout.placement.autorouter import _search, _steps_by_heading
from eda_persona_layout.placement.copper_clearance import Shape
from eda_persona_layout.placement.copper_grid import (
    Obstacle,
    RoutingMasks,
    blocked_by_distance,
    drill_exclusion,
)


@pytest.mark.parametrize(
    "a,b,radius",
    [
        ((-1.25, 0.5), (1.75, 0.5), 0.125),
        ((0.225, 2.1), (0.225, -2.3), 0.25),
        ((0.1, 0.3), (0.1, 0.3), 0.34),
        ((2.2, -1.4), (-0.25, 1.05), 0.125),
        ((-2.2, -1.4), (1.35, 0.6), 0.25),
        ((-1, -0.2), (0.2, 0.8), 0.0),
    ],
)
def test_distance_grid_matches_independent_shape_check(a, b, radius):
    shape = Obstacle("fixed", (1,), a, b, radius)
    points = (a, b) if radius else (a, (b[0], a[1]), b, (a[0], b[1]), a)
    fixed = Shape("test", shape.net, shape.layers, points, radius)
    step, clearance, bounds = 0.2, 0.385, (-15, 15, -15, 15)
    for via in (True, False):
        cells = set(shape.cells(step, clearance, bounds, via=via))
        expected = set()
        limit = hypot(clearance + radius, 0 if via else step / 2)
        for x, y in product(range(-15, 16), repeat=2):
            p = (x * step, y * step)
            gap = fixed.gap(Shape("point", "trial", (1,), (p, p), 0))
            if gap + radius < limit:
                expected.add((x, y))
        assert cells == expected
        if not via:
            for x, y in product(range(-15, 15), repeat=2):
                if (x, y) in cells:
                    continue
                for last in ((x + 1, y), (x, y + 1)):
                    if last not in cells:
                        line = ((x * step, y * step), (last[0] * step, last[1] * step))
                        assert (
                            fixed.gap(Shape("segment", "trial", (1,), line, 0)) >= clearance - 1e-8
                        )


def test_distance_grid_retains_layer_and_via_restrictions():
    obstacles = [Obstacle("A", (2,), (0, 0), (1, 1), 0)]
    args = (obstacles, 0.2, 0.385, (-5, 10, -5, 10))
    assert not blocked_by_distance(*args, "A", via=False)
    assert (0, 0) in blocked_by_distance(*args, "A", via=True)
    other = blocked_by_distance(*args, "B", via=False)
    assert (0, 0, 2) in other and (0, 0, 1) not in other
    assert (-2, -2, 2) not in other


@pytest.mark.parametrize("precise", [False, True])
@pytest.mark.parametrize("selected", [None, {"A", "B"}])
def test_incremental_masks_keep_overlaps_and_discard_reservations(precise, selected):
    grid = 0.2
    cache = RoutingMasks(grid, selected)
    shapes = [
        ("A", (1,), -1, -0.6, 0.6, 0.4),
        ("B", (1,), -0.2, -0.4, 1.2, 0.6),
        ("C", (2,), -0.6, -0.4, 0.6, 0.4),
        (None, (1, 2), 1, 1, 1.8, 1.8),
        ("B", (1, 2), -1.6, 1.4, -1.4, 1.6),
    ]
    if precise:
        shapes = [Obstacle(n, l, (x, y), (u, v), 0) for n, l, x, y, u, v in shapes]

    def mask(keep, extra, owner, via, margin=0.16, bounds=(-12, 12, -10, 10)):
        current = shapes[:keep] + extra
        got = cache.blocked(current, margin, bounds, owner, via=via, permanent=keep)
        expected = RoutingMasks(grid).blocked(current, margin, bounds, owner, via=via)
        assert got == expected
        return got

    for via in (False, True):
        index = (-8, 7) if via else (-8, 7, 1)
        assert index in mask(3, [shapes[-1]], "A", via)
        assert index not in mask(3, [], "B", via)
        assert index not in mask(3, [], "B", via, 0.20)
        assert index not in mask(4, [], "B", via, 0.16, (-6, 6, -6, 6))
        assert index in mask(5, [], "A", via)
        assert (index in mask(5, [], "B", via)) == via
    blocked = mask(5, [], "A", False)
    assert (0, 0, 1) in blocked and (0, 0, 2) in blocked
    assert (-5, 0, 1) not in blocked
    with pytest.raises(ValueError, match="append-only"):
        mask(2, [], "B", False)


@pytest.mark.parametrize("grid", [0.125, 0.175, 0.2, 0.25])
def test_drill_mask_matches_physical_separation_including_coincident_vias(grid):
    bounds = (-8, 5, -7, 8)
    for center in ((0, 0), (-0.5475, -0.43), (-4 * grid, 3 * grid), (0.2, -0.000000001)):
        for drill in (0.3, 0.45):
            expected = {
                (x, y)
                for x, y in product(range(-8, 6), range(-7, 9))
                if 1e-8 < dist(center, (x * grid, y * grid)) < drill + 0.3
            }
            assert set(drill_exclusion(center, grid, drill, bounds)) == expected


def test_heading_cache_preserves_costs_and_order_without_a_step_back_to_parent():
    for layer, h, v in ((1, 1, 1.18), (2, 1.68, 1.5)):
        for penalty in (7, 26, 44):
            table = _steps_by_heading(layer, h, v, penalty)
            for (a, b), moves in table.items():
                expected = []
                for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    if (i, j) == (-a, -b):
                        continue
                    cost = h if i else v
                    if (a or b) and (a != i or b != j):
                        cost += 0.04
                    expected.append((i, j, layer, cost))
                assert moves == (*expected, (0, 0, 3 - layer, penalty))


def test_flood_probe_uses_all_exits_after_via_and_finds_sealed_goals():
    start = (0, 0, 1)
    goal = (40, 40, 1)

    def clear(point):
        x, y, z = point
        return (
            0 <= x <= 42
            and 0 <= y <= 42
            and (z == 2 or point == goal or abs(40 - x) + abs(40 - y) > 1)
        )

    assert _search(start, goal, clear, lambda x, y: False, {goal}) is None
    result = _search(start, goal, clear, lambda x, y: (x, y) in {(40, 40), (20, 20)}, {goal})
    assert result[0] == start and result[-1] == goal
    assert [p for p, q in pairwise(result) if p[2] != q[2]] == [(20, 20, 1), (40, 40, 2)]
