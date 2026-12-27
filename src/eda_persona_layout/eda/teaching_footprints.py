"""Versioned, fictional teaching fixtures in millimetres.

This is the complete source for these two fixtures, independent of exported data.
No package here is a vendor footprint. No fallback by pin count, part number or
outline size is allowed. Terminal and land numbers are separate namespaces.
"""

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Literal

from ..core.models import DfmBaseline

TEACHING_KEY = "BoardFitTeaching"


@dataclass(frozen=True)
class TeachingPad:
    number: str
    pin: str | None
    kind: Literal["signal", "ep", "nc", "mechanical", "hole"]
    x: float
    y: float
    width: float
    height: float
    drill: float = 0.0
    shape: Literal["RECT", "ELLIPSE"] = "RECT"
    layer: int = 1
    plated: bool = True


@dataclass(frozen=True)
class TeachingFootprint:
    name: str
    package: str
    role: str
    width: float
    depth: float
    installed_height: float
    keepout_radius: float
    # The circuit is part of this teaching example. A net must be declared
    # explicitly on both the symbol terminal and the board before it is used.
    terminals: tuple[tuple[str, str, str], ...]
    pads: tuple[TeachingPad, ...]
    version: str = "1.1"
    unit: str = "mm"
    origin: tuple[float, float] = (0.0, 0.0)
    direction: str = "板顶俯视，X 向右，Y 向上，底层先反转局部 X，再逆时针旋转"

    @property
    def digest(self):
        content = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(content.encode()).hexdigest()

    @property
    def description(self):
        return f"BoardFit 教学用虚构封装 {self.package} v{self.version} SHA256 {self.digest}"

    def pad(self, number):
        return next((p for p in self.pads if p.number == number), None)

    def physical_numbers(self, pin):
        return tuple(p.number for p in self.pads if p.pin == pin)

    def assignment(self, number):
        """Custom TPadNetWire.attrsMap data, never a native pin-swap instruction."""
        pad = self.pad(number)
        return {
            "package": self.package,
            "version": self.version,
            "kind": pad.kind,
            "pin": pad.pin,
        }

    def validate(self, part):
        ref = part.designator
        if part.lcsc_part:
            raise ValueError(f"{ref} 教学封装不能用于真实料号 {part.lcsc_part}")
        if (part.name, part.package, part.role, part.width_mm, part.footprint_depth_mm) != (
            self.name,
            self.package,
            self.role,
            self.width,
            self.depth,
        ):
            raise ValueError(f"{ref} 身份或尺寸与 {self.package} 教学定义不一致")
        if not {"height_mm", "keepout_radius_mm"} <= part.model_fields_set or (
            part.height_mm,
            part.keepout_radius_mm,
        ) != (self.installed_height, self.keepout_radius):
            raise ValueError(f"{ref} 装配高度或安装禁区与 {self.package} 教学定义不一致")
        pins = [(pin.number, pin.name, pin.net) for pin in part.pins]
        if len(pins) != len(self.terminals) or set(pins) != set(self.terminals):
            raise ValueError(f"{ref} 逻辑端子或网络与 {self.package} 教学定义不一致")


SPLIT = TeachingFootprint(
    name="BoardFit 教学分接片",
    package="BF-EDU-SPLIT-V1",
    role="ic",
    width=8.0,
    depth=6.0,
    installed_height=1.5,
    keepout_radius=0.0,
    terminals=(
        ("1", "IN", "SIGNAL"),
        ("2", "RET", "RETURN"),
        ("4", "OUT", "AUX"),
        ("EP", "EP", "SPREADER"),
    ),
    pads=(
        TeachingPad("1", "1", "signal", -3.0, 2.0, 1.2, 0.8),
        TeachingPad("2", "2", "signal", -3.0, 0.0, 1.2, 0.8),
        TeachingPad("3", None, "nc", -3.0, -2.0, 1.2, 0.8),
        TeachingPad("4", "4", "signal", 3.0, -2.0, 1.2, 0.8),
        TeachingPad("5", "2", "signal", 3.0, 0.0, 1.2, 0.8),
        TeachingPad("6", None, "mechanical", 3.0, 2.0, 1.2, 0.8),
        TeachingPad("EP", "EP", "ep", 0.25, -0.25, 2.0, 2.0),
    ),
)
MOUNT = TeachingFootprint(
    name="BoardFit 教学安装孔",
    package="BF-EDU-MOUNT-V1",
    role="mounting_hole",
    width=2.8,
    depth=2.8,
    installed_height=0.0,
    keepout_radius=2.2,
    terminals=(),
    pads=(
        TeachingPad(
            "1",
            None,
            "hole",
            0.0,
            0.0,
            2.8,
            2.8,
            drill=2.4,
            shape="ELLIPSE",
            layer=12,
            plated=False,
        ),
    ),
)


def teaching_footprint(part):
    """Return only exact local definitions. Validate the instance before use."""
    return next((item for item in (SPLIT, MOUNT) if item.package == part.package), None)


def teaching_instances(design):
    result = {}
    for part in design.components:
        if spec := teaching_footprint(part):
            spec.validate(part)
            result[part.designator] = spec
        elif part.package.upper().startswith("BF-EDU-"):
            raise ValueError(f"{part.designator} 教学封装版本 {part.package} 无本地定义")
    return result


def check_teaching_fixture(design):
    """An intact teaching board has two connectors and one mounting hole.

    The drawing may rotate or mirror its instances. A missing mounting
    component or relaxed index rule must not silently redefine this exercise.
    """
    members = teaching_instances(design)
    if not members or len(members) != len(design.components):
        return
    if Counter(members.values()) != Counter({SPLIT: 2, MOUNT: 1}):
        raise ValueError("教学对照需要两件分接片和一个独立安装孔，请核对器件及安装孔清单")
    expected = {net for spec in members.values() for _, _, net in spec.terminals}
    if {net.net_name for net in design.nets} != expected:
        raise ValueError("教学对照的 NET 声明与完整端子表不符")
    for key, minimum in DfmBaseline().model_dump().items():
        if getattr(design.dfm, key) < minimum:
            raise ValueError(f"教学对照的 {key} 低于本地核验基线 {minimum:g} mm")
