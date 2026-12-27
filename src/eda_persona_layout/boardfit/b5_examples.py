"""B5 test fixture. One single-light board and a distinct, isolated SHIELD net.

This module only makes new synthetic projects. It never annotates an import.
"""

from decimal import Decimal
from itertools import pairwise
from uuid import uuid4

from ..agents.orchestrator import route_offline_design
from ..core.models import NetConnection, NetLabel, PinDef, Point2D, WireSegment
from ..core.revision_meta import sha256
from ..core.units import sch_unit_to_mm
from ..eda.eprj3 import Eprj3IO
from ..eda.package_geometry import package_pads
from ..eda.schematic_symbols import symbol_pins
from ..placement.enclosure_handoff import build_enclosure_spec
from ..placement.extractor import ConstraintExtractor
from .panel import template
from .port_drawing import CALLOUTS, Drawing, drawing_pdf
from .port_records import AnchoredPad, AnchoredPattern, PortRecord, Reading, Source
from .store import output_path
from .verification import save

B5_TEXT = "J1 停产，保留外壳、安装孔、按键和灯窗，只能调整 J1 和必要走线。"


def _test_board():
    board = template("single")
    board.project_name = "BoardFit-Synthetic-10"
    part = board.get_component("J1")
    part.name = "USB-C / 6+4 (synthetic)"
    part.package = "BF-SYNTH-6+4"
    part.width_mm, part.footprint_depth_mm = 6.8, 10.8
    part.pcb_pos.x = 3.4
    part.value = "BF-1000"
    tabs = ["7", "8", "9", "10"]
    shield = "SHIELD"
    board.nets.append(NetConnection(net_name=shield, nodes=[("J1", s) for s in tabs]))
    part.pins.extend(PinDef(name=shield, number=s, net=shield) for s in tabs)
    layout = package_pads(part)
    for pin in part.pins:
        x, y = layout[pin.number][:2]
        pin.offset = Point2D(x=x, y=y)
    kind = "usb_shield"
    board.metadata["sch_symbols"]["J1"] = kind
    pins = symbol_pins(kind, [pin.number for pin in part.pins])
    board.metadata["sch_pin_layout"]["J1"] = {k: list(v) for k, v in pins.items()}
    # The original six hotspots stay fixed. Route the four tabs to their
    # own common bus inside the input block, separate from signal ground.
    bus = []
    for n in tabs:
        dx, dy, *_ = pins[n]
        y = part.sch_pos.y + dy
        start = Point2D(x=part.sch_pos.x + dx, y=y)
        end = Point2D(x=part.sch_pos.x - sch_unit_to_mm(55), y=y)
        board.wires.append(WireSegment(net_name=shield, start=start, end=end))
        bus.append(end)
    board.wires.extend(WireSegment(net_name=shield, start=a, end=b) for a, b in pairwise(bus))
    board.net_labels.append(NetLabel(net_name=shield, pos=bus[0]))
    return board


def fixture_profile():
    """Build just the in-memory teaching case. No routing, files or approvals."""
    design = _test_board()
    spec = build_enclosure_spec(design, ConstraintExtractor.extract(design))
    # Specify the S-10 drawing from its exact nominal dimensions. Deriving the
    # opening from two world coordinates first would give a 5.3999999999999995
    # datum for a 5.4 mm drawing. Never round values on an imported sheet.
    opening = next(row for row in spec.side_cutouts if row.designator == "J1")
    gap = Decimal(str(opening.tolerance_mm))
    opening.width_mm = float(Decimal(str(design.get_component("J1").footprint_depth_mm)) + gap)
    thicknesses = (spec.wall_thickness_mm, spec.standoff_height_mm, spec.board_thickness_mm)
    opening.z_bottom_mm = float(sum(Decimal(str(v)) for v in thicknesses) - gap / 2)
    data = spec.model_dump()
    data["connector_checks"] = {
        "J1": {
            "evidence": "B5 合成壳体和插头包络图 S-10，mm。仅用于流程测试。",
            "tolerances_mm": {
                "wall": 0.01,
                "standoff": 0.02,
                "board": 0.02,
                "edge": 0.01,
                "along": 0.02,
                "width": 0.02,
                "height": 0.02,
                "z_bottom": 0.01,
            },
            "projection_limit_mm": 0.18,
            "min_tip_length_mm": 6.8,
            "plug": {"width_mm": 8.18, "height_mm": 2.40, "depth_mm": 7.0},
        }
    }
    return design, spec, data


def make_original(parent):
    folder = output_path(parent) / uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    design, _, data = fixture_profile()
    route = route_offline_design(design)
    if route.unrouted_pairs:
        raise ValueError(f"十焊盘合成基准未布通 {route.unrouted_pairs}")
    project = Eprj3IO.write(design, folder, create_only=True)
    (project / "fixture.txt").write_text(
        "BF-SYNTH-6+4 · SHIELD is independent of GND.\n", encoding="utf-8"
    )
    shell = folder / "shell.json"
    save(shell, data)
    return project, shell


