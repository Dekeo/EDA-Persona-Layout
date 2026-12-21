"""Check the fallback against geometry and fresh on-disk projects."""

from pathlib import Path

import pytest

from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.placement.autorouter import Pad
from eda_persona_layout.placement.contact_search import PITCH_MM, REACH_MM, _cells, _segments
from eda_persona_layout.placement.continuity import crosses_pad


@pytest.mark.parametrize(
    "a,b",
    [
        ((-2, -2), (1.75, -2)),
        ((-2, -2), (-2, 1.75)),
        ((-1.125, -0.875), (-1.125, -0.875)),
        ((-1.875, 1.625), (1.875, -1.875)),
        ((-1.8, -1.3), (0.3, 1.25)),
    ],
)
def test_contact_sweep_matches_brute_force_on_translated_grid(a, b):
    origin = (-4.125, -4.375)
    offset = (-0.35, 0.875)
    half = (0.525, 0.75)
    center = (-1.23, 0.875)
    expected = set()
    for i in range(36):
        for j in range(36):
            x, y = origin[0] + PITCH_MM * i, origin[1] + PITCH_MM * j
            pad = Pad(
                "T7", "P", "BUS", (x + offset[0], y + offset[1]), 2 * half[0], 2 * half[1], (2,)
            )
            if crosses_pad(a, b, pad, 0):
                expected.add((x, y))
    assert expected
    assert set(_cells(a, b, offset, half, origin, center)) == expected
    assert set(_cells(b, a, offset, half, origin, center)) == expected


def test_long_segment_is_clipped_to_the_bounded_search():
    center = (15.125, 7.25)
    points = list(_cells((-1e6, 7.25), (1e6, 7.25), (0, 0), (0.5, 0.1), (0, 0), center))
    assert len(points) == 2 * REACH_MM / PITCH_MM
    assert max(abs(x - center[0]) for x, _ in points) <= REACH_MM


def test_other_side_trace_cannot_guide_an_smd_pad_but_a_via_can():
    land = Pad("T7", "P", "BUS", (1, 2), 0.6, 0.8, (2,))
    route = {
        "tracks": [
            {"net": "BUS", "layer": 1, "start": (1, 2), "end": (2, 2)},
            {"net": "X", "layer": 2, "start": (2, 3), "end": (1, 4)},
            {"net": "BUS", "layer": 2, "start": (3, 2), "end": (4, 2)},
        ],
        "vias": [{"net": "BUS", "center": (3, 2)}, {"net": "X", "center": (1, 4)}],
    }
    assert _segments(land, route) == [((3, 2), (4, 2)), ((3, 2), (3, 2))]


def test_contact_search_follows_the_input_copper_and_never_edits_it(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    from boardfit_contact import audit, prepare
    from boardfit_stress import fixture

    original, shell = fixture(tmp_path / "original")
    source_hash = project_hash(original)
    points = []
    for name, settings in [("base", (0, 0)), ("bend", (-0.25, 0)), ("width", (0, 0.75))]:
        folder = tmp_path / name
        folder.mkdir()
        project = prepare(folder, original, settings)
        initial = project_hash(project)
        studio = Studio(folder / "review")
        draft = studio.open_project(project, shell)
        plan = studio.plan(draft, "仅允许移动 C3，禁止重布 GND。", zones=[B_ZONE])
        run = studio.confirm(plan["id"])
        candidate = run["candidates"]["local"]
        check = audit(folder, original, settings, run)
        assert check["source"] == initial == project_hash(project)
        assert check["guide"]["succeeded"] and check["guide"]["ordinary"] > 0
        assert 0 < check["guide"]["attempted"] <= check["guide"]["clear"]
        assert check["guide"]["blocked"] > 0
        assert len(candidate["preserved_nets"]) == 13
        assert not candidate["checks"]["unrouted_pairs"]
        records = candidate["routing_impact"]["record_retention"]["GND"]
        assert records["intact"] == records["before"] == records["after"]
        assert records["in_order"]
        points.append(check["center_mm"])
    assert points[0] != points[1] and points[0] != points[2]
    assert project_hash(original) == source_hash
