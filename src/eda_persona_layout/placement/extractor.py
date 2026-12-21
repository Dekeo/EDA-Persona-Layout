"""Translate connectivity and component intent into deterministic placement rules."""

import re
from collections import defaultdict

from ..core.models import CircuitDesign, ComponentSpec
from ..eda.package_geometry import header_length
from .breath555 import RING_LEDS, RING_RADIUS_MM
from .constraints import (
    EDGE_ANGLE,
    BoardEdgeConstraint,
    EnclosureProfile,
    IsolationConstraint,
    MicroClusterConstraint,
    MountingKeepoutConstraint,
    PlacementConstraintSet,
    UserFacingGroupConstraint,
)


def _description(c: ComponentSpec) -> str:
    return f"{c.name} {c.value} {c.package} {c.module}".casefold()


def _capacitor(c: ComponentSpec) -> bool:
    return c.designator.upper().startswith("C") or "capacitor" in _description(c)


class ConstraintExtractor:
    @staticmethod
    def extract(
        design: CircuitDesign,
        enclosure: EnclosureProfile | None = None,
        *,
        include_enclosure: bool | None = None,
    ) -> PlacementConstraintSet:
        # Native placement extracts again after the real footprint dimensions arrive.
        if include_enclosure is None:
            include_enclosure = design.metadata.get("include_enclosure", True)
        if not include_enclosure:
            profile = EnclosureProfile(enclosure_name="bare_board", rail_keepout_mm=0)
        elif enclosure:
            profile = enclosure.model_copy(deep=True)
        else:
            profile = EnclosureProfile.model_validate(design.metadata.get("enclosure_profile", {}))
        result = PlacementConstraintSet(
            include_enclosure=include_enclosure,
            enclosure=profile,
            **(
                {"min_component_clearance_mm": design.dfm.min_component_clearance_mm}
                if design.dfm.min_component_clearance_mm != 0.25
                else {}
            ),
            min_edge_margin_mm=design.dfm.min_component_to_edge_mm,
        )
        parts = sorted(design.components, key=lambda c: c.designator)
        corners = (
            ("bl", "tr")
            if sum(c.role == "mounting_hole" for c in parts) == 2
            else ("bl", "br", "tl", "tr")
        )
        nets = defaultdict(set)
        for net in design.nets:
            for ref, _ in net.nodes:
                nets[ref].add(net.net_name)
        rails = {r.net_name for r in design.power_rails if not r.is_ground}
        grounds = {r.net_name for r in design.power_rails if r.is_ground}
        for net in design.nets:
            label = net.net_name.upper()
            if "GND" in label or label in {"0", "VSS", "GROUND"}:
                grounds.add(net.net_name)
            elif re.fullmatch(
                r"[+-]?(?:\d+V\d*|\d+(?:\.\d+)?V|V(?:DD|CC|IN|OUT|BUS|BAT|AA|DDA|CCA)\w*)", label
            ):
                rails.add(net.net_name)
        for c in parts:
            for pin in c.pins:
                if pin.net and pin.name.upper() in {"VDD", "VCC", "VIN", "VOUT", "VBUS", "AVDD"}:
                    rails.add(pin.net)

        def cluster(c, members, kind, limit, anchor_pin=None):
            items = [m for m in members if m.designator != c.designator]
            refs = sorted({m.designator for m in items})
            if refs:
                effective = float(limit)
                if anchor_pin is None:
                    clearance = max(design.dfm.min_component_clearance_mm, 2.0)
                    for m in items:
                        # Ensure center-to-center limit remains physically feasible for large real footprints.
                        min_center = (
                            max(c.width_mm, c.footprint_depth_mm) / 2
                            + max(m.width_mm, m.footprint_depth_mm) / 2
                            + clearance
                        )
                        if min_center + 3.0 > effective:
                            effective = round(min_center + 3.0, 2)
                result.micro_clusters.append(
                    MicroClusterConstraint(
                        name=f"{kind}_{c.designator}_{refs[0]}",
                        anchor_designator=c.designator,
                        anchor_pin=anchor_pin,
                        member_designators=refs,
                        cluster_type=kind,
                        max_distance_mm=effective,
                    )
                )

        ui = []
        pin_usage: dict[tuple[str, tuple[str, ...]], int] = defaultdict(int)
        per_pin_count: dict[tuple[str, str], int] = defaultdict(int)
        for c in parts:
            ref = c.designator
            description = _description(c)
            if c.role == "connector" and c.edge_preference != "interior":
                edge = c.edge_preference
                if edge == "any":
                    secondary = any(
                        word in description
                        for word in (
                            "sensor",
                            "expansion",
                            "header",
                            "gpio",
                            "aux",
                            "排针",
                            "扩展",
                            "传感器",
                        )
                    )
                    primary = any(
                        word in description for word in ("usb", "type-c", "power", "main", "供电")
                    )
                    edge = (
                        profile.secondary_io_edge
                        if secondary and not primary
                        else profile.primary_io_edge
                    )
                    if edge == "none":
                        edge = profile.primary_io_edge
                rotation = EDGE_ANGLE[edge]
                row = header_length(c)
                native = bool(design.metadata.get("lcsc_resolution"))
                if native and design.metadata.get("mcu_breakout") and len(c.pins) >= 2:
                    ends = {p.number: p.offset for p in c.pins}
                    if "1" in ends and "2" in ends:
                        dx = ends["2"].x - ends["1"].x
                        dy = ends["2"].y - ends["1"].y
                        if (
                            abs(max(abs(dx), abs(dy)) - 2.54) < 0.02
                            and min(abs(dx), abs(dy)) < 0.02
                        ):
                            along = 0 if dx > 2 else 180 if dx < -2 else 90 if dy > 2 else 270
                            rotation = (
                                {"bottom": 0, "top": 180, "right": 90, "left": 270}[edge] - along
                            ) % 360
                elif row and (row >= 5 or design.metadata.get("mcu_breakout")):
                    # Pin 1 starts at the left of the bottom row, right of the top row.
                    rotation = {"bottom": 0, "top": 180, "right": 90, "left": 270}[edge]
                if c.package == "TYPE-C-SMD_TYPE-C-6P_1" and not native:
                    rotation = (EDGE_ANGLE[edge] - 90) % 360
                # For a native side-entry USB receptacle the contact row sits at the
                # rear. Face the mouth outward even when the library uses a different zero.
                if design.metadata.get("lcsc_resolution") and "usb" in description and c.pins:
                    contacts = [
                        p for p in c.pins if p.name.upper() in {"GND", "VBUS", "CC1", "CC2"}
                    ] or c.pins
                    xs = [p.offset.x for p in contacts]
                    ys = [p.offset.y for p in contacts]
                    if max(ys) - min(ys) < 0.2 and abs(ys[0]) > 0.5:
                        rotation = (rotation - (90 if ys[0] > 0 else 270)) % 360
                    elif max(xs) - min(xs) < 0.2 and max(xs) < -0.5:
                        rotation = (rotation + 180) % 360
                result.edge_constraints.append(
                    BoardEdgeConstraint(
                        designator=ref,
                        edge=edge,
                        setback_mm=max(0.4, design.dfm.min_copper_to_edge_mm)
                        if design.metadata.get("lcsc_resolution")
                        or row
                        and row >= 5
                        or c.package == "TYPE-C-SMD_TYPE-C-6P_1"
                        else 0,
                        expected_rotation=rotation,
                        plug_clearance_mm=c.plug_clearance_mm if include_enclosure else 0,
                    )
                )
            if include_enclosure and c.role == "mounting_hole":
                index = len(result.mounting_keepouts)
                result.mounting_keepouts.append(
                    MountingKeepoutConstraint(
                        designator=ref,
                        corner_hint=corners[index] if index < len(corners) else "auto",
                        keepout_radius_mm=c.keepout_radius_mm
                        or profile.mounting_hole_keepout_radius_mm,
                    )
                )
            if c.is_user_facing or c.role in {"button", "led"}:
                ui.append(ref)
            connected = [
                other
                for other in parts
                if other != c and (nets[ref] & nets[other.designator]) - grounds
            ]
            if c.role == "decoupling":
                candidates = [
                    a
                    for a in connected
                    if a.role in {"mcu", "ic", "power"}
                    and (nets[ref] & nets[a.designator] & rails) - grounds
                ]
                if candidates:
                    anchor = min(
                        candidates,
                        key=lambda a: (
                            a.module != c.module,
                            ("mcu", "ic", "power").index(a.role),
                            a.designator,
                        ),
                    )
                    connected_pins = [
                        p
                        for p in anchor.pins
                        if p.net in rails & nets[ref] and (p.offset.x or p.offset.y)
                    ]
                    # RESET/EN can share a rail with VCC but are not supply pins.
                    supplies = [
                        p
                        for p in connected_pins
                        if re.fullmatch(
                            r"(?:VCC|VDD|VIN|VDDA|AVDD|AVCC|VBAT)(?:_?\d+)?", p.name.upper()
                        )
                    ]
                    supplies.sort(key=lambda p: p.name.upper() == "VBAT")
                    matching_pins = [p.number for p in supplies or connected_pins]
                    if matching_pins:
                        key = (anchor.designator, tuple(matching_pins))
                        pin = matching_pins[pin_usage[key] % len(matching_pins)]
                        pin_usage[key] += 1
                        extra = per_pin_count[(anchor.designator, pin)]
                        per_pin_count[(anchor.designator, pin)] += 1
                        limit = 7.0 + 2.5 * extra
                    else:
                        pin = None
                        limit = 7.0
                    cluster(anchor, [c], "decoupling", limit, pin)
            elif c.role == "crystal":
                signals = nets[ref] - rails - grounds
                signal_parts = [a for a in connected if signals & nets[a.designator]]
                anchor = next((a for a in signal_parts if a.role == "mcu"), None)
                if anchor:
                    pin = next(
                        (
                            p.number
                            for p in anchor.pins
                            if p.net in signals and (p.offset.x or p.offset.y)
                        ),
                        None,
                    )
                    cluster(
                        anchor, [c, *(a for a in signal_parts if _capacitor(a))], "crystal", 9, pin
                    )
            elif c.role == "power":
                power_nodes = rails | {
                    n for n in nets[ref] if re.search(r"(^|[_\d])(SW|LX|PH)($|[_\d])", n.upper())
                }
                power_nodes.update(
                    p.net
                    for p in c.pins
                    if p.net and p.name.upper() in {"SW", "LX", "PH", "VIN", "VOUT"}
                )
                members = [
                    a
                    for a in connected
                    if a.role in {"passive", "protection", "other"}
                    and (nets[a.designator] & nets[ref] & power_nodes) - grounds
                    and (a.designator.upper().startswith(("L", "D")) or _capacitor(a))
                ]
                # A buck output capacitor is on the far side of the series inductor.
                outputs = set().union(
                    *(
                        nets[a.designator] - nets[ref] - grounds
                        for a in members
                        if a.designator.upper().startswith("L")
                    )
                )
                members.extend(
                    a
                    for a in parts
                    if a.role == "passive"
                    and _capacitor(a)
                    and outputs & nets[a.designator]
                    and grounds & nets[a.designator]
                )
                cluster(c, members, "power_loop", 11)
        if design.metadata.get("reference_layout") == "breath555_ring" and set(RING_LEDS) <= set(
            ui
        ):
            # The switch and charging indicator still form a straight row at the edge.
            ui = [ref for ref in ui if ref not in RING_LEDS]
            result.user_facing_groups.append(
                UserFacingGroupConstraint(
                    name="breath555_ring",
                    designators=list(RING_LEDS),
                    align_axis="radial",
                    center_designator="U2",
                    radius_mm=RING_RADIUS_MM,
                )
            )
        if include_enclosure and ui:
            result.user_facing_groups.append(UserFacingGroupConstraint(designators=ui))
        power = [c.designator for c in parts if c.role == "power" or c.module.casefold() == "power"]
        analog = [
            c.designator
            for c in parts
            if c.role in {"sensor", "analog"}
            or any(s in c.module.casefold() for s in ("analog", "sensor"))
        ]
        if power and analog:
            result.isolations.append(
                IsolationConstraint(
                    name="power_to_analog", group_a=power, group_b=analog, min_separation_mm=6
                )
            )
        return result
