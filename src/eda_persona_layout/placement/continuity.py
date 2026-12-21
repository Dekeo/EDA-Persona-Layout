"""Conservative pad-to-pad continuity of two-layer trace centrelines.

Contacts are evaluated in millimetres on each common layer. A copper area
touching by width alone is left for native review. A nonzero fill, mask or
manufacturing process cannot be inferred from a pair of line endpoints.
"""

from math import dist

from ..core.units import oriented_offset
from .copper_clearance import _distance, _separation

EPS = 1e-7


def crosses_pad(a, b, pad, angle):
    """A compressed line can pass through a land with no endpoint on it."""
    if pad.contains(*a, angle) or pad.contains(*b, angle):
        return True

    def local(p):
        x, y = p[0] - pad.center[0], p[1] - pad.center[1]
        return oriented_offset(x, y, -angle, "top") if pad.local_size else (x, y)

    (x, y), (u, v) = local(a), local(b)
    w, h = pad.local_size or (pad.width, pad.height)
    rx, ry = w / 2, h / 2
    if min(rx, ry) <= 0:
        return False
    if pad.shape == "ELLIPSE":
        return _distance((0, 0), (x / rx, y / ry), (u / rx, v / ry)) <= 1 + EPS
    if pad.shape == "OVAL":
        r = min(rx, ry)
        return _separation((x, y), (u, v), (r - rx, r - ry), (rx - r, ry - r)) <= r + EPS
    return _clip(x, y, u, v, rx, ry, EPS) is not None


def _clip(x, y, u, v, rx, ry, tolerance):
    # Clip the parameter interval of the segment against the two slabs.
    low, high = 0.0, 1.0
    for p, q, half in ((x, u, rx), (y, v, ry)):
        half += tolerance
        if abs(q - p) <= EPS:
            if abs(p) > half:
                return None
            continue
        s, t = (-half - p) / (q - p), (half - p) / (q - p)
        low = max(low, min(s, t))
        high = min(high, max(s, t))
        if low > high:
            return None
    return low, high


def retained_contacts(design, pads, tracks, moved, retained):
    """Describe where a moved pad meets a kept trace away from either endpoint."""
    result = []
    origin = design.board.origin

    def relative(p):
        return [round(p[0] - origin.x, 7), round(p[1] - origin.y, 7)]

    for pad in pads:
        if pad.ref not in moved or pad.net not in retained:
            continue
        angle = design.get_component(pad.ref).pcb_rotation if pad.local_size else 0
        for track in tracks:
            if track["net"] != pad.net or track["layer"] not in pad.layers:
                continue
            a, b = track["start"], track["end"]
            if (
                pad.contains(*a, angle)
                or pad.contains(*b, angle)
                or not crosses_pad(a, b, pad, angle)
            ):
                continue
            evidence = {
                "net": pad.net,
                "pad": f"{pad.ref}.{pad.number}",
                "kind": "crossing",
                "ref": pad.ref,
                "pad_xy_mm": relative(pad.center),
                "layer": track["layer"],
                "width_mm": track["width"],
                "start": relative(a),
                "end": relative(b),
                "shape": pad.shape,
            }
            if pad.shape == "RECT":
                (x, y), (u, v) = [
                    oriented_offset(p[0] - pad.center[0], p[1] - pad.center[1], -angle, "top")
                    for p in (a, b)
                ]
                w, h = pad.local_size or (pad.width, pad.height)
                section = _clip(x, y, u, v, w / 2, h / 2, 0)
                if section:
                    lo, hi = section
                    mid = (lo + hi) / 2
                    inset = min(w / 2 - abs(x + (u - x) * mid), h / 2 - abs(y + (v - y) * mid))
                    evidence.update(
                        inside_length_mm=round((hi - lo) * dist(a, b), 7),
                        midpoint_inset_mm=round(inset, 7),
                        edge_review=inset < track["width"] / 2,
                        section=[
                            relative((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
                            for t in section
                        ],
                    )
            result.append(evidence)
    return result


def connected(design, nodes, pads, tracks, vias):
    """Return missing terminals and physically separate copper components.

    Sweep bounding boxes along the less crowded board axis. Each trace, via
    and pad is one conductive object. A via or a plated through hole belongs
    to both layers, so no implicit transition can occur at an ordinary cross.
    """
    wires = [(t["start"], t["end"], t["layer"]) for t in tracks]
    wires.extend((v["center"], v["center"], 3) for v in vias)
    count = len(wires)
    size = count + len(pads)
    roots = list(range(size))
    ranks = [1] * size

    def root(i):
        while i != roots[i]:
            roots[i] = roots[roots[i]]
            i = roots[i]
        return i

    def join(i, j):
        i, j = root(i), root(j)
        if i == j:
            return
        if ranks[i] < ranks[j]:
            i, j = j, i
        roots[j] = i
        ranks[i] += ranks[j]

    boxes = []
    for i, ((x, y), (u, v), layers) in enumerate(wires):
        boxes.append((min(x, u), max(x, u), min(y, v), max(y, v), layers, i))
    pins = {}
    angles = []
    for k, pad in enumerate(pads):
        i = count + k
        x, y = pad.center
        dx, dy = pad.width / 2, pad.height / 2
        boxes.append((x - dx, x + dx, y - dy, y + dy, sum(pad.layers), i))
        angles.append(design.get_component(pad.ref).pcb_rotation if pad.local_size else 0)
        pins[pad.ref, pad.number] = i

    if boxes:

        def density(axis):
            span = max(b[axis + 1] for b in boxes) - min(b[axis] for b in boxes)
            return sum(b[axis + 1] - b[axis] + EPS for b in boxes) / max(span, EPS)

        if density(0) > density(2):
            boxes = [(a, b, x, y, l, i) for x, y, a, b, l, i in boxes]
    active = []
    for lo, hi, bottom, top, mask, i in sorted(boxes):
        active = [r for r in active if r[0] + EPS >= lo]
        for _, low, high, layers, j in active:
            if not mask & layers or low > top + EPS or high + EPS < bottom:
                continue
            left, right = (i, j) if i < j else (j, i)
            if left >= count or root(left) == root(right):
                continue
            a, b, _ = wires[left]
            if right >= count:
                k = right - count
                if crosses_pad(a, b, pads[k], angles[k]):
                    join(left, right)
            else:
                c, d, _ = wires[right]
                if a == c or a == d or b == c or b == d or _separation(a, b, c, d) <= EPS:
                    join(left, right)
        active.append((hi, bottom, top, mask, i))

    groups = {node: root(pins[node]) for node in nodes if node in pins}
    reference = groups.get(nodes[0]) if nodes else None
    missing = {node for node in nodes if node not in groups or groups[node] != reference}
    terminals = set(groups.values())
    unused = [i for i in range(count) if root(i) not in terminals]
    orphans = []
    for i in unused[:4]:
        a, b, layer = wires[i]
        if layer == 3:
            orphans.append({"kind": "via", "center": list(a)})
        else:
            orphans.append({"kind": "track", "layer": layer, "start": list(a), "end": list(b)})
    return missing, len(unused), orphans
