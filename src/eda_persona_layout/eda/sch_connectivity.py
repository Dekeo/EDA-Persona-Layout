"""Contact graph for a single native sheet. No PCB or cached netlist inputs."""

import re
from collections import defaultdict
from math import cos, radians, sin

from ..core.models import NetConnection, NetLabel, PinDef, Point2D, WireSegment
from ..core.units import api_angle_to_file_angle, sch_unit_to_mm
from .eprj3_stream import Eprj3FormatError

LABEL_KEYS = {"NET", "_NETLABEL_"}


def resolve_part(symbol, requested, ref):
    requested = str(requested or "")
    parts = dict(symbol.active("PART"))
    groups = {p["partId"] for _, p in symbol.active("PIN") if p.get("partId")}
    choices = groups or set(parts)
    if requested in choices or not choices:
        return requested
    if len(choices) == 1 and len(parts) <= 1:
        return next(iter(choices))

    def normalize(value):
        return re.sub(r"[\s._:/-]+", ".", value.strip().casefold()).strip(".")

    def ordinal(value):
        token = normalize(value).split(".")[-1]
        suffix = re.fullmatch(r"(?:gate|unit|part)([a-z]|[0-9]+)", token)
        if suffix:
            token = suffix[1]
        if token.isdigit():
            return int(token)
        if re.fullmatch("[a-z]", token):
            return ord(token) - 96
        return None

    aliases = {key: [key, parts.get(key, {}).get("title") or ""] for key in choices}
    matches = {
        k
        for k, values in aliases.items()
        if any(v and normalize(v) == normalize(requested) for v in values)
    }
    if not matches and (number := ordinal(requested)) is not None:
        matches = {k for k, values in aliases.items() if any(ordinal(v) == number for v in values)}
    if len(matches) != 1:
        raise Eprj3FormatError(
            f"{ref}: ambiguous partId {requested!r}，子部件无法唯一确定 {sorted(choices)}"
        )
    return matches.pop()


def global_name(attrs, title):
    if name := attrs.get("Global Net Name"):
        return name
    for value in (title, attrs.get("Name"), attrs.get("SymbolName")):
        if isinstance(value, str) and (
            match := re.fullmatch(r"(Power|Ground)-(.+)", value, re.IGNORECASE)
        ):
            return attrs.get("NET") or attrs.get("_NETLABEL_") or match[2]
    return None


def trace_sheet(sheet, components, geometry, ports, anonymous, *, mirrored=()):
    """Join endpoints, pin contacts and explicit junctions, never bare X crossings."""
    parent = {}

    def xy(x, y):
        p = round(x, 6), round(y, 6)
        parent.setdefault(p, p)
        return p

    def find(p):
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p

    def join(a, b):
        parent[find(a)] = find(b)

    def pos(p):
        return Point2D(x=p[0], y=p[1])

    contacts = {}
    for c in components:
        # Pin vectors in the Y-up library stream turn with the file angle.
        angle = radians(api_angle_to_file_angle(c.sch_rotation))
        # File mirroring reflects the rotated symbol about the world Y axis.
        # The local library geometry already includes that reflection at 0°,
        # so M R(angle) = R(-angle) M for mirrored instances.
        if c.designator in mirrored:
            angle = -angle
        for number, (x, y, _, _) in geometry[c.designator].items():
            contacts[c.designator, number] = xy(
                c.sch_pos.x + x * cos(angle) - y * sin(angle),
                c.sch_pos.y + x * sin(angle) + y * cos(angle),
            )

    def location(b):
        return xy(sch_unit_to_mm(b["x"]), sch_unit_to_mm(b["y"]))

    for _, junction in sheet.active("JUNCTION"):
        location(junction)
    names = defaultdict(set)
    labels = []
    for body, name in ports:
        p = location(body)
        names[p].add(name)
        labels.append(
            NetLabel(
                net_name=name,
                pos=pos(p),
                is_global=True,
                rotation=api_angle_to_file_angle(body.get("rotation") or 0),
            )
        )
    groups = dict(sheet.active("WIRE"))
    lines = []
    anchors = defaultdict(list)
    for _, b in sheet.active("LINE"):
        group = b.get("lineGroup")
        if group not in groups:
            continue
        a, z = [
            xy(sch_unit_to_mm(b[k + "X"]), sch_unit_to_mm(b[k + "Y"])) for k in ("start", "end")
        ]
        join(a, z)
        lines.append((a, z))
        anchors[group].append(a)
    for _, attr in sheet.active("ATTR"):
        name = attr.get("value")
        if attr.get("key") not in LABEL_KEYS or not name:
            continue
        group = attr.get("parentId")
        located = attr.get("x") is not None and attr.get("y") is not None
        if group in groups:
            if not anchors[group]:
                continue
            names[anchors[group][0]].add(name)
        elif located:
            names[location(attr)].add(name)
        if located and attr.get("valueVisible"):
            labels.append(
                NetLabel(
                    net_name=name,
                    pos=Point2D(x=sch_unit_to_mm(attr["x"]), y=sch_unit_to_mm(attr["y"])),
                    align_right=attr.get("align") == "RIGHT_BOTTOM",
                    rotation=api_angle_to_file_angle(attr.get("rotation") or 0),
                )
            )
    # WIRE is an attribute owner. Disconnected pieces cannot obtain continuity
    # just because they retain the same owner after an accidental deletion.
    for a, b in lines:
        x, y = a
        dx, dy = b[0] - x, b[1] - y
        for p in parent:
            if (
                min(x, b[0]) <= p[0] <= max(x, b[0])
                and min(y, b[1]) <= p[1] <= max(y, b[1])
                and abs((p[0] - x) * dy - (p[1] - y) * dx) < 1e-6
            ):
                join(a, p)
    named = defaultdict(set)
    for point, values in names.items():
        named[find(point)].update(values)
    nodes = defaultdict(list)
    for pin, p in contacts.items():
        nodes[find(p)].append(pin)
    wired = {find(a) for a, _ in lines}
    actual = {}
    nets = defaultdict(list)
    reserved = set().union(*named.values())
    for root in sorted(nodes.keys() | wired):
        pins = sorted(nodes[root])
        if len(named[root]) > 1:
            raise Eprj3FormatError(f"Conflicting names at {root}: {sorted(named[root])}")
        if named[root]:
            name = next(iter(named[root]))
        elif len(pins) > 1 or (pins and root in wired):
            name = "$" + "_".join(pins[0])
            while name in reserved:
                name = "$" + name
            reserved.add(name)
            anonymous.add(name)
        else:
            continue
        actual[root] = name
        if pins:
            nets[name].extend(pins)
    for c in components:
        c.pins = [
            PinDef(number=n, name=n, net=actual.get(find(contacts[c.designator, n])))
            for n in geometry[c.designator]
        ]
    return (
        [NetConnection(net_name=k, nodes=sorted(v)) for k, v in sorted(nets.items())],
        [WireSegment(net_name=actual.get(find(a), ""), start=pos(a), end=pos(b)) for a, b in lines],
        labels,
    )
