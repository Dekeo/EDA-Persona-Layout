"""Field-level provenance for the shell used at preview time.

Read the original declarations, before defaults are filled. A derived feature
inherits uncertainty from its inputs. PCB holes are evidence for the board
only, never a claim that the same hole was measured on a physical shell.
"""

from ..eda.saved_pads import Footprints

SIZES = (
    ("board_size_mm", "板框宽 × 高"),
    ("inner_size_mm", "内腔长 × 宽 × 高"),
    ("outer_size_mm", "外形长 × 宽 × 高"),
    ("wall_thickness_mm", "壁厚"),
    ("board_thickness_mm", "PCB 厚度"),
    ("standoff_height_mm", "支柱高度"),
    ("xy_fit_per_side_mm", "单侧装配余量"),
)
EDGE = {"left": "左侧", "right": "右侧", "top": "上侧", "bottom": "下侧"}


def dimensions(draft, *, spec=None, items=None, zones=None):
    spec = spec or draft.spec
    items = draft.items() if items is None else items
    raw = draft.original_fields or {}
    full = "enclosure_name" in raw
    source = "原壳规格" if full else "开孔清单"
    rows = []
    imported = draft.source is not None
    assumed = "原板与装配规则推算" if imported else "示例模板推算"
    pending = imported
    if not imported:
        source = "示例模板"

    # No mutating defaults or re-reading an external file while making a plan.
    def add(target, field, name, value, origin, review=False, *, ref=""):
        rows.append(
            {
                "target": target,
                "field": field,
                "name": name,
                "value": value,
                "source": origin,
                "review": review,
                "ref": ref,
            }
        )

    top_unknown = False
    for key, name in SIZES:
        value = getattr(spec, key)
        if isinstance(value, tuple):
            value = list(value)
        origin, review = assumed, pending
        if key in raw:
            origin, review = ("原壳规格" if full else "用户提供的尺寸"), False
        elif key == "board_size_mm":
            origin, review = ("原 PCB 板框" if imported else "模板板框"), False
        elif key == "outer_size_mm" and "inner_size_mm" in raw:
            origin, review = "内腔加双侧壁厚", "wall_thickness_mm" not in raw
        elif key == "inner_size_mm" and "outer_size_mm" in raw:
            origin, review = "外形减双侧壁厚", "wall_thickness_mm" not in raw
        if key in ("inner_size_mm", "board_thickness_mm", "standoff_height_mm"):
            top_unknown |= review
        add(
            "板框与原壳" if draft.mode == "reuse" else "板框与面板",
            key,
            name,
            value,
            origin,
            review,
        )
    add(
        "装配",
        "available_height_mm",
        "板顶可用高度",
        spec.inner_size_mm[2] - spec.standoff_height_mm - spec.board_thickness_mm,
        "内腔高度减支柱与板厚",
        top_unknown,
    )
    drilled = set()
    if imported:
        try:
            drilled = set(dict(Footprints.read(draft.design).holes))
        except (KeyError, ValueError, TypeError):
            # Preview-only boards still need visible defaults, with warnings.
            pass
    openings = {entry["designator"]: entry for entry in raw.get("openings", [])}
    original = {row.designator: row for row in [*draft.spec.top_windows, *draft.spec.side_cutouts]}

    def opening(row):
        ref = row.designator
        given = {key for key, value in openings.get(ref, {}).items() if value is not None}

        def feature(key, name, value, *, position=False):
            origin, review = assumed, pending
            diameter = key == "hole_diameter_mm" and given.intersection(("width_mm", "height_mm"))
            if full or key in given or diameter or (position and {"x_mm", "y_mm"} <= given):
                origin, review = source, False
            elif key == "hole_diameter_mm" and ref in drilled:
                origin, review = "PCB 钻孔代用", True
            elif position and ref in original and row != original[ref]:
                origin, review = "本次面板定位", False
            elif position and imported:
                origin = "原 PCB 位置推算"
            elif key == "z_bottom_mm":
                origin = "壁厚、支柱、板厚及公差推算"
            add(ref, key, name, value, origin, review, ref=ref)

        if hasattr(row, "edge"):
            feature("edge", "接口朝向", EDGE[row.edge])
            feature("center_along_edge_mm", "沿边中心", row.center_along_edge_mm, position=True)
            feature("z_bottom_mm", "侧孔底边 Z", row.z_bottom_mm)
            feature("tolerance_mm", "开孔总公差", row.tolerance_mm)
        elif hasattr(row, "hole_diameter_mm"):
            feature("center_mm", "安装孔中心 X、Y", [row.x_mm, row.y_mm], position=True)
            feature("hole_diameter_mm", "安装孔直径", row.hole_diameter_mm)
            feature("boss_outer_diameter_mm", "孔柱外径", row.boss_outer_diameter_mm)
            feature("keepout_radius_mm", "规定禁区半径", row.keepout_radius_mm)
            effective = items[ref]["keepout_radius_mm"]
            known = full or "keepout_radius_mm" in given and "boss_outer_diameter_mm" in given
            add(
                ref,
                "effective_radius_mm",
                "实际采用半径",
                effective,
                "取原板、禁区与孔柱半径最大值",
                pending and not known,
                ref=ref,
            )
            return
        else:
            feature("center_mm", "顶窗中心 X、Y", [row.center_x_mm, row.center_y_mm], position=True)
        feature("width_mm", "开孔宽度", row.width_mm)
        feature("height_mm", "开孔高度", row.height_mm)

    for row in [*spec.side_cutouts, *spec.top_windows, *spec.mounting_bosses]:
        opening(row)
    supplied = raw.get("height_keepout_zones", [])
    for i, zone in enumerate(draft.zones if zones is None else zones):
        box = zone.bbox
        origin = "原板或已接受版本"
        if i >= len(draft.zones):
            origin = "本次新增要求"
        elif any(
            z["bbox"] == box.model_dump() and z["max_height_mm"] == zone.max_height_mm
            for z in supplied
        ):
            origin = "原壳限高清单"
        add(
            zone.name,
            "height_zone",
            "左下 X、Y / 右上 X、Y / 限高",
            [box.min_x, box.min_y, box.max_x, box.max_y, zone.max_height_mm],
            origin,
        )
    return rows
