"""Deterministic two-layer rectilinear router. All geometry is in millimetres."""

from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from heapq import heappop, heappush
from itertools import pairwise
from math import ceil, dist, floor, inf

from ..core.copper_diff import compare_copper
from ..core.units import oriented_offset, rotated_size
from .continuity import connected
from .copper_clearance import displaced_vias, nearby_copper, require_clearance
from .copper_grid import Obstacle, RoutingMasks, drill_exclusion
from .wire_sizes import WireSizes

XY = tuple[float, float]
Cell = tuple[int, int, int]


@dataclass(frozen=True)
class Pad:
    ref: str
    number: str
    net: str | None
    center: XY
    width: float
    height: float
    layers: tuple[int, ...]
    # Width and height bound copper in board axes. Keep the original rectangle for
    # rendering and for the inscribed terminal radius of oblique pads.
    local_size: XY | None = None
    # Physical bore, distinct from its plated annulus or NPTH clearance.
    drill_diameter: float | None = None
    shape: str = "RECT"

    @classmethod
    def from_footprint(
        cls, ref, number, net, center, w, h, layers, rotation, *, shape="RECT", drill_diameter=None
    ):
        return cls(
            ref,
            number,
            net,
            center,
            *rotated_size(w, h, rotation),
            layers,
            (w, h) if rotation % 90 else None,
            drill_diameter=drill_diameter,
            shape=shape,
        )

    def contains(self, px, py, angle):
        """A rectangular bounding corner of a round land is not a terminal."""
        dx, dy = px - self.center[0], py - self.center[1]
        if self.local_size:
            dx, dy = oriented_offset(dx, dy, -angle, "top")
        w, h = self.local_size or (self.width, self.height)
        if self.shape == "ELLIPSE":
            if min(w, h) <= 0:
                return False
            return (2 * dx / w) ** 2 + (2 * dy / h) ** 2 <= 1 + 1e-7
        if self.shape == "OVAL":
            radius = min(w, h) / 2
            return (
                max(0, abs(dx) - w / 2 + radius) ** 2 + max(0, abs(dy) - h / 2 + radius) ** 2
                <= (radius + 1e-7) ** 2
            )
        return abs(dx) <= w / 2 + 1e-7 and abs(dy) <= h / 2 + 1e-7


@dataclass(frozen=True)
class TrackSegment:
    net: str
    layer: int
    start: XY
    end: XY
    width: float


@dataclass(frozen=True)
class ViaSpec:
    net: str
    center: XY
    drill: float
    diameter: float


@dataclass
class RoutingResult:
    tracks: list[TrackSegment] = field(default_factory=list)
    vias: list[ViaSpec] = field(default_factory=list)
    routed_nets: list[str] = field(default_factory=list)
    unrouted_pairs: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def total_track_length_mm(self):
        return sum(dist(t.start, t.end) for t in self.tracks)

    @property
    def via_count(self):
        return len(self.vias)


class DisconnectedNet(ValueError):
    """Retain each unresolved network independently of a routing summary."""

    def __init__(self, failures):
        self.failures = failures
        self.net = failures[0]["net"]
        messages = []
        for fault in failures:
            text = f"PCB {fault['net']}"
            if fault["missing"]:
                text += " 缺少连续铜连接 " + ", ".join(fault["missing"])
            if fault["orphan_count"]:
                text += f" 有 {fault['orphan_count']} 段铜线或过孔未接入焊盘"
            messages.append(text)
        super().__init__(" / ".join(messages))


def verify_copper_paths(design, pads, routing, *, only=None):
    """Verify centreline junctions, plated layers and pad reachability."""
    by_net = defaultdict(list)
    tracks = defaultdict(list)
    vias = defaultdict(list)
    assigned = {}
    for pad in pads:
        key = pad.ref, pad.number
        if (
            key in assigned
            and (assigned[key] or pad.net)
            and (only is None or assigned[key] in only or pad.net in only)
        ):
            raise ValueError(f"{pad.ref}.{pad.number} 实体焊盘编号重复，无法核对连通")
        assigned[key] = pad.net
        if pad.net:
            by_net[pad.net].append(pad)
    for t in routing["tracks"]:
        tracks[t["net"]].append(t)
    for v in routing["vias"]:
        vias[v["net"]].append(v)
    failures = []
    for net in design.nets:
        name = net.net_name
        if only is not None and name not in only:
            continue
        # A logical terminal can feed more than one physical land. Check
        # reachability of every contact, without changing the logical graph.
        contacts = {(pad.ref, pad.number) for pad in by_net[name]}
        nodes = [*net.nodes, *sorted(contacts.difference(net.nodes))]
        if len(nodes) < 2 and not (tracks[name] or vias[name]):
            continue
        missing, count, examples = connected(design, nodes, by_net[name], tracks[name], vias[name])
        if missing or count:
            failures.append(
                {
                    "net": name,
                    "missing": [f"{ref}.{pin}" for ref, pin in sorted(missing)],
                    "orphan_count": count,
                    "orphan_examples_mm": examples,
                }
            )
    if failures:
        raise DisconnectedNet(failures)


def _isolated_goal(start, goal, allowed, via_allowed, steps):
    """Prove a terminal is sealed off before flooding a large open board.

    Trace steps and through-via permissions are symmetric. If the small reverse
    flood is inconclusive, leave both the A* search and its tie breaks intact.
    """
    seen = {goal}
    pending = [goal]
    while pending:
        x, y, layer = pending.pop()
        for dx, dy, side, _ in steps[layer][0, 0]:
            cell = (x + dx, y + dy, side)
            if cell in seen or not allowed(cell):
                continue
            if side != layer and not via_allowed(x, y):
                continue
            if cell == start or len(seen) >= 512:
                return False
            seen.add(cell)
            pending.append(cell)
    return True


