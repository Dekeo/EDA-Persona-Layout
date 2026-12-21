"""Panel dimensions and poses use millimetres from the PCB's lower-left corner."""

import json
from dataclasses import dataclass
from itertools import combinations
from math import hypot, isclose
from pathlib import Path
from typing import Literal

from pydantic import ConfigDict, Field

from ..agents.architect import ArchitectAgent
from ..agents.schemas import DesignBrief
from ..core.models import BBox, CircuitDesign, Model, Point2D
from ..core.revision_inputs import index_parts
from ..eda.board_shape import mechanical_pads, outline_radius
from ..eda.component_dimensions import measurement_notes
from ..eda.saved_pads import Footprints
from ..llm.provider import UnifiedLLMClient, resolve_provider
from ..mechanical.port import Placement, mating_center
from ..persona.profile import get_builtin_profile
from ..persona.schematic_restyler import SchematicRestyler
from ..placement.constraints import HeightKeepoutZone
from ..placement.copper_clearance import edge_distance
from ..placement.enclosure_handoff import EnclosureSpec, build_enclosure_spec
from ..placement.extractor import ConstraintExtractor
from ..placement.solver import PhysicsEnclosurePlacer
from .port_records import port_conditions


class PanelPoint(Model):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    x: float
    y: float
    locked: bool = False


class Opening(Model):
    model_config = ConfigDict(extra="forbid", strict=True)
    designator: str
    x_mm: float
    y_mm: float
    width_mm: float | None = Field(default=None, gt=0)
    height_mm: float | None = Field(default=None, gt=0)
    edge: Literal["left", "right", "top", "bottom"] | None = None
    z_bottom_mm: float | None = Field(default=None, ge=0)
    hole_diameter_mm: float | None = Field(default=None, gt=0)
    boss_outer_diameter_mm: float | None = Field(default=None, gt=0)
    keepout_radius_mm: float | None = Field(default=None, gt=0)


def template(name, size=None):
    wishes = {"single": "555 单灯呼吸灯", "ring": "555 八灯环呼吸灯"}
    if not isinstance(name, str) or name not in wishes:
        raise ValueError("请选择单灯或八灯环模板")
    style = get_builtin_profile("modular_netlabel")
    _, design = ArchitectAgent(UnifiedLLMClient(resolve_provider("mock"))).plan_from_wish(
        DesignBrief(wish_text=wishes[name]), style
    )
    # Leave room for the four standoffs and a movable ring in an enclosure.
    width, height = size or (70, 48)
    if not (10 <= width <= 300 and 10 <= height <= 300):
        raise ValueError("模板板框每边应在 10 至 300 mm 范围内")
    design.board.width_mm, design.board.height_mm = width, height
    styled = SchematicRestyler.apply(design, style)
    if styled.title_block_intrusions or not styled.equivalence.is_equivalent:
        raise ValueError("模板原理图标题栏或网表校验失败")
    fit = PhysicsEnclosurePlacer.solve(styled.design)
    if not fit.feasible:
        raise ValueError("板框无法容纳模板，请增大尺寸。" + " / ".join(fit.infeasibility_reasons))
    fit.design.metadata["enclosure_profile"] = fit.constraints.enclosure.model_dump()
    return fit.design


def _openings(spec):
    rows = [*spec.side_cutouts, *spec.top_windows, *spec.mounting_bosses]
    result = {row.designator: row for row in rows}
    if len(rows) != len(result):
        raise ValueError("开孔清单中存在重复位号")
    return result


def _unique_keys(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f"原壳文件含重复字段 {key}")
        data[key] = value
    return data


def _dimensions(inferred, supplied):
    dims = {**inferred.model_dump(), **supplied}
    for name, value in supplied.items():
        values = value if name.endswith("_size_mm") else (value,)
        if not isinstance(values, (list, tuple)) or any(
            type(v) not in (int, float) for v in values
        ):
            raise ValueError(f"{name} 需要毫米数值，请检查原壳尺寸")
    wall = dims["wall_thickness_mm"]
    if "outer_size_mm" not in supplied:
        dims["outer_size_mm"] = [v + 2 * wall for v in dims["inner_size_mm"]]
    elif "inner_size_mm" not in supplied:
        dims["inner_size_mm"] = [v - 2 * wall for v in dims["outer_size_mm"]]
    spec = EnclosureSpec.model_validate(dims)
    for slot in spec.side_cutouts:
        slot.z_bottom_mm = (
            spec.wall_thickness_mm
            + spec.standoff_height_mm
            + spec.board_thickness_mm
            - slot.tolerance_mm / 2
        )
    return spec


