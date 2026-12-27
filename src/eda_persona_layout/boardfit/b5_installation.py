"""Locked faces, ports, light windows, button and drilled mounting positions.

The datum is the lower left of the PCB. As in the enclosure handoff, the
lower and left inner walls are the specified fit distance from the PCB.
These bounds do not certify corner radii, threaded parts or a real enclosure.
"""

from itertools import combinations
from math import hypot

from ..eda.saved_pads import Footprints
from ..mechanical.port import ASSEMBLY_CLEARANCE_MM, Placement
from .b5_margins import B5_CENTER_LIMIT_MM, check_center_limit
from .panel import merge_zones, shell_fields
from .store import StalePlan, evidence_bytes

EPS = 1e-7


def shell_gaps(spec, fields):
    """Keep measurements separate from the panel editor's helpful defaults."""
    if "enclosure_name" not in fields:
        given = {o["designator"] for o in fields.get("openings", ())}
        absent = sorted(
            item.designator
            for item in (*spec.top_windows, *spec.mounting_bosses, *spec.side_cutouts)
            if item.designator not in given
        )
        missing = "缺 " + "、".join(absent) + "。" if absent else ""
        return [
            "原壳安装清单不完整。"
            + missing
            + "开孔简表含推算值，请提供完整的原壳规格、孔窗、孔柱、限高和坐标基准。"
        ]
    gaps = []
    if not fields["enclosure_name"].strip():
        gaps.append("请补充原壳名称，以核对壳体来源")
    if "coordinate_system" not in fields:
        gaps.append("原壳未明示坐标系，请核对板框左下原点、Y 向上、外底 Z 零点和毫米单位")
    for field, measured in spec.model_dump(mode="json").items():
        if field == "coordinate_system" and field not in fields:
            continue
        if fields.get(field) != measured:
            raise StalePlan(f"原壳 {field} 与所用规格不同，请重新读取。")
    return gaps


def check_mount_source(design, spec, fields, zones):
    issues = shell_gaps(spec, fields)
    supplied = merge_zones(design, fields.get("height_keepout_zones", []))
    if supplied != list(zones):
        raise StalePlan("原壳或原板登记的限高区域与当前约束不一致。")
    return issues


def draft_gaps(draft):
    """The mutable in-memory draft cannot add evidence to its source file."""
    if draft.shell is None:
        return ["未绑定独立的原壳记录"]
    fields = shell_fields(evidence_bytes(draft.shell, draft.shell_hash))
    fields.pop("component_measurements", None)
    if fields != draft.original_fields:
        raise StalePlan("原壳明示内容与当前草稿不同，请重新读取。")
    return check_mount_source(draft.design, draft.spec, fields, draft.zones)


def _mm(value):
    return round(value, 8) + 0.0


def _axis(x, y):
    return [_mm(x), _mm(y)]


def _rect(center, size):
    x, y = center
    w, h = size
    return (x - w / 2, y - h / 2, x + w / 2, y + h / 2)


def _within(box, bounds):
    return [
        _mm(v)
        for v in (box[0] - bounds[0], box[1] - bounds[1], bounds[2] - box[2], bounds[3] - box[3])
    ]


def _overlap(box_a, box_b):
    return min(min(box_a[i + 2], box_b[i + 2]) - max(box_a[i], box_b[i]) for i in (0, 1))


def _fixed_heights(design, spec, ref, tolerances, errors, pending):
    """Hold the outer height fixed. Allow floor and lid to thicken together.

    A bottom part and the support start at the same inner floor. For a top
    part, the losses are both walls, support and PCB. This is a partial
    stack, without manufacturing tolerances for each unchanged component.
    """
    top_room = spec.inner_size_mm[2] - spec.standoff_height_mm - spec.board_thickness_mm
    terms = ("standoff", "board", "wall")
    top_loss = (
        tolerances["standoff"] + tolerances["board"] + 2 * tolerances["wall"]
        if all(k in tolerances for k in terms)
        else None
    )
    if top_loss is None:
        pending.append("缺少固定件高度叠差所需的支柱、板厚或壁厚公差")
    rows = {}
    for part in design.components:
        name = part.designator
        if name == ref or part.role == "mounting_hole":
            continue
        top = part.layer == "top"
        room = top_room if top else spec.standoff_height_mm
        limit = spec.max_component_height_mm if top else spec.max_bottom_height_mm
        loss = top_loss if top else tolerances.get("standoff")
        height = part.height_mm if "height_mm" in part.model_fields_set else None
        if height is None or height <= 0 or part.layer not in ("top", "bottom"):
            pending.append(f"{name} 固定件高度或安装层未核定")
            continue
        if height > limit + EPS:
            errors.append(f"{name} 固定件高度 {height:g} mm 超过原壳登记的 {limit:g} mm")
        clearance = room - height
        remaining = clearance - loss - ASSEMBLY_CLEARANCE_MM if loss is not None else None
        if remaining is not None and remaining < -EPS:
            errors.append(
                f"{name} 固定件高度扣除板壳叠差与装配预留后超出净空 {_mm(-remaining):g} mm"
            )
        rows[name] = {
            "layer": part.layer,
            "height_mm": _mm(height),
            "listed_limit_mm": limit,
            "to_inner_mm": _mm(clearance),
            "stack_loss_mm": _mm(loss) if loss is not None else None,
            "reserve_mm": ASSEMBLY_CLEARANCE_MM,
            "remaining_mm": _mm(remaining) if remaining is not None else None,
        }
    return rows