@lru_cache(maxsize=16)
def _steps_by_heading(layer, horizontal, vertical, via_cost):
    """Preserve the original tie order, charging 0.04 only for a bend.

    A positive-cost step back to the parent can never improve its score.
    Starting a run or crossing a via resets the incoming direction to (0, 0).
    """
    directions = ((1, 0, horizontal), (-1, 0, horizontal), (0, 1, vertical), (0, -1, vertical))
    choices = {}
    for a, b, _ in (*directions, (0, 0, 0)):
        outgoing = []
        for dx, dy, penalty in directions:
            if (dx, dy) == (-a, -b):
                continue
            if (a or b) and (dx, dy) != (a, b):
                penalty += 0.04
            outgoing.append((dx, dy, layer, penalty))
        outgoing.append((0, 0, 3 - layer, via_cost))
        choices[a, b] = tuple(outgoing)
    return choices


def _search(start, goal, allowed, via_allowed, tree, via_cost=24, bottom_cost=1.3, limit=60000):
    gx, gy, gl = goal
    # Horizontal runs are cheaper on top, vertical runs on the bottom.
    steps = {
        1: _steps_by_heading(1, 1.0, 1.18, via_cost),
        2: _steps_by_heading(2, bottom_cost + 0.18, bottom_cost, via_cost),
    }
    initial = abs(start[0] - gx) + abs(start[1] - gy) + via_cost * (start[2] != gl)
    queue = [(initial, 0, start)]
    costs = {start: 0}
    parent = {}
    check_goal = len(tree) == 1 and goal in tree
    best = costs.get
    while queue and len(costs) <= limit:
        _, cost, node = heappop(queue)
        if costs[node] != cost:
            continue
        if node == goal or node in tree:
            path = [node]
            while node in parent:
                node = parent[node]
                path.append(node)
            return path[::-1]
        if check_goal and len(costs) > 512:
            check_goal = False
            if _isolated_goal(start, goal, allowed, via_allowed, steps):
                return None
        x, y, layer = node
        prev = parent.get(node)
        heading = (x - prev[0], y - prev[1]) if prev else (0, 0)
        for dx, dy, next_layer, step in steps[layer][heading]:
            nx, ny = x + dx, y + dy
            nxt = (nx, ny, next_layer)
            new = cost + step
            if new >= best(nxt, inf) or not allowed(nxt):
                continue
            if next_layer != layer and not via_allowed(x, y):
                continue
            costs[nxt] = new
            parent[nxt] = node
            estimate = abs(nx - gx) + abs(ny - gy) + (via_cost if next_layer != gl else 0)
            heappush(queue, (new + estimate, new, nxt))
    return None


def _routing_pads(design, pads):
    if pads is None and "routing_pads" in design.metadata:
        pads = [Pad(**p) for p in design.metadata["routing_pads"]]
    if pads is None:
        pads = []
        for c in design.components:
            for p in c.pins:
                dx, dy = oriented_offset(p.offset.x, p.offset.y, c.pcb_rotation, c.layer)
                pads.append(
                    Pad(
                        c.designator,
                        p.number,
                        p.net,
                        (c.pcb_pos.x + dx, c.pcb_pos.y + dy),
                        0,
                        0,
                        (1 if c.layer == "top" else 2,),
                    )
                )
    return list(pads)


def _score(route):
    return len(route.unrouted_pairs), route.via_count, route.total_track_length_mm


def _main_plane(board, obstacles, ground, spacing, grid):
    """Largest connected region on the bottom after signal routing (conservative raster)."""
    xmin, xmax = ceil(board.min_x / grid) + 1, floor(board.max_x / grid)
    ymin, ymax = ceil(board.min_y / grid) + 1, floor(board.max_y / grid)
    available = {(x, y) for x in range(xmin, xmax) for y in range(ymin, ymax)}
    for owner, layers, left, bottom, right, top in obstacles:
        if owner == ground or 2 not in layers:
            continue
        for x in range(ceil((left - spacing) / grid), floor((right + spacing) / grid) + 1):
            for y in range(ceil((bottom - spacing) / grid), floor((top + spacing) / grid) + 1):
                available.discard((x, y))
    largest = set()
    while len(available) > len(largest):
        todo = [available.pop()]
        region = set(todo)
        while todo:
            x, y = todo.pop()
            for point in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if point in available:
                    available.remove(point)
                    region.add(point)
                    todo.append(point)
        if len(region) > len(largest):
            largest = region
    return largest


def _check_stitches(design, pads, route, targets=()):
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND"}
    # Check actual vias after the signal pass. An isolated stitch can often reach the
    # main pour with just a short top-side bridge, avoiding another full ground tree.
    suspect = [
        Pad("via", str(i), v.net, v.center, 0, 0, (1,))
        for i, v in enumerate(route.vias)
        if v.net in grounds
    ]
    if not suspect and not targets:
        return route
    patched = _route(
        design,
        pads,
        0.25,
        True,
        seed=_without_nets(route, set()),
        retry=True,
        selected=grounds,
        patches=(suspect, targets),
    )
    if len(patched.unrouted_pairs) == len(route.unrouted_pairs):
        return patched
    # If top copper cages the via, open the bottom plane instead. Rip up only the
    # signal traces bordering the island, then re-evaluate the resulting pour.
    failed = {ref for _, ref, _ in patched.unrouted_pairs if ref.startswith("via.")}
    points = [p.center for p in suspect if f"via.{p.number}" in failed]
    points.extend(p.center for p in targets)
    if not points:
        return patched
    power = {r.net_name for r in design.power_rails}
    blockers = {
        t.net
        for t in route.tracks
        if t.layer == 2
        and t.net not in grounds
        and any(
            all(min(a, b) - 1.5 <= q <= max(a, b) + 1.5 for a, b, q in zip(t.start, t.end, p))
            for p in points
        )
    }
    if not blockers:
        return patched
    order = sorted(blockers, key=lambda n: (n not in power, n))
    for priority in (order, order[::-1]):
        seed = _without_nets(route, blockers)
        candidate = _route(
            design, pads, 0.125, True, seed=seed, retry=True, selected=blockers, priority=priority
        )
        if candidate.unrouted_pairs:
            continue
        checked = _route(
            design,
            pads,
            0.25,
            True,
            seed=candidate,
            retry=True,
            selected=grounds,
            patches=(suspect, []),
        )
        if not checked.unrouted_pairs:
            return checked
    return patched


