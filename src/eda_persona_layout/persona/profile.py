"""Serializable schematic style preferences."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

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
        raise ValueError(f"未知或已停用的风格预设 {name}")
    return profile.model_copy(deep=True)


def get_builtin_profile(name: str) -> StyleProfile:
    if name not in _PROFILES:
        raise ValueError(f"Unknown profile {name!r}. Available: {', '.join(_PROFILES)}")
    return _PROFILES[name].model_copy(deep=True)


def save_profile(profile: StyleProfile, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(profile.model_dump_json(indent=2) + "\n", encoding="utf-8")


def load_profile(path: Path) -> StyleProfile:
    return StyleProfile.model_validate_json(path.read_text(encoding="utf-8-sig"))


def load_profile_safe(path: Path) -> tuple[StyleProfile, list[str]]:
    profile = StyleProfile(profile_name=path.stem or "fallback")
    warnings = []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise TypeError("expected an object")
    except (OSError, ValueError, TypeError) as exc:
        return profile, [f"{path}: using default profile ({exc})"]
    for name in StyleProfile.model_fields:
        if name not in data:
            warnings.append(f"{name}: missing, using default")
            continue
        try:
            setattr(profile, name, data[name])
        except ValidationError as exc:
            warnings.append(f"{name}: using default ({exc.errors()[0]['msg']})")
    warnings.extend(
        f"{k}: unknown field ignored" for k in data.keys() - StyleProfile.model_fields.keys()
    )
    return profile, warnings


PERSONAL_FIELDS = tuple(
    k for k in StyleProfile.model_fields if k not in ("profile_name", "description")
)
STYLE_LOCK = RLock()


class Preference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: Any
    enabled: bool = True
    sources: list[str] = Field(default_factory=list)
    support_count: int = Field(default=0, ge=0)
    confidence: float = Field(default=0, ge=0, le=1)
    fallback_reason: str | None = None


def default_preferences():
    default = StyleProfile(profile_name="personal")
    return {
        key: Preference(value=getattr(default, key), fallback_reason="暂无工程证据，使用默认值")
        for key in PERSONAL_FIELDS
    }


class PersonalStyle(BaseModel):
    preferences: dict[str, Preference] = Field(default_factory=default_preferences)
    history: list[dict] = Field(default_factory=list)

    def effective(self, once=None):
        # Validate stored values even if a preference is temporarily disabled.
        values = StyleProfile(
            profile_name="personal", **{k: p.value for k, p in self.preferences.items()}
        )
        result = StyleProfile(profile_name="personal")
        for k, p in self.preferences.items():
            if p.enabled:
                setattr(result, k, getattr(values, k))
        for k, value in (once or {}).items():
            if k not in PERSONAL_FIELDS:
                raise ValueError("未知个人风格项")
            setattr(result, k, value)
        return result

    def payload(self):
        return {
            **self.model_dump(),
            "profile": self.effective().model_dump(),
            "builtin_profiles": list_builtin_profiles(),
        }


def personal_path():
    return (
        Path(os.environ.get("EDA_PERSONA_CONFIG_DIR") or Path.home() / ".eda-persona")
        / "personal_style.json"
    )


def load_personal():
    path = personal_path()
    if not path.exists():
        return PersonalStyle()
    style = PersonalStyle.model_validate_json(path.read_bytes())
    style.preferences = {**default_preferences(), **style.preferences}
    style.effective()
    return style


def save_personal(style):
    style.effective()
    with STYLE_LOCK:
        path = personal_path()
        path.parent.mkdir(exist_ok=True, parents=True)
        with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf8", delete=False) as f:
            f.write(style.model_dump_json(indent=2))
        try:
            Path(f.name).replace(path)
        finally:
            Path(f.name).unlink(missing_ok=True)
    return style


def edit_personal(changes):
    with STYLE_LOCK:
        style = load_personal()
        for key, change in changes.items():
            if key not in PERSONAL_FIELDS:
                raise ValueError("未知个人风格项")
            current = style.preferences[key].model_dump()
            if not isinstance(change, dict):
                change = {"value": change}
            if (
                change.get("value", current["value"]) != current["value"]
                and "sources" not in change
            ):
                current.update(
                    sources=["手动设置"], support_count=1, confidence=1, fallback_reason=None
                )
            style.preferences[key] = Preference.model_validate({**current, **change})
        return save_personal(style)
