"""Closed poses use measured geometry; no OpenCASCADE or client needed."""

import math

import pytest

from eda_persona_layout.core.models import BoardOutline, CircuitDesign, ComponentSpec, Point2D
from eda_persona_layout.mechanical.assembly import check_assembly, register_three_points
from eda_persona_layout.mechanical.interference import Box, check_pair
from eda_persona_layout.placement.constraints import BoardEdgeConstraint, PlacementConstraintSet
from eda_persona_layout.placement.enclosure_handoff import build_enclosure_spec


def cube(name, x):
    return Box(name, (x, 0, 0), (x + 2, 2, 2))


def test_22_01_box_penetration_volume_exact():
    row = check_pair(cube("A", 0), cube("B", 1))
    assert row["near"] and row["objects"] == ["A", "B"]
    assert row["status"] == "penetration" and row["position_mm"] == [1.5, 1, 1]
    assert row["intersection_volume_mm3"] == pytest.approx(4, abs=0.001)


def test_22_02_contact_vs_clearance_threshold():
    a = cube("post", 0)
    contact = check_pair(a, cube("PCB", 2), 0.2, mating_faces={("post", "PCB")})
    assert contact["min_clearance_mm"] == contact["intersection_volume_mm3"] == 0
    assert contact["status"] == "insufficient_clearance"
    gap = check_pair(a, cube("PCB", 2.3), 0.2)
    assert not gap["near"] and gap["status"] == "passed"
    assert gap["min_clearance_mm"] == pytest.approx(0.3, abs=0.001)
    assert check_pair(a, cube("B", 2.2001))["status"] == "needs_manual_review"
    diagonal = check_pair(a, Box("B", (2.15, 2.15, 0), (3, 3, 1)))
    assert diagonal["near"] and diagonal["status"] == "passed"
    assert diagonal["min_clearance_mm"] == pytest.approx(math.hypot(0.15, 0.15))
    for z, status in (
        (2, "exempt_contact"),
        (1.95, "penetration"),
        (2.05, "insufficient_clearance"),
    ):
        pcb = Box("PCB", (0, 0, z), (2, 2, z + 1))
        assert check_pair(pcb, a, mating_faces={("post", "PCB")})["status"] == status


def connector():
    part = ComponentSpec(
        designator="J1",
        name="port",
        role="connector",
        package="USB",
        sch_pos=Point2D(x=0, y=0),
        pcb_pos=Point2D(x=12, y=17),
        width_mm=4,
        footprint_depth_mm=6,
        height_mm=3,
        edge_preference="left",
    )
    return CircuitDesign(
        project_name="port",
        board=BoardOutline(width_mm=40, height_mm=20, origin=Point2D(x=10, y=7)),
        components=[part],
        nets=[],
        metadata={"plug_models": {"J1": {"width_mm": 5, "height_mm": 2, "depth_mm": 6}}},
    )


STEP = b"""ISO-10303-21;
HEADER;
ENDSEC;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=AXIS2_PLACEMENT_3D('',#1,$,$);
#3=BLOCK('Board',#2,40.,20.,1.6);
#4=BLOCK('J1',#2,4.,6.,3.);
#7=PRODUCT('J1','J1','',(#8));
ENDSEC;
END-ISO-10303-21;"""


def test_22_03_three_point_registration_and_j1_cutout_mismatch():
    design = connector()
    rules = PlacementConstraintSet(
        edge_constraints=[BoardEdgeConstraint(designator="J1", edge="left")]
    )
    spec = build_enclosure_spec(design, rules)
    design.components[0].pcb_pos.x = 48
    bad = check_assembly(design, spec, step=STEP)
    assert bad["transform"]["board_top_mm"] == 5.6
    assert max(bad["registration"]["residuals_mm"]) <= 0.01
    assert any(
        i["status"] == "cutout_edge_mismatch" and i["objects"] == ["J1", "cutout:J1"]
        for i in bad["issues"]
    )
    assert "右侧" in bad["change_requests"][0]
    rules.edge_constraints[0].edge = "right"
    spec = build_enclosure_spec(design, rules)
    result = check_assembly(design, spec, step=STEP)
    assert result["status"] == "passed", result
    assert result["interfaces"][0]["margins_mm"] == pytest.approx([0.2] * 4)
    assert result["plug_clearance_verified"]
    points = result["registration"]["measured_mm"]
    assert register_three_points(points, [points[0], points[2], points[1]])["mirrored"]
    assert register_three_points(points, points, "mil")["status"] == "failed"
    assert register_three_points(points, [points[0]] * 3)["status"] == "failed"
    rotated = [points[0], (2.2, 42.2, 4), (-17.8, 2.2, 4)]
    reg = register_three_points(points, rotated)
    assert not reg["mirrored"] and reg["status"] == "failed" and reg["orientation_error_deg"] == 90
    design.metadata["plug_models"]["J1"]["width_mm"] = 8
    hit = check_assembly(design, spec, step=STEP)
    assert not hit["plug_clearance_verified"]
    assert any(
        i["objects"] == ["plug:J1", "right"] and i["intersection_volume_mm3"] > 0
        for i in hit["issues"]
    )
    design.metadata.clear()
    assert not check_assembly(design, spec, step=STEP)["plug_clearance_verified"]


def test_22_04_bottom_interference_missing_step_and_bare_board():
    design = connector()
    spec = build_enclosure_spec(
        design,
        PlacementConstraintSet(
            edge_constraints=[BoardEdgeConstraint(designator="J1", edge="left")]
        ),
    )
    for scope, step in [
        (None, None),
        ("board_only", STEP),
        ("assembly", STEP.replace(b"J1", b"Q2")),
        ("assembly", STEP.replace(b"BLOCK('J1'", b"LABEL('J1'")),
    ]:
        report = check_assembly(design, spec, step=step, export={"step_scope": scope})
        assert report["status"] == "needs_manual_review"
        assert report["coverage"]["missing_models"] == ["J1"]
        if scope == "board_only":
            assert "仅含板体" in report["reason"]
    design.components[0].layer = "bottom"
    report = check_assembly(design, spec, step=STEP)
    assert report["bottom_clearances_mm"]["J1"] == -1
    assert any(
        i["objects"] == ["J1", "floor"] and i["intersection_volume_mm3"] == pytest.approx(24)
        for i in report["issues"]
    )
    bare = check_assembly(design, spec, include_enclosure=False)
    assert bare["status"] == "not_applicable" and "裸板" in bare["reason"]
