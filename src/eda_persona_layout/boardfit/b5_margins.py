"""Independent necessary conditions for a read-only measurement worksheet.

All deductions are non-negative. Subtracting only the known ones provides
an *upper bound*, never an estimate of the final margin. Signed base terms
must be present even to report this bound. No setting or authority flows
from these conditional calculations into a writer or a placement solver.
"""

from decimal import Decimal, localcontext

from ..mechanical.port import ASSEMBLY_CLEARANCE_MM

B5_CENTER_LIMIT_MM = 0.1


def check_center_limit(value):
    """A generic exchange request may tighten, but never relax, the B5 datum."""
    if type(value) not in (int, float) or not 0 < value <= B5_CENTER_LIMIT_MM:
        raise ValueError(f"B5 对中限值须大于零且不超过 {B5_CENTER_LIMIT_MM:g} mm")


def _number(v):
    return None if v is None else float(v or 0)


def _balance(label, terms, costs, *, support=0):
    """Each entry is a named observation and a multiplier in the same mm system."""

    def total(seq):
        return sum(
            (
                Decimal(str(value)) * Decimal(str(weight))
                for _, value, weight in seq
                if value is not None
            ),
            Decimal(0),
        )

    if any(v is not None and v < 0 or factor < 0 for _, v, factor in costs):
        raise ValueError("余量扣减项不可为负")
    missing = [name for name, v, _ in terms + costs if v is None]
    nominal = total(terms) if all(v is not None for _, v, _ in terms) else None
    ceiling = None if nominal is None else nominal - total(costs)
    bound = None
    # Independently solve each vertical half space, even when the locked
    # standoff has not yet been measured. Never substitute its limit for it.
    if support and all(k == "支柱高" or v is not None for k, v, _ in terms + costs):
        base = total([item for item in terms if item[0] != "支柱高"])
        bound = (total(costs) - base) / support
    return {
        "label": label,
        "status": (
            "blocked" if ceiling is not None and ceiling < 0 else "review" if missing else "within"
        ),
        "nominal_mm": _number(nominal),
        "upper_bound_mm": _number(ceiling),
        "remaining_mm": None if missing else _number(ceiling),
        "missing": missing,
        "terms": [{"name": k, "mm": v, "coefficient": s} for k, v, s in terms],
        "deductions": [{"name": k, "mm": v, "coefficient": s} for k, v, s in costs],
        "standoff_bound_mm": _number(bound),
    }


def _vertical_bounds(rows, current):
    low = {"支柱非负": 0.0}
    high = {}
    absent = set()
    for key in ("bottom", "plug_bottom", "top", "plug_top"):
        row = rows[key]
        tgt = low if "bottom" in key else high
        tgt[row["label"]] = row["standoff_bound_mm"]
        absent.update(x for x in row["missing"] if x != "支柱高")
    floor = max(low.values()) if None not in low.values() else None
    ceiling = min(high.values()) if None not in high.values() else None
    contradictions = (
        floor is not None
        and ceiling is not None
        and floor > ceiling
        or any(rows[k]["status"] == "blocked" for k in ("bottom", "plug_bottom", "top", "plug_top"))
    )
    complete = floor is not None and ceiling is not None and current is not None
    # The individual balances already include the exact input stack. Taking
    # their minimum avoids subtracting rounded JSON endpoints again.
    margin = (
        min(
            current,
            *(rows[k]["remaining_mm"] for k in ("bottom", "plug_bottom", "top", "plug_top")),
        )
        if complete
        else None
    )
    return {
        "low_mm": floor,
        "high_mm": ceiling,
        "current_mm": current,
        "lower_bounds": low,
        "upper_bounds": high,
        "missing": sorted(absent | ({"支柱高"} if current is None else set())),
        "status": "blocked" if contradictions else "within" if complete else "review",
        "remaining_mm": margin,
    }


