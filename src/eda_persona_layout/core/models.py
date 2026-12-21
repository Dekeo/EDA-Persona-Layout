from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .units import normalize_angle_deg, rotated_size

Angle = Annotated[float, AfterValidator(normalize_angle_deg)]
Role = Literal[
    "mcu",
    "power",
    "decoupling",
    "crystal",
    "connector",
    "passive",
    "ic",
    "led",
    "button",
    "protection",
    "mounting_hole",
    "other",
    "sensor",
    "analog",
]


class Model(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, validate_assignment=True)


class Point2D(Model):
    x: float
    y: float


def origin() -> Point2D:
    return Point2D(x=0, y=0)


class BBox(Model):
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @property
    def width(self) -> float:
        return self.max_x - self.min_x

    @property
    def height(self) -> float:
        return self.max_y - self.min_y

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center(self) -> Point2D:
        return Point2D(x=self.min_x + self.width / 2, y=self.min_y + self.height / 2)

    def intersects(self, other: BBox, clearance: float = 0.0) -> bool:
        """Touching at exactly the requested spacing is permissible."""
        return (
            self.min_x < other.max_x + clearance
            and other.min_x < self.max_x + clearance
            and self.min_y < other.max_y + clearance
            and other.min_y < self.max_y + clearance
        )

    def contains_box(self, inner: BBox, margin: float = 0.0) -> bool:
        return (
            self.min_x + margin <= inner.min_x
            and inner.max_x <= self.max_x - margin
            and self.min_y + margin <= inner.min_y
            and inner.max_y <= self.max_y - margin
        )


class PowerRailSpec(Model):
    net_name: str
    nominal_v: float
    is_ground: bool = False
    source_designator: str | None = None


class PinDef(Model):
    number: str
    name: str
    net: str | None = None
    offset: Point2D = Field(default_factory=origin)


class ComponentSpec(Model):
    designator: str
    name: str
    value: str = ""
    package: str
    lcsc_part: str | None = None
    role: Role = "other"
    module: str = "general"
    sch_pos: Point2D
    sch_rotation: Angle = 0.0
    pcb_pos: Point2D
    # PCB components support arbitrary CCW angles. Only schematic symbols snap to the grid.
    pcb_rotation: Annotated[float, AfterValidator(lambda angle: angle % 360)] = 0.0
    layer: Literal["top", "bottom"] = "top"
    width_mm: float = Field(gt=0)
    footprint_depth_mm: float = Field(gt=0)
    height_mm: float = Field(default=1.5, ge=0, description="Installed Z height above the PCB")
    edge_preference: Literal["any", "left", "right", "top", "bottom", "interior"] = "any"
    is_user_facing: bool = False
    keepout_radius_mm: float = Field(default=0, ge=0)
    plug_clearance_mm: float = Field(default=0, ge=0)
    rated_voltage: float | None = None
    polarity: Literal["none", "pin1_anode", "pin1_cathode"] = "none"
    is_series_passive: bool = False
    pins: list[PinDef] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def legacy_footprint_dimensions(cls, data: Any) -> Any:
        # v0.1/v0.2 Python callers supplied footprint depth as height_mm.
        if isinstance(data, dict) and "footprint_depth_mm" not in data:
            return {**data, "footprint_depth_mm": data.get("height_mm", data.get("width_mm"))}
        return data

    def pcb_bbox(self) -> BBox:
        w, h = rotated_size(self.width_mm, self.footprint_depth_mm, self.pcb_rotation)
        x, y = self.pcb_pos.x, self.pcb_pos.y
        return BBox(min_x=x - w / 2, min_y=y - h / 2, max_x=x + w / 2, max_y=y + h / 2)


class NetConnection(Model):
    net_name: str
    nodes: list[tuple[str, str]]


class WireSegment(Model):
    net_name: str
    start: Point2D
    end: Point2D


class NetLabel(Model):
    net_name: str
    pos: Point2D
    rotation: Angle = 0.0
    is_global: bool = False
    align_right: bool = False


