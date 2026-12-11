"""User-local provider profiles. Only the private store serializes credentials."""

import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from pydantic import Field, ValidationError

from ..core.models import Model
from .provider import ProviderConfig, mask_secret


class SavedProviderStore(Model):
    active_profile: str | None = None
    profiles: dict[str, ProviderConfig] = Field(default_factory=dict)


class AtomicConfigStore:
    filename: str

    def __init__(self, config_path: Path | None = None):
        directory = Path(os.environ.get("EDA_PERSONA_CONFIG_DIR") or Path.home() / ".eda-persona")
        self.config_path = (config_path or directory / self.filename).expanduser().resolve()

    @contextmanager
    def _locked(self):
        path = self.config_path
        if any((p / ".git").exists() for p in path.parents):
            raise ValueError("Choose a provider configuration directory outside Git")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # A separate lock file survives atomic replacement by another CLI or UI process.
        with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
            lock.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    def _write(self, store):
        tmp = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.config_path.parent, delete=False
            ) as file:
                tmp = Path(file.name)
                file.write(store.model_dump_json(indent=2))
                file.flush()
                os.fsync(file.fileno())
            tmp.replace(self.config_path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def save(self, store):
        with self._locked():
            self._write(store)


class ProviderStoreManager(AtomicConfigStore):
    filename = "providers.json"

    def load(self) -> SavedProviderStore:
        try:
            return SavedProviderStore.model_validate_json(self.config_path.read_bytes())
        except FileNotFoundError:
            return SavedProviderStore()
        except ValidationError:
            raise ValueError("Invalid providers.json") from None

    def add_or_update(self, profile: ProviderConfig, set_active: bool = False):
        if not profile.name or not profile.name.strip():
            raise ValueError("Profile name is required")
        with self._locked():
            store = self.load()
            old = store.profiles.get(profile.name)
            if old:
                changes = profile.model_dump(exclude_unset=True)
                if not changes.get("api_key"):
                    changes.pop("api_key", None)
                profile = old.model_copy(update=changes)
            store.profiles[profile.name] = profile
            if set_active:
                store.active_profile = profile.name
            self._write(store)

    def remove(self, name: str) -> bool:
        with self._locked():
            store = self.load()
            if name not in store.profiles:
                return False
            del store.profiles[name]
            if store.active_profile == name:
                store.active_profile = None
            self._write(store)
            return True

    def save_models(self, profile: ProviderConfig, models: list[str]):
        with self._locked():
            store = self.load()
            if store.profiles.get(profile.name) != profile:
                raise ValueError("Profile changed during model discovery. Fetch the list again.")
            store.profiles[profile.name].models = models
            self._write(store)

    def set_active(self, name: str) -> ProviderConfig:
        with self._locked():
            store = self.load()
            if name not in store.profiles:
                raise ValueError("Unknown provider profile")
            store.active_profile = name
            self._write(store)
            return store.profiles[name]

    def get_active(self) -> ProviderConfig | None:
        store = self.load()
        return store.profiles.get(store.active_profile)

    def list_profiles(self, masked: bool = True) -> list[dict[str, Any]]:
        return [self.describe(p, masked) for p in self.load().profiles.values()]

    @staticmethod
    def describe(profile: ProviderConfig, masked: bool = True) -> dict[str, Any]:
        if not masked:
            return profile.model_dump()
        data = profile.model_dump(exclude={"api_key", "extra_headers"})
        data = {k: profile.redact(v) if isinstance(v, str) else v for k, v in data.items()}
        data["models"] = [profile.redact(name) for name in profile.models]
        key = profile.effective_key()
        return dict(data, api_key_masked=mask_secret(key), has_key=bool(key))

    def export_eval_entries(self, only_enabled: bool = True) -> list[ProviderConfig]:
        return [
            entry
            for p in self.load().profiles.values()
            if p.enabled_for_eval or not only_enabled
            for entry in p.evaluation_models()
        ]
