"""Pose-independent necessary condition for reusing a footprint as-is.

Rigid motion preserves every distance. If each matched centre is displaced by
at most e, each matched *distance* can change by at most 2e. Group spans by the
unordered pair of printed terminal labels. For any two lists that can be
matched within 2e, the kth smallest lengths must also be within 2e (count how
many values can lie below either threshold). This handles repeated numbers
without assuming that sorted spans name the same pair of physical entities.

This is only an exclusion test. It cannot detect chirality, polarity, pad
shape, actual pin function, tolerances or a missing feature.
"""

import csv
import io
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations
from math import isfinite, isqrt, sqrt
from typing import NamedTuple

from ..core.revision_meta import digest
from ..core.units import PCB_MIL_MM
from .port_alignment import SIGNALS

# Convert exact decimal receipt values (mil) to mm before taking differences.
_MIL = Fraction(str(PCB_MIL_MM))
_SCALE = 10**12  # integer interval endpoints, not an engineering tolerance
_PRINT = 10**10


class _Span(NamedTuple):
    squared: Fraction
    ids: tuple[str, str]
    low: int
    high: int


class _Geometry(NamedTuple):
    counts: Counter
    groups: dict[tuple[str, str], list[_Span]]


def _xy(p):
    values = (p.get("x"), p.get("y"))
    if any(type(t) not in (int, float) or not isfinite(t) for t in values):
        raise ValueError("跨距缺少有效坐标")
    return tuple(Fraction(str(t)) * _MIL for t in values)


def distances(pads):
    """Measured spans from raw local centres. No assignment or pose as input."""
    if (
        len(pads) not in (6, 8, 10)
        or any(
            not isinstance(p.get(k), str) or not p[k].strip() for k in ("id", "pin") for p in pads
        )
        or len({p["id"] for p in pads}) != len(pads)
    ):
        raise ValueError("跨距需要完整、独立的实体焊盘")
    counts = Counter(p["pin"] for p in pads)
    if any(counts[s] != 1 for s in SIGNALS):
        raise ValueError("缺少六个唯一触点")
    records = sorted((p["pin"], p["id"], _xy(p)) for p in pads)
    groups = defaultdict(list)
    for (first, lid, (x, y)), (second, rid, (u, v)) in combinations(records, 2):
        length2 = (x - u) ** 2 + (y - v) ** 2
        # Enclose sqrt on both sides, so even a rounded endpoint cannot
        # increase the lower bound advertised to the reviewer.
        scaled = length2 * _SCALE**2
        low = isqrt(scaled.numerator // scaled.denominator)
        high = low + int(low**2 != scaled)
        groups[first, second].append(_Span(length2, (lid, rid), low, high))
    return _Geometry(counts, {k: sorted(values) for k, values in groups.items()})


def witness(left, right):
    """Keep a pair of spans certifying the strongest detected lower bound."""
    full = left.counts == right.counts
    n = sum(left.counts.values()) if full else len(SIGNALS)
    spans = 0
    best = None
    for names in sorted(left.groups):
        if not full and not set(names).issubset(SIGNALS):
            continue
        aa, bb = left.groups[names], right.groups[names]
        for rank, (a, b) in enumerate(zip(aa, bb, strict=True), 1):
            spans += 1
            # Use the lower endpoint of the longer span minus the upper
            # endpoint of the shorter. Keep exact inequality even at zero.
            gap = max(a.low - b.high, b.low - a.high, 0)
            distinct = a.squared != b.squared
            if best is not None and (gap, distinct) <= best:
                continue
            best = gap, distinct
            l, r = sqrt(a.squared), sqrt(b.squared)
            result = {
                "coverage": "whole" if full else "contacts",
                "entities": n,
                "pins": list(names),
                "rank": rank,
                "group_size": len(aa),
                "before": list(a.ids),
                "after": list(b.ids),
                "before_mm": round(l, 10),
                "after_mm": round(r, 10),
                "gap_mm": round(abs(l - r), 10),
                "lower_mm": (gap * _PRINT // (2 * _SCALE)) / _PRINT,
                "different": distinct,
                "write_allowed": False,
            }
    if best is None or spans != n * (n - 1) // 2:
        raise ValueError("缺少跨距依据")
    return {"spans": spans, **result}


def span_packet(items, aligned):
    top = {i["code"]: distances(i["pads"]) for i in items if i["top_only"]}
    expected = set(combinations(sorted(top), 2))
    rows = {}
    if len(top) != sum(bool(i["top_only"]) for i in items):
        raise ValueError("跨距基准料号重复")
    for p in aligned:
        a, b = p["from"], p["to"]
        if (
            (a, b) not in expected
            or p["write_allowed"] is not False
            or p["same_number_multiset"] is not (top[a].counts == top[b].counts)
        ):
            raise ValueError("跨距与只读配准对象不符")
        expected.remove((a, b))
        rows[a + "/" + b] = witness(top[a], top[b])
    if expected:
        raise ValueError("跨距配对不完整")
    return {
        "pairs": rows,
        "summary": {
            "count": len(rows),
            "spans": sum(r["spans"] for r in rows.values()),
            "whole": sum(r["coverage"] == "whole" for r in rows.values()),
            "nonzero": sum(r["lower_mm"] > 0 for r in rows.values()),
            "different": sum(r["different"] for r in rows.values()),
        },
        "method": "平移或旋转不改变两点距离。若每个对应中心最多偏 e，两点的间距差最多为 2e。间距差的一半给出至少一处中心偏移的下界。取所有可核对脚号组合中最强的一项，数值向下截断。",
        "repeated": "同号有多枚时，把同一对脚号的所有跨距分别按长度排序，再比较相同序位。若存在逐一相差不超过 2e 的配对，排序后各项也必满足。显示的实体用于追溯各侧读数，不推定它们应直接配对。",
        "limit": "仅对保持脚号、原样复用的几何条件有效。下界非零只能排除精确重合，未应用制造或装配公差。零下界不能证明适配，也不能识别镜像、接网或孔槽。",
        "write_allowed": False,
    }


def _csv(v):
    value = str(v)
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def span_csv(survey):
    packet = span_packet(survey["items"], survey["aligned"])
    if digest(packet) != digest(survey["spans"]):
        raise ValueError("跨距与原始中心位置不符")
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(
        [
            "基准料号",
            "比较料号",
            "范围",
            "比较实体数",
            "跨距数",
            "脚号1",
            "脚号2",
            "同组长度序位",
            "组内总数",
            "基准实体1",
            "基准实体2",
            "比较实体1",
            "比较实体2",
            "基准间距 mm",
            "比较间距 mm",
            "绝对间距差 mm",
            "最大中心偏移下界 mm",
            "存在间距差",
            "可写",
        ]
    )
    for key, r in sorted(packet["pairs"].items()):
        writer.writerow(
            map(
                _csv,
                [
                    *key.split("/"),
                    "全部实体" if r["coverage"] == "whole" else "仅同名触点",
                    r["entities"],
                    r["spans"],
                    *r["pins"],
                    r["rank"],
                    r["group_size"],
                    *r["before"],
                    *r["after"],
                    r["before_mm"],
                    r["after_mm"],
                    r["gap_mm"],
                    r["lower_mm"],
                    "是" if r["different"] else "否",
                    "否",
                ],
            )
        )
    return out.getvalue().encode("utf-8-sig")
