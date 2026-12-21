"""Physical slots narrower than the placement grid, in board-relative coordinates."""

from math import dist

import pytest

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.panel import rules_for, template
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import height_margins, read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.saved_pads import Footprints
from eda_persona_layout.placement.constraints import HeightKeepoutZone
from eda_persona_layout.placement.enclosure_handoff import (
    build_enclosure_spec,
    write_enclosure_spec,
)
from eda_persona_layout.placement.extractor import ConstraintExtractor
from eda_persona_layout.placement.local_revision import _narrow_centers


def rib(label, x, y, u, v, limit=3.5):
    return HeightKeepoutZone(
        name=label, bbox={"min_x": x, "min_y": y, "max_x": u, "max_y": v}, max_height_mm=limit
    )


def test_only_facing_surfaces_form_a_slot():
    blocked = (3, 12.05, 18, 24, True)
    remote = (12.2, 35, 26, 30, False)
    on_grid = (12.25, 19, 19, 30, False)
    close = (12.18, 27, 22, 26, False)
    assert not _narrow_centers([blocked, remote, on_grid], 0, 12)
    assert _narrow_centers([blocked, remote, on_grid, close], 0, 12) == {12.115: {(22, 24)}}
    assert not _narrow_centers([blocked, close], 0.1, 12)


@pytest.mark.parametrize(
    ("angle", "layer", "dx", "dy", "cx", "cy"),
    [
        (180, "top", 0, 0, 42.125, 19.875),
        (45, "bottom", -15.137, 34.518, 42.125, 18.875),
        (135, "top", 14.486, -78.134, 41.875, 29.125),
    ],
)
def test_rotated_board_slots_are_searched_off_grid_and_measured_from_saved_bodies(
    angle, layer, dx, dy, cx, cy, tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    board = template("single")
    part = board.get_component("C3")
    part.layer = layer
    part.pcb_rotation = angle
    board.metadata["enclosure_profile"]["allow_bottom_placement"] = layer == "bottom"
    spec = build_enclosure_spec(board, ConstraintExtractor.extract(board))
    assert not route_offline_design(board).unrouted_pairs
    board.board.origin.x = dx
    board.board.origin.y = dy
    for item in board.components:
        item.pcb_pos.x += dx
        item.pcb_pos.y += dy
    for track in board.metadata["routing"]["tracks"]:
        for key in ("start", "end"):
            x, y = track[key]
            track[key] = [x + dx, y + dy]
    for via in board.metadata["routing"]["vias"]:
        x, y = via["center"]
        via["center"] = [x + dx, y + dy]
    project = Eprj3IO.write(board, tmp_path / "source")
    shell = write_enclosure_spec(spec, project.parent / "original.json")
    original_hash = project_hash(project)
    saved, old = read_verified(project)
    shape = part.pcb_bbox()
    half_w = shape.width / 2 + 0.075
    half_h = shape.height / 2 + 0.075
    zones = [
        rib("north", 20, cy + half_h, 70, 48),
        rib("south", 20, 0, 70, cy - half_h),
        rib("west", 20, 0, cx - half_w, 48),
        rib("east", cx + half_w, 0, 70, 48),
    ]
    app = Studio(tmp_path / "review")
    draft = app.open_project(project, shell)
    proposal = app.plan(draft, "保持外壳，避开加强肋", zones=zones)
    assert proposal["original_conflict_refs"] == ["C3"]
    run = app.confirm(proposal["id"])
    local = run["candidates"]["local"]
    after, copper = read_verified(local["project"])
    current = after.get_component("C3")
    assert (current.pcb_pos.x - dx, current.pcb_pos.y - dy) == pytest.approx((cx, cy), abs=1e-5)
    assert current.pcb_rotation == angle and current.layer == layer
    assert local["moved"] == ["C3"] and not local["other_nets"]
    assert local["changed_nets"] == compare_copper(old, copper)["changed_nets"]
    assert not copper["unrouted_pairs"] and not local["checks"]["lock_drift"]
    rows = height_margins(after, rules_for(after, spec, zones))
    assert local["checks"]["height_margins"] == rows
    assert {r["name"] for r in rows["C3"]} == {"north", "south", "east", "west"}
    for measure in rows["C3"]:
        assert measure["kind"] == "xy"
        assert measure["gap_mm"] == pytest.approx(0.075, abs=1e-5)
        assert dist(measure["body_point_mm"], measure["zone_point_mm"]) == pytest.approx(
            0.075, abs=1e-5
        )
    old_pads = {p.number: p for p in Footprints.read(saved)(saved) if p.ref == "C3"}
    for pad in Footprints.read(after)(after):
        if pad.ref == "C3":
            previous = old_pads[pad.number]
            assert pad.layers == previous.layers == ((1,) if layer == "top" else (2,))
            assert pad.center == pytest.approx(
                (previous.center[0] + cx - 42, previous.center[1] + cy - 24), abs=1e-5
            )
    assert project_hash(project) == original_hash


def test_vertical_allowance_and_xy_distance_are_different_measurements():
    board = template("single")
    spec = build_enclosure_spec(board, ConstraintExtractor.extract(board))
    zones = [
        rib("齐平", 41, 23, 43, 25, 5.5),
        rib("高盖", 41, 23, 43, 25, 7),
        rib("斜角", 44.45, 26.55, 47, 30),
    ]
    rows = height_margins(board, rules_for(board, spec, zones))["C3"]
    assert [(r["kind"], r["gap_mm"]) for r in rows] == [("z", 0), ("xy", 0.5), ("z", 1.5)]
    assert rows[1]["body_point_mm"] == [44.15, 26.15]
    assert rows[1]["zone_point_mm"] == [44.45, 26.55]