# Independent drawing schedule, in mm. This is not derived from the board's
# exported PADs or from the CAD library geometry used to generate the fixture.
SCHEDULE = (
    ("A5", "CC1", 2.45, 0.5, 1.2, 0.6),
    ("B5", "CC2", 2.45, -0.5, 1.2, 0.6),
    ("A9", "VBUS", 2.45, -1.5, 1.2, 0.7),
    ("B9", "VBUS", 2.45, 1.5, 1.2, 0.7),
    ("A12", "GND", 2.45, -2.75, 1.2, 0.8),
    ("B12", "GND", 2.45, 2.75, 1.2, 0.8),
    ("7", "SHIELD", -1.7, 4.45, 1.55, 1.2),
    ("8", "SHIELD", 1.5, 4.45, 1.55, 1.2),
    ("9", "SHIELD", 1.5, -4.45, 1.55, 1.2),
    ("10", "SHIELD", -1.7, -4.45, 1.55, 1.2),
)


def _drawing(model, offset, axis, body, depth=4.0, tabs="7-10 SHIELD"):
    return Drawing(
        model,
        {
            "mouth_width": 8.34,
            "mouth_height": 2.56,
            "offset": offset,
            "center_z": axis,
            "reach": 3.4,
            "projection": 0.0,
            "body_x": 6.8,
            "body_y": 10.8,
            "body_z": body,
        },
        mounting_note=f"{tabs}   /   NO HOLES OR CUTS   /   INSERTION {depth:.2f} +/- 0.05 mm",
        pattern_name="BF-SYNTH-6+4",
        contact_note="USB-C   /   6P + 4 TABS",
    )


DRAWINGS = {
    "original": _drawing("BF-1000", 0.0, 1.60, 3.20),
    "direct": _drawing("BF-1001", 0.0, 1.62, 3.24),
    "shift": _drawing("BF-1002", 0.35, 1.65, 3.30),
    "negative": _drawing("BF-1003", -0.25, 1.58, 3.16),
    "tall": _drawing("BF-1004", 0.0, 2.40, 4.80),
    "unknown": _drawing("BF-1005", 0.0, 1.6, 3.20, tabs="7-9 SHIELD, 10 NET ?"),
    "shoulder": _drawing("BF-1006", 0.0, 1.6, 3.20, 4.65),
    "mismatch": _drawing("BF-1007", 0.0, 1.6, 3.20),
}


def demo_record(key, *, reviewed=False):
    """Only the generated fixture may be reviewed automatically during replays."""
    drawing = DRAWINGS[key]
    rows = []
    for n, function, x, y, width, height in SCHEDULE:
        tab = function == "SHIELD"
        rows.append(
            AnchoredPad(
                number=n,
                role="anchor" if tab else "contact",
                function=function,
                x=x,
                y=y,
                width=width,
                height=height,
                layer=1,
                shape="RECT",
                hole="none",
                drill_mm=None,
                rotation_deg=0,
                plated=True,
                net=function,
            )
        )
    if key == "unknown":
        rows[-1].net = None
    if key == "mismatch":
        rows[7].x += 0.15
    source = Source(
        name=drawing.model + " · 合成尺寸与焊盘表",
        page=1,
        kind="synthetic",
        sha256=sha256(drawing_pdf(drawing)),
        image_sha256=sha256(drawing.svg().encode()),
    )
    pattern = AnchoredPattern(
        name="BF-SYNTH-6+4",
        family="power-6+4-smt",
        evidence=drawing.model + " / 合成焊盘表，独立屏蔽网络，mm",
        mount="top-smt",
        datum="land-center",
        face="-X",
        pads=rows,
        shields=["7", "8", "9", "10"],
        locators=[],
        slots=[],
        edge_cutouts=[],
        insertion_mm=4.65 if key == "shoulder" else 4.0,
        insertion_tolerance_mm=0.05,
        insertion_evidence=drawing.model + " / INSERTION",
        confirmed=reviewed,
    )
    fields = {
        k: Reading(
            raw=v,
            unit="mm",
            tolerance=drawing.tolerance,
            annotation=CALLOUTS[k].code,
            region=drawing.regions()[k],
            method="fixture",
            confirmed=reviewed,
        )
        for k, v in drawing.numbers.items()
    }
    return PortRecord(
        model=drawing.model,
        drawing_model=drawing.model,
        unit="mm",
        source=source,
        pattern=pattern,
        fields=fields,
        confirmed=reviewed,
    )


def is_fixture_record(record):
    """Reject edited or relabelled samples, allowing only harmless row permutations."""
    key = next((key for key, d in DRAWINGS.items() if d.model == record.model), None)
    if not key or not isinstance(record.pattern, AnchoredPattern):
        return False
    expected = demo_record(key, reviewed=True)
    supplied = record.model_copy(deep=True)
    for item in (supplied, expected):
        item.pattern.pads.sort(key=lambda pad: pad.number)
        if item.pattern.shields:
            item.pattern.shields.sort()
    return supplied == expected
