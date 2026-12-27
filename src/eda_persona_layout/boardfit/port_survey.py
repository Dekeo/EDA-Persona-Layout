"""Read-only comparisons on pinned EasyEDA geometry and footprint receipts.

Library coordinates are mil, even for a footprint with CANVAS display unit mm.
Never interpret a bare PAD list as a list of pins, or a 2D bbox as a mating datum.
"""

from collections import Counter
from itertools import combinations
from math import dist, isfinite

from ..core.revision_meta import digest, sha256
from ..core.units import pcb_mil_to_mm
from ..eda.eprj3_stream import parse_document_blocks


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _number(value):
    return type(value) in (float, int) and isfinite(value)


def pad_signature(pads):
    """Compare every field except the local geometry id, keeping multiplicity."""
    rows = [{k: v for k, v in pad.items() if k != "padId"} for pad in pads]
    return sorted(rows, key=lambda row: (row["padNumber"], digest(row)))


def geometry_class(geometry):
    pads = geometry["pads"]
    _require(pads and len({p["padId"] for p in pads}) == len(pads), "缺少实体焊盘或 ID 重复")
    for p in pads:
        _require(
            p["padId"]
            and isinstance(p["padNumber"], str)
            and p["shape"]
            and p["type"]
            and type(p["plated"]) is bool
            and p["layerIds"]
            and all(type(layer) is int for layer in p["layerIds"])
            and all(_number(p[k]) for k in ("width", "height", "x", "y", "rotation"))
            and min(p["width"], p["height"]) > 0,
            f"{p['padId']} 几何字段无效",
        )
    if any(
        p["layerIds"] != [1] or p.get("holeType") or p.get("slotSize") or p.get("holeDiameter")
        for p in pads
    ):
        return "contains_non_top_or_drilled_pad"
    if all(p["shape"] == "RECT" for p in pads):
        return "top_only_rectangles"
    return "top_only_other_shapes"


def read_footprint(value, geometry):
    """Cross-check source against API. Report features separately from the pads."""
    (block,) = parse_document_blocks(value["source"])
    _require(
        block.doc_type == "FOOTPRINT"
        and block.uuid == geometry["uuid"]
        and value["geometry"] == geometry,
        "封装源流身份或几何与批量回执不同",
    )
    geometry_class(geometry)
    expected = {p["padId"]: p for p in geometry["pads"]}
    offsets = {}
    holes = {}
    special = {}
    for uid, row in block.active("PAD"):
        pad = expected.pop(uid, None)
        definition = row["defaultPad"]
        hole = row["hole"]
        _require(
            pad
            and all(
                row[key] == pad[name]
                for key, name in (
                    ("num", "padNumber"),
                    ("centerX", "x"),
                    ("centerY", "y"),
                    ("padAngle", "rotation"),
                    ("plated", "plated"),
                    ("padType", "type"),
                )
            )
            and type(row["plated"]) is bool
            and type(row["layerId"]) is int
            and all(_number(row[k]) for k in ("centerX", "centerY", "padAngle"))
            and all(_number(definition[k]) for k in ("width", "height"))
            and definition["padType"] == pad["shape"]
            and definition["width"] == pad["width"]
            and definition["height"] == pad["height"],
            f"焊盘 {uid} 源流和几何不一致",
        )
        if hole is not None:
            _require(
                isinstance(hole, dict)
                and all(_number(hole.get(k)) and hole[k] >= 0 for k in ("width", "height"))
                and hole.get("holeType") in ("SLOT", "ROUND"),
                f"焊盘 {uid} 孔型或尺寸无法确认",
            )
        if pad.get("holeType"):
            _require(
                row["layerId"] == 12
                and {1, 2} <= set(pad["layerIds"])
                and hole
                and hole["holeType"] == pad["holeType"]
                and hole["width"] >= hole["height"] > 0
                and (
                    (
                        hole["holeType"] == "SLOT"
                        and pad["slotSize"] == {"length": hole["width"], "width": hole["height"]}
                    )
                    or (
                        hole["holeType"] == "ROUND"
                        and pad["holeDiameter"] == hole["width"] == hole["height"]
                    )
                ),
                f"焊盘 {uid} 钻孔证据不一致",
            )
        else:
            _require(
                [row["layerId"]] == pad["layerIds"]
                and pad.get("slotSize") is None
                and pad.get("holeDiameter") is None
                and (hole is None or hole["width"] == hole["height"] == 0),
                f"焊盘 {uid} 层或钻孔证据不一致",
            )
        offset = [row.get("padOffsetX"), row.get("padOffsetY")]
        _require(
            all(v is None or _number(v) for v in (*offset, row.get("relativeAngle"))),
            f"焊盘 {uid} 孔偏移或相对角度无效",
        )
        if any(offset):
            offsets[uid] = offset
        # THoleDef also permits width = height = 0 for a pad with no hole.
        # Nonzero offsets or a plated flag alone never create a drill.
        holes[uid] = {
            "layer": row["layerId"],
            "definition_mil": hole,
            "drilled": bool(hole and hole["height"] > 0),
            "offset_mil": offset,
            "relative_angle_deg": row.get("relativeAngle"),
            "plated_flag": row["plated"],
        }
        if row.get("specialPad"):
            special[uid] = len(row["specialPad"])
    _require(not expected, "封装源流缺少回执中的焊盘")
    features = []
    outlines = []
    layer_counts = Counter()
    for kind in ("FILL", "POLY", "HOLE", "REGION", "VIA", "POUR", "LINE", "ARC"):
        for uid, body in block.active(kind):
            layer = body.get("layerId")
            layer_counts[f"{kind}/{layer}"] += 1
            if layer == 48:
                outlines.append({"id": uid, "type": kind, "path_mil": body.get("path")})
            if (
                kind not in ("HOLE", "VIA")
                and layer not in (1, 2, 11, 12, 47)
                and layer not in range(15, 47)
            ):
                continue
            features.append(
                {
                    "id": uid,
                    "type": kind,
                    "layer": layer,
                    "path_mil": body.get("path"),
                    "poly_type": body.get("polyType"),
                    "fill_style": body.get("fillStyle"),
                }
            )
    return {
        "uuid": block.uuid,
        "source_sha256": sha256(value["source"].encode("utf-8")),
        "display_unit": [v["unit"] for _, v in block.active("CANVAS")],
        "hole_offsets_mil": offsets,
        "hole_records": holes,
        "special_pad_counts": special,
        "graphic_counts": dict(layer_counts),
        "component_shapes": outlines,
        "features": features,
        "verified_pad_count": len(geometry["pads"]),
    }


