"""Regression cases found by moving small components beside dense existing copper."""

from math import cos, dist, sin, tau
from random import Random

import pytest

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.models import CircuitDesign
from eda_persona_layout.core.revision_diff import compare_revisions, load_revision_inputs
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.saved_pads import Footprints
from eda_persona_layout.placement.autorouter import Pad
from eda_persona_layout.placement.copper_clearance import Shape, nearby_copper
from eda_persona_layout.placement.local_revision import (
    apply_target_poses,
    moved_parts,
    pose,
    route_candidate,
)


@pytest.fixture(scope="module")
def board(tmp_path_factory):
    template_board = template("single")
    assert not route_offline_design(template_board).unrouted_pairs
    project = Eprj3IO.write(template_board, tmp_path_factory.mktemp("source"))
    saved, copper = read_verified(project)
    return project, CircuitDesign.model_validate(saved.model_dump()), Footprints.read(saved), copper


def move(base, ref, x, y):
    return apply_target_poses(base, {ref: {**pose(base.get_component(ref)), "x": x, "y": y}})


@pytest.mark.parametrize(
    "ref,x,y,other,neighbour",
    [
        ("R5", 14.25, 27.125, ["VBUS"], None),
        ("R6", 14.25, 27.125, ["VBUS"], None),
        ("R5", 24.25, 27.125, ["GND"], None),
        ("R6", 24.25, 27.125, ["GND"], None),
        ("R3", 53.875, 21.5, ["DIS"], None),
        ("R1", 53.875, 21.5, ["DIS"], None),
        ("R4", 53.875, 21.5, ["DIS"], None),
        ("R7", 53.875, 21.5, ["DIS"], None),
    ],
)
def test_escape_does_not_release_distant_nets(board, ref, x, y, other, neighbour):
    _, base, pads, original = board
    changed = move(base, ref, x, y)
    result = route_candidate(base, changed, partial=True, pads_for=pads, protected={"LEDK"})
    assert result["moved"] == [ref]
    assert result["other_nets"] == other
    trace = result["routing_trace"]
    assert trace["passes"][0]["unrouted_pairs"]
    assert not trace["passes"][-1]["unrouted_pairs"]
    assert "LEDK" in trace["fixed"]
    assert (trace["neighbour"] or {}).get("net") == neighbour
    assert all("LEDK" not in p["extra"] for p in trace["passes"])
    diff = compare_copper(original, changed.metadata["routing"])
    assert diff["preserved_nets"] == trace["fixed"]
    assert diff["changed_nets"] == result["changed_nets"]


def test_no_release_of_blocked_protected_net(board):
    _, base, pads, original = board
    target = move(base, "R5", 24.25, 27.125)
    for net in ("GND", "DIS"):
        with pytest.raises(ValueError, match="保护网络.*" + net):
            route_candidate(base, target, partial=True, pads_for=pads, protected={net})
        assert compare_copper(original, target.metadata["routing"])["changed_nets"] == []


def test_route_around_protected_vias_survives_readback(board, tmp_path):
    project, _, _, original = board
    studio = Studio(tmp_path)
    draft = studio.open_project(project)
    plan = studio.plan(draft, "仅允许移动 R5，R5 移到 (24.25,27.125)，禁止重布 BAT")
    result = studio.confirm(plan["id"])["candidates"]["local"]
    assert result["other_nets"] == ["GND"]
    assert result["routing_impact"]["other_pad_conflicts"] == ["GND"]
    conflict = result["routing_impact"]["changed"]["GND"]["pad_conflict"]
    assert conflict["pad"] == "R5.1" and conflict["kind"] == "track"
    assert conflict["gap_mm"] < conflict["required_mm"]
    assert result["routing_impact"]["other_without_pad_conflict"] == []
    assert result["routing_trace"]["passes"][-1]["distance_mask"]
    assert not result["routing_trace"]["neighbour"]
    assert result["checks"]["offline_clearance"]["status"] == "passed"
    readback, saved = read_verified(result["project"])
    assert readback.get_component("R5").pcb_pos.y == pytest.approx(27.125)
    diff = compare_copper(original, saved)
    assert "BAT" in diff["preserved_nets"]
    assert diff["changed_nets"] == result["changed_nets"]


def test_small_displacement_can_keep_a_connected_locked_route(board, tmp_path):
    project, _, _, original = board
    studio = Studio(tmp_path)
    draft = studio.open_project(project)
    plan = studio.plan(draft, "C3 移到 (42.25,24)，禁止重布 GND、RAMP")
    run = studio.confirm(plan["id"])
    result = run["candidates"]["local"]
    assert result["moved"] == ["C3"]
    assert result["changed_nets"] == []
    assert result["routing_trace"]["still_connected"] == ["GND", "RAMP"]
    assert not result["routing_trace"]["passes"]
    readback, saved = read_verified(result["project"])
    assert readback.get_component("C3").pcb_pos.x == pytest.approx(42.25)
    assert compare_copper(original, saved)["changed_nets"] == []