def repair_connections(design, pads, route, targets, attempt=0):
    """Rebuild disconnected signal trees and bridge reported ground islands to the plane."""
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND"}
    priority = [p.net for p in targets if p.net not in grounds]
    priority.extend(n for n, _, _ in route.unrouted_pairs)
    if attempt:
        # A persistent split needs a physical ground tree even if the pour cannot join it.
        return _route(
            design, pads, 0.125, False, retry=True, priority=[*priority, *sorted(grounds)]
        )
    if priority:
        route = _retry(design, pads, route, 0.25, True, priority)
    return _check_stitches(design, pads, route, [p for p in targets if p.net in grounds])


def _without_nets(route, removed):
    return RoutingResult(
        [t for t in route.tracks if t.net not in removed],
        [v for v in route.vias if v.net not in removed],
        [n for n in route.routed_nets if n not in removed],
        [p for p in route.unrouted_pairs if p[0] not in removed],
    )


class ProtectedConflict(ValueError):
    """The new lands cannot coexist with exact preservation of these nets."""

    def __init__(self, nets):
        self.nets = frozenset(nets)
        super().__init__(
            "保护网络 " + "、".join(sorted(self.nets)) + " 与移动后的焊盘或净距冲突，请修改目标位置"
        )


def reroute_selected(
    design,
    pads,
    previous,
    affected,
    moved,
    *,
    evidence=None,
    protected=(),
    redraw=False,
    reconnect=(),
    round_keepouts=(),
    corner_radius_mm=0,
):
    """Keep verified copper, unblocking the smallest neighbourhood first.

    A moved terminal can still touch the old trace. Conversely, the terminal
    can obstruct a different net even though its own net remains connected.
    Never rip up a locked net, including during escape retries.
    """
    prior = RoutingResult(
        [TrackSegment(**t) for t in previous["tracks"]],
        [ViaSpec(**v) for v in previous["vias"]],
        list(previous.get("routed_nets", [])),
    )
    sizes = WireSizes.read(previous)
    protected = set(protected)
    copper_nets = {t.net for t in [*prior.tracks, *prior.vias]}
    removed = set()
    for name in sorted(affected):
        try:
            verify_copper_paths(design, pads, previous, only={name})
        except DisconnectedNet:
            removed.add(name)
    blockers = [
        item
        for item in nearby_copper(
            design, pads, previous, moved=moved, reach=design.dfm.min_trace_spacing_mm
        )
        if item["net"] not in removed
    ]
    removed.update(item["net"] for item in blockers)
    displaced = list(displaced_vias(pads, previous, moved))
    for hit in displaced:
        if hit["net"] in protected:
            raise ValueError(
                f"保护网络 {hit['net']} 原过孔与 {hit['pad']} 钻孔重叠，请修改目标位置"
            )
    if fixed := removed & protected:
        raise ProtectedConflict(fixed)
    fresh = (set(reconnect) & set(affected) & copper_nets) - protected - removed
    removed.update(fresh)
    if redraw:
        # A whole-board alternative must still keep protected geometry in
        # every search pass. Discarding it here and testing equality at the
        # end would miss routes that can go around these copper obstacles.
        removed.update(copper_nets - protected)

    # An existing plated terminal can replace a through via at its new
    # position. Retain all track segments only if both layers still reach
    # every terminal without the via. Otherwise reconnect just that net.
    retire = [hit for hit in displaced if hit["net"] not in removed]
    if retire:
        indices = {hit["via_index"] for hit in retire}
        prior.vias = [v for i, v in enumerate(prior.vias) if i not in indices]
        try:
            verify_copper_paths(design, pads, asdict(prior), only={hit["net"] for hit in retire})
        except DisconnectedNet as exc:
            removed.update(f["net"] for f in exc.failures)

    passes = []
    exits = []
    last_failed = []

    def record(released, *, extra=None):
        if evidence is not None:
            retired = [h for h in retire if h["net"] not in released]
            released = set(released) | {h["net"] for h in retired}
            evidence.update(
                retired_vias=retired,
                requested=sorted(affected),
                reconnected=sorted(fresh),
                still_connected=sorted(set(affected) - released),
                released=sorted(released),
                fixed=sorted(copper_nets - released),
                protected=sorted(protected),
                blockers=blockers,
                neighbour=extra,
                escape_candidates=exits,
                passes=passes,
            )

    def attempt(grid, released, first, retry, *, precise=False, starts=()):
        nonlocal last_failed
        result = _route(
            design,
            sorted(pads, key=lambda p: p.ref not in starts) if starts else pads,
            grid,
            False,
            seed=_without_nets(prior, released),
            selected=released,
            priority=first,
            retry=retry,
            precise=precise,
            sizes=sizes,
        )
        passes.append(
            {
                "grid_mm": grid,
                "priority": first,
                "extra": sorted(released - removed),
                "retry": retry,
                "distance_mask": precise,
                "start_parts": sorted(starts),
                "unrouted_pairs": result.unrouted_pairs,
            }
        )
        last_failed = list(dict.fromkeys(n for n, _, _ in result.unrouted_pairs))
        return result

    def verified_distance(grid, first, retry, refs=()):
        candidate = attempt(grid, removed, first, retry, precise=True, starts=refs)
        if candidate.unrouted_pairs:
            return None
        copper = asdict(candidate)
        try:
            verify_copper_paths(design, pads, copper)
            require_clearance(design, pads, copper, corner_radius_mm=corner_radius_mm)
        except ValueError as exc:
            passes[-1]["rejected_reason"] = str(exc)
            return None
        return candidate

    def circular_redraw():
        # An enlarged post can seal several channels in a box mask. Begin
        # with actual distances. Reorder only the failed branches at the same
        # pitch, then compare with an independently aligned finer grid.
        # A second order reserves space for copper directly obstructed by
        # the post and for wider old traces. With no such obstruction, try
        # the two largest fan-outs. Protected nets remain in every seed.
        hits = nearby_copper(
            design, [], previous, moved=round_keepouts, reach=design.dfm.min_trace_spacing_mm
        )
        order = [h["net"] for h in hits if h["net"] in removed]
        if order:
            widths = {n: sizes.main_width(n) for n in removed if sizes.main_width(n)}
            broad = sorted(widths, key=lambda n: (-widths[n], n))
            if broad:
                order.extend(n for n in broad if widths[n] > widths[broad[-1]] and n not in order)
        else:
            counts = defaultdict(int)
            for pad in pads:
                if pad.net in removed:
                    counts[pad.net] += 1
            order = sorted(counts, key=lambda n: (-counts[n], n))[:2]
        options = []
        tried = set()
        for grid, preference in ((0.25, []), (0.25, None), (0.25, order), (0.15, [])):
            first = last_failed if preference is None else preference
            signature = grid, tuple(first)
            if signature in tried:
                continue
            tried.add(signature)
            candidate = verified_distance(grid, first, True)
            if candidate is None:
                continue
            changes = compare_copper(previous, asdict(candidate))
            if changes["changed_nets"] is None:
                raise ValueError("安装禁区重排缺少逐网铜线依据")
            other = sorted(set(changes["changed_nets"]) - set(affected))
            score = (len(other), round(candidate.total_track_length_mm, 6), candidate.via_count)
            passes[-1].update(other_nets=other, track_length_mm=score[1], via_count=score[2])
            options.append((score, len(passes) - 1, candidate))
        if not options:
            return None
        _, selected_pass, chosen = min(options, key=lambda record: record[:2])
        passes[selected_pass]["selected"] = True
        return chosen

    def distance_retry():
        # The fast rectangular masks may overestimate corners of existing
        # tracks and vias. Retain the original widths and clearance limits.
        failed = passes[first_box]["unrouted_pairs"]
        order = list(dict.fromkeys(name for name, _, _ in failed))
        starts = set(moved) | {end.rsplit(".", 1)[0] for _, _, end in failed}
        # A low via cost can consume a second terminal's sole exit. Keep the
        # regular via penalty as a fallback and finally grow the routing tree
        # from the constrained terminals. Every pass starts from original copper.
        modes = [(0.2, order[:1], True, ()), (0.2, order[:1], False, ())]
        if len(order) > 1:
            modes.append((0.2, order, False, ()))
        modes.append((0.175, order, False, starts))
        for grid, first, retry, refs in modes:
            if candidate := verified_distance(grid, first, retry, refs):
                return candidate
        return None

    record(removed)
    if not removed:
        return prior
    if round_keepouts and redraw and (chosen := circular_redraw()):
        return chosen
    first_box = len(passes)
    priority = []
    precise_tried = False
    # Try differently aligned grids and prioritize the failed branches before
    # disturbing any neighbouring trace. Keep the same widths and clearances.
    for grid, retry, reorder in (
        (0.25, False, False),
        (0.25, True, True),
        (0.2, True, False),
        (0.125, False, False),
        (0.125, True, True),
    ):
        first = priority if reorder else []
        result = attempt(grid, removed, first, retry)
        if not last_failed:
            return result
        priority = list(dict.fromkeys(last_failed + priority))
        # If both orders found the same trapped branch, a finer bounding
        # box may still close it. Try the actual boundaries early.
        if (
            len(passes) == first_box + 2
            and passes[first_box]["unrouted_pairs"][0] == result.unrouted_pairs[0]
        ):
            precise_tried = True
            if candidate := distance_retry():
                return candidate

    # Vary the grid separately. Changing both the grid and priority at once
    # can lose the only order that fits between two fixed pads.
    initial = last_failed
    for grid in (0.18, 0.15):
        result = attempt(grid, removed, priority, True)
        if not last_failed:
            return result

    if not precise_tried and (candidate := distance_retry()):
        return candidate

    # A fixed trace beside a trapped terminal may block its only escape.
    # Try the nearest two networks separately. Always start afresh from
    # the original copper and give the newly released network the last turn.
    terminals = {p for entry in passes for _, a, b in entry["unrouted_pairs"] for p in (a, b)}
    exits.extend(
        {**item, "protected": item["net"] in protected}
        for item in nearby_copper(design, pads, previous, terminals=terminals, reach=2.0)
        if item["net"] not in removed
    )
    exits.sort(key=lambda item: item["pad"].rsplit(".", 1)[0] not in moved)
    for item in [e for e in exits if not e["protected"]][:2]:
        released = removed | {item["net"]}
        order = list(dict.fromkeys(initial + sorted(removed)))
        for grid in (0.25, 0.25, 0.18):
            candidate = attempt(grid, released, order, True)
            if not last_failed:
                record(released, extra=item)
                return candidate
            preferred = list(dict.fromkeys(last_failed + order))
            order = preferred if preferred != order else [item["net"], *sorted(removed)]
    # Keep the diagnostic for the smallest set, never publish partial copper.
    return result


