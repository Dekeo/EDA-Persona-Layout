"""Test the old copper against the saved, fixed new placement.

A failed net on unchanged tracks or an old trace too close to a new pad
is an individual lower bound on the set of changed nets. Only for these
fixed poses, the same netlist and this offline geometry/continuity model.
"""

from itertools import combinations
from math import hypot

from ..eda.saved_pads import Footprints
from ..placement.autorouter import DisconnectedNet, verify_copper_paths
from ..placement.copper_clearance import nearby_copper
from .b5_overlap import strip_overlap


def _inset(pad, track):
    """Maximum signed inset from a centreline segment to all four pad edges.

    In board axes the lower envelope of the four affine distances is
    piecewise linear. Its maximum is at an endpoint or a pair intersection.
    A negative result is a rectangular offset, not a Euclidean clearance.
    """
    a, b = sorted((track["start"], track["end"]))
    x, y = a[0] - pad.center[0], a[1] - pad.center[1]
    dx, dy = b[0] - a[0], b[1] - a[1]
    w, h = pad.width / 2, pad.height / 2
    sides = ((w + x, dx), (w - x, -dx), (h + y, dy), (h - y, -dy))
    params = [0, 0.5, 1]
    for (p, k), (q, m) in combinations(sides, 2):
        if k != m and 0 < (t := (q - p) / (k - m)) < 1:
            params.append(t)
    depth, _, t = max(
        (round(min(c + s * t for c, s in sides), 10), -abs(t - 0.5), t) for t in params
    )
    return depth + 0.0, (a[0] + dx * t, a[1] + dy * t)


def _contact(pad, tracks, xy):
    witnesses = []
    for row in tracks:
        if row["net"] != pad.net or row["layer"] not in pad.layers:
            continue
        inset, point = _inset(pad, row)
        witnesses.append((inset, row, point))
    if not witnesses:
        return {"state": "no_trace", "review": True, "inset_mm": None, "strip": None}
    inset, row, point = max(witnesses, key=lambda w: (w[0], -w[1]["width"], w[2]))
    radius = row["width"] / 2
    state = (
        "inside"
        if inset >= radius
        else ("near" if inset > 0 else "edge" if inset == 0 else "outside")
    )
    return {
        "state": state,
        "review": state != "inside",
        "inset_mm": inset,
        "point_mm": xy(point),
        "start_mm": xy(row["start"]),
        "end_mm": xy(row["end"]),
        "layer": row["layer"],
        "width_mm": row["width"],
        "strip": strip_overlap(
            xy(pad.center), (pad.width, pad.height), xy(row["start"]), xy(row["end"]), row["width"]
        ),
    }


def trace_contacts(design, pads, old, new, ref, changed):
    """A separate read-only diagnostic. It does not replace continuity or DRC."""
    origin = design.board.origin

    def xy(p):
        return [round(p[0] - origin.x, 8), round(p[1] - origin.y, 8)]

    rows = []
    for pad in pads:
        if pad.ref != ref:
            continue
        if pad.shape != "RECT" or pad.local_size or not pad.net:
            raise ValueError(f"{ref}.{pad.number} 无法按正交矩形核查走线接触")
        rows.append(
            {
                "pad": f"{ref}.{pad.number}",
                "net": pad.net,
                "retained": pad.net not in changed,
                "center_mm": xy(pad.center),
                "size_mm": [pad.width, pad.height],
                "prior": _contact(pad, old["tracks"], xy),
                "current": _contact(pad, new["tracks"], xy),
            }
        )
    return sorted(rows, key=lambda r: r["pad"])


def copper_witnesses(actual, old, new, ref, changed):
    """Use two readbacks, never the router's requested/released lists or cost."""
    pads = Footprints.read(actual)(actual)
    failures = []
    try:
        verify_copper_paths(actual, pads, old)
    except DisconnectedNet as exc:
        failures = exc.failures
    limit = actual.dfm.min_trace_spacing_mm
    prior = nearby_copper(actual, pads, old, moved={ref}, reach=limit, by_pad=True)
    # Report the new nearest same-layer trace of the *same* net for each
    # previously obstructed pad. The nearest feature may itself have changed.
    extent = hypot(actual.board.width_mm, actual.board.height_mm) + 1
    observed = {
        (item["pad"], item["net"]): item
        for item in nearby_copper(actual, pads, new, moved={ref}, reach=extent, by_pad=True)
    }
    needs = sorted({v["net"] for v in failures + prior})
    required = []
    for name in needs:
        hits = [
            {"prior": row, "current": observed.get((row["pad"], name))}
            for row in prior
            if row["net"] == name
        ]
        required.append(
            {
                "net": name,
                "endpoints": sorted(
                    f"{part}.{pin}"
                    for net in actual.nets
                    if net.net_name == name
                    for part, pin in net.nodes
                ),
                "connectivity": next((n for n in failures if n["net"] == name), None),
                "spacing": hits,
                "changed": name in changed,
            }
        )
    return {
        "ref": ref,
        "contacts": trace_contacts(actual, pads, old, new, ref, changed),
        "contact_method": (
            "在每枚矩形焊盘的同层同网线段上找中心线最深入点，取到四边最小有符号距离的最大值。"
            "正值在内、0 贴边、负值在外。小于半线宽需人工复核。"
            "另算所选线段两端之间等宽矩形与焊盘的相交面积，排除端帽、其他线段和过孔。"
            "此平面投影不能当作实际铜接触面积、焊接可靠性或连通证明。负内缩不能当作异网净距。"
        ),
        "limit_mm": limit,
        "required": required,
        "required_nets": needs,
        "additional_nets": sorted(set(changed) - set(needs)),
        "unresolved": sorted(set(needs) - set(changed)),
        "equals_lower_bound": set(needs) == set(changed),
        "scope": (
            "按保存后的器件位置、网络和焊盘不变，把原板铜线放回，逐网查中心线连通和异网间距。"
            "仅对该几何及离线判据说明必须改变的网络数，不证明全局最优、最短走线或原生 DRC。"
        ),
    }


