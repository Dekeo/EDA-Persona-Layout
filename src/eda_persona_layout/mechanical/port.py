"""Side connector datums. XY is relative to the board, Z to the outer floor.

A mating face is on local -X, its lateral dimension runs along local +Y.
Only cardinal placements have an unambiguous projection on a rectangular wall.
"""

from dataclasses import dataclass
from math import isfinite

from ..core.units import oriented_offset

ASSEMBLY_CLEARANCE_MM = 0.1
NORMAL = {"left": (-1, 0), "right": (1, 0), "bottom": (0, -1), "top": (0, 1)}
DIRECTIONS = {
    "left": "左沿（沿边负向）",
    "right": "右沿（沿边正向）",
    "bottom": "下沿",
    "top": "上沿",
    "center": "沿边中心",
    "recess": "插接面内缩",
    "protrusion": "插接面外凸",
    "datum": "板边伸出量",
    "body": "本体限高",
    "plug_left": "插头左沿",
    "plug_right": "插头右沿",
    "plug_bottom": "插头下沿",
    "plug_top": "插头上沿",
}


@dataclass(frozen=True)
class Placement:
    x: float
    y: float
    angle: float
    layer: str

    @classmethod
    def on_board(cls, component, board):
        origin, position = board.origin, component.pcb_pos
        return cls(
            position.x - origin.x, position.y - origin.y, component.pcb_rotation, component.layer
        )

    def vector(self, x, y):
        if self.layer not in ("top", "bottom") or self.angle % 90:
            raise ValueError("仅支持正交安装且板面明确的侧插接口")
        return oriented_offset(x, y, self.angle, self.layer)

    def check_edge(self, edge):
        if self.vector(-1, 0) != NORMAL.get(edge):
            raise ValueError(f"插接方向与原壳开孔 {edge} 不符，请核对板面和旋转")


@dataclass(frozen=True)
class Mouth:
    width: float
    height: float
    offset: float
    center_z: float
    reach: float
    projection: float
    body_height: float

    def __post_init__(self):
        if not all(type(n) in (float, int) and isfinite(n) for n in vars(self).values()):
            raise ValueError("插口尺寸需为有限数值")
        if min(self.width, self.height, self.center_z, self.reach, self.body_height) <= 0:
            raise ValueError("插口、中心高度、本体高度及基准距必须为正")

    @classmethod
    def from_mm(cls, values):
        return cls(
            *(
                values[k]
                for k in (
                    "mouth_width",
                    "mouth_height",
                    "offset",
                    "center_z",
                    "reach",
                    "projection",
                    "body_z",
                )
            )
        )


def solve_pose(slot, size, origin: Placement, mouth: Mouth):
    """Inverse transform. No height input can influence XY."""
    origin.check_edge(slot.edge)
    nx, ny = NORMAL[slot.edge]
    axis_x, axis_y = origin.vector(0, 1)
    u = slot.center_along_edge_mm
    wall_x = size[0] if nx > 0 else 0.0
    wall_y = size[1] if ny > 0 else 0.0
    inset = mouth.reach - mouth.projection
    return Placement(
        (wall_x if nx else u) - nx * inset - axis_x * mouth.offset,
        (wall_y if ny else u) - ny * inset - axis_y * mouth.offset,
        origin.angle,
        origin.layer,
    )


def mating_center(pose, mouth, spec):
    """Forward kinematics from an actual placement. Does not consume a target pose."""
    dx, dy = pose.vector(-mouth.reach, mouth.offset)
    bottom = spec.wall_thickness_mm + spec.standoff_height_mm
    z = (
        bottom + spec.board_thickness_mm + mouth.center_z
        if pose.layer == "top"
        else bottom - mouth.center_z
    )
    return pose.x + dx, pose.y + dy, z


def _r(value):
    return round(value, 8) + 0.0


