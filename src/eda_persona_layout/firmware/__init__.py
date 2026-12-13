"""Local, deterministic firmware checks for the supported STM32 board."""

from .build import (
    BuildReport,
    Observation,
    build_firmware,
    discover_arm_gcc,
    inspect_build,
    record_observation,
)
from .generate import generate_firmware
from .pinmap import PinmapReport, resolve_pins

__all__ = [
    "BuildReport",
    "Observation",
    "PinmapReport",
    "build_firmware",
    "discover_arm_gcc",
    "generate_firmware",
    "inspect_build",
    "record_observation",
    "resolve_pins",
]