class BoardOutline(Model):
    width_mm: float
    height_mm: float
    origin: Point2D = Field(default_factory=origin)

    def bbox(self) -> BBox:
        x, y = self.origin.x, self.origin.y
        return BBox(min_x=x, min_y=y, max_x=x + self.width_mm, max_y=y + self.height_mm)


class DfmBaseline(Model):
    min_trace_width_mm: float = Field(default=0.10, ge=0)
    min_trace_spacing_mm: float = Field(default=0.10, ge=0)
    min_copper_to_edge_mm: float = Field(default=0.20, ge=0)
    min_component_to_edge_mm: float = Field(default=0.50, ge=0)
    min_component_clearance_mm: float = Field(default=0.25, ge=0)
    min_via_drill_mm: float = Field(default=0.20, ge=0)
    min_annular_ring_mm: float = Field(default=0.15, ge=0)


class CircuitDesign(Model):
    project_name: str
    schematic_title: str = "Schematic1"
    sheet_title: str = "P1"
    pcb_title: str = "PCB1"
    board: BoardOutline
    dfm: DfmBaseline = Field(default_factory=DfmBaseline)
    components: list[ComponentSpec]
    nets: list[NetConnection]
    power_rails: list[PowerRailSpec] = Field(default_factory=list)
    wires: list[WireSegment] = Field(default_factory=list)
    net_labels: list[NetLabel] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def get_component(self, designator: str) -> ComponentSpec | None:
        return next((c for c in self.components if c.designator == designator), None)

    def find_pcb_overlaps(self, clearance: float = 0.0) -> list[tuple[str, str]]:
        boxes = [(c, c.pcb_bbox()) for c in self.components]
        return [
            (a.designator, b.designator)
            for (a, first), (b, second) in combinations(boxes, 2)
            if a.layer == b.layer and first.intersects(second, clearance)
        ]

    def validate_integrity(self) -> list[str]:
        errors: list[str] = []
        refs = Counter(c.designator for c in self.components)
        if not refs:
            errors.append("Empty board: componentCount must be > 0")
        if self.board.width_mm <= 0 or self.board.height_mm <= 0:
            errors.append("Board dimensions must be positive")
        for ref, count in refs.items():
            if not ref.strip() or count > 1:
                errors.append(f"Missing or duplicate designator: {ref!r}")
        assigned: dict[tuple[str, str], set[str]] = defaultdict(set)
        numbers = {c.designator: {p.number for p in c.pins} for c in self.components}
        seen_nets: set[str] = set()
        for net in self.nets:
            if net.net_name in seen_nets or not net.net_name:
                errors.append(f"Missing or duplicate net name: {net.net_name!r}")
            seen_nets.add(net.net_name)
            for ref, pin in net.nodes:
                if ref not in refs:
                    errors.append(f"Net {net.net_name} references unknown designator {ref}")
                elif numbers[ref] and pin not in numbers[ref]:
                    errors.append(f"Net {net.net_name} references unknown pin {ref}.{pin}")
                assigned[ref, pin].add(net.net_name)
        for comp in self.components:
            for pin in comp.pins:
                if pin.net:
                    declared = assigned[comp.designator, pin.number]
                    if pin.net not in declared:
                        errors.append(
                            f"Netlist missing {comp.designator}.{pin.number} on {pin.net}"
                        )
                    declared.add(pin.net)
        by_component: dict[tuple[str, str], set[str]] = defaultdict(set)
        for (ref, pin), nets in assigned.items():
            if len(nets) > 1:
                errors.append(f"{ref}.{pin} assigned to multiple nets: {sorted(nets)}")
            for net_name in nets:
                by_component[ref, net_name].add(pin)
        series = {c.designator for c in self.components if c.is_series_passive}
        for (ref, net_name), pins in by_component.items():
            if ref in series and len(pins) > 1:
                errors.append(f"Series passive {ref} short: pins {sorted(pins)} on {net_name}")
        return errors