def _retry(design, pads, route, grid, ground_plane, priority, *, sizes=None):
    """Try the failed nets in place, then remove neighbouring blockers, finally reorder all."""
    best = None
    priority = list(dict.fromkeys(priority))
    full_passes = set()
    for attempt in range(6):
        dense = attempt % 2 == 1
        if attempt == 0:
            removed = set(priority)
        elif attempt == 1:
            # Tracks immediately beside a terminal can seal the only escape corridor.
            points = [pad.center for pad in pads if pad.net in priority]
            removed = set(priority)
            for t in route.tracks:
                if any(
                    all(min(a, b) - 2 <= q <= max(a, b) + 2 for a, b, q in zip(t.start, t.end, p))
                    for p in points
                ):
                    removed.add(t.net)
        else:
            # A full rebuild is deterministic for a given order and density.
            key = (dense, tuple(priority))
            if key in full_passes:
                break
            full_passes.add(key)
            removed = {p.net for p in pads if p.net}
        seed = _without_nets(route, removed)
        candidate = _route(
            design,
            pads,
            min(grid, 0.125),
            ground_plane,
            retry=True,
            seed=seed,
            selected=removed,
            priority=priority,
            dense=dense,
            reserve=attempt >= 2,
            sizes=sizes,
        )
        if not candidate.unrouted_pairs:
            return candidate
        if best is None or _score(candidate) < _score(best):
            best = candidate
        priority = list(dict.fromkeys([p[0] for p in candidate.unrouted_pairs] + priority))
    return best


