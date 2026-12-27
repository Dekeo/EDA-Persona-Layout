"""Private application preferences. Model bindings refer to provider profiles by name."""

import json
from typing import Literal

from pydantic import ConfigDict, Field, ValidationError

from ..core.models import Model
from .provider import BUILTIN_PROVIDERS, ProviderConfig, ReasoningEffort, infer_vendor_from_model
from .store import AtomicConfigStore, ProviderStoreManager


class ModelRef(Model):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    profile: str = Field(min_length=1)
    model: str = Field(min_length=1)


class RoleRoutingConfig(Model):
    model_config = ConfigDict(extra="forbid")
    architect: ModelRef | None = None
    schematic: ModelRef | None = None
    placement: ModelRef | None = None
    critic: ModelRef | None = None


class AppSettings(Model):
    model_config = ConfigDict(extra="forbid")
    reasoning_effort: ReasoningEffort = "auto"
    execution_mode: Literal["single", "role_routing"] = "single"
    default_model: ModelRef | None = None
    fallback_models: list[ModelRef] = Field(default_factory=list)
    role_models: RoleRoutingConfig = Field(default_factory=RoleRoutingConfig)
    output_root: str | None = None
    lceda_edition: Literal["auto", "mainland", "international"] = "auto"
    lceda_path: str | None = None
    auto_open_in_eda: bool = False
    max_repair_rounds: int = Field(default=3, ge=1, le=5)


def resolve_model_config(ref: ModelRef, provider_manager: ProviderStoreManager) -> ProviderConfig:
    if ref.profile == "mock":
        return BUILTIN_PROVIDERS["mock"].model_copy(deep=True)
    cfg = provider_manager.load().profiles.get(ref.profile)
    if cfg is None:
        raise ValueError("Unknown provider profile")
    return cfg.model_copy(
        deep=True,
        update={"model": ref.model, "vendor": infer_vendor_from_model(ref.model, cfg.vendor)},
    )


class AppSettingsManager(AtomicConfigStore):
    filename = "settings.json"
    resolve_model_config = staticmethod(resolve_model_config)

    def load(self) -> AppSettings:
        try:
            data = json.loads(self.config_path.read_bytes())
            # Migrate only persisted bindings. Incoming settings remain strict.
            if isinstance(data, dict) and isinstance(roles := data.get("role_models"), dict):
                roles.pop("style_profiler", None)
            return AppSettings.model_validate(data)
        except FileNotFoundError:
            return AppSettings()
        except (ValidationError, json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Invalid settings.json") from None

    def save(self, store: AppSettings):
        super().save(AppSettings.model_validate(store.model_dump()))

    def save_effort(self, effort: ReasoningEffort) -> AppSettings:
        with self._locked():
            settings = AppSettings.model_validate(
                {**self.load().model_dump(), "reasoning_effort": effort}
            )
            self._write(settings)
            return settings