def _validate_shell(spec, inferred, design):
    parts = index_parts(design, 1)
    holes, required = _openings(spec), _openings(inferred)
    if unknown := sorted(holes.keys() - parts.keys()):
        raise ValueError("开孔缺少对应位号 " + "、".join(unknown))
    if missing := sorted(required.keys() - holes.keys()):
        raise ValueError("原壳清单缺少结构件 " + "、".join(missing))
    if unbound := sorted(holes.keys() - required.keys()):
        raise ValueError(
            "原壳开孔没有对应的结构角色，请核对位号或补录器件角色 " + "、".join(unbound)
        )
    for ref, row in holes.items():
        if ref in required and not isinstance(row, type(required[ref])):
            raise ValueError(f"{ref} 开孔类型与原板不一致")
    for slot in spec.side_cutouts + spec.top_windows:
        if min(slot.width_mm, slot.height_mm) <= 0:
            raise ValueError(f"{slot.designator} 开孔尺寸必须大于零")
    for window in spec.top_windows:
        if window.kind != required[window.designator].kind:
            raise ValueError(
                f"{window.designator} 的顶窗角色 {window.kind} 与原板 {required[window.designator].kind} 不一致"
            )
    for slot in spec.side_cutouts:
        if slot.designator in required and slot.edge != required[slot.designator].edge:
            raise ValueError(f"{slot.designator} 接口朝向与原板不一致")
        if min(slot.tolerance_mm, slot.z_bottom_mm) < 0:
            raise ValueError(f"{slot.designator} 开孔公差和底边高度必须非负")
    for boss in spec.mounting_bosses:
        if (
            not 0 < boss.hole_diameter_mm < boss.boss_outer_diameter_mm
            or boss.keepout_radius_mm <= 0
        ):
            raise ValueError(
                f"{boss.designator} 安装孔径和禁布半径必须为正，孔柱外径必须大于安装孔径"
            )
    if (
        min(
            *spec.inner_size_mm,
            *spec.outer_size_mm,
            spec.wall_thickness_mm,
            spec.board_thickness_mm,
            spec.standoff_height_mm,
        )
        <= 0
        or spec.xy_fit_per_side_mm < 0
    ):
        raise ValueError("原壳净空、板厚和壁厚必须为正数，侧边余量必须非负")
    if any(
        not isclose(a, b, abs_tol=0.001)
        for a, b in zip(spec.board_size_mm, (design.board.width_mm, design.board.height_mm))
    ):
        raise ValueError("原壳规格中的板框与原 PCB 尺寸不一致")
    if any(
        not isclose(outer - inner, 2 * spec.wall_thickness_mm, abs_tol=0.001)
        for inner, outer in zip(spec.inner_size_mm, spec.outer_size_mm, strict=True)
    ):
        raise ValueError("原壳内外尺寸与壁厚不一致，请核对单位和双侧壁厚")
    if any(
        board + 2 * spec.xy_fit_per_side_mm > inner + 0.001
        for board, inner in zip(spec.board_size_mm, spec.inner_size_mm[:2], strict=True)
    ):
        raise ValueError("原壳内腔无法容纳板框和两侧余量，请复核内尺寸或板框")
    if spec.inner_size_mm[2] <= spec.board_thickness_mm + spec.standoff_height_mm:
        raise ValueError("原壳净高不足，扣除 PCB 厚度和支柱后无器件空间")
    if not 0 <= spec.max_bottom_height_mm <= spec.max_component_height_mm:
        raise ValueError("原壳记录的板底器件高度或最大器件高度无效")
    for slot in spec.side_cutouts:
        lower = spec.wall_thickness_mm
        upper = spec.outer_size_mm[2] - spec.wall_thickness_mm
        if slot.z_bottom_mm < lower - 1e-6 or slot.z_bottom_mm + slot.height_mm > upper + 1e-6:
            raise ValueError(
                f"{slot.designator} 侧孔高度范围 [{slot.z_bottom_mm:g}, {slot.z_bottom_mm + slot.height_mm:g}] mm 超出侧壁 [{lower:g}, {upper:g}] mm。跨底板或顶盖的开槽需单独复核"
            )