def test_near_diagonal_respects_round_end_and_layer(board):
    _, base, _, _ = board
    pad = Pad("R4", "1", "VBUS", (20, 20), 1, 1, (1,))
    track = {"start": (19, 19), "end": (19.2, 19.2), "net": "GND", "layer": 1, "width": 0.2}
    route = {"tracks": [track], "vias": []}

    def blockers():
        return nearby_copper(base, [pad], route, moved=["R4"], reach=0.26)

    assert not blockers()
    track["end"] = (19.25, 19.25)
    assert blockers()[0]["net"] == "GND"
    track["layer"] = 2
    assert not blockers()


def test_movement_tolerance_matches_saved_report(board):
    _, base, _, _ = board
    shifted = move(base, "C3", 42.000001, 24)
    part = shifted.get_component("C3")
    part.pcb_rotation += 360
    assert moved_parts(base, shifted) == {}
    part.pcb_rotation += 0.01
    assert set(moved_parts(base, shifted)) == {"C3"}
    part.pcb_rotation = 180
    part.layer = "bottom"
    assert set(moved_parts(base, shifted)) == {"C3"}


def test_all_pad_witnesses_on_one_net_are_order_and_direction_independent(board):
    _, base, _, _ = board
    pads = [
        Pad(ref, "1", "VIN", (x, y), 1, 1, (1,))
        for ref, x, y in (("R4", 20, 20), ("R2", 24, 20), ("R5", 27, 20.75))
    ]
    line = {"start": (10, 20), "end": (40, 20), "width": 0.25, "layer": 1, "net": "GND"}
    other = dict(line, start=(50, 30), end=(51, 35))

    def hits(lands, segments, by_pad):
        return nearby_copper(
            base,
            lands,
            {"tracks": segments, "vias": []},
            moved=["R2", "R4", "R5"],
            reach=0.26,
            by_pad=by_pad,
        )

    found = hits(pads, [line, other], True)
    assert [p["pad"] for p in found] == ["R2.1", "R4.1", "R5.1"]
    assert [p["xy_mm"] for p in found] == [[24, 20], [20, 20], [27, 20]]
    assert [p["gap_mm"] for p in found] == [-0.125, -0.125, 0.125]
    assert found == hits(
        pads[::-1], [other, dict(line, start=line["end"], end=line["start"])], True
    )
    assert hits(pads, [line, other], False) == [found[0]]


def test_swept_witnesses_follow_oblique_lands_and_point_vias():
    rng = Random(50192)
    for i in range(1024):
        angle = rng.random() * tau
        w, h = [rng.uniform(0.1, 2) for _ in range(2)]
        vertices = tuple(
            (cos(angle) * u - sin(angle) * v, sin(angle) * u + cos(angle) * v)
            for u, v in ((w, h), (-w, h), (-w, -h), (w, -h), (w, h))
        )
        land = Shape("R1.1", "GND", (1,), vertices, 0)
        a = rng.uniform(-3, 3), rng.uniform(-3, 3)
        b = a if i % 4 == 0 else (rng.uniform(-3, 3), rng.uniform(-3, 3))
        trace = Shape("wire", "RAMP", (1,), (a, b), 0.125)
        p, q = land.witness(a, b)
        assert (p, q) == land.witness(b, a)
        assert dist(p, q) - trace.radius == pytest.approx(land.gap(trace), abs=1e-9)
        assert dist(a, q) + dist(q, b) == pytest.approx(dist(a, b), abs=1e-9)
        assert dist(p, land.nearest(p)) < 1e-9


def test_placement_without_nets_does_not_invalidate_the_version(tmp_path):
    design = template("single")
    design.nets = []
    design.metadata.pop("routing", None)
    with pytest.raises(ValueError, match=r"Netlist missing J1\.A5"):
        Eprj3IO.write(design, tmp_path)
    assert not list(tmp_path.iterdir())
    # A placement-only project has no copper or electrical assignments at
    # either endpoint. Preserve the physical pin inventory.
    for part in design.components:
        for pin in part.pins:
            pin.net = None
    design.power_rails = []
    design.wires = []
    design.net_labels = []
    assert not design.validate_integrity()
    Eprj3IO.write(design, tmp_path)
    saved = load_revision_inputs(tmp_path, 1, direct=True)
    assert not saved.integrity_warnings
    assert not saved.saved_copper["tracks"]
    routing = compare_revisions(saved, saved).routing
    assert routing["status"] == "unverified"
    assert routing["changed_nets"] is None
    assert not routing["copper_equivalence_verified"]


