"""Enclosure handoff in mm. XY centres are relative to the PCB lower-left;
Z dimensions are measured from the outside bottom face. Tolerance is the
total increase in each cutout dimension, shared equally by its two sides.
"""

import json
import re
from pathlib import Path

from ..core.models import CircuitDesign, Model
from .constraints import Edge, PlacementConstraintSet


class SideCutoutSpec(Model):
    designator: str
    edge: Edge
    center_along_edge_mm: float
    width_mm: float
    height_mm: float
    z_bottom_mm: float
    tolerance_mm: float


class TopWindowSpec(Model):
    designator: str
    center_x_mm: float
    center_y_mm: float
    width_mm: float
    height_mm: float
    kind: str


class MountingBossSpec(Model):
    designator: str
    x_mm: float
    y_mm: float
    hole_diameter_mm: float
    boss_outer_diameter_mm: float
    keepout_radius_mm: float


class EnclosureSpec(Model):
    enclosure_name: str
    coordinate_system: str = "mm; XY from lower-left PCB corner, Z from outer floor"
    board_size_mm: tuple[float, float]
    inner_size_mm: tuple[float, float, float]
    outer_size_mm: tuple[float, float, float]
    wall_thickness_mm: float
    board_thickness_mm: float
    standoff_height_mm: float
    xy_fit_per_side_mm: float
    max_component_height_mm: float
    max_bottom_height_mm: float
    side_cutouts: list[SideCutoutSpec]
    top_windows: list[TopWindowSpec]
    mounting_bosses: list[MountingBossSpec]


def build_enclosure_spec(
    design: CircuitDesign, constraints: PlacementConstraintSet
) -> EnclosureSpec:
    profile = constraints.enclosure
    board = design.board.bbox()
    parts = {c.designator: c for c in design.components}
    tol, wall = profile.cutout_tolerance_mm, profile.wall_thickness_mm
    bottom = max((c.height_mm for c in parts.values() if c.layer == "bottom"), default=0)
    top = max((c.height_mm for c in parts.values() if c.layer == "top"), default=0)
    thickness = profile.board_thickness_mm
    standoff = max(profile.standoff_height_mm, bottom + tol / 2)
    board_top = wall + standoff + thickness
    headroom = profile.max_internal_height_mm if profile.fixed_cavity else top
    inner_z = standoff + thickness + headroom + tol / 2
    side = []
    for rule in constraints.edge_constraints:
        c = parts[rule.designator]
        box = c.pcb_bbox()
        vertical = rule.edge in ("left", "right")
        side.append(
            SideCutoutSpec(
                designator=c.designator,
                edge=rule.edge,
                center_along_edge_mm=c.pcb_pos.y - board.min_y
                if vertical
                else c.pcb_pos.x - board.min_x,
                width_mm=(box.height if vertical else box.width) + tol,
                height_mm=c.height_mm + tol,
                z_bottom_mm=board_top - tol / 2,
                tolerance_mm=tol,
            )
        )
    windows = []
    for r in dict.fromkeys(r for g in constraints.user_facing_groups for r in g.designators):
        c = parts[r]
        box = c.pcb_bbox()
        windows.append(
            TopWindowSpec(
                designator=r,
                kind=c.role,
                center_x_mm=c.pcb_pos.x - board.min_x,
                center_y_mm=c.pcb_pos.y - board.min_y,
                width_mm=box.width + tol,
                height_mm=box.height + tol,
            )
        )
    bosses = []
    for rule in constraints.mounting_keepouts:
        c = parts[rule.designator]
        match = re.search(r"\bM(\d+(?:\.\d+)?)", c.package + " " + c.name, re.IGNORECASE)
        bore = (float(match[1]) if match else 3.0) + 0.2
        diameter = 2 * rule.keepout_radius_mm
        if diameter <= bore:
            raise ValueError(
                f"{c.designator}: boss diameter {diameter:g} must exceed hole {bore:g} mm"
            )
        bosses.append(
            MountingBossSpec(
                designator=c.designator,
                x_mm=c.pcb_pos.x - board.min_x,
                y_mm=c.pcb_pos.y - board.min_y,
                hole_diameter_mm=bore,
                boss_outer_diameter_mm=diameter,
                keepout_radius_mm=rule.keepout_radius_mm,
            )
        )
    inner = (board.width + tol, board.height + tol, inner_z)
    return EnclosureSpec(
        enclosure_name=profile.enclosure_name,
        board_size_mm=(board.width, board.height),
        inner_size_mm=inner,
        outer_size_mm=tuple(d + 2 * wall for d in inner),
        wall_thickness_mm=wall,
        board_thickness_mm=thickness,
        standoff_height_mm=standoff,
        xy_fit_per_side_mm=tol / 2,
        max_component_height_mm=max(top, bottom),
        max_bottom_height_mm=bottom,
        side_cutouts=side,
        top_windows=windows,
        mounting_bosses=bosses,
    )