def _routing_rules(rules):
    drill = max(0.3, rules.min_via_drill_mm)
    diameter = max(0.65, drill + 2 * rules.min_annular_ring_mm)
    return drill, diameter, max(0.18, rules.min_trace_spacing_mm)


def _smd_groups(pads):
    by_ref = defaultdict(list)
    for pad in pads:
        by_ref[pad.ref].append(pad)
    for group in by_ref.values():
        if len(group) >= 6 and all(len(p.layers) == 1 for p in group):
            yield group


def _tight_pitch_groups(pads, failed, rules):
    """Find failed SMD rows whose adjacent exits cannot fit two vias side by side."""
    _, diameter, spacing = _routing_rules(rules)
    failed_nets = {net for net, _, _ in failed}
    return [
        group
        for group in _smd_groups(pads)
        if any(
            (a.net in failed_nets or b.net in failed_nets)
            and dist(a.center, b.center) < diameter + spacing
            for a, b in pairwise(group)
        )
    ]


def _fine_pitch(pads):
    return any(
        len(group) >= 16 and min(min(p.width, p.height) for p in group) < 0.45
        for group in _smd_groups(pads)
    )


def route_board(design, pads=None, grid=0.25, *, ground_plane=True, sizes=None):
    if grid not in (0.25, 0.5):
        raise ValueError("Unsupported routing grid")
    pads = _routing_pads(design, pads)
    if grid == 0.25 and _fine_pitch(pads):
        from .dense_router import route_dense

        if complete := route_dense(design, pads):
            return complete
    route = _route(design, pads, grid, ground_plane, sizes=sizes)
    fanout = None
    if route.unrouted_pairs and not ground_plane:
        tight = _tight_pitch_groups(pads, route.unrouted_pairs, design.dfm)
        if tight:
            # Give adjacent leads opposite exits before earlier nets close off the row.
            fanout = _route(design, pads, 0.125, False, retry=True, staggered=tight, sizes=sizes)
            if not fanout.unrouted_pairs:
                return fanout
    # Retain the low-via strategy on boards where just changing the net order suffices.
    priority = []
    trial = route
    for _ in range(2):
        if not trial.unrouted_pairs:
            break
        next_priority = list(dict.fromkeys([n for n, _, _ in trial.unrouted_pairs] + priority))
        if next_priority == priority:
            break
        priority = next_priority
        trial = _route(design, pads, grid, ground_plane, priority=priority, sizes=sizes)
        route = min(route, trial, key=_score)
    if route.unrouted_pairs:
        retry = _retry(
            design,
            pads,
            route,
            grid,
            ground_plane,
            [p[0] for p in route.unrouted_pairs],
            sizes=sizes,
        )
        route = min(route, retry, key=_score)
        if fanout is not None:
            route = min(route, fanout, key=_score)
    elif ground_plane and route.via_count * 100 > design.board.width_mm * design.board.height_mm:
        # Keep the alternative low-via ordering for dense but fully routed boards.
        route = min(route, _route(design, pads, grid, ground_plane, dense=True), key=_score)
    if ground_plane:
        route = _check_stitches(design, pads, route)
    return route


