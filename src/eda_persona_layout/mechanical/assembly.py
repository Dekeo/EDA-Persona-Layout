"""Reconstruct the closed pose from the enclosure handoff, never the flat SCAD layout."""

import math
import re
from itertools import combinations

from ..core.models import CircuitDesign
from ..placement.enclosure_handoff import EnclosureSpec
from ..sourcing.cost import population
from .interference import Box, check_pair
from .port import ASSEMBLY_CLEARANCE_MM, Placement, mating_center

EDGES = {"left": "左", "right": "右", "bottom": "下", "top": "上"}
DIRECTION = {"left": (-1, 0, 0), "right": (1, 0, 0), "bottom": (0, -1, 0), "top": (0, 1, 0)}


def register_three_points(reference_mm, measured_mm, unit="mm"):
    """Compare ordered landmarks in the closed frame, without fitting away scale or handedness."""

    def triangle(points):
        if len(points) != 3 or any(len(p) != 3 or not all(map(math.isfinite, p)) for p in points):
            raise ValueError("配准需要三个有效 XYZ 基准点")
        a, b, c = points
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    first, second = triangle(reference_mm), triangle(measured_mm)
    residuals = [math.dist(a, b) for a, b in zip(reference_mm, measured_mm)]
    mirrored = first * second < 0
    degenerate = abs(first) < 1e-9 or abs(second) < 1e-9

    def heading(points):
        origin, x_point, _ = points
        return math.atan2(x_point[1] - origin[1], x_point[0] - origin[0])

    rotation = math.degrees(heading(measured_mm) - heading(reference_mm))
    ok = unit == "mm" and not (degenerate or mirrored) and max(residuals) <= 0.01
    return {
        "reference_mm": reference_mm,
        "measured_mm": measured_mm,
        "residuals_mm": residuals,
        "tolerance_mm": 0.01,
        "unit": unit,
        "mirrored": mirrored,
        "degenerate": degenerate,
        "orientation_error_deg": (rotation + 180) % 360 - 180 if not degenerate else None,
        "status": "passed" if ok else "failed",
    }


def step_coverage(refs, export, step: bytes | None):
    """A successful 'assembly' request alone proves nothing about individual components."""
    scope = export.get("step_scope")
    valid = bool(
        step
        and step.lstrip().startswith(b"ISO-10303-21;")
        and step.rstrip().endswith(b"END-ISO-10303-21;")
        and b"HEADER;" in step
        and b"DATA;" in step
        and re.search(rb"\bPRODUCT\s*\(", step)
    )
    # Product labels can survive failed model downloads. The PCB alone is one
    # solid, even in a file whose producer requested an assembly.
    solid_count = (
        len(
            re.findall(
                rb"=\s*(?:MANIFOLD_SOLID_BREP|BREP_WITH_VOIDS|FACETED_BREP|BLOCK|CSG_SOLID)\s*\(",
                step,
            )
        )
        if valid
        else 0
    )
    if not solid_count or "board.step" in export.get("errors", {}):
        scope = "missing"
    elif solid_count == 1 or export.get("assembly_step_error"):
        scope = "board_only"
    covered = set()
    if scope not in ("missing", "board_only"):
        names = re.findall(
            rb"(?:PRODUCT|NEXT_ASSEMBLY_USAGE_OCCURRENCE)\s*\(\s*'([^']*)'\s*,\s*'([^']*)'", step
        )
        # Native names start with "J1~...". Do not match R1 inside a package,
        # model identifier, document header or comment.
        tokens = {
            name.decode("utf-8", "replace").split("~", 1)[0].strip()
            for pair in names
            for name in pair
        }
        declared = export.get("modeled_refs", [])
        if isinstance(declared, list) and all(isinstance(r, str) for r in declared):
            tokens.update(declared)
        covered = set(refs) & tokens
        scope = "assembly" if covered else "unverified"
    missing = sorted(set(refs) - covered)
    return {
        "step_scope": scope,
        "covered_refs": sorted(covered),
        "missing_models": missing,
        "complete": scope == "assembly" and not missing,
        "valid_step": bool(solid_count),
        "solid_count": solid_count,
    }


