"""Additional evidence and forward checks for the six-contact test receptacle."""

from ..mechanical.port import ASSEMBLY_CLEARANCE_MM
from .port_records import AnchoredPattern

TOLERANCES = {"wall", "standoff", "board", "edge", "along", "width", "height", "z_bottom"}


def lateral_bounds(error, center_allowance, margins):
    """Signed half spaces along the board edge, without rounding.

    A positive translation increases left clearance and consumes right
    clearance. The caller supplies margins after manufacturing allowances.
    Accept either the synthetic projection's floats or worksheet Decimals.
    """
    lows = {"center": -center_allowance - error}
    highs = {"center": center_allowance - error}
    for prefix in ("", "plug_"):
        left, right = prefix + "left", prefix + "right"
        if left in margins and right in margins:
            lows[left] = -margins[left]["remaining_mm"]
            highs[right] = margins[right]["remaining_mm"]
    return lows, highs


def fit_gaps(conditions):
    pending = []
    if not conditions.get("plug"):
        pending.append("插头金属端最大包络")
    if not conditions.get("min_tip_length_mm"):
        pending.append("金属端最小长度")
    elif (
        conditions.get("plug") and conditions["min_tip_length_mm"] > conditions["plug"]["depth_mm"]
    ):
        pending.append("金属端长度上下限矛盾")
    if conditions.get("projection_limit_mm") is None:
        pending.append("板边伸出限制")
    if missing := TOLERANCES - conditions.get("tolerances_mm", {}).keys():
        pending.append("原壳公差 " + "、".join(sorted(missing)))
    return pending


def check_insertion(result, profile, spec, conditions):
    """Bound the plug shoulder outside a straight wall through the full stroke.

    The retained barrel length ahead of the shoulder is minimum tip length
    minus maximum engagement. The furthest wall is measured from the mouth.
    Both metal cross-section and axial travel must pass.
    """
    row = profile["record"]["pattern"]
    if not row.get("family"):
        return
    pattern = AnchoredPattern.model_validate(row)
    if gaps := fit_gaps(conditions):
        raise ValueError("插头依据不足 · " + " / ".join(gaps))
    if pattern.insertion_mm is None or pattern.insertion_tolerance_mm is None:
        raise ValueError("缺少有效插深与公差")
    st = conditions["tolerances_mm"]
    tol = profile["tolerances_mm"]
    plug = conditions["plug"]
    face_to_outside = spec.wall_thickness_mm + spec.xy_fit_per_side_mm - result["projection_mm"]
    exposed = conditions["min_tip_length_mm"] - pattern.insertion_mm
    axial = pattern.insertion_tolerance_mm + tol["reach"] + st["edge"] + st["wall"]
    result["insertion"] = {
        "min_tip_length_mm": conditions["min_tip_length_mm"],
        "engagement_mm": pattern.insertion_mm,
        "engagement_tolerance_mm": pattern.insertion_tolerance_mm,
        "exposed_min_mm": round(exposed - pattern.insertion_tolerance_mm, 8),
        "face_to_outer_wall_mm": round(face_to_outside, 8),
        "evidence": pattern.insertion_evidence,
    }
    for code, label, nominal, error, reserve, field in (
        (
            "plug_shoulder",
            "包胶止挡到外壁",
            exposed - face_to_outside,
            axial,
            ASSEMBLY_CLEARANCE_MM,
            "reach",
        ),
        (
            "plug_fit_x",
            "金属端与插口单侧宽度",
            (result["width_mm"] - plug["width_mm"]) / 2,
            tol["mouth_width"] / 2,
            0,
            "mouth_width",
        ),
        (
            "plug_fit_z",
            "金属端与插口单侧高度",
            (result["height_mm"] - plug["height_mm"]) / 2,
            tol["mouth_height"] / 2,
            0,
            "mouth_height",
        ),
    ):
        net = round(nominal - error - reserve, 10)
        item = {
            "label": label,
            "nominal_mm": round(nominal, 10),
            "uncertainty_mm": round(error, 10),
            "worst_mm": round(nominal - error, 10),
            "required_mm": reserve,
            "remaining_mm": net,
            "field": field,
        }
        result["margins"][code] = item
        if net < 0:
            result["ok"] = False
            result["conflicts"].append(
                {
                    **item,
                    "direction": code,
                    "shortfall_mm": -net,
                    "message": f"{label}最坏 {item['worst_mm']:g} mm，要求 {reserve:g} mm，差 {-net:g} mm",
                }
            )
    result["limits"] = (
        "按给定金属端包络、有效插深与公差核对直线行程，要求包胶止挡留在壳外。未验证实物、线缆弯折和三维碰撞。"
    )