def _one(sheet, side, profile):
    slot, board, housing = sheet.opening, sheet.board, sheet.housing
    conditions = sheet.conditions
    st = conditions.tolerances_mm if conditions else {}
    plug = conditions.plug if conditions else None
    tip_w = plug.width_mm if plug else None
    tip_h = plug.height_mm if plug else None
    pat = getattr(sheet, side).pattern
    upright = (
        pat.mount == "top-smt"
        and pat.face == "-X"
        and pat.datum == "land-center"
        and board.layer == "top"
    )
    # A correction remains conditional on a per-field confirmation. A
    # confirmed nominal with missing tolerance may still prove a conflict.
    m = {}
    t = {}
    for r in profile["rows"]:
        if r["confirmed"] and r["method"] != "mock" and (r["annotation"] or r["region"]):
            m[r["key"]] = r["mm"]
            t[r["key"]] = r["tolerance_mm"]
    x, y = m.get("mouth_width"), m.get("mouth_height")
    w, h = slot.width_mm, slot.height_mm
    z = m.get("center_z") if upright else None
    support = housing.standoff_height_mm
    stack = [
        ("底壁厚公差", st.get("wall"), 1),
        ("支柱公差", st.get("standoff"), 1),
        ("板厚公差", st.get("board"), 1),
    ]
    pos_z = stack + [("轴高公差", t.get("center_z"), 1), ("开孔下沿公差", st.get("z_bottom"), 1)]
    pos_x = [("横向偏移公差", t.get("offset"), 1), ("开孔沿边公差", st.get("along"), 1)]
    gap = ASSEMBLY_CLEARANCE_MM
    entries = {
        "center": _balance("沿边对中余量上限", [("中心限值", B5_CENTER_LIMIT_MM, 1)], pos_x),
        "body": _balance(
            "本体限高",
            [
                ("顶面限高", housing.max_component_height_mm, 1),
                ("本体高度", m.get("body_z") if upright else None, -1),
            ],
            stack + [("本体高度公差", t.get("body_z"), 1)],
        ),
    }
    # Opposed edges are summed. Their signed offset cancels, but tolerance
    # losses at *both* edges still apply. Passing a sum never proves fit.
    for axis, label, opening, mouth, tip, position in (
        ("width", "横向", w, x, tip_w, pos_x),
        ("height", "竖向", h, y, tip_h, pos_z),
    ):
        span = "宽" if axis == "width" else "高"
        both = [(name, v, a * 2) for name, v, a in position] + [
            ("孔" + span + "公差", st.get(axis), 1)
        ]
        opening_term = ("孔" + span, opening, 1)
        mouth_tol = ("插口" + span + "公差", t.get("mouth_" + axis), 1)
        entries["mouth_" + axis] = _balance(
            label + "合计 · 插口",
            [opening_term, ("插口" + span, mouth, -1)],
            both + [mouth_tol, ("两侧预留", slot.tolerance_mm, 1)],
        )
        entries["plug_" + axis] = _balance(
            label + "合计 · 金属端",
            [opening_term, ("金属端最大" + span, tip, -1)],
            both + [("单侧规则预留", gap, 2)],
        )
        entries["mate_" + axis] = _balance(
            "金属端与插口" + span + "差",
            [("插口" + span, mouth, 1), ("金属端最大" + span, tip, -1)],
            [mouth_tol],
        )
    for prefix, noun, v, costs in (
        (
            "",
            "插口",
            y,
            [("插口高公差", t.get("mouth_height"), 0.5), ("两侧预留", slot.tolerance_mm, 0.5)],
        ),
        ("plug_", "金属端", tip_h, [("单侧规则预留", gap, 1)]),
    ):
        for edge, desc, sign in (("bottom", "下沿", 1), ("top", "上沿", -1)):
            terms = [
                ("底壁厚", housing.wall_thickness_mm, sign),
                ("支柱高", support, sign),
                ("板厚", board.board_thickness_mm, sign),
                ("轴高与顶贴基准", z, sign),
                ("孔下沿", slot.z_bottom_mm, -sign),
                (noun + "高", v, -0.5),
            ]
            deductions = pos_z + costs
            if edge == "top":
                terms.append(("孔高", h, 1))
                deductions.append(("孔高公差", st.get("height"), 1))
            entries[prefix + edge] = _balance(noun + desc, terms, deductions, support=sign)
    return {
        "model": getattr(sheet, side).model,
        "checks": entries,
        "standoff": _vertical_bounds(entries, support),
    }


def independent_margins(sheet, profiles):
    """Bounds only. No new position, approved dimension or clearance is returned."""
    with localcontext() as context:
        # Keep the same precision as the signed travel study even when inputs
        # differ by hundreds of decimal places. Round only in the UI.
        context.prec = 660
        return {side: _one(sheet, side, profile) for side, profile in profiles.items()}


def report_conflicts(limits, add):
    for side, report in limits.items():
        name = "原件" if side == "original" else "候选"
        for key, row in report["checks"].items():
            if row["status"] != "blocked":
                continue
            state = "只扣已知项，剩余至多" if row["missing"] else "按给定值剩余"
            add(
                side + ".limits." + key,
                f"{name} · {row['label']}不足。{state} {row['upper_bound_mm']:g} mm。",
                blocked=True,
            )
        height = report["standoff"]
        lo, hi = height["low_mm"], height["high_mm"]
        if lo is not None and hi is not None and lo > hi:
            add(
                side + ".limits.standoff",
                f"{name} · 支柱高下界 {lo:g} mm 高于上界 {hi:g} mm，竖向约束无交集。",
                blocked=True,
            )