def validate_zone(raw):
    """Do not let a typo or a boolean masquerade as a physical limit."""
    if isinstance(raw, dict):
        extra = set(raw) - HeightKeepoutZone.model_fields.keys()
        if isinstance(box := raw.get("bbox"), dict):
            extra |= set(box) - BBox.model_fields.keys()
        if extra:
            raise ValueError("限高区有无法识别的字段 " + "、".join(sorted(extra)))
    zone = HeightKeepoutZone.model_validate(raw, strict=True)
    if not zone.name.strip():
        raise ValueError("请填写限高区名称")
    return zone


def merge_zones(design, supplied=()):
    """Persisted profile boxes are absolute mm. Panel inputs are board-relative."""
    profile = ConstraintExtractor.extract(design, include_enclosure=True).enclosure
    origin = design.board.origin
    zones = []
    for z in profile.height_keepout_zones:
        box = z.bbox
        zones.append(
            z.model_copy(
                update={
                    "bbox": BBox(
                        min_x=box.min_x - origin.x,
                        max_x=box.max_x - origin.x,
                        min_y=box.min_y - origin.y,
                        max_y=box.max_y - origin.y,
                    )
                }
            )
        )
    if not isinstance(supplied, (list, tuple)):
        raise TypeError("限高区必须是矩形列表")
    for raw in supplied:
        z = validate_zone(raw)
        if not any(old.bbox == z.bbox and old.max_height_mm == z.max_height_mm for old in zones):
            zones.append(z)
    return zones


def shell_fields(raw):
    data = json.loads(raw, object_pairs_hook=_unique_keys) if raw is not None else {}
    if not isinstance(data, dict):
        raise TypeError("原壳规格需要 JSON 对象")
    if "component_measurements" in data and not isinstance(data["component_measurements"], dict):
        raise ValueError("component_measurements 必须是按位号填写的测量清单")
    return data