def evaluate_port(
    spec,
    slot,
    pose,
    mouth,
    tolerances,
    *,
    center_limit,
    reference_projection,
    shell_tolerances=None,
    projection_limit=None,
    plug=None,
):
    """Report independent limits. The slot's fit reserve isn't manufacturing uncertainty.

    Interval arithmetic adds absolute errors rather than cancelling opposing errors.
    Unspecified uncertainty is reported, never described as a verified zero tolerance.
    """
    pose.check_edge(slot.edge)
    st = shell_tolerances or {}
    if any(
        type(v) not in (int, float) or not isfinite(v) or v < 0
        for v in (*tolerances.values(), *st.values())
    ):
        raise ValueError("制造公差必须是非负有限值")
    x, y, z = mating_center(pose, mouth, spec)
    w, h = spec.board_size_mm
    extension = {"left": -x, "right": x - w, "top": y - h, "bottom": -y}[slot.edge]
    along = y if slot.edge in ("left", "right") else x
    dx = along - slot.center_along_edge_mm
    dy = z - (slot.z_bottom_mm + slot.height_mm / 2)
    side = (slot.width_mm - mouth.width) / 2
    half = (slot.height_mm - mouth.height) / 2
    fit = slot.tolerance_mm / 2
    delta = extension - reference_projection
    t = lambda k: tolerances.get(k, 0.0)
    u = lambda k: st.get(k, 0.0)
    wide = t("offset") + u("along") + (t("mouth_width") + u("width")) / 2
    stack = u("wall") + u("standoff") + (u("board") if pose.layer == "top" else 0)
    tall = stack + t("center_z") + t("mouth_height") / 2 + u("z_bottom")
    depth = t("reach") + u("edge")
    limit_z = spec.max_component_height_mm if pose.layer == "top" else spec.max_bottom_height_mm
    # The independent enclosure fit allowance bounds a change in insertion depth.
    allowed = spec.xy_fit_per_side_mm if projection_limit is None else projection_limit
    if not isfinite(allowed) or allowed < 0:
        raise ValueError("插接面伸出量限制必须为有限非负值")
    rows = [
        ("left", side + dx, wide, fit, "offset"),
        ("right", side - dx, wide, fit, "offset"),
        ("bottom", half + dy, tall, fit, "center_z"),
        ("top", half - dy, tall + u("height"), fit, "center_z"),
        ("center", center_limit - abs(dx), t("offset") + u("along"), 0, "offset"),
        ("recess", allowed + delta, depth, 0, "reach"),
        ("protrusion", allowed - delta, depth, 0, "reach"),
        (
            "datum",
            allowed - abs(extension - mouth.projection),
            depth + t("projection"),
            0,
            "projection",
        ),
        ("body", limit_z - mouth.body_height, t("body_z") + stack, 0, "body_z"),
    ]
    if plug:
        # A supplied envelope bounds the plug, independently of the receptacle.
        # Check the full aperture interval before sweeping its nominal box.
        px = (slot.width_mm - plug["width_mm"]) / 2
        pz = (slot.height_mm - plug["height_mm"]) / 2
        tx = t("offset") + u("along") + u("width") / 2
        tz = stack + t("center_z") + u("z_bottom")
        gap = ASSEMBLY_CLEARANCE_MM
        rows.extend(
            [
                ("plug_left", px + dx, tx, gap, "offset"),
                ("plug_right", px - dx, tx, gap, "offset"),
                ("plug_bottom", pz + dy, tz, gap, "center_z"),
                ("plug_top", pz - dy, tz + u("height"), gap, "center_z"),
            ]
        )
    margins = {}
    problems = []
    for key, nominal, uncertainty, reserve, field in rows:
        net = nominal - uncertainty - reserve
        margins[key] = {
            "label": DIRECTIONS[key],
            "nominal_mm": _r(nominal),
            "uncertainty_mm": _r(uncertainty),
            "worst_mm": _r(nominal - uncertainty),
            "required_mm": _r(reserve),
            "remaining_mm": _r(net),
            "field": field,
        }
        if net < -1e-7:
            conflict = {"direction": key, "shortfall_mm": _r(-net), **margins[key]}
            conflict["message"] = (
                f"{DIRECTIONS[key]}名义余量 {_r(nominal):g} mm，"
                f"最坏 {_r(nominal - uncertainty):g} mm，要求 {_r(reserve):g} mm，差 {_r(-net):g} mm"
            )
            problems.append(conflict)
    return {
        "ok": not problems,
        "edge": slot.edge,
        "origin_mm": [_r(pose.x), _r(pose.y)],
        "angle": pose.angle,
        "layer": pose.layer,
        "center_mm": [_r(x), _r(y), _r(z)],
        "along_mm": _r(along),
        "width_mm": mouth.width,
        "height_mm": mouth.height,
        "along_error_mm": _r(dx),
        "z_error_mm": _r(dy),
        "center_limit_mm": center_limit,
        "projection_mm": _r(extension),
        "projection_change_mm": _r(delta),
        "depth_limit_mm": _r(allowed),
        "board_top_mm": _r(
            spec.wall_thickness_mm + spec.standoff_height_mm + spec.board_thickness_mm
        ),
        "board_bottom_mm": _r(spec.wall_thickness_mm + spec.standoff_height_mm),
        "slot_center_mm": [
            _r(slot.center_along_edge_mm),
            _r(slot.z_bottom_mm + slot.height_mm / 2),
        ],
        "slot_size_mm": [slot.width_mm, slot.height_mm],
        "plug_envelope_mm": plug,
        "margins": margins,
        "conflicts": problems,
        "limits": (
            "按原壳单侧装配余量限制相对伸出变化。"
            if projection_limit is None
            else "按原壳给定限值核对伸出变化。"
        )
        + "只计有来源的公差。有效插深与实物仍待验证。",
    }
