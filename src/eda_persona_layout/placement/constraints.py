"""Mechanical dimensions are millimetres in the board's Y-up coordinate frame."""

from math import cos, sin, tau
from typing import Annotated, Literal

from pydantic import Field, model_validator

from ..core.models import Angle, BBox, Model, Point2D

Edge = Literal["left", "right", "top", "bottom"]
Distance = Annotated[float, Field(ge=0)]
Positive = Annotated[float, Field(gt=0)]
EDGE_ANGLE = {"left": 0, "bottom": 90, "right": 180, "top": 270}


class BoardEdgeConstraint(Model):
    designator: str
    edge: Edge
    align_flush: bool = True
    setback_mm: Distance = 0
    expected_rotation: Angle = 0
    plug_clearance_mm: Distance = 0


class MicroClusterConstraint(Model):
    name: str
    anchor_designator: str
    anchor_pin: str | None = None
    member_designators: list[str]
    max_distance_mm: Positive
    cluster_type: Literal["decoupling", "crystal", "power_loop", "general"]


class IsolationConstraint(Model):
    name: str
    group_a: list[str]
    group_b: list[str]
    min_separation_mm: Distance


class MountingKeepoutConstraint(Model):
    designator: str
    center: Point2D | None = None
    keepout_radius_mm: Positive = 3.2
    corner_hint: Literal["tl", "tr", "bl", "br", "auto"] = "auto"


def ring_offsets(count, radius):
    """Clockwise, starting half a pitch to the left of twelve o'clock."""
    for i in range(count):
        angle = (i - 0.5) * tau / count
        yield radius * sin(angle), radius * cos(angle)


class UserFacingGroupConstraint(Model):
    name: str = "top_panel_ui"
    designators: list[str] = Field(default_factory=list)
    align_axis: Literal["horizontal", "vertical", "radial"] = "horizontal"
    preferred_zone: Literal["top_edge", "bottom_edge", "front_center"] = "top_edge"
    min_pitch_mm: Distance = 5
    center_designator: str | None = None
    radius_mm: Positive | None = None

    @model_validator(mode="after")
    def check_ring(self):
        if self.align_axis == "radial" and (
            not self.center_designator
            or not self.radius_mm
            or len(self.designators) < 3
            or self.center_designator in self.designators
        ):
            raise ValueError(
                "A radial group needs a separate center, a radius and at least three members"
            )
        return self


class HeightKeepoutZone(Model):
    name: str
    bbox: BBox
    max_height_mm: Distance

    @model_validator(mode="after")
    def check_bounds(self):
        if self.bbox.width <= 0 or self.bbox.height <= 0:
            raise ValueError("Height zone requires a positive rectangular area")
        return self


class EnclosureProfile(Model):
    enclosure_name: str = "compact_handheld_box"
    primary_io_edge: Edge = "left"
    secondary_io_edge: Literal["left", "right", "top", "bottom", "none"] = "right"
    allow_bottom_placement: bool = False
    wall_thickness_mm: Positive = 2
    board_thickness_mm: Positive = 1.6
    standoff_height_mm: Positive = 2.0
    cutout_tolerance_mm: Distance = 0.4
    rail_keepout_mm: Distance = 1
    mounting_hole_keepout_radius_mm: Positive = 3.2
    max_internal_height_mm: Positive = 12
    height_keepout_zones: list[HeightKeepoutZone] = Field(default_factory=list)
    fixed_cavity: bool = False
    board_width_mm: Positive | None = None
    board_height_mm: Positive | None = None


NATIVE_COURTYARD_MM = 1.2
SOLDER_CLEARANCE_MM = 1.8


class PlacementConstraintSet(Model):
    include_enclosure: bool = True
    enclosure: EnclosureProfile = Field(default_factory=EnclosureProfile)
    edge_constraints: list[BoardEdgeConstraint] = Field(default_factory=list)
    micro_clusters: list[MicroClusterConstraint] = Field(default_factory=list)
    isolations: list[IsolationConstraint] = Field(default_factory=list)
    mounting_keepouts: list[MountingKeepoutConstraint] = Field(default_factory=list)
    user_facing_groups: list[UserFacingGroupConstraint] = Field(default_factory=list)
    min_component_clearance_mm: Distance = 0.25
    min_edge_margin_mm: Distance = 0.5
