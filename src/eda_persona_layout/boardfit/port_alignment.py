"""Rigid registration diagnostics for top-side USB-C power footprint receipts.

Coordinate-only screening is deliberately independent from the replacement gate.
No match here constitutes an electrical, mechanical or manufacturing approval.
"""

from collections import Counter, defaultdict
from itertools import combinations, permutations
from math import dist, fsum, isfinite

from ..core.units import pcb_mil_to_mm
from .port_survey import geometry_class, pad_signature

SIGNALS = ("A12", "A9", "A5", "B5", "B9", "B12")
# Round reported sub-nanometre arithmetic noise only. No design tolerance
# or allowance for an unknown locating hole or terminal is inferred.
DIGITS = 10


def _xy(p):
    return (pcb_mil_to_mm(p["x"]), pcb_mil_to_mm(p["y"]))


def _rotate(x, y, quarter):
    return ((x, y), (-y, x), (-x, -y), (y, -x))[quarter]


def _centroid(points):
    return tuple(fsum(axis) / len(axis) for axis in zip(*points, strict=True))


def _partition(geometry):
    if not geometry_class(geometry).startswith("top_only"):
        raise ValueError("配准只处理顶层无焊盘钻孔的几何回执")
    labels = {}
    extra = []
    for p in geometry["pads"]:
        n = p["padNumber"]
        if n not in SIGNALS:
            extra.append(p)
        elif n in labels:
            raise ValueError("六个基准脚号必须唯一")
        else:
            labels[n] = p
    if labels.keys() != set(SIGNALS) or len(extra) not in (0, 2, 4):
        raise ValueError("配准需六个同名基准焊盘和零、二或四个其他焊盘")
    return [labels[n] for n in SIGNALS], sorted(extra, key=lambda r: r["padId"])


def _fit(before, after, q):
    a = [_xy(p) for p in before]
    b = [_rotate(*_xy(p), q) for p in after]
    dx, dy = (x - y for x, y in zip(_centroid(a), _centroid(b), strict=True))
    errors = [dist((x + dx, y + dy), p) for p, (x, y) in zip(a, b, strict=True)]
    return fsum(e * e for e in errors), q, dx, dy


def _bounds(pad, q, dx, dy):
    # Use the bounding rectangle as reported. A polygon's box is only a
    # diagnostic and can never produce a full rectangular match.
    box = pad["bbox"]
    values = [box[k] for k in ("minX", "minY", "maxX", "maxY")]
    if not all(type(v) in (int, float) and isfinite(v) for v in values):
        raise ValueError("回执缺少有效焊盘边界")
    x1, y1, x2, y2 = (pcb_mil_to_mm(v) for v in values)
    corners = (_rotate(x1, y1, q), _rotate(x2, y2, q))
    xx, yy = zip(*corners, strict=True)
    return (min(xx) + dx, min(yy) + dy, max(xx) + dx, max(yy) + dy)


def _row(a, b, q, dx, dy):
    x, y = _rotate(*_xy(b), q)
    px, py = _xy(a)
    delta = (x + dx - px, y + dy - py)
    edges = [abs(i - j) for i, j in zip(_bounds(a, 0, 0, 0), _bounds(b, q, dx, dy), strict=True)]
    # Raw angles follow the embedded footprint. Compare orientation in
    # counter-clockwise domain coordinates, including 180-degree differences.
    a_angle = (360 - a["rotation"]) % 360
    b_angle = (360 - b["rotation"] + q * 90) % 360
    return {
        "before_id": a["padId"],
        "after_id": b["padId"],
        "pin": a["padNumber"],
        "candidate_pin": b["padNumber"],
        "delta_mm": [round(v, DIGITS) for v in delta],
        "center_error_mm": round(dist((0, 0), delta), DIGITS),
        "edge_error_mm": round(max(edges), DIGITS),
        "same_size": all(a[k] == b[k] for k in ("width", "height")),
        "same_rotation": a_angle == b_angle,
        "same_material": all(a[k] == b[k] for k in ("plated", "type", "shape", "layerIds")),
        "rectangular": a["shape"] == b["shape"] == "RECT",
    }


def _match_extra(a, b, q, dx, dy):
    if len(a) != len(b):
        return None, None
    if not a:
        return [], []
    # Keep two separate hypotheses. The second ignores numbering to reveal
    # mirrored or reordered hold-downs. It cannot change pin correspondence.
    cost = [[_row(x, y, q, dx, dy) for y in b] for x in a]

    def score(rows):
        return (
            sum(p["pin"] != p["candidate_pin"] for p in rows),
            max(p["center_error_mm"] for p in rows),
            max(p["edge_error_mm"] for p in rows),
            sum(not p["same_rotation"] or not p["same_material"] for p in rows),
        )

    def spatial(rows):
        labels, center, edge, material = score(rows)
        return center, edge, fsum(p["center_error_mm"] ** 2 for p in rows), material, labels

    options = [[cost[i][j] for i, j in enumerate(order)] for order in permutations(range(len(b)))]
    return min(options, key=score), min(options, key=spatial)