def contact_review(proof):
    """Report positive shallow contact separately from zero or missing inset."""
    return [
        {
            "pad": row["pad"],
            "net": row["net"],
            "retained": row["retained"],
            "inset_mm": row["current"]["inset_mm"],
            "width_mm": row["current"].get("width_mm"),
            "state": row["current"]["state"],
        }
        for row in proof["contacts"]
        if row["current"]["review"]
    ]


def pending_evidence(proof):
    missing = []
    for contact in contact_review(proof):
        if contact["state"] != "near":
            missing.append(
                f"{contact['pad']}（{contact['net']}）未能核到走线中心线进入焊盘内部，"
                "仅贴边或无可量测线段，需复核实际铜连接。"
            )
    if proof["additional_nets"]:
        missing.append("不能独立证明还必须改动 " + "、".join(proof["additional_nets"]))
    if proof["unresolved"]:
        missing.append("旧铜线冲突未解决 · " + "、".join(proof["unresolved"]))
    return missing


def frozen_copper(base, trial, ref, protected):
    """Explain refusal using the untouched old copper at both placements.

    Only called for an already rejected top-side synthetic case. Do not
    reroute here and never assume a different candidate would be blocked.
    """
    from ..eda.eprj3 import Eprj3IO

    old = Eprj3IO.read_copper(base)
    footprint = Footprints.read(base)
    original = footprint(base)
    pads = footprint(trial)
    limit = trial.dfm.min_trace_spacing_mm
    hits = [
        row
        for row in nearby_copper(trial, pads, old, moved={ref}, reach=limit, by_pad=True)
        if row["net"] in protected
    ]
    broken = {}
    try:
        verify_copper_paths(trial, pads, old)
    except DisconnectedNet as exc:
        broken = {r["net"]: r for r in exc.failures if r["net"] in protected}
    nets = set(broken) | {item["net"] for item in hits}
    if not nets:
        return None
    # A comparison on the same frozen file. Nearest features may differ, but
    # the protected net, pad and metal are the same before and after.
    scope = {
        (item["pad"], item["net"]): item
        for item in nearby_copper(
            base,
            original,
            old,
            moved={ref},
            reach=hypot(base.board.width_mm, base.board.height_mm) + 1,
            by_pad=True,
        )
    }
    copper = {k: [x for x in old[k] if x["net"] in nets] for k in ("tracks", "vias")}

    def rectangles(items):
        return {
            ref: [
                {
                    "number": p.number,
                    "net": p.net,
                    "x": p.center[0],
                    "y": p.center[1],
                    "w": p.width,
                    "h": p.height,
                    "rotation": 0,
                }
                for p in items
                if p.ref == ref and p.shape == "RECT" and not p.local_size
            ]
        }

    distances = []
    for item in hits:
        prior = scope.get((item["pad"], item["net"]))
        if prior is None:
            raise ValueError(f"{item['pad']} 的原铜线无法定位，请另查原板")
        distances.append(
            {
                "prior": prior,
                "current": item,
                "shortfall_mm": round(limit - item["gap_mm"], 6),
            }
        )
    return {
        "limit_mm": limit,
        "nets": sorted(nets),
        "disconnected": broken,
        "gaps": distances,
        "before": {"pads": rectangles(original)},
        "after": {"pads": rectangles(pads)},
        "copper": copper,
        "scope": "固定原板铜线，只比较原位置与试摆位置。取同一网络与同一异网焊盘的最近处。未保存、未重布，负值表示重叠。",
    }


def describe_frozen(proof):
    source = "原板铜线及焊盘 · 未重布"
    for index, pair in enumerate(proof["gaps"]):
        row = pair["current"]
        name = row["net"]
        label = (
            f"保护网络 {name} 与 {row['pad']} 净距 {row['gap_mm']:.3f} mm，"
            f"低于 {proof['limit_mm']:.3f} mm，差 {pair['shortfall_mm']:.3f} mm"
        )
        if name in proof["disconnected"]:
            label += "，且原线失连"
        yield {"message": label, "source": source, "page": None, "obstacle": index}
    named = {r["current"]["net"] for r in proof["gaps"]}
    for name in sorted(proof["disconnected"].keys() - named):
        yield {"message": f"保护网络 {name} 按原铜线检查时失连", "source": source, "page": None}
