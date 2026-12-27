"""Fixed schematic templates and validated presets from enabled plugins."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Name = Annotated[str, Field(min_length=1)]


class StyleProfile(BaseModel):
    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    profile_name: Name
    description: str = ""
    wiring_style: Literal["net_label_modular", "direct_signal_flow", "hybrid"] = "net_label_modular"
    signal_flow: Literal["left_to_right", "top_to_bottom"] = "left_to_right"
    use_module_boxes: bool = True
    grid_mm: Positive = 2.54
    min_pin_stub_mm: Positive = 5.08
    module_gap_mm: Positive = 15.24
    component_pitch_x_mm: Positive = 25.4
    component_pitch_y_mm: Positive = 20.32
    power_rail_style: Literal["plus_prefix", "bare_voltage", "vcc_prefix"] = "plus_prefix"
    gnd_name: Name = "GND"
    net_naming_case: Literal["UPPER_SNAKE", "PascalCase", "preserve"] = "UPPER_SNAKE"
    preferred_passive_package: Name = "0603"
    preferred_lcsc_parts: dict[str, str] = Field(default_factory=dict)
    avoid_a4_title_block: bool = True
    show_designator: bool = True
    show_value: bool = True
    add_module_notes: bool = True


_PROFILES = {
    p.profile_name: p
    for p in (
        StyleProfile(profile_name="modular_netlabel", description="模块卡片、短引线与网络标签"),
        StyleProfile(
            profile_name="compact_signal_flow",
            description="左进右出，优先正交直连",
            wiring_style="direct_signal_flow",
            power_rail_style="bare_voltage",
            preferred_passive_package="0402",
            use_module_boxes=False,
            add_module_notes=False,
            component_pitch_y_mm=15.24,
            module_gap_mm=7.62,
        ),
        StyleProfile(
            profile_name="teaching_standard",
            description="宽间距、模块说明与规范电源标注",
            wiring_style="hybrid",
            power_rail_style="vcc_prefix",
            preferred_passive_package="0805",
            module_gap_mm=17.78,
            component_pitch_x_mm=30.48,
            component_pitch_y_mm=25.4,
        ),
    )
}


def list_builtin_profiles() -> list[str]:
    return list(_PROFILES)


def available_profiles() -> dict[str, StyleProfile]:
    from ..extensions.plugins import get_plugin_presets

    return {**_PROFILES, **get_plugin_presets()}


def get_profile(name: str) -> StyleProfile:
    if name in _PROFILES:
        return get_builtin_profile(name)
    profile = available_profiles().get(name)
    if profile is None:
        raise ValueError(f"未知或已停用的排版模板 {name}")
    return profile.model_copy(deep=True)


def get_builtin_profile(name: str) -> StyleProfile:
    if name not in _PROFILES:
        raise ValueError(f"Unknown profile {name!r}. Available: {', '.join(_PROFILES)}")
    return _PROFILES[name].model_copy(deep=True)