def write_enclosure_spec(spec: EnclosureSpec, output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(spec.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return output_path


def export_openscad_shell(spec: EnclosureSpec, output_path: Path) -> Path:
    # Tables use only numbers and enumerated edges; designator strings are not SCAD source.
    holes = [
        [h.x_mm, h.y_mm, h.boss_outer_diameter_mm, h.hole_diameter_mm] for h in spec.mounting_bosses
    ]
    slots = [
        [
            s.edge,
            s.center_along_edge_mm,
            s.width_mm,
            s.height_mm,
            s.z_bottom_mm
            - spec.wall_thickness_mm
            - spec.standoff_height_mm
            - spec.board_thickness_mm,
        ]
        for s in spec.side_cutouts
    ]
    windows = [[w.center_x_mm, w.center_y_mm, w.width_mm, w.height_mm] for w in spec.top_windows]
    params = {
        "pcb": spec.board_size_mm,
        "wall": spec.wall_thickness_mm,
        "fit": spec.xy_fit_per_side_mm,
        "pcb_thickness": spec.board_thickness_mm,
        "standoff": spec.standoff_height_mm,
        "headroom": spec.inner_size_mm[2] - spec.board_thickness_mm - spec.standoff_height_mm,
        "bosses": holes,
        "slots": slots,
        "windows": windows,
    }
    header = "\n".join(f"{name} = {json.dumps(value)};" for name, value in params.items())
    source = (
        header
        + """
// Millimetres. Layout for printing: base and lid, both flat on the bed.
$fn = 64;
eps = 0.01;
origin_xy = wall + fit;
width = pcb[0] + 2*origin_xy;
depth = pcb[1] + 2*origin_xy;
pcb_top = wall + standoff + pcb_thickness;
rim = pcb_top + headroom;

module side_slot(s) {
    edge = s[0];
    start = origin_xy + s[1] - s[2]/2;
    z = pcb_top + s[4];
    if (edge == "left" || edge == "right")
        translate([edge == "left" ? -eps : width-wall-eps, start, z])
            cube([wall+2*eps, s[2], s[3]]);
    else
        translate([start, edge == "bottom" ? -eps : depth-wall-eps, z])
            cube([s[2], wall+2*eps, s[3]]);
}

module base() {
    difference() {
        cube([width, depth, rim]);
        translate([wall,wall,wall]) cube([width-2*wall,depth-2*wall,rim-wall+eps]);
        for (s = slots) side_slot(s);
        for (b = bosses)
            translate([origin_xy+b[0],origin_xy+b[1],-eps])
                cylinder(h=wall+2*eps,d=b[3]);
    }
    for (b = bosses)
        translate([origin_xy+b[0],origin_xy+b[1],wall-eps])
            difference() {
                cylinder(h=standoff+eps,d=b[2]);
                translate([0,0,-eps]) cylinder(h=standoff+3*eps,d=b[3]);
            }
}

module lid() {
    difference() {
        cube([width,depth,wall]);
        for (w = windows)
            translate([origin_xy+w[0]-w[2]/2,origin_xy+w[1]-w[3]/2,-eps])
                cube([w[2],w[3],wall+2*eps]);
        for (b = bosses)
            translate([origin_xy+b[0],origin_xy+b[1],-eps])
                cylinder(h=wall+2*eps,d=b[3]);
    }
}

base();
translate([width+5,0,0]) lid();
"""
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(source, encoding="utf-8")
    return output_path