def read_shell(design, raw=None):
    """Complete partial measurements only from the *original* PCB, with provenance."""
    rules = ConstraintExtractor.extract(design, include_enclosure=True)
    inferred = build_enclosure_spec(design, rules)
    notes = list(measurement_notes(design))
    if getattr(design, "_eprj3_source", None) is not None:
        standalone = sorted(ref for ref, _ in mechanical_pads(design._eprj3_source.main("PCB")))
        if standalone:
            notes.append(
                "独立非金属化圆孔按固定机械孔处理，需确认是否有孔柱及其尺寸 "
                + "、".join(standalone)
            )
        try:
            holes = dict(Footprints.read(design).holes)
        except (ValueError, KeyError, TypeError):
            notes.append("未能从源 PCB 完整读取焊盘与钻孔，安装孔径暂按封装推算")
        else:
            for boss in inferred.mounting_bosses:
                if boss.designator in holes:
                    boss.hole_diameter_mm = holes[boss.designator]
            if holes:
                notes.append(
                    "原板非金属化钻孔直径来自 PCB 焊盘与封装，需核实螺钉与装配公差 "
                    + "、".join(f"{r} {size:g} mm" for r, size in sorted(holes.items()))
                )
    data = raw.copy() if isinstance(raw, dict) else shell_fields(raw)
    measured = port_conditions(data)
    data.pop("connector_checks", None)
    if measured:
        notes.append(
            "原壳含换型专项复核依据 "
            + "、".join(f"{ref} {item['evidence']}" for ref, item in measured.items())
        )
    zones = merge_zones(design, data.pop("height_keepout_zones", []))
    if missing := sorted(
        c.designator for c in design.components if "height_mm" not in c.model_fields_set
    ):
        notes.append("以下器件缺少实测或标称高度，显示为默认估值，须实测 " + "、".join(missing))
    if "enclosure_name" in data:
        if unknown := set(data) - EnclosureSpec.model_fields.keys():
            raise ValueError("原壳规格中有无法识别的字段 " + "、".join(sorted(unknown)))
        spec = EnclosureSpec.model_validate_json(json.dumps(data, allow_nan=False), strict=True)
        for field in ("side_cutouts", "top_windows", "mounting_bosses"):
            for row, typed in zip(data[field], getattr(spec, field), strict=True):
                if unknown := set(row) - type(typed).model_fields.keys():
                    raise ValueError(
                        f"{typed.designator} 开孔含未知字段 " + "、".join(sorted(unknown))
                    )
        if spec.coordinate_system != EnclosureSpec.model_fields["coordinate_system"].default:
            raise ValueError("请将壳体坐标转换为板框左下原点、Y 向上、外壳底面 Z 零点的毫米坐标")
        origin = "原壳规格"
    else:
        openings = data.pop("openings", [])
        if not isinstance(openings, list):
            raise ValueError("开孔清单需要位号和坐标组成的列表")
        entries = [Opening.model_validate(p) for p in openings]
        if set(data) - {
            "board_size_mm",
            "inner_size_mm",
            "outer_size_mm",
            "wall_thickness_mm",
            "board_thickness_mm",
            "standoff_height_mm",
            "xy_fit_per_side_mm",
        }:
            raise ValueError("原壳字段无法识别，请使用 enclosure_spec.json 或 openings 清单")
        origin = "开孔清单" if entries else "壳体尺寸" if data else "原板推算"
        notes.append("未提供的开孔、壁厚、支柱及净空尺寸由原板推算，需对照实物复核")
        spec = _dimensions(inferred, data)
        by_ref = _openings(spec)
        given = set()
        for row in entries:
            ref = row.designator
            if ref in given or ref not in by_ref:
                raise ValueError(f"{ref} 开孔重复或没有对应的结构器件")
            given.add(ref)
            target = by_ref[ref]
            if not hasattr(target, "edge") and (row.edge or row.z_bottom_mm is not None):
                raise ValueError(f"{ref} 不是侧边接口，不能指定板边或接口高度")
            if not hasattr(target, "hole_diameter_mm") and (
                row.hole_diameter_mm or row.boss_outer_diameter_mm or row.keepout_radius_mm
            ):
                raise ValueError(f"{ref} 不是安装孔，请核对清单")
            if hasattr(target, "edge"):
                if row.edge and row.edge != target.edge:
                    raise ValueError(f"{ref} 接口朝向与原板不一致")
                # Older lists use the connector's centre, others the projection
                # onto the edge. Never silently discard a contradictory axis.
                vertical = target.edge in ("left", "right")
                pos = design.get_component(ref).pcb_pos
                board = design.board
                normal = row.x_mm if vertical else row.y_mm
                centre = pos.x - board.origin.x if vertical else pos.y - board.origin.y
                edge = {"right": board.width_mm, "top": board.height_mm}.get(target.edge, 0)
                if min(abs(normal - centre), abs(normal - edge)) > 0.001:
                    raise ValueError(f"{ref} 坐标与接口板边不符，请填写板边坐标或原器件中心")
                if row.z_bottom_mm is not None:
                    target.z_bottom_mm = row.z_bottom_mm
                else:
                    notes.append(f"{ref} 侧孔底边高度由原板和支柱推算，需实测")
                target.center_along_edge_mm = row.y_mm if vertical else row.x_mm
            elif hasattr(target, "hole_diameter_mm"):
                target.x_mm, target.y_mm = row.x_mm, row.y_mm
                sizes = {
                    v for v in (row.width_mm, row.height_mm, row.hole_diameter_mm) if v is not None
                }
                if len(sizes) > 1:
                    raise ValueError(f"{ref} 圆形安装孔给出了互相矛盾的直径")
                if sizes:
                    target.hole_diameter_mm = sizes.pop()
                else:
                    notes.append(f"{ref} 壳体孔径暂用原板封装值，需实测")
                if row.boss_outer_diameter_mm:
                    target.boss_outer_diameter_mm = row.boss_outer_diameter_mm
                if row.keepout_radius_mm:
                    target.keepout_radius_mm = row.keepout_radius_mm
                continue
            else:
                target.center_x_mm, target.center_y_mm = row.x_mm, row.y_mm
            for key in ("width_mm", "height_mm"):
                if (v := getattr(row, key)) is not None:
                    setattr(target, key, v)
                else:
                    notes.append(f"{ref} 的{'宽度' if key == 'width_mm' else '高度'}需实测")
        if missing := sorted(by_ref.keys() - given):
            notes.append("由原板推算开孔位置和尺寸的位号为 " + "、".join(missing))
    _validate_shell(spec, inferred, design)
    if extra := measured.keys() - {s.designator for s in spec.side_cutouts}:
        raise ValueError("换型复核依据没有对应的原壳侧孔 " + "、".join(sorted(extra)))
    return spec, origin, notes, zones