def _shell(spec, offset, bottom):
    wall = spec.wall_thickness_mm
    w, h, z = spec.outer_size_mm
    rim = z - wall
    panels = {
        "left": [Box("left", (0, 0, wall), (wall, h, rim))],
        "right": [Box("right", (w - wall, 0, wall), (w, h, rim))],
        "bottom": [Box("bottom", (wall, 0, wall), (w - wall, wall, rim))],
        "top": [Box("top", (wall, h - wall, wall), (w - wall, h, rim))],
        "floor": [Box("floor", (0, 0, 0), (w, h, wall))],
        "lid": [Box("lid", (0, 0, rim), (w, h, z))],
    }

    def cut(panel, tool):
        panels[panel] = [piece for box in panels[panel] for piece in box.subtract(tool)]

    for slot in spec.side_cutouts:
        low = offset + slot.center_along_edge_mm - slot.width_mm / 2
        high = low + slot.width_mm
        start, end = slot.z_bottom_mm, slot.z_bottom_mm + slot.height_mm
        if slot.edge in ("left", "right"):
            cut(slot.edge, Box("slot", (0, low, start), (w, high, end)))
        else:
            cut(slot.edge, Box("slot", (low, 0, start), (high, h, end)))
    for window in spec.top_windows:
        x, y = offset + window.center_x_mm, offset + window.center_y_mm
        dx, dy = window.width_mm / 2, window.height_mm / 2
        cut("lid", Box("window", (x - dx, y - dy, rim), (x + dx, y + dy, z)))
    shell = [p for pieces in panels.values() for p in pieces]
    for boss in spec.mounting_bosses:
        x, y = offset + boss.x_mm, offset + boss.y_mm
        r = boss.boss_outer_diameter_mm / 2
        shell.append(Box("boss:" + boss.designator, (x - r, y - r, wall), (x + r, y + r, bottom)))
    return shell


def _component_box(part, origin, bottom, top):
    x, y = part.pcb_pos.x + origin[0], part.pcb_pos.y + origin[1]
    z = top if part.layer == "top" else bottom - part.height_mm
    angle = math.radians(part.pcb_rotation)
    c, s = abs(math.cos(angle)), abs(math.sin(angle))
    if part.pcb_rotation % 90 == 0:
        c, s = round(c), round(s)
    dx = (part.width_mm * c + part.footprint_depth_mm * s) / 2
    dy = (part.width_mm * s + part.footprint_depth_mm * c) / 2
    return Box(part.designator, (x - dx, y - dy, z), (x + dx, y + dy, z + part.height_mm))


def _edge_distances(box, pcb):
    return {
        "left": box.low[0] - pcb.low[0],
        "right": pcb.high[0] - box.high[0],
        "bottom": box.low[1] - pcb.low[1],
        "top": pcb.high[1] - box.high[1],
    }


def _port(part, box, slot, edge, shell, offset, plug, required, *, mating=None):
    ref = part.designator
    x, y, z = ((a + b) / 2 for a, b in zip(box.low, box.high))
    if mating:
        mouth, (x, y, z) = mating
        x, y = x + offset, y + offset
    vertical = edge in ("left", "right")
    direction = DIRECTION[edge]
    port = {
        "ref": ref,
        "edge": edge,
        "position_mm": [x, y, z],
        "cutout_edge": slot.edge if slot else None,
        "cutout_width_mm": slot.width_mm if slot else None,
        "insertion_direction": [-v for v in direction],
        "plug_clearance_verified": False,
        "min_clearance_mm": None,
        "cutout_center_mm": None,
    }
    if slot:
        center = offset + slot.center_along_edge_mm
        width, depth, wall = next(b for b in shell if b.name == "floor").high
        face = {
            "left": wall / 2,
            "bottom": wall / 2,
            "right": width - wall / 2,
            "top": depth - wall / 2,
        }[slot.edge]
        cz = slot.z_bottom_mm + slot.height_mm / 2
        port["cutout_center_mm"] = (
            [face, center, cz] if slot.edge in ("left", "right") else [center, face, cz]
        )
    if not slot or edge != slot.edge:
        port["status"] = "cutout_edge_mismatch" if slot else "missing_cutout"
        return port, [
            {
                "status": port["status"],
                "objects": [ref, "cutout:" + ref],
                "position_mm": [x, y, z],
                "instruction": f"将 {ref} 侧孔与{EDGES[edge]}侧板边对齐",
            }
        ]
    axis = int(vertical)
    if mating:
        along = (x, y)[axis]
        low, high = along - mouth.width / 2, along + mouth.width / 2
        lower, upper = z - mouth.height / 2, z + mouth.height / 2
        port.update(datum="mating_face", mouth_size_mm=[mouth.width, mouth.height])
    else:
        low, high = box.low[axis], box.high[axis]
        lower, upper = box.low[2], box.high[2]
    margins = [
        low - (center - slot.width_mm / 2),
        center + slot.width_mm / 2 - high,
        lower - slot.z_bottom_mm,
        slot.z_bottom_mm + slot.height_mm - upper,
    ]
    port.update(margins_mm=margins, min_clearance_mm=min(margins))
    issues = []
    if min(margins) + 1e-8 < slot.tolerance_mm / 2:
        issues.append(
            {
                "status": "cutout_margin",
                "objects": [ref, "cutout:" + ref],
                "position_mm": [x, y, z],
                "min_clearance_mm": min(margins),
                "required_mm": slot.tolerance_mm / 2,
                "instruction": f"调整 {ref} 侧孔中心与尺寸，恢复两侧余量",
            }
        )
    if not isinstance(plug, dict) or not all(
        type(plug.get(key)) in (int, float) and math.isfinite(plug[key]) and plug[key] > 0
        for key in ("width_mm", "height_mm", "depth_mm")
    ):
        port["status"] = "missing_plug_model"
        issues.append(
            {
                "status": "needs_manual_review",
                "objects": [ref, "plug:" + ref],
                "reason": "缺少插头模型，插拔空间未验证",
                "position_mm": [x, y, z],
            }
        )
        return port, issues
    width, height, depth = (float(plug[k]) for k in ("width_mm", "height_mm", "depth_mm"))
    normal = 1 - axis
    sign = direction[normal]
    start = box.high[normal] if sign == 1 else box.low[normal]
    if mating:
        start = (x, y)[normal]
    middle = [x, y, z]
    middle[normal] = start + sign * depth / 2
    half = [depth / 2, width / 2, height / 2] if vertical else [width / 2, depth / 2, height / 2]
    body = Box(
        "plug:" + ref,
        tuple(a - b for a, b in zip(middle, half)),
        tuple(a + b for a, b in zip(middle, half)),
    )
    stroke = max(abs(face - start) + wall, part.plug_clearance_mm, depth)
    sweep = body.swept(tuple(stroke * v for v in direction))
    hits = [check_pair(sweep, obstacle, required) for obstacle in shell if obstacle.name != ref]
    port.update(
        sweep_mm=stroke,
        sweep_bounds_mm=[sweep.low, sweep.high],
        plug_min_clearance_mm=min(row["min_clearance_mm"] for row in hits),
    )
    collisions = [row for row in hits if row["status"] != "passed"]
    port["plug_clearance_verified"] = not collisions
    issues.extend(
        {**row, "ref": ref, "instruction": f"调整 {ref} 插拔方向的避让空间"} for row in collisions
    )
    port["status"] = "blocked" if issues else "passed"
    return port, issues


