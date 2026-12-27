import json
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from typer.testing import CliRunner

from eda_persona_layout.cli import app
from eda_persona_layout.core.models import (
    BBox,
    BoardOutline,
    CircuitDesign,
    ComponentSpec,
    NetConnection,
    PinDef,
    Point2D,
    PowerRailSpec,
)
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
from eda_persona_layout.eda.svg_preview import render_enclosure_overlay_svg
from eda_persona_layout.placement.constraints import EnclosureProfile, HeightKeepoutZone
from eda_persona_layout.placement.enclosure_handoff import (
    EnclosureSpec,
    build_enclosure_spec,
    export_openscad_shell,
    write_enclosure_spec,
)
from eda_persona_layout.placement.extractor import ConstraintExtractor
from eda_persona_layout.placement.metrics import compare_layouts, evaluate_layout
from eda_persona_layout.placement.solver import PhysicsEnclosurePlacer, generate_baseline_layout


def control_board():
    parts = []
    nets = defaultdict(list)

    def part(ref, name, role, package, size, z, signals, module="logic", **extra):
        pins = []
        for i, net in enumerate(signals, 1):
            pin = str(i)
            pins.append(PinDef(name=net, number=pin, net=net))
            nets[net].append((ref, pin))
        parts.append(
            ComponentSpec(
                designator=ref,
                name=name,
                role=role,
                package=package,
                module=module,
                sch_pos=Point2D(x=15 + len(parts) % 5 * 35, y=35 + len(parts) // 5 * 28),
                pcb_pos=Point2D(x=0, y=0),
                width_mm=size[0],
                footprint_depth_mm=size[1],
                height_mm=z,
                pins=pins,
                **extra,
            )
        )

    part(
        "J1",
        "Type-C power",
        "connector",
        "USB-C",
        (7.5, 9),
        3,
        ["VBUS", "GND"],
        "input",
        plug_clearance_mm=1.2,
    )
    part(
        "U1",
        "Buck converter",
        "power",
        "SOT-23-6",
        (3, 3),
        1.2,
        ["VBUS", "SW", "FB", "GND"],
        "power",
    )
    part("L1", "Power inductor", "passive", "SMD", (5, 5), 4.5, ["SW", "3V3"], "power")
    part("D1", "Schottky diode", "protection", "SMA", (3, 2), 1.2, ["GND", "SW"], "power")
    part("C1", "Input filter", "passive", "0805", (2, 1.25), 1, ["VBUS", "GND"], "power")
    part("C2", "Output filter", "passive", "0805", (2, 1.25), 1, ["3V3", "GND"], "power")
    part("R1", "Feedback upper", "passive", "0603", (1.6, 0.8), 0.6, ["3V3", "FB"], "power")
    part("R2", "Feedback lower", "passive", "0603", (1.6, 0.8), 0.6, ["FB", "GND"], "power")
    part(
        "U2",
        "Controller",
        "mcu",
        "QFN-48",
        (6, 6),
        1.2,
        ["3V3", "GND", "OSC_IN", "OSC_OUT", "KEY_A", "KEY_B", "LED_A", "LED_B", "SCL", "SDA"],
    )
    part("Y1", "8 MHz crystal", "crystal", "3225", (3.2, 2.5), 0.9, ["OSC_IN", "OSC_OUT"])
    for i, n in enumerate(("OSC_IN", "OSC_OUT"), 3):
        part(f"C{i}", "18 pF load", "passive", "0603", (1.6, 0.8), 0.6, [n, "GND"])
    for i in range(5, 8):
        part(f"C{i}", "0.1 uF", "decoupling", "0603", (1.6, 0.8), 0.6, ["3V3", "GND"])
    part(
        "J2",
        "Sensor header",
        "connector",
        "JST",
        (4, 7),
        2.8,
        ["3V3", "GND", "SCL", "SDA"],
        "sensor",
        edge_preference="right",
    )
    for i in (1, 2):
        letter = "AB"[i - 1]
        part(
            f"K{i}",
            "Pushbutton",
            "button",
            "SMD",
            (3, 3),
            2,
            ["KEY_" + letter, "GND"],
            is_user_facing=True,
        )
        part(
            f"R{i + 2}",
            "LED current limit",
            "passive",
            "0603",
            (1.6, 0.8),
            0.6,
            ["LED_" + letter, "LED_K" + letter],
        )
        part(f"D{i + 1}", "Status LED", "led", "0805", (2, 1.25), 0.8, ["LED_K" + letter, "GND"])
    for i in range(1, 5):
        part(
            f"H{i}",
            "Mounting hole",
            "mounting_hole",
            "M3",
            (3.2, 3.2),
            0,
            [],
            keepout_radius_mm=3.2,
        )
    return CircuitDesign(
        project_name="Control-03",
        components=parts,
        board=BoardOutline(width_mm=65, height_mm=42, origin=Point2D(x=-8, y=3)),
        power_rails=[
            PowerRailSpec(net_name=n, nominal_v=v, is_ground=v == 0)
            for n, v in (("VBUS", 5), ("3V3", 3.3), ("GND", 0))
        ],
        nets=[NetConnection(net_name=n, nodes=nodes) for n, nodes in nets.items()],
    )


@pytest.fixture(scope="module")
def solved():
    design = control_board()
    profile = EnclosureProfile(
        height_keepout_zones=[
            HeightKeepoutZone(
                name="battery", bbox=BBox(min_x=6, min_y=19, max_x=16, max_y=29), max_height_mm=1.3
            )
        ]
    )
    result = PhysicsEnclosurePlacer.solve(design, enclosure=profile)
    assert result.feasible, result.infeasibility_reasons
    return result


def test_case03(solved, tmp_path):
    design = solved.design
    report = solved.metrics
    rules = solved.constraints
    assert report.feasible and report.violations == []
    assert report.overlap_pairs == report.out_of_board_components == []
    assert report.height_zone_violations == report.mounting_keepout_violations == []
    assert (
        report.edge_interface_compliance_rate
        == report.decoupling_compliance_rate
        == report.cluster_compliance_rate
        == 1
    )
    assert report.used_io_edges == ["left", "right"]
    clusters = defaultdict(set)
    for g in rules.micro_clusters:
        clusters[g.cluster_type].update(g.member_designators)
    assert clusters["power_loop"] >= {"C1", "C2", "D1", "L1"}
    assert clusters["crystal"] == {"Y1", "C3", "C4"}
    assert clusters["decoupling"] == {"C5", "C6", "C7"}
    assert rules.isolations
    assert {c.layer for c in design.components} == {"top"}
    baseline = evaluate_layout(generate_baseline_layout(control_board()), rules)
    comparison = compare_layouts(baseline, report)
    assert comparison.ratline_reduction_pct >= 25
    assert comparison.score_improvement > 0
    assert PhysicsEnclosurePlacer.solve(control_board(), rules).design == design
    spec = build_enclosure_spec(design, rules)
    assert spec.max_component_height_mm == 4.5
    assert (
        len(spec.side_cutouts) == 2
        and len(spec.top_windows) == 4
        and len(spec.mounting_bosses) == 4
    )
    j = design.get_component("J1")
    slot = spec.side_cutouts[0]
    assert slot.width_mm == pytest.approx(9.4) and slot.height_mm == pytest.approx(3.4)
    assert slot.center_along_edge_mm == pytest.approx(j.pcb_pos.y - design.board.origin.y)
    assert spec.outer_size_mm[0] == pytest.approx(69.4)
    assert spec.mounting_bosses[0].hole_diameter_mm == 3.2
    path = write_enclosure_spec(spec, tmp_path / "enclosure_spec.json")
    assert EnclosureSpec.model_validate_json(path.read_bytes()) == spec
    scad = export_openscad_shell(spec, tmp_path / "enclosure_shell.scad").read_text()
    for token in (
        "module base()",
        "module lid()",
        "module side_slot(s)",
        "for (b = bosses)",
        "for (w = windows)",
    ):
        assert token in scad
    svg = ET.parse(render_enclosure_overlay_svg(design, rules, spec, tmp_path / "overlay.svg"))
    for attr, count in (
        ("data-cutout", 2),
        ("data-window", 4),
        ("data-boss", 4),
        ("data-height", 26),
    ):
        assert len(svg.findall(f".//*[@{attr}]")) == count
    project = Eprj3IO.write(design, tmp_path / "project")
    assert Eprj3IO.read(project) == design
    assert Eprj3IO.validate(project).is_valid


def test_edge01_fixed_cavity_and_height():
    design = control_board()
    design.board.width_mm = design.board.height_mm = 10
    result = PhysicsEnclosurePlacer.solve(design, enclosure=EnclosureProfile(fixed_cavity=True))
    assert not result.feasible and result.design is None and result.infeasibility_reasons
    assert max(result.recommended_min_board_mm) > 10
    result = PhysicsEnclosurePlacer.solve(
        control_board(),
        enclosure=EnclosureProfile(max_internal_height_mm=3),
        allow_dual_side_fallback=True,
    )
    assert not result.feasible and not result.dual_side_suggested
    assert any("L1" in s and "4.5" in s and "3" in s for s in result.infeasibility_reasons)


def test_edge01_dual_side(tmp_path):
    original = control_board()
    template = original.get_component("R1")
    parts = [template.model_copy(deep=True) for _ in range(6)]
    for i, c in enumerate(parts):
        c.designator = f"R{i}"
        c.pins = []
        c.width_mm = c.footprint_depth_mm = 4
    # Build a mechanical fixture with no circuit, rather than deleting the
    # logical pin tables from a previously connected electrical project.
    design = CircuitDesign(
        project_name=original.project_name,
        board=BoardOutline(width_mm=12, height_mm=12),
        components=parts,
        nets=[],
        dfm=original.dfm,
    )
    result = PhysicsEnclosurePlacer.solve(design)
    assert not result.feasible and result.dual_side_suggested
    result = PhysicsEnclosurePlacer.solve(design, allow_dual_side_fallback=True)
    assert result.feasible, result.infeasibility_reasons
    assert {c.layer for c in result.design.components} == {"top", "bottom"}
    assert result.metrics.violations == [] and result.design.find_pcb_overlaps() == []
    source = Eprj3IO.write(design, tmp_path / "input")
    out = tmp_path / "packed"
    cli = CliRunner()
    placed = cli.invoke(
        app, ["place", str(source), "--out", str(out), "--allow-dual-side", "--export-enclosure"]
    )
    assert placed.exit_code == 0, (placed.output, placed.exception)
    roundtrip = Eprj3IO.read(out / design.project_name)
    assert [(c.layer, c.pcb_pos) for c in roundtrip.components] == [
        (c.layer, c.pcb_pos) for c in result.design.components
    ]
    assert cli.invoke(app, ["layout-eval", str(out / design.project_name)]).exit_code == 0
    assert (
        json.loads((out / "enclosure_spec.json").read_bytes())["max_bottom_height_mm"]
        == template.height_mm
    )


def test_exact_edge_frontage():
    original = control_board()
    parts = [original.get_component(ref).model_copy(deep=True) for ref in ("J1", "J2")]
    for c in parts:
        c.pins = []
        c.edge_preference = "left"
        c.plug_clearance_mm = 1
    design = CircuitDesign(
        project_name=original.project_name,
        board=original.board.model_copy(deep=True),
        components=parts,
        nets=[],
        dfm=original.dfm,
    )
    design.board.height_mm = 20  # 9 + 7 mm bodies and four 1 mm plug allowances.
    result = PhysicsEnclosurePlacer.solve(design)
    assert result.feasible, result.infeasibility_reasons
    a, b = result.design.components
    assert b.pcb_bbox().min_y - a.pcb_bbox().max_y == pytest.approx(2)


def test_edge03_repair(solved):
    damaged = solved.design.model_copy(deep=True)
    damaged.get_component("C5").pcb_pos = Point2D(x=54, y=43)
    port = damaged.get_component("J1")
    port.pcb_pos = Point2D(x=17, y=18)
    port.pcb_rotation = 180
    damaged.get_component("R1").pcb_pos = damaged.get_component("H2").pcb_pos
    report = evaluate_layout(damaged, solved.constraints)
    assert not report.feasible
    assert {"mounting_keepout", "edge_interface", "decoupling_distance"} <= {
        v.code for v in report.violations
    }
    assert "R1" in report.mounting_keepout_violations
    repaired = PhysicsEnclosurePlacer.solve(damaged, solved.constraints)
    assert repaired.feasible and repaired.metrics.violations == []
    assert (
        repaired.metrics.edge_interface_compliance_rate
        == repaired.metrics.decoupling_compliance_rate
        == 1
    )


@pytest.mark.parametrize(
    ("edge", "angle"), [("left", 0), ("bottom", 90), ("right", 180), ("top", 270)]
)
def test_custom_io_edge_and_panel(edge, angle):
    design = control_board()
    design.get_component("J2").edge_preference = "any"
    rules = ConstraintExtractor.extract(
        design, EnclosureProfile(primary_io_edge=edge, secondary_io_edge="none")
    )
    assert {e.edge for e in rules.edge_constraints} == {edge}
    rules.user_facing_groups[0].align_axis = "vertical"
    rules.user_facing_groups[0].preferred_zone = "front_center"
    rules.mounting_keepouts[0].center = Point2D(x=0, y=10)
    result = PhysicsEnclosurePlacer.solve(design, rules)
    assert result.feasible, result.infeasibility_reasons
    assert result.metrics.used_io_edges == [edge]
    assert result.design.get_component("H1").pcb_pos == Point2D(x=0, y=10)
    assert {c.pcb_rotation for c in result.design.components if c.role == "connector"} == {angle}
    spec = build_enclosure_spec(result.design, rules)
    assert len({w.center_x_mm for w in spec.top_windows}) == 1
    port = result.design.get_component("J1")
    port.pcb_rotation += 90
    report = evaluate_layout(result.design, rules)
    assert report.edge_interface_compliance_rate == 0.5


def test_edge_capacity_and_local_height(solved):
    design = control_board()
    design.get_component("J1").plug_clearance_mm = 30
    result = PhysicsEnclosurePlacer.solve(design, allow_dual_side_fallback=True)
    assert not result.feasible and result.recommended_min_board_mm[1] >= 69
    assert any("left edge" in reason for reason in result.infeasibility_reasons)
    design = solved.design.model_copy(deep=True)
    rules = solved.constraints
    design.get_component("L1").pcb_pos = rules.enclosure.height_keepout_zones[0].bbox.center
    assert "L1" in evaluate_layout(design, rules).height_zone_violations
    assert "L1" not in solved.metrics.height_zone_violations


def test_legacy_xy_and_z_independent(tmp_path):
    design = control_board()
    path = Eprj3IO.write(design, tmp_path)
    file = next(path.rglob("*.epcb2"))
    docs = parse_document_blocks(file.read_text(encoding="utf-8"))
    body = next(docs[-1].active("COMPONENT"))[1]
    metadata = json.loads(body["attrs"]["edaPersonaLayout"])
    metadata.pop("height_mm")
    body["attrs"]["edaPersonaLayout"] = json.dumps(metadata)
    file.write_text(serialize_document_blocks(docs), encoding="utf-8")
    j = Eprj3IO.read(path).get_component("J1")
    assert j.footprint_depth_mm == 9 and j.height_mm == 1.5
    j.height_mm = 2.2
    assert j.pcb_bbox().height == 9


def test_place_and_eval_cli(tmp_path):
    design = control_board()
    source = Eprj3IO.write(design, tmp_path / "input")
    runner = CliRunner()
    out = tmp_path / "out"
    result = runner.invoke(
        app, ["place", str(source), "--out", str(out), "--compare-baseline", "--export-enclosure"]
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert "Ratline" in result.output and "Score" in result.output
    for name in (
        "pcb_preview.svg",
        "pcb_comparison.svg",
        "enclosure_shell.scad",
        "enclosure_spec.json",
        "enclosure_preview.svg",
    ):
        assert (out / name).stat().st_size > 0
    result = runner.invoke(app, ["layout-eval", str(out / design.project_name)])
    assert result.exit_code == 0 and "0 violations" in result.output
    profile = tmp_path / "fixed.json"
    profile.write_text('{"max_internal_height_mm":3,"fixed_cavity":true}')
    blocked = tmp_path / "blocked"
    result = runner.invoke(
        app, ["place", str(source), "--out", str(blocked), "--enclosure", str(profile)]
    )
    assert result.exit_code != 0 and "L1" in result.output and "Recommended" in result.output
    assert not blocked.exists()
    result = runner.invoke(app, ["layout-eval", str(source), "--enclosure", str(profile)])
    assert result.exit_code != 0 and "L1" in result.output


def test_place_from_index_cannot_overwrite_input(tmp_path):
    source = Eprj3IO.write(control_board(), tmp_path / "input")
    index = source / f"{source.name}.eprj3"
    original = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
    runner = CliRunner()
    for destination in (source.parent, source / "nested"):
        blocked = runner.invoke(app, ["place", str(index), "--out", str(destination)])
        assert blocked.exit_code != 0 and "separate" in blocked.output
    assert all(p.read_bytes() == content for p, content in original.items())
    out = tmp_path / "out"
    placed = runner.invoke(app, ["place", str(index), "--out", str(out)])
    assert placed.exit_code == 0, placed.output
    result = runner.invoke(app, ["layout-eval", str(out / source.name / index.name)])
    assert result.exit_code == 0 and "0 violations" in result.output


@pytest.mark.skipif(discover_lceda_executable() is None, reason="Official EasyEDA CLI unavailable")
def test_case03_official_format(solved, tmp_path: Path):
    bridge = LcedaCliBridge(dry_run=False)
    project = Eprj3IO.write(solved.design, tmp_path)
    for ext in ("*.esch2", "*.epcb2"):
        result = bridge.validate_file_official(next(project.rglob(ext)))
        assert result.ok, result.stdout
        assert result.parsed_json["value"]["summary"]["error"] == 0
