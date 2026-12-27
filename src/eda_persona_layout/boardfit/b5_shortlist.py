"""Explain the first reason against reusing an archived footprint unchanged.

No file access or CAD API. Consume only the verified catalogue and orthogonal
pair registrations. Missing observations never become a positive assertion.
"""

import csv
import io
from collections import Counter
from itertools import combinations

from ..core.revision_meta import digest

STEPS = {
    "blocked": "单件已有冲突",
    "topology": "安装或脚号不同",
    "contacts": "触点不重合",
    "other": "固定脚或记录不同",
    "review": "待补证",
}
WHY = {
    "mount": "安装字段不符",
    "count": "实体焊盘数量不同",
    "pin": "附加脚编号或每号实体数不同",
    "shape": "六触点有位置、边界、类型或角度差异",
    "tab": "六触点重合，固定焊盘仍有差异",
    "record": "配准后重合，原始记录仍有差异",
    "same": "原始 PAD 仅忽略实体 ID 后相同，须查独立证据",
}


def contact_mismatch(p):
    return (
        p["pin"] != p["candidate_pin"]
        or any(
            p[k] is not True for k in ("same_size", "same_material", "same_rotation", "rectangular")
        )
        or p["center_error_mm"] != 0
        or p["edge_error_mm"] != 0
    )


def classify(a, b, pair):
    """First differentiating check. Does not replace the per-part vetoes."""
    if pair["same_mount"] is False:
        return "topology", "mount"
    if a["pad_count"] != b["pad_count"]:
        return "topology", "count"
    if not pair["same_number_multiset"]:
        return "topology", "pin"
    if len(pair["contacts"]) != 6 or any(contact_mismatch(row) for row in pair["contacts"]):
        return "contacts", "shape"
    if not pair["all_rectangles_registered"]:
        return "other", "tab"
    if not pair["raw_equal_except_id"]:
        return "other", "record"
    return "review", "same"


def shortlist(items, registered):
    """Apply the same constraints to every allowed ordering, including reversals."""
    by_code = {r["code"]: r for r in items}
    if len(by_code) != len(items) or any(
        r["write_allowed"] is not False
        or r["status"] != ("blocked" if r["conflicts"] else "review")
        for r in items
    ):
        raise ValueError("目录料号重复或只读状态有变")
    vetoed = sorted(c for c, r in by_code.items() if r["status"] == "blocked")
    bases = sorted(set(by_code) - set(vetoed))
    if any(not by_code[c]["top_only"] for c in bases):
        raise ValueError("未拦截的基准件超出本次配准范围")
    pairs = {(p["from"], p["to"]): p for p in registered}
    if len(pairs) != len(registered) or any(
        p["write_allowed"] is not False or a not in by_code or b not in by_code or a >= b
        for (a, b), p in pairs.items()
    ):
        raise ValueError("目录配准项重复、顺序错误或并非只读")
    groups = {c: {"first": {}, "counts": {"blocked": len(vetoed)}} for c in bases}
    retained = []
    for x, y in combinations(bases, 2):
        a, b = by_code[x], by_code[y]
        pair = pairs.get((x, y))
        same = a["mount"] == b["mount"] if a["mount"] and b["mount"] else None
        if (
            not pair
            or pair["same_mount"] is not same
            or pair["same_uuid"] is not (a["uuid"] == b["uuid"])
            or len(pair["contacts"]) != 6
        ):
            raise ValueError("缺少完整双件配准或料号依据不一致")
        category, reason = classify(a, b, pair)
        if category == "review":
            retained.append([x, y])
        for original, candidate in ((x, y), (y, x)):
            groups[original]["first"][candidate] = [category, reason]
    for code, record in groups.items():
        total = Counter(step for step, _ in record["first"].values())
        record["counts"].update({k: total[k] for k in STEPS if k != "blocked"})
        if sum(record["counts"].values()) != len(items) - 1 or code in record["first"]:
            raise ValueError("逐料号排除数未闭合")
    return {
        "steps": STEPS,
        "reasons": WHY,
        "vetoed": vetoed,
        "bases": groups,
        "pairs": retained,
        "observations": len(bases) * (len(items) - 1),
        "write_allowed": False,
        "method": "每次选一个无单件硬冲突的基准，与目录中其他料号逐一比较。按首次不符归类，保留每款的全部单件冲突和缺证。基准只是选择条件，原板身份待核。",
        "limit": "严格检查能否原样复用旧封装。配准只解释差异，不认可改号、移孔或新开槽。缺安装字段仍须核实。所有结果只读。",
    }


def _safe(v):
    value = str(v)
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def export_cells(items, overview):
    by_code = {r["code"]: r for r in items}
    for code, selection in sorted(overview["bases"].items()):
        origin = by_code[code]
        for target, r in sorted(by_code.items()):
            if code == target:
                continue
            if r["conflicts"]:
                key = "blocked"
                reason = r["conflicts"][0]
            else:
                key, reason_key = selection["first"][target]
                reason = WHY[reason_key]
            yield [
                code,
                origin["model"],
                target,
                r["model"],
                origin["mount"] or "待核",
                r["mount"] or "待核",
                origin["pad_count"],
                r["pad_count"],
                "相同" if origin["uuid"] == r["uuid"] else "不同",
                STEPS[key],
                reason,
                " / ".join(r["conflicts"]),
                " / ".join(sorted(set(origin["missing"] + r["missing"]))),
                "否",
                origin["geometry_sha256"],
                r["geometry_sha256"],
            ]


def shortlist_csv(survey):
    view = shortlist(survey["items"], survey["aligned"])
    if digest(view) != digest(survey["shortlist"]):
        raise ValueError("基准逐项筛选的内容有变")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        [
            "假定基准",
            "基准型号",
            "其余料号",
            "比较型号",
            "基准安装方式",
            "比较安装方式",
            "基准实体数",
            "比较实体数",
            "封装 UUID",
            "首次归类",
            "具体原因",
            "单件冲突",
            "双方缺证并集",
            "可写",
            "基准几何 SHA-256",
            "比较几何 SHA-256",
        ]
    )
    writer.writerows(map(_safe, row) for row in export_cells(survey["items"], view))
    return stream.getvalue().encode("utf-8-sig")