def test_fractional_file_origin_cannot_change_the_relative_route(board, tmp_path):
    from eda_persona_layout.boardfit.cases import B_ZONE
    from eda_persona_layout.web.boardfit import board_view

    project, base, _, _ = board
    dx, dy = -15.137, 34.518
    translated = base.model_copy(deep=True)
    translated.board.origin.x = dx
    translated.board.origin.y = dy

    def shift(point):
        return [point[0] + dx, point[1] + dy]

    for part in translated.components:
        part.pcb_pos.x += dx
        part.pcb_pos.y += dy
    for t in translated.metadata["routing"]["tracks"]:
        t["start"], t["end"] = shift(t["start"]), shift(t["end"])
    for v in translated.metadata["routing"]["vias"]:
        v["center"] = shift(v["center"])
    shifted = Eprj3IO.write(translated, tmp_path / "source")
    left = load_revision_inputs(project.parent, 1, direct=True)
    right = load_revision_inputs(shifted.parent, 2, direct=True)
    edit = compare_revisions(left, right)
    assert edit.layout["origin_shift"] == {"dx_mm": dx, "dy_mm": dy}
    assert edit.layout["moved_count"] == 0
    assert edit.routing["changed_nets"] == []

    studio = Studio(tmp_path / "review")

    def build(path):
        draft = studio.open_project(path)
        plan = studio.plan(draft, "避开横梁", zones=[B_ZONE])
        assert plan["original_conflict_refs"] == ["C3"]
        return studio.confirm(plan["id"])["candidates"]

    normal, offset = build(project), build(shifted)
    for kind in ("local", "full"):
        original, old = read_verified(normal[kind]["project"])
        changed, new = read_verified(offset[kind]["project"])
        assert changed.board.origin == translated.board.origin
        assert compare_copper(old, new, origins=((0, 0), (dx, dy)))["changed_nets"] == []
        assert offset[kind]["track_length_mm"] == normal[kind]["track_length_mm"]
        assert offset[kind]["via_count"] == normal[kind]["via_count"]
        for a, b in zip(board_view(original)["parts"], board_view(changed)["parts"], strict=True):
            assert a["ref"] == b["ref"]
            assert (a["x"], a["y"]) == pytest.approx((b["x"], b["y"]), abs=1e-5)
    assert (
        offset["local"]["alternatives"][0]["poses"] == normal["local"]["alternatives"][0]["poses"]
    )


def test_same_pose_and_whole_layout_keep_explicit_copper(board, tmp_path):
    project, _, _, original = board
    studio = Studio(tmp_path)
    draft = studio.open_project(project)
    plan = studio.plan(
        draft,
        "保留原壳。X=40-44，Y=18-26，限高 2 mm。禁止重布 LEDK",
        compare_routing=True,
    )
    run = studio.confirm(plan["id"])
    assert run["recommended"] == "local"
    results = run["candidates"]
    assert set(results) == {"full", "local", "retrace"}
    assert results["retrace"]["comparison"]["same_poses"]
    assert "LEDK" not in results["retrace"]["comparison"]["changed_between"]
    assert "Q1" in results["full"]["routing_trace"]["held_endpoints"]
    for name, candidate in results.items():
        _, saved = read_verified(candidate["project"])
        assert "LEDK" in compare_copper(original, saved)["preserved_nets"]
        trace = candidate["routing_trace"]
        assert "LEDK" in trace["fixed"]
        assert "LEDK" not in trace["released"]
        assert all("LEDK" not in step["extra"] for step in trace["passes"])
        if name != "local":
            assert trace["strategy"] == "protected_full"


def test_full_routing_rejects_an_intersecting_protected_trace(board):
    _, base, pads, prior = board
    target = move(base, "R5", 24.25, 27.125)
    with pytest.raises(ValueError, match="保护网络.*GND"):
        route_candidate(base, target, partial=False, pads_for=pads, protected={"GND"})
    assert compare_copper(prior, target.metadata["routing"])["changed_nets"] == []


def test_preserve_direct_contact_can_use_a_displaced_endpoint(board, tmp_path):
    from eda_persona_layout.boardfit.cases import B_ZONE
    from eda_persona_layout.boardfit.workflow import Studio

    project, *_ = board
    s = Studio(tmp_path / "review")
    p = s.plan(s.open_project(project), "保留原壳，禁止重布 RAMP", zones=[B_ZONE])
    run = s.confirm(p["id"])
    assert not run["failures"]
    assert run["recommended"] == "local"
    local, whole = (run["candidates"][k] for k in ("local", "full"))
    assert local["changed_nets"] == ["GND"]
    assert len(whole["moved"]) > 1 and "C3" in whole["moved"]
    assert whole["routing_trace"]["relocated_endpoints"]["C3"] == pose(
        Eprj3IO.read(local["project"]).get_component("C3")
    )
    for result in run["candidates"].values():
        assert "RAMP" in result["preserved_nets"]
        assert "RAMP" not in result["routing_trace"]["released"]
        assert result["checks"]["contact_review"][0]["net"] == "RAMP"
        assert not result["checks"]["unrouted_pairs"]