def register(old, new):
    """Transform the candidate toward the reference. Never reflect the board."""
    a, extra_a = _partition(old)
    b, extra_b = _partition(new)
    _, q, dx, dy = min(_fit(a, b, q) for q in range(4))
    terminals = [_row(x, y, q, dx, dy) for x, y in zip(a, b, strict=True)]
    other, spatial = _match_extra(extra_a, extra_b, q, dx, dy)
    compared = terminals + (other or [])
    center = max(p["center_error_mm"] for p in terminals)
    exact = pad_signature(old["pads"]) == pad_signature(new["pads"])
    aligned = other is not None and all(
        p["rectangular"]
        and p["same_material"]
        and p["same_size"]
        and p["same_rotation"]
        and p["pin"] == p["candidate_pin"]
        and not p["center_error_mm"]
        and not p["edge_error_mm"]
        for p in compared
    )
    return {
        "raw_equal_except_id": exact,
        "quarter_turn_deg": q * 90,
        "translation_mm": [round(dx, DIGITS), round(dy, DIGITS)],
        "contact_center_max_mm": center,
        "contact_edge_max_mm": max(p["edge_error_mm"] for p in terminals),
        "extra_counts": [len(extra_a), len(extra_b)],
        "extra_center_max_mm": max((p["center_error_mm"] for p in other), default=None)
        if other
        else None,
        "same_number_multiset": Counter(p["padNumber"] for p in extra_a)
        == Counter(p["padNumber"] for p in extra_b),
        "spatial_center_max_mm": max((p["center_error_mm"] for p in spatial), default=None)
        if spatial
        else None,
        "spatial_mismatched_labels": sum(p["pin"] != p["candidate_pin"] for p in spatial)
        if spatial
        else None,
        "different_assignment": other != spatial,
        "all_rectangles_registered": aligned,
        "contacts": terminals,
        "other": other,
        "spatial_other": spatial if other != spatial else None,
        "write_allowed": False,
    }


def survey_alignment(rows):
    top = []
    groups = defaultdict(list)
    for row in rows:
        groups[row["uuid"]].append(row)
        if row["class"].startswith("top_only"):
            top.append(row)
    shared = []
    for uid, members in groups.items():
        if len(members) < 2:
            continue
        mounting = sorted({r["mount"] for r in members if r["mount"]})
        shared.append(
            {
                "uuid": uid,
                "codes": [
                    {"code": r["code"], "model": r["model"], "mount": r["mount"]} for r in members
                ],
                "mount_conflict": len(mounting) > 1,
                "unspecified": sum(not r["mount"] for r in members),
                "write_allowed": False,
            }
        )
    results = []
    for old, new in combinations(sorted(top, key=lambda r: r["code"]), 2):
        check = register(old["geometry"], new["geometry"])
        worst = max(check["contacts"], key=lambda v: (v["center_error_mm"], v["edge_error_mm"]))
        results.append(
            {
                "from": old["code"],
                "to": new["code"],
                "same_uuid": old["uuid"] == new["uuid"],
                "same_mount": old["mount"] == new["mount"]
                if old["mount"] and new["mount"]
                else None,
                "worst_contact": worst,
                **check,
            }
        )
    summary = {
        "materials": len(top),
        "pairs": len(results),
        "shared_uuid_groups": len(shared),
        "shared_uuid_mount_disagreements": sum(r["mount_conflict"] for r in shared),
        "exact_raw_pairs": sum(r["raw_equal_except_id"] for r in results),
        "registered_centers": sum(not r["contact_center_max_mm"] for r in results),
        "registered_rectangles": sum(r["all_rectangles_registered"] for r in results),
        "different_assignments": sum(r["different_assignment"] for r in results),
        "label_or_position": (
            "附加焊盘等数时分别按脚号优先、位置优先枚举配对。"
            "位置优先只用于发现编号与几何的分歧，不允许改号或更换网络。"
            "数量不同不做部分指派。无附加焊盘时最大偏差不适用。"
        ),
        "additional_after_registration": [
            [r["from"], r["to"]]
            for r in results
            if r["all_rectangles_registered"] and not r["raw_equal_except_id"]
        ],
        "criteria": "从候选朝原件做四种正交旋转，按六个同名焊盘质心求平移，取中心残差平方和最小者。不镜像。相同脚号保留每枚实体，固定焊盘最多枚举 4! 种配对。",
        "limits": "先查原始记录完全一致性，再区分原点与旋转差异。多边形仅比较外界框。中心重合不证明共用网络、插接面、孔槽或装配可用，输出永不可写。",
    }
    return {"summary": summary, "pairs": results, "shared": shared}