def installation(
    design, spec, ref, *, measured=None, conditions=None, threshold_mm=B5_CENTER_LIMIT_MM
):
    """Read the actual placements and drilling from the project. Never infer a pad net."""
    check_center_limit(threshold_mm)
    bores = dict(Footprints.read(design).holes)
    origin = design.board.origin
    dz = spec.inner_size_mm[2] - spec.standoff_height_mm - spec.board_thickness_mm
    fit = spec.xy_fit_per_side_mm
    inner = (-fit, -fit, spec.inner_size_mm[0] - fit, spec.inner_size_mm[1] - fit)
    errors = []
    pending = []
    tolerance = (conditions or {}).get("tolerances_mm", {})
    heights = _fixed_heights(design, spec, ref, tolerance, errors, pending)
    windows = {}
    fixed = {}
    ports = {}
    if spec.max_bottom_height_mm > spec.standoff_height_mm + EPS:
        errors.append("登记板底高度超出支柱至底板的净高")
    if spec.max_component_height_mm > max(dz, spec.max_bottom_height_mm) + EPS:
        errors.append("登记的最大器件高度超出壳内可用净高")
    if any(
        abs(s - r) > 0.001
        for s, r in zip(
            spec.board_size_mm, (design.board.width_mm, design.board.height_mm), strict=True
        )
    ):
        errors.append("原壳板框尺寸与 PCB 不同")
    for item in [*spec.top_windows, *spec.mounting_bosses]:
        name = item.designator
        part = design.get_component(name)
        pos = Placement.on_board(part, design.board)
        window = hasattr(item, "center_x_mm")
        x, y = (item.center_x_mm, item.center_y_mm) if window else (item.x_mm, item.y_mm)
        center = _axis(x, y)
        actual = _axis(pos.x, pos.y)
        drift = hypot(pos.x - x, pos.y - y)
        locked = {
            "ref": name,
            "kind": item.kind if window else "mounting_hole",
            "center_mm": center,
            "part_mm": actual,
            "delta_mm": _axis(pos.x - x, pos.y - y),
            "center_error_mm": _mm(drift),
            "angle_deg": pos.angle,
            "layer": pos.layer,
        }
        if part.layer != "top":
            errors.append(f"{name} 不在固定的顶面")
        if window:
            size = _axis(item.width_mm, item.height_mm)
            box = _rect((x, y), (item.width_mm, item.height_mm))
            windows[name] = box
            edges = _within(box, inner)
            bb = part.pcb_bbox()
            body = (
                bb.min_x - origin.x,
                bb.min_y - origin.y,
                bb.max_x - origin.x,
                bb.max_y - origin.y,
            )
            inside = _within(body, box)
            locked.update(
                window_mm=size,
                body_mm=_axis(bb.width, bb.height),
                face_remaining_mm=edges,
                part_remaining_mm=inside,
                center_limit_mm=threshold_mm,
            )
            if min(edges) < -EPS:
                errors.append(f"{name} 顶窗越过原壳内侧边界 {_mm(-min(edges)):g} mm，需另核侧壁")
            if min(inside) < -1e-6 or drift > threshold_mm + EPS:
                errors.append(f"{name} 器件轮廓或中心偏差超出锁定顶窗")
        else:
            drill = bores.get(name)
            radius = item.boss_outer_diameter_mm / 2
            edges = _within(_rect((x, y), (2 * radius, 2 * radius)), inner)
            locked.update(
                drill_mm=None if drill is None else _mm(drill),
                listed_hole_mm=_mm(item.hole_diameter_mm),
                boss_diameter_mm=_mm(item.boss_outer_diameter_mm),
                keepout_radius_mm=_mm(item.keepout_radius_mm),
                face_remaining_mm=edges,
            )
            if drill is None:
                pending.append(f"{name} 缺少可核对的 PCB 原始钻孔")
            elif abs(drill - item.hole_diameter_mm) > 0.001:
                errors.append(f"{name} PCB 钻孔直径与原壳安装孔不符")
            if drift > EPS:
                errors.append(f"{name} 安装孔不在固定中心，偏差 {_mm(drift):g} mm")
            if min(edges) < -EPS:
                errors.append(f"{name} 孔柱与侧壁相交")
        if name in fixed:
            errors.append(f"{name} 重复登记了安装位置")
        fixed[name] = locked
    for (a, x), (b, y) in combinations(windows.items(), 2):
        if _overlap(x, y) > EPS:
            errors.append(f"{a}、{b} 顶窗互相重叠，原壳孔不能合并")
    if set(bores) - set(fixed):
        pending.append("存在未核对的安装钻孔 " + "、".join(sorted(set(bores) - set(fixed))))
    slots = {}
    for item in spec.side_cutouts:
        name = item.designator
        part = design.get_component(name)
        pos = Placement.on_board(part, design.board)
        arc = item.center_along_edge_mm
        half = item.width_mm / 2
        vertical = item.edge in ("left", "right")
        length = spec.inner_size_mm[int(vertical)]
        z0 = item.z_bottom_mm
        z1 = z0 + item.height_mm
        box = (arc - half, z0, arc + half, z1)
        slots[name] = (item.edge, box)
        room = (
            -fit,
            spec.wall_thickness_mm,
            length - fit,
            spec.outer_size_mm[2] - spec.wall_thickness_mm,
        )
        margins = _within(box, room)
        if min(margins) < -EPS:
            errors.append(f"{name} 侧孔跨越壳内侧壁、底板或顶盖，超出直开孔范围")
        observed = measured if name == ref else None
        checks = conditions if name == ref else None
        t = checks.get("tolerances_mm", {}) if checks else {}
        adjusted = None
        if {"along", "width", "height", "z_bottom", "wall"} <= t.keys():
            border = t["along"] + t["width"] / 2
            low = t["z_bottom"] + t["wall"]
            adjusted = [
                _mm(n - d)
                for n, d in zip(margins, (border, low, border, low + t["height"]), strict=True)
            ]
            if min(adjusted) < -EPS:
                errors.append(
                    f"{name} 侧孔扣除给定位置与尺寸公差后跨越壳内边界 {_mm(-min(adjusted)):g} mm"
                )
        elif name == ref:
            pending.append(f"{name} 侧孔与壳内侧壁之间缺少可核对的公差")
        ports[name] = {
            "edge": item.edge,
            "origin_mm": _axis(pos.x, pos.y),
            "angle_deg": pos.angle,
            "slot_center_mm": _axis(arc, (z0 + z1) / 2),
            "slot_mm": _axis(item.width_mm, item.height_mm),
            "face_remaining_mm": margins,
            "face_after_tolerances_mm": adjusted,
            "mouth_mm": observed["center_mm"] if observed else None,
            "along_error_mm": observed["along_error_mm"] if observed else None,
            "z_error_mm": observed["z_error_mm"] if observed else None,
        }
    for (a, (face, x)), (b, (edge, y)) in combinations(slots.items(), 2):
        if face == edge and _overlap(x, y) > EPS:
            errors.append(f"{a}、{b} 的同侧开孔相互重叠，禁止并孔")
    if ref not in ports:
        errors.append(f"{ref} 没有对应的原壳侧孔")
    return {
        "board_mm": _axis(design.board.width_mm, design.board.height_mm),
        "inner_edges_mm": [_mm(v) for v in inner],
        "wall_mm": spec.wall_thickness_mm,
        "fit_mm": fit,
        "standoff_mm": spec.standoff_height_mm,
        "board_thickness_mm": spec.board_thickness_mm,
        "top_room_mm": _mm(dz),
        "fixed": fixed,
        "fixed_heights": heights,
        "height_scope": (
            "按固定外高、两侧壁厚同增，顶面扣除底壁、顶盖、支柱与板厚公差，"
            "板底只扣支柱公差。固定件使用标称高度，不含各器件自身高度公差。"
        ),
        "ports": ports,
        "issues": errors,
        "pending": pending,
        "scope": "仅按水平板、矩形内腔与开孔核对位置。边距按左、下、右、上排列，侧孔左、右指沿边负、正方向。未核对螺纹、窗角、真实孔柱公差和实体装配。",
    }


def compare_installations(original, actual, spec, ref, *, before, after, conditions, threshold_mm):
    observed = {}
    for key, source, port in (("before", original, before), ("after", actual, after)):
        data = installation(
            source, spec, ref, measured=port, conditions=conditions, threshold_mm=threshold_mm
        )
        issues = data["issues"] + data["pending"]
        if issues:
            raise ValueError("固定安装位置复核未通过 · " + " / ".join(issues))
        observed[key] = data
    if observed["before"]["fixed"] != observed["after"]["fixed"]:
        raise ValueError("原板安装孔、按键或灯窗对应关系发生变化")
    if observed["before"]["fixed_heights"] != observed["after"]["fixed_heights"]:
        raise ValueError("原板固定器件高度或所在层发生变化")
    return observed
