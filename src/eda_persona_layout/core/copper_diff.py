"""Compare two-layer copper geometry in millimetres, independent of primitive IDs."""

from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from math import isfinite

from .units import pcb_mil_to_mm


def _geometry(route, origin):
    if not isinstance(route, dict) or route.get("unit", "mm") not in ("mm", "mil"):
        raise ValueError("missing route or unsupported unit")
    if not all(isinstance(route.get(k), list) for k in ("tracks", "vias")):
        raise ValueError("missing copper evidence")
    if route.get("incomplete") or not all(isfinite(x) for x in origin):
        raise ValueError("incomplete copper evidence")
    groups = defaultdict(list)

    def mm(value):
        if type(value) not in (float, int) or not isfinite(value):
            raise ValueError("invalid copper dimension")
        return pcb_mil_to_mm(value) if route.get("unit") == "mil" else value

    def xy(point):
        if not isinstance(point, (tuple, list)):
            raise TypeError("invalid copper point")
        x, y = point
        result = mm(x) - origin[0], mm(y) - origin[1]
        if not all(map(isfinite, result)):
            raise ValueError("invalid copper point")
        return result

    for track in route["tracks"]:
        width = mm(track["width"])
        layer = track["layer"]
        a, b = sorted((xy(track["start"]), xy(track["end"])))
        if type(layer) is not int or width <= 0 or layer not in (1, 2) or a == b:
            raise ValueError("invalid track")
        groups[track["net"]].append((layer, width, *a, *b))
    for via in route["vias"]:
        hole, pad = mm(via["drill"]), mm(via["diameter"])
        if not 0 < hole < pad:
            raise ValueError("invalid via")
        groups[via["net"]].append((0, hole, pad, *xy(via["center"])))
    if not route["tracks"] or any(not isinstance(n, str) or not n.strip() for n in groups):
        raise ValueError("unidentified net or no tracks")
    return groups


def _difference(left, right, tol):
    def close(a, b):
        return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))

    def same(a, b):
        if a[0] != b[0]:
            return False
        return close(a, b) or (a[0] and close(a, (*b[:2], *b[4:], *b[2:4])))

    left, right = sorted(left), sorted(right)
    if left == right:
        return [], []
    # Seed exact pairs, then find augmenting paths within a narrow X range.
    # A greedy nearest match fails on duplicates near the rounding boundary.
    # Use an iterative search so a large net never exceeds the recursion limit.
    index, exact = defaultdict(list), defaultdict(list)
    for j, row in enumerate(right):
        index[row[0]].append((row[2] if row[0] else row[3], j))
        exact[row].append(j)
    for bucket in index.values():
        bucket.sort()
    matches, retained = {}, {}
    for i, row in enumerate(left):
        if exact[row]:
            j = exact[row].pop()
            matches[j], retained[i] = i, j

    def assign(first):
        queue = deque([first])
        previous = {}
        while queue:
            i = queue.popleft()
            row = left[i]
            bucket = index[row[0]]
            x = row[2] if row[0] else row[3]
            lo = bisect_left(bucket, (x - tol,))
            hi = bisect_right(bucket, (x + tol, len(right)))
            for k in range(lo, hi):
                j = bucket[k][1]
                if j in previous or not same(row, right[j]):
                    continue
                previous[j] = i
                if j in matches:
                    queue.append(matches[j])
                    continue
                while True:
                    i = previous[j]
                    old = retained.get(i)
                    matches[j], retained[i] = i, j
                    if old is None:
                        return
                    j = old

    for i in range(len(left)):
        if i not in retained:
            assign(i)
    return (
        [r for i, r in enumerate(left) if i not in retained],
        [r for j, r in enumerate(right) if j not in matches],
    )


def _describe(rows):
    return {
        "tracks": [
            {"layer": r[0], "width": r[1], "start": r[2:4], "end": r[4:]} for r in rows if r[0]
        ],
        "vias": [{"drill": r[1], "diameter": r[2], "center": r[3:]} for r in rows if not r[0]],
    }


def compare_copper(before, after, *, origins=((0, 0), (0, 0)), tol_mm=0.00001, expected=((), ())):
    """A missing or partial route cannot establish which networks stayed intact."""
    if not isfinite(tol_mm) or tol_mm < 0:
        raise ValueError("invalid copper tolerance")
    unknown = {"status": "unverified", "changed_nets": None, "preserved_nets": None}
    try:
        a, b = (_geometry(r, o) for r, o in zip((before, after), origins, strict=True))
        for route, required in zip((before, after), expected, strict=True):
            if route.get("unrouted_pairs") or set(required) - {t["net"] for t in route["tracks"]}:
                return unknown
    except (TypeError, ValueError, KeyError, OverflowError, IndexError):
        return unknown
    nets = a.keys() | b.keys()
    changed = {}
    for net in sorted(nets):
        removed, added = _difference(a.get(net, []), b.get(net, []), tol_mm)
        if removed or added:
            changed[net] = {"removed": _describe(removed), "added": _describe(added)}
    for route in (before, after):
        if route.get("connectivity_failed"):
            failed = {f["net"] for f in route.get("continuity_issues", ())}
            for name in failed or {route.get("disconnected_net")}:
                change = changed.get(name)
                # Never classify a second unresolved net as preserved just
                # because the first fault was a same-count geometry edit.
                if not change or any(
                    len(change["removed"][k]) != len(change["added"][k]) for k in ("tracks", "vias")
                ):
                    return unknown
    return {
        "status": "compared",
        "changed_nets": list(changed),
        "changes": changed,
        "preserved_nets": sorted(nets - set(changed)),
        "tolerance_mm": tol_mm,
    }