def check_assembly(
    design: CircuitDesign,
    spec: EnclosureSpec | None,
    *,
    include_enclosure=True,
    export=None,
    step=None,
    dnp_refs=(),
    required_mm=ASSEMBLY_CLEARANCE_MM,
    mouths=None,
    plug_overrides=None,
):
    export = export or {}
    flags = population(design, dnp_refs)
    parts = {
        p.designator: p for p in design.components if flags[p.designator] in ("fitted", "manual")
    }
    coverage = step_coverage(parts, export, step)
    issues, ports = [], []
    report = {
        "status": "needs_manual_review",
        "issues": issues,
        "interfaces": ports,
        "coverage": coverage,
        "plug_clearance_verified": False,
        "change_requests": [],
    }
    if include_enclosure is False:
        return {**report, "status": "not_applicable", "reason": "裸板模式，未启用板壳装配核查"}
    if spec is None:
        return {**report, "reason": "缺少有效的 enclosure_spec.json"}
    board = design.board.bbox()
    offset = spec.wall_thickness_mm + spec.xy_fit_per_side_mm
    origin = [offset - board.min_x, offset - board.min_y]
    bottom = spec.wall_thickness_mm + spec.standoff_height_mm
    top = bottom + spec.board_thickness_mm
    pcb = Box("PCB", (offset, offset, bottom), (offset + board.width, offset + board.height, top))

    def corners(w, h):
        return [
            (offset, offset, bottom),
            (offset + w, offset, bottom),
            (offset, offset + h, bottom),
        ]

    measured = export.get("registration_points_mm", corners(board.width, board.height))
    try:
        reg = register_three_points(
            corners(*spec.board_size_mm), measured, export.get("unit", "mm")
        )
    except (ValueError, TypeError, KeyError, OverflowError):
        reg = {"status": "failed", "reason": "基准点无效", "residuals_mm": []}
    report.update(
        transform={
            "translation_mm": [*origin, bottom],
            "board_bottom_mm": bottom,
            "board_top_mm": top,
            "board_origin_mm": [offset, offset],
            "assembly_direction": [0, 0, -1],
            "unit": "mm",
        },
        registration=reg,
        board_size_mm=[board.width, board.height],
        outer_size_mm=spec.outer_size_mm,
        wall_thickness_mm=spec.wall_thickness_mm,
        bosses=[
            {
                "ref": "boss:" + b.designator,
                "center_mm": [offset + b.x_mm, offset + b.y_mm],
                "diameter_mm": b.boss_outer_diameter_mm,
                "hole_mm": b.hole_diameter_mm,
            }
            for b in spec.mounting_bosses
        ],
        required_mm=required_mm,
    )
    if reg["status"] != "passed":
        issues.append(
            {
                "status": "registration_failed",
                "objects": ["PCB", "enclosure"],
                "instruction": "核对板框尺寸、单位、镜像与装配朝向",
            }
        )
    shell = _shell(spec, offset, bottom)
    boxes = {r: _component_box(p, origin, bottom, top) for r, p in parts.items() if p.height_mm > 0}
    report["boxes"] = [
        {"ref": b.name, "low": b.low, "high": b.high, "layer": parts[b.name].layer}
        for b in boxes.values()
    ]
    report["exempt_contacts"] = []
    report["bottom_clearances_mm"] = {
        r: b.low[2] - spec.wall_thickness_mm for r, b in boxes.items() if parts[r].layer == "bottom"
    }
    holes = {p.designator: p.pcb_pos for p in design.components if p.role == "mounting_hole"}
    mates = set()
    for boss in spec.mounting_bosses:
        point = holes.get(boss.designator)
        name = "boss:" + boss.designator
        if (
            point
            and math.hypot(point.x - board.min_x - boss.x_mm, point.y - board.min_y - boss.y_mm)
            <= 0.01
        ):
            mates.add((name, "PCB"))
        else:
            issues.append(
                {
                    "status": "boss_mismatch",
                    "objects": [name, "PCB"],
                    "position_mm": [boss.x_mm + offset, boss.y_mm + offset, bottom],
                    "instruction": f"将 {boss.designator} 支柱与安装孔中心对齐",
                }
            )

    def inspect(a, b):
        row = check_pair(a, b, required_mm, mating_faces=mates)
        if row["status"] == "exempt_contact":
            report["exempt_contacts"].append(row)
        elif row["status"] != "passed":
            issues.append({**row, "instruction": f"调整 {a.name} 与 {b.name} 的装配间隙"})

    for body in [pcb, *boxes.values()]:
        for panel in shell:
            inspect(body, panel)
    for first, second in combinations(boxes.values(), 2):
        inspect(first, second)
    slots = {s.designator: s for s in spec.side_cutouts}
    if len(slots) != len(spec.side_cutouts):
        issues.append(
            {
                "status": "needs_manual_review",
                "objects": ["enclosure"],
                "reason": "同一位号存在多个侧孔，请复核开孔清单",
            }
        )
    plugs = {**design.metadata.get("plug_models", {}), **(plug_overrides or {})}
    for ref, part in parts.items():
        if not part.height_mm or part.pcb_rotation % 90:
            issues.append(
                {
                    "status": "needs_manual_review",
                    "objects": [ref],
                    "reason": "高度或旋转需实体复核",
                }
            )
        if ref not in boxes:
            continue
        distances = _edge_distances(boxes[ref], pcb)
        edge = min(distances, key=distances.get)
        if ref in slots or (
            part.role == "connector"
            and (
                part.edge_preference in EDGES
                or part.plug_clearance_mm
                or distances[edge] <= spec.xy_fit_per_side_mm
            )
        ):
            mating = None
            if mouth := (mouths or {}).get(ref):
                pose = Placement.on_board(part, design.board)
                pose.check_edge(edge)
                mating = (mouth, mating_center(pose, mouth, spec))
            port, problems = _port(
                part,
                boxes[ref],
                slots.get(ref),
                edge,
                [*shell, pcb, *boxes.values()],
                offset,
                plugs.get(ref),
                required_mm,
                mating=mating,
            )
            ports.append(port)
            issues.extend(problems)
    report["plug_clearance_verified"] = coverage["complete"] and all(
        p["plug_clearance_verified"] for p in ports
    )
    report["change_requests"] = list(
        dict.fromkeys(i["instruction"] for i in issues if "instruction" in i)
    )
    if not coverage["complete"]:
        report["reason"] = (
            "STEP 仅含板体，仅核查板框与包围盒预警"
            if coverage["step_scope"] == "board_only"
            else "缺少可核对的 STEP 器件模型，仅提供包围盒预警"
        )
    elif not issues:
        report.update(status="passed", reason="闭合装配的三点配准、长方体间隙与插拔扫掠通过")
    else:
        report["reason"] = "存在装配问题，请定位并复核"
    if any(i["status"] != "needs_manual_review" for i in issues):
        report["status"] = "failed"
    return report