@dataclass
class Draft:
    key: str
    mode: str
    design: CircuitDesign
    spec: EnclosureSpec
    origin: str
    notes: list[str]
    zones: list[HeightKeepoutZone]
    source: Path | None = None
    shell: Path | None = None
    source_hash: str = ""
    shell_hash: str = ""
    generation: int = 0
    base: Path | None = None
    base_hash: str = ""
    template_name: str = ""
    panel_locks: frozenset[str] = frozenset()
    original_fields: dict | None = None

    def items(self):
        items = {}
        board = self.design.board.bbox()
        constraints = ConstraintExtractor.extract(self.design, include_enclosure=True)
        keepouts = {r.designator: r.keepout_radius_mm for r in constraints.mounting_keepouts}
        groups = {
            r: g.name
            for g in constraints.user_facing_groups
            if g.align_axis == "radial"
            for r in g.designators
        }
        for ref, row in _openings(self.spec).items():
            c = self.design.get_component(ref)
            box = c.pcb_bbox()
            x, y = c.pcb_pos.x - board.min_x, c.pcb_pos.y - board.min_y
            w, h = box.width, box.height
            edge = getattr(row, "edge", None)
            if edge in ("left", "right"):
                y, h = row.center_along_edge_mm, row.width_mm
            elif edge:
                x, w = row.center_along_edge_mm, row.width_mm
            elif hasattr(row, "hole_diameter_mm"):
                x, y, w, h = row.x_mm, row.y_mm, row.hole_diameter_mm, row.hole_diameter_mm
            else:
                x, y, w, h = row.center_x_mm, row.center_y_mm, row.width_mm, row.height_mm
            fixed = self.mode == "reuse" or c.role == "mounting_hole"
            specific = {}
            if edge:
                specific = {
                    "opening_width_mm": row.width_mm,
                    "opening_height_mm": row.height_mm,
                    "z_bottom_mm": row.z_bottom_mm,
                }
            if c.role == "mounting_hole":
                specific = {
                    "boss_outer_diameter_mm": row.boss_outer_diameter_mm,
                    "keepout_radius_mm": max(
                        row.keepout_radius_mm,
                        row.boss_outer_diameter_mm / 2,
                        keepouts[ref],
                    ),
                }
            items[ref] = {
                **specific,
                "ref": ref,
                "x": x,
                "y": y,
                "w": w,
                "h": h,
                "role": c.role,
                "edge": edge,
                "layer": c.layer,
                "rotation": c.pcb_rotation,
                "group": groups.get(ref),
                "fixed": fixed,
                "locked": fixed or ref in self.panel_locks,
            }
        return items

    def edit(self, edits):
        items = self.items()
        spec = self.spec.model_copy(deep=True)
        holes = _openings(spec)
        for ref, raw in edits.items():
            if ref not in items:
                raise ValueError(f"未知面板位号 {ref}")
            p = PanelPoint.model_validate(raw)
            row = items[ref]
            unlocking = "locked" in p.model_fields_set and not p.locked and not row["fixed"]
            if row["locked"] and not unlocking:
                if abs(p.x - row["x"]) > 1e-6 or abs(p.y - row["y"]) > 1e-6:
                    raise ValueError(f"{ref} 已锁定，不能修改原壳、安装孔或已锁定窗口的位置")
                continue
            hole = holes[ref]
            if row["edge"]:
                vertical = row["edge"] in ("left", "right")
                if abs(p.x - row["x"] if vertical else p.y - row["y"]) > 1e-6:
                    raise ValueError(f"{ref} 接口必须保持原朝向并沿板边移动")
                hole.center_along_edge_mm = p.y if vertical else p.x
            else:
                hole.center_x_mm, hole.center_y_mm = p.x, p.y
            row.update(x=p.x, y=p.y, locked=p.locked)
        boxes = {}
        board = BBox(
            min_x=0, min_y=0, max_x=self.design.board.width_mm, max_y=self.design.board.height_mm
        )
        radius = outline_radius(self.design)
        if radius is None:
            raise ValueError("附加板框、槽线或圆角定义无法可靠解析，请核对原板轮廓")
        for ref, item in items.items():
            x, y, w, h = (item[k] for k in ("x", "y", "w", "h"))
            b = BBox(min_x=x - w / 2, min_y=y - h / 2, max_x=x + w / 2, max_y=y + h / 2)
            if item["role"] == "mounting_hole":
                gap = edge_distance(board, x, y, radius) - w / 2
            else:
                # The nearest corner to either pair of edges also has the
                # smallest clearance to a convex rounded rectangle.
                gap = edge_distance(
                    board, min(x, board.width - x) - w / 2, min(y, board.height - y) - h / 2, radius
                )
            if gap < -1e-6:
                raise ValueError(f"{ref} 开孔越界，请向板内移动或调整板框")
            boxes[ref] = b
        for a, b in combinations(boxes, 2):
            if boxes[a].intersects(boxes[b], -1e-7):
                raise ValueError(f"{a} 与 {b} 的开孔重叠，请分开窗口后再生成计划")
        return items, spec