def hole_registration(pads, circles):
    """Describe each circle in an orthonormal frame tied to a row of contacts.

    Use the farthest two labelled contacts as a baseline. Computing the normal
    using the cross product also works for vertical and oblique rows.
    """
    _require(len(pads) >= 2 and circles, "缺少焊盘排或独立孔依据")
    _require(len({p["padNumber"] for p in pads}) == len(pads), "基准排脚号不唯一")
    coords = {p["padNumber"]: (p["x"], p["y"]) for p in pads}
    a, b = max(combinations(sorted(coords), 2), key=lambda pair: dist(*(coords[k] for k in pair)))
    x0, y0 = coords[a]
    length = dist(coords[a], coords[b])
    _require(length > 0, "基准排无有效长度")
    tx, ty = (coords[b][0] - x0) / length, (coords[b][1] - y0) / length

    def local(x, y):
        dx, dy = x - x0, y - y0
        return (dx * tx + dy * ty, dy * tx - dx * ty)

    _require(all(abs(local(x, y)[1]) < 1e-8 for x, y in coords.values()), "焊盘不共线")
    result = []
    for uid, (x, y, radius) in circles.items():
        _require(all(_number(v) for v in (x, y, radius)) and radius > 0, "孔位或半径不明")
        along, normal = local(x, y)
        result.append(
            {
                "id": uid,
                "center_mil": [x, y],
                "diameter_mm": pcb_mil_to_mm(2 * radius),
                "along_mm": pcb_mil_to_mm(along),
                "normal_mm": pcb_mil_to_mm(normal),
                "distance_mm": pcb_mil_to_mm(abs(normal)),
            }
        )
    return {"row": [a, b], "holes": sorted(result, key=lambda h: h["along_mm"])}


def compare_pair(old, new):
    """Compare two supplier rows without treating a common UUID as a pass."""
    g1, g2 = (r["geometry"] for r in (old, new))
    pads1, pads2 = (pad_signature(g["pads"]) for g in (g1, g2))
    result = {
        "from": old["code"],
        "to": new["code"],
        "same_uuid": g1["uuid"] == g2["uuid"],
        "same_pad_records": pads1 == pads2,
        "same_body_bbox": g1["bodyBBox"] == g2["bodyBBox"],
        "body_bbox_delta_mm": {
            k: pcb_mil_to_mm(g2["bodyBBox"][k] - g1["bodyBBox"][k])
            for k in ("minX", "minY", "maxX", "maxY")
        },
        "pad_counts": [len(pads1), len(pads2)],
        "mount": [old["mount"], new["mount"]],
        "conflicts": [],
        "missing": sorted(set(old["missing"] + new["missing"])),
        "write_allowed": False,
    }
    conflicts = result["conflicts"]
    if old["mount"] and new["mount"] and old["mount"] != new["mount"]:
        conflicts.append("目录安装方式不一致，须按图纸核对侧插方向")
    if not result["same_pad_records"]:
        conflicts.append("PAD 记录存在差异，不能按完全同焊盘直接替换")
    if result["same_pad_records"] and all(row.get("circles_mil") for row in (old, new)):
        registers = [hole_registration(r["geometry"]["pads"], r["circles_mil"]) for r in (old, new)]
        result["registration"] = registers
        left, right = [reg["holes"] for reg in registers]
        if len(left) != len(right):
            conflicts.append("定位孔数量不同")
        else:
            deltas = []
            for before, after in zip(left, right, strict=True):
                deltas.append(
                    {
                        "ids": [before["id"], after["id"]],
                        "distance_delta_mm": round(
                            after["distance_mm"] - before["distance_mm"], 10
                        ),
                        "residual_mm": round(
                            dist(
                                (before["along_mm"], before["normal_mm"]),
                                (after["along_mm"], after["normal_mm"]),
                            ),
                            10,
                        ),
                        "diameter_delta_mm": round(
                            after["diameter_mm"] - before["diameter_mm"], 10
                        ),
                    }
                )
            result["holes"] = deltas
            if any(d["residual_mm"] or d["diameter_delta_mm"] for d in deltas):
                conflicts.append("焊盘排对齐后定位孔仍不一致，整体平移不能同时对齐")
        if old.get("edge_mil") != new.get("edge_mil"):
            conflicts.append("板边切口不同，禁止改槽")
    for row in (old, new):
        conflicts.extend(f"{row['code']} · {reason}" for reason in row.get("conflicts", []))
    result["status"] = "blocked" if conflicts else "review"
    return result


def pad_inventory(geometry):
    counts = Counter(p["padNumber"] for p in geometry["pads"])
    return {
        "class": geometry_class(geometry),
        "pad_count": len(geometry["pads"]),
        "repeated_numbers": {n: c for n, c in counts.items() if c > 1},
        "pad_signature": digest(pad_signature(geometry["pads"])),
    }