def _route(
    design,
    pads,
    grid,
    ground_plane,
    *,
    dense=False,
    retry=False,
    seed=None,
    selected=None,
    priority=(),
    patches=None,
    reserve=False,
    staggered=(),
    precise=False,
    sizes=None,
):
    stitch_radius = 5.8 if dense else 4.8
    board = design.board.bbox()
    rules = design.dfm
    result = seed or RoutingResult()
    nets = defaultdict(list)
    # Rectangular conservative copper envelopes include duplicate/NC and through-hole pads.
    obstacles = []
    physical = []
    masks = RoutingMasks(grid, selected)
    if precise and (reserve or staggered or patches or ground_plane):
        raise ValueError("Distance masks require unreserved point-to-point routing")
    direct = design.metadata.get("reference_layout") in ("breath555", "breath555_ring")

    def sections(a, b):
        # Short, overlapping envelopes avoid blocking an entire square around a diagonal.
        count = max(1, ceil(min(abs(a[0] - b[0]), abs(a[1] - b[1])) / grid)) if direct else 1
        last = a
        for i in range(1, count + 1):
            pt = (
                b
                if i == count
                else (a[0] + (b[0] - a[0]) * i / count, a[1] + (b[1] - a[1]) * i / count)
            )
            yield last, pt
            last = pt

    def obstacle(net, layers, a, b, rx, ry, *, land=False):
        if precise:
            if land:
                x, y = a
                physical.append(Obstacle(net, layers, (x - rx, y - ry), (x + rx, y + ry), 0))
            else:
                physical.append(Obstacle(net, layers, a, b, rx))
        for p, q in sections(a, b):
            obstacles.append(
                (
                    net,
                    layers,
                    min(p[0], q[0]) - rx,
                    min(p[1], q[1]) - ry,
                    max(p[0], q[0]) + rx,
                    max(p[1], q[1]) + ry,
                )
            )

    for pad in pads:
        if pad.net:
            nets[pad.net].append(pad)
        obstacle(
            pad.net, pad.layers, pad.center, pad.center, pad.width / 2, pad.height / 2, land=True
        )
    for c in design.components:
        if c.role == "mounting_hole":
            radius = max(c.width_mm / 2, c.footprint_depth_mm / 2, c.keepout_radius_mm or 0)
            point = (c.pcb_pos.x, c.pcb_pos.y)
            obstacle(None, (1, 2), point, point, radius, radius)
    for t in result.tracks:
        obstacle(t.net, (t.layer,), t.start, t.end, t.width / 2, t.width / 2)
    for v in result.vias:
        obstacle(v.net, (1, 2), v.center, v.center, v.diameter / 2, v.diameter / 2)
    power = {r.net_name for r in design.power_rails}
    grounds = {r.net_name for r in design.power_rails if r.is_ground} | {"GND"}
    if not ground_plane:
        grounds.clear()
    default_drill, default_diameter, spacing = _routing_rules(rules)
    # Reserve escape lanes at fine-pitch rows. Reservations are not copper:
    # the owning net can leave on either layer without paying for an unused via.
    reservations = []
    if reserve or staggered:
        for group in staggered or _smd_groups(pads):
            # Count unconnected leads too so a changed signal preserves row parity.
            for index, pad in enumerate(group):
                if not pad.net or len(pad.layers) != 1 or pad.net in grounds:
                    continue
                axis = int(pad.height > pad.width)
                if min(pad.width, pad.height) > 0.9 or max(pad.width, pad.height) < 1:
                    continue
                center = sum(p.center[axis] for p in group) / len(group)
                end = list(pad.center)
                direction = 1 if end[axis] > center else -1
                if staggered and index % 2:
                    direction *= -1
                end[axis] += direction * (
                    max(pad.width, pad.height) / 2 + default_diameter / 2 + spacing + grid
                )
                radius = max(0.125, rules.min_trace_width_mm / 2)
                obstacle(pad.net, pad.layers, pad.center, end, radius, radius)
                reservations.append(obstacles.pop())
                if staggered:
                    obstacle(pad.net, (1, 2), end, end, default_diameter / 2, default_diameter / 2)
                    reservations.append(obstacles.pop())

    def route_net(net):
        if len(nets[net]) < 2 and net not in grounds:
            return
        width = max(0.5 if net in power else 0.25, rules.min_trace_width_mm)
        drill, diameter = default_drill, default_diameter
        if sizes is not None:
            # The sheet may not identify power rails. Prefer physical copper
            # sizes on that net, without weakening explicit design rules.
            width = max(sizes.main_width(net) or width, rules.min_trace_width_mm)
            if via_size := sizes.preferred_via(net):
                drill = max(via_size[0], rules.min_via_drill_mm)
                diameter = max(via_size[1], drill + 2 * rules.min_annular_ring_mm)

        fixed = len(obstacles)
        obstacles.extend(r for r in reservations if r[0] != net)
        if retry and net in grounds and (sizes is None or sizes.main_width(net) is None):
            width = max(0.25, rules.min_trace_width_mm)

        # Inflate by half a grid as well: adjacent clear cells imply a clear
        # connecting segment, including the off-grid endpoint fanout.
        edge = rules.min_copper_to_edge_mm + width / 2
        xmin, xmax = ceil((board.min_x + edge) / grid), floor((board.max_x - edge) / grid)
        ymin, ymax = ceil((board.min_y + edge) / grid), floor((board.max_y - edge) / grid)

        bounds = xmin, xmax, ymin, ymax
        shapes = physical if precise else obstacles
        permanent = len(physical) if precise else fixed
        blocked = masks.blocked(
            shapes, spacing + width / 2, bounds, net, via=False, permanent=permanent
        )
        via_blocked = masks.blocked(
            shapes, spacing + diameter / 2, bounds, net, via=True, permanent=permanent
        )
        del obstacles[fixed:]
        if staggered:
            # After the owning net is routed only its real tracks and vias need clearance.
            reservations[:] = [r for r in reservations if r[0] != net]

        def inside(x, y, radius):
            edge = rules.min_copper_to_edge_mm + radius
            return (
                board.min_x + edge <= x <= board.max_x - edge
                and board.min_y + edge <= y <= board.max_y - edge
            )

        def allowed(cell):
            return cell not in blocked and xmin <= cell[0] <= xmax and ymin <= cell[1] <= ymax

        # The fixed mask already excludes other copper. Grow the drill-web
        # exclusion as same-net vias are added, without rescanning every hole
        # at each A* expansion. Use the physical edge, not a rounded cell count.
        drill_cells = set()
        for via in result.vias:
            if via.net == net:
                drill_cells.update(drill_exclusion(via.center, grid, drill, bounds))
        via_edge = rules.min_copper_to_edge_mm + diameter / 2
        left, right = board.min_x + via_edge, board.max_x - via_edge
        bottom, top = board.min_y + via_edge, board.max_y - via_edge

        def via_allowed(x, y):
            xy = x, y
            return (
                xy not in via_blocked
                and xy not in drill_cells
                and left <= x * grid <= right
                and bottom <= y * grid <= top
            )

        def cell(pad):
            return round(pad.center[0] / grid), round(pad.center[1] / grid), pad.layers[0]

        def track(layer, p, q, trace_width=width):
            if dist(p, q) > 1e-9:
                result.tracks.append(TrackSegment(net, layer, p, q, trace_width))
                obstacle(net, (layer,), p, q, trace_width / 2, trace_width / 2)

        def _aabb_clear(layer, a, b, trace_width=width):
            margin = spacing + trace_width / 2
            al = min(a[0], b[0]) - margin
            ab = min(a[1], b[1]) - margin
            ar = max(a[0], b[0]) + margin
            at = max(a[1], b[1]) + margin
            if not (inside(*a, trace_width / 2) and inside(*b, trace_width / 2)):
                return False
            for owner, layers, left, bottom, right, top in obstacles:
                if owner == net or layer not in layers:
                    continue
                if al <= right and ar >= left and ab <= top and at >= bottom:
                    return False
            return True

        # A spoke has just two facing pads. Only bypass the grid if the entire
        # centre-to-centre run has clearance on their common copper layer.
        if (
            design.metadata.get("reference_layout") == "breath555_ring"
            and net.startswith("LED_A")
            and len(nets[net]) == 2
        ):
            a, b = nets[net]
            if (
                1 in a.layers
                and 1 in b.layers
                and all(_aabb_clear(1, p, q) for p, q in sections(a.center, b.center))
            ):
                track(1, a.center, b.center)
                result.routed_nets.append(net)
                return

        def emit_polyline(layer, points):
            """Emit a same-layer orthogonal chain with clearance-checked 45-degree corner chamfers."""
            pts = []
            for pt in points:
                if not pts or dist(pts[-1], pt) > 1e-9:
                    pts.append(pt)
            if len(pts) < 2:
                return
            if len(pts) == 2:
                track(layer, pts[0], pts[1])
                return

            # Try a straight 45° run and at most one axial leg. Keep the search
            # result whenever a pad, existing trace or via obstructs both elbows.
            if direct:
                a, b = pts[0], pts[-1]
                dx, dy = b[0] - a[0], b[1] - a[1]
                length = min(abs(dx), abs(dy))
                if length >= grid:
                    sx, sy = (length if dx > 0 else -length), (length if dy > 0 else -length)
                    for corner in ((a[0] + sx, a[1] + sy), (b[0] - sx, b[1] - sy)):
                        legs = ((a, corner), (corner, b))
                        if all(
                            _aabb_clear(layer, p, q) for u, v in legs for p, q in sections(u, v)
                        ):
                            for u, v in legs:
                                track(layer, u, v)
                            return

            # Merge collinear consecutive segments before chamfering corners.
            merged = [pts[0]]
            for i in range(1, len(pts) - 1):
                p0, p1, p2 = merged[-1], pts[i], pts[i + 1]
                dx1, dy1 = p1[0] - p0[0], p1[1] - p0[1]
                dx2, dy2 = p2[0] - p1[0], p2[1] - p1[1]
                if abs(dx1 * dy2 - dy1 * dx2) <= 1e-9 and (dx1 * dx2 + dy1 * dy2) >= 0:
                    continue
                merged.append(p1)
            merged.append(pts[-1])

            if len(merged) == 2:
                track(layer, merged[0], merged[1])
                return

            # Compute safe 45-degree chamfer distance at each 90-degree interior corner.
            n = len(merged)
            seg_lens = [dist(merged[i], merged[i + 1]) for i in range(n - 1)]
            chamfers = [0.0] * n
            for i in range(1, n - 1):
                p0, p1, p2 = merged[i - 1], merged[i], merged[i + 1]
                dx1, dy1 = p1[0] - p0[0], p1[1] - p0[1]
                dx2, dy2 = p2[0] - p1[0], p2[1] - p1[1]
                l1, l2 = seg_lens[i - 1], seg_lens[i]
                if l1 <= 1e-9 or l2 <= 1e-9:
                    continue
                # Only chamfer orthogonal (90-degree) turns into 45-degree bevels.
                if abs(dx1 * dx2 + dy1 * dy2) > 1e-6 * l1 * l2:
                    continue
                u1 = (dx1 / l1, dy1 / l1)
                u2 = (dx2 / l2, dy2 / l2)
                max_c = min(l1 * 0.45, l2 * 0.45, 1.25)
                candidates = [c for c in (1.25, 1.0, 0.75, 0.5, 0.35, 0.25) if c <= max_c + 1e-9]
                if not candidates and max_c >= 0.15:
                    candidates = [round(max_c, 3)]
                for c in candidates:
                    b1 = (p1[0] - u1[0] * c, p1[1] - u1[1] * c)
                    b2 = (p1[0] + u2[0] * c, p1[1] + u2[1] * c)
                    if _aabb_clear(layer, b1, b2):
                        chamfers[i] = c
                        break

            out_pts = [merged[0]]
            for i in range(1, n - 1):
                c = chamfers[i]
                if c > 0:
                    p0, p1, p2 = merged[i - 1], merged[i], merged[i + 1]
                    l1, l2 = seg_lens[i - 1], seg_lens[i]
                    b1 = (p1[0] - (p1[0] - p0[0]) / l1 * c, p1[1] - (p1[1] - p0[1]) / l1 * c)
                    b2 = (p1[0] + (p2[0] - p1[0]) / l2 * c, p1[1] + (p2[1] - p1[1]) / l2 * c)
                    out_pts.extend((b1, b2))
                else:
                    out_pts.append(merged[i])
            out_pts.append(merged[-1])
            for a, b in pairwise(out_pts):
                track(layer, a, b)

        def pos(n):
            return n[0] * grid, n[1] * grid

        def terminal(pad):
            # The grid point is already a valid terminal inside the pad. Tiny angled
            # tails to its exact centre can make the editor skew a long merged trace.
            point = pos(cell(pad))
            if dist(point, pad.center) < min(pad.local_size or (pad.width, pad.height)) / 2:
                return point
            return pad.center

        escapes = {}

        def escape(pad):
            start = cell(pad)
            if allowed(start):
                return start
            if id(pad) in escapes:
                return escapes[id(pad)]
            # Leave a fine-pitch pad along its long axis before snapping to the
            # routing grid. The neck and its connection to the grid must both clear.
            axis = 0 if pad.width > pad.height else 1
            target = min(width, pad.width, pad.height, 0.25)
            neck = max(rules.min_trace_width_mm, target)
            if sizes is not None:
                # Use full original width first where the original net had
                # no narrow fanout. A smaller neck is a last resort and must
                # be identified on the reread board.
                previous = sizes.widths.get(net, {})
                preferred = min(width, min(previous, default=neck))
                if preferred > neck and (node := escape_at_width(pad, start, axis, preferred)):
                    return node
            return escape_at_width(pad, start, axis, neck) or start

        def escape_at_width(pad, start, primary, neck):
            axes = (primary, 1 - primary) if retry else (primary,)
            for steps in range(1, 1 + ceil((max(pad.width, pad.height) / 2 + 2) / grid)):
                for axis, sign in ((a, s) for a in axes for s in (1, -1)):
                    x, y, l = start
                    node = (x + sign * steps, y, l) if axis == 0 else (x, y + sign * steps, l)
                    point = pos(node)
                    bend = (point[0], pad.center[1]) if axis == 0 else (pad.center[0], point[1])
                    if (
                        allowed(node)
                        and _aabb_clear(l, pad.center, bend, neck)
                        and _aabb_clear(l, bend, point, neck)
                    ):
                        track(l, pad.center, bend, neck)
                        track(l, bend, point, neck)
                        escapes[id(pad)] = node
                        return node
            return None

        def add_via(node):
            point = pos(node)
            via = ViaSpec(net, point, drill, diameter)
            if via not in result.vias:
                result.vias.append(via)
                drill_cells.update(drill_exclusion(point, grid, drill, bounds))
                obstacle(net, (1, 2), point, point, diameter / 2, diameter / 2)

        if net in grounds:
            stitches = {cell(pad) for pad in nets[net] if len(pad.layers) == 2}
            plane = None
            targets = nets[net]
            if patches:
                suspect, forced = patches
                plane = _main_plane(board, obstacles, net, spacing + grid / 2, grid)
                targets = [p for p in forced if p.net == net]
                targets.extend(p for p in suspect if p.net == net and cell(p)[:2] not in plane)
                stitches.clear()
            # Escape SMD ground pads to the opposite plane. PTH pads already stitch both faces.
            for pad in targets:
                if len(pad.layers) == 2 and plane is None:
                    continue
                start = escape(pad)
                queue = deque([start] if allowed(start) else [])
                parent = {start: None}
                nearby = {
                    s
                    for s in stitches
                    if s[2] == start[2] and dist(s[:2], start[:2]) * grid <= stitch_radius
                }
                fallback = None
                while queue:
                    node = queue.popleft()
                    if (
                        fallback is None
                        and via_allowed(*node[:2])
                        and (plane is None or node[:2] in plane)
                    ):
                        fallback = node
                    if node in nearby or (
                        fallback
                        and (not nearby or (retry and dist(node[:2], start[:2]) * grid >= 2.5))
                    ):
                        if node not in nearby:
                            node = fallback
                        break
                    for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                        nxt = (node[0] + dx, node[1] + dy, node[2])
                        if (
                            nxt not in parent
                            and dist(nxt[:2], start[:2]) * grid
                            <= (10 if patches else stitch_radius)
                            and allowed(nxt)
                        ):
                            queue.append(nxt)
                            parent[nxt] = node
                else:
                    node = fallback
                if node is None:
                    result.unrouted_pairs.append((net, f"{pad.ref}.{pad.number}", "plane"))
                    continue
                if node not in stitches:
                    add_via(node)
                    stitches.add(node)
                chain = []
                while node is not None:
                    chain.append(pos(node))
                    node = parent[node]
                if id(pad) not in escapes:
                    chain.append(terminal(pad))
                emit_polyline(start[2], chain[::-1])
            return
        tree = set()
        remaining = list(nets[net])
        joined = [remaining.pop(0)]
        failed = False
        while remaining:
            a, b = min(
                ((a, b) for a in joined for b in remaining),
                key=lambda pair: dist(pair[0].center, pair[1].center),
            )
            remaining.remove(b)
            start, goal = escape(a), escape(b)
            tree.add(start)
            if len(a.layers) == 2 and id(a) not in escapes:
                tree.add((*start[:2], 3 - start[2]))
            path = (
                _search(
                    goal,
                    start,
                    allowed,
                    via_allowed,
                    tree,
                    7 if retry else (26 if dense else 44),
                    1.05 if retry else (1.4 if dense else 1.5),
                    350000 if retry else 95000,
                )
                if allowed(start)
                and allowed(goal)
                and all(inside(*p.center, width / 2) for p in (a, b))
                else None
            )
            if path is None:
                result.unrouted_pairs.append((net, f"{a.ref}.{a.number}", f"{b.ref}.{b.number}"))
                failed = True
                continue
            joined.append(b)
            first_track = len(result.tracks)
            path.reverse()
            # Split the routed path into same-layer polylines and chamfer 90-degree corners to 45°.
            layer_chain = (
                [pos(path[0])]
                if id(a) in escapes or path[0] != start
                else [terminal(a), pos(path[0])]
            )
            layer_id = path[0][2]
            for cur, nxt in pairwise(path):
                if cur[2] != nxt[2]:
                    emit_polyline(layer_id, layer_chain)
                    add_via(cur)
                    layer_id = nxt[2]
                    layer_chain = [pos(nxt)]
                else:
                    layer_chain.append(pos(nxt))
            if id(b) not in escapes:
                layer_chain.append(terminal(b))
            emit_polyline(layer_id, layer_chain)
            # A chamfer removes its original grid corner. Only allow later branches
            # to terminate on copper actually emitted, including T junctions.
            for segment in result.tracks[first_track:]:
                x, y = segment.start
                u, v = segment.end
                if abs(x - u) < 1e-8:
                    for iy in range(ceil(min(y, v) / grid), floor(max(y, v) / grid) + 1):
                        tree.add((round(x / grid), iy, segment.layer))
                elif abs(y - v) < 1e-8:
                    for ix in range(ceil(min(x, u) / grid), floor(max(x, u) / grid) + 1):
                        tree.add((ix, round(y / grid), segment.layer))
        if not failed:
            result.routed_nets.append(net)

    order = sorted(nets, key=lambda n: (n not in power, -len(nets[n]), n))
    if not ground_plane:

        def span(name):
            return max(dist(a.center, b.center) for a in nets[name] for b in nets[name])

        order = sorted(nets, key=lambda name: (span(name), name))
    elif dense:
        order = sorted(nets, key=lambda n: (-len(nets[n]), n))
    for net in dict.fromkeys([*sorted(grounds & nets.keys()), *priority, *order]):
        if net in nets and (selected is None or net in selected):
            route_net(net)
    return result