def rules_for(design, spec, zones):
    rules = ConstraintExtractor.extract(design, include_enclosure=True)
    profile = rules.enclosure
    profile.fixed_cavity = True
    profile.board_width_mm, profile.board_height_mm = spec.board_size_mm
    profile.wall_thickness_mm = spec.wall_thickness_mm
    profile.board_thickness_mm = spec.board_thickness_mm
    profile.standoff_height_mm = spec.standoff_height_mm
    profile.max_internal_height_mm = (
        spec.inner_size_mm[2] - spec.standoff_height_mm - spec.board_thickness_mm
    )
    origin = design.board.origin
    for zone in zones:
        box = zone.bbox
        if not (
            0 <= box.min_x < box.max_x <= design.board.width_mm
            and 0 <= box.min_y < box.max_y <= design.board.height_mm
        ):
            raise ValueError(f"{zone.name} 限高区超出板框，请按左下角原点输入")
        absolute = zone.model_copy(deep=True)
        absolute.bbox = BBox(
            min_x=origin.x + box.min_x,
            max_x=origin.x + box.max_x,
            min_y=origin.y + box.min_y,
            max_y=origin.y + box.max_y,
        )
        if absolute not in profile.height_keepout_zones:
            profile.height_keepout_zones.append(absolute)
    bosses = {b.designator: b for b in spec.mounting_bosses}
    for rule in rules.mounting_keepouts:
        boss = bosses[rule.designator]
        rule.center = Point2D(x=origin.x + boss.x_mm, y=origin.y + boss.y_mm)
        rule.keepout_radius_mm = max(
            boss.keepout_radius_mm, boss.boss_outer_diameter_mm / 2, rule.keepout_radius_mm
        )
    # Panel positions take precedence over the template's optional row alignment.
    rules.user_facing_groups = []
    return rules


def panel_errors(design, spec, tolerance_mm, *, mouths=None):
    offsets = {}
    errors = []
    holes = (
        dict(Footprints.read(design).holes)
        if getattr(design, "_eprj3_source", None) is not None
        else {}
    )
    start = design.board.origin
    for row in [*spec.top_windows, *spec.mounting_bosses]:
        ref = row.designator
        c = design.get_component(ref)
        window = hasattr(row, "center_x_mm")
        x, y = (row.center_x_mm, row.center_y_mm) if window else (row.x_mm, row.y_mm)
        dx, dy = c.pcb_pos.x - start.x - x, c.pcb_pos.y - start.y - y
        offsets[ref] = round(hypot(dx, dy), 8)
        if offsets[ref] > (tolerance_mm if window else 0.001) or c.layer != "top":
            errors.append(f"{ref} 中心偏差 {offsets[ref]:g} mm 或板面不符")
        if window:
            box = c.pcb_bbox()
            if (
                max(
                    abs(dx) + (box.width - row.width_mm) / 2,
                    abs(dy) + (box.height - row.height_mm) / 2,
                )
                > 1e-6
            ):
                errors.append(f"{ref} 超出窗口边界")
        elif ref in holes and abs(row.hole_diameter_mm - holes[ref]) > 0.001:
            errors.append(
                f"{ref} PCB 钻孔 {holes[ref]:g} mm 与原壳清单孔径 {row.hole_diameter_mm:g} mm 不符，请核对螺钉公差"
            )
        elif ref not in holes and row.hole_diameter_mm + 1e-6 < min(
            c.width_mm, c.footprint_depth_mm
        ):
            errors.append(f"{ref} 安装孔径不足")
    for slot in spec.side_cutouts:
        c = design.get_component(slot.designator)
        along = c.pcb_pos.y - start.y if slot.edge in ("left", "right") else c.pcb_pos.x - start.x
        if mouth := (mouths or {}).get(slot.designator):
            pose = Placement.on_board(c, design.board)
            pose.check_edge(slot.edge)
            center = mating_center(pose, mouth, spec)
            along = center[int(slot.edge in ("left", "right"))]
        offsets[slot.designator] = round(abs(along - slot.center_along_edge_mm), 8)
        if offsets[slot.designator] > tolerance_mm:
            errors.append(f"{slot.designator} 沿边偏差 {offsets[slot.designator]:g} mm")
    return errors, offsets
