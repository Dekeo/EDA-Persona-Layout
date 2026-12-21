"""BoardFit measurement annotations for a folder project with incomplete body data.

Measurements describe the installed body, in footprint-local millimetres.
Never infer pad geometry, pin assignments, poses or copper from this file.
"""

from math import isclose
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

KEY = "boardfit_component_measurements"


class ComponentMeasurement(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False
    )

    source: str = Field(min_length=1, max_length=180)
    height_mm: float | None = Field(default=None, ge=0)
    width_mm: float | None = Field(default=None, gt=0)
    footprint_depth_mm: float | None = Field(default=None, gt=0)
    role: Literal["button", "led", "connector", "mounting_hole"] | None = None
    edge: Literal["left", "right", "bottom", "top", "interior"] | None = None

    @model_validator(mode="after")
    def complete(self):
        if (self.width_mm is None) != (self.footprint_depth_mm is None):
            raise ValueError("器件外形宽度和深度应成对提供")
        if all(v is None for v in (self.height_mm, self.width_mm, self.role, self.edge)):
            raise ValueError("缺少需要补录的器件尺寸或面板角色")
        return self


def missing_dimensions(ref):
    return f"{ref}: missing footprint dimensions, using 1 mm fallback"


def apply_measurements(design, source, attrs, supplied=None):
    """Only fill missing information. Reject contradictions with recorded geometry."""
    if supplied is None and KEY not in design.metadata:
        return
    annotations = {}
    for group in (design.metadata.get(KEY, {}), {} if supplied is None else supplied):
        if not isinstance(group, dict):
            raise TypeError("component_measurements 需要按位号列出的测量对象")
        for ref, data in group.items():
            if not isinstance(ref, str) or not ref or design.get_component(ref) is None:
                raise ValueError(f"测量清单的器件不存在 {ref}")
            try:
                row = ComponentMeasurement.model_validate(data)
            except ValueError as exc:
                raise ValueError(f"{ref} 尺寸补录无效，请核对来源与毫米数值。{exc}") from exc
            if ref in annotations and annotations[ref] != row:
                raise ValueError(f"{ref} 的补录数据与已冻结的测量记录冲突")
            annotations[ref] = row

    for ref, row in annotations.items():
        part = design.get_component(ref)
        if row.role:
            if part.role not in ("other", row.role):
                raise ValueError(f"{ref} 与原板器件角色不一致")
            part.role = row.role
        if row.edge:
            if part.role != "connector" or part.edge_preference not in ("any", row.edge):
                raise ValueError(f"{ref} 侧孔方向与原板接口不一致")
            part.edge_preference = row.edge
        if part.role == "connector" and part.edge_preference == "any" and row.role:
            raise ValueError(f"{ref} 补录侧接口时请明确原板的 edge 朝向，板内连接器填 interior")
        if row.height_mm is not None:
            if (row.height_mm == 0) != (part.role == "mounting_hole"):
                raise ValueError(f"{ref} 非安装孔应给出正高度，安装孔高度为 0")
            if "height_mm" in part.model_fields_set and not isclose(
                part.height_mm, row.height_mm, abs_tol=1e-6
            ):
                raise ValueError(
                    f"{ref} 补录高度与原板已有的 {part.height_mm:g} mm 不一致，请核实原始资料"
                )
            part.height_mm = row.height_mm
        if row.width_mm is not None:
            warning = missing_dimensions(ref)
            if warning in source.warnings:
                recorded = attrs.get(ref, {})
                if any(
                    field in recorded
                    and not isclose(getattr(part, key), getattr(row, key), abs_tol=1e-6)
                    for field, key in (("WidthMm", "width_mm"), ("HeightMm", "footprint_depth_mm"))
                ):
                    raise ValueError(f"{ref} 补录尺寸与现有封装数据不一致")
                source.warnings.remove(warning)
            elif not (
                isclose(part.width_mm, row.width_mm, abs_tol=1e-6)
                and isclose(part.footprint_depth_mm, row.footprint_depth_mm, abs_tol=1e-6)
            ):
                raise ValueError(f"{ref} 补录宽度或深度与原板封装不一致")
            part.width_mm = row.width_mm
            part.footprint_depth_mm = row.footprint_depth_mm
        if row.edge:
            # "any" in old component metadata does not override a body
            # that is already flush with an unambiguous edge of the PCB.
            board, body = design.board.bbox(), part.pcb_bbox()
            clearances = {
                "left": body.min_x - board.min_x,
                "right": board.max_x - body.max_x,
                "bottom": body.min_y - board.min_y,
                "top": board.max_y - body.max_y,
            }
            touching = {side for side, gap in clearances.items() if gap <= 1e-5}
            if touching and row.edge not in touching:
                raise ValueError(f"{ref} 补录侧孔方向与器件实际贴合的原板边不一致")
    if annotations:
        design.metadata[KEY] = {
            ref: row.model_dump(exclude_none=True) for ref, row in sorted(annotations.items())
        }


def measurement_notes(design):
    for ref, data in design.metadata.get(KEY, {}).items():
        values = []
        if "height_mm" in data:
            values.append(f"高度 {data['height_mm']:g} mm")
        if "width_mm" in data:
            values.append(f"外形 {data['width_mm']:g} × {data['footprint_depth_mm']:g} mm")
        if "role" in data:
            values.append(
                {"button": "按键", "led": "灯窗", "connector": "接口", "mounting_hole": "安装孔"}[
                    data["role"]
                ]
            )
        if "edge" in data:
            values.append(
                {
                    "left": "左侧",
                    "right": "右侧",
                    "top": "上侧",
                    "bottom": "下侧",
                    "interior": "板内",
                }[data["edge"]]
            )
        yield f"{ref} 已补录{'、'.join(values)}，来源为 {data['source']}，请核对实物及封装原点"
