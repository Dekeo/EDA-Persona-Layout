"""Validate local declarative bundles and expose only their declared data."""

import io
import json
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from importlib.util import find_spec
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..eda.cli_bridge import discover_lceda_editions
from ..firmware.build import discover_arm_gcc
from ..persona.profile import StyleProfile, list_builtin_profiles
from ..simulation.runner import discover_ngspice
from ..sourcing.cost import CostInputs
from .registry import (
    BUILTIN_PLUGINS,
    ID_PATTERN,
    Registry,
    asset,
    check_id,
    copy_package,
    registry_lock,
    relative_path,
)
from .skills import parse_skill


class PluginManifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    schema_version: Literal[1] = 1
    id: str = Field(pattern=ID_PATTERN)
    name: str = Field(min_length=1, max_length=80)
    version: str = Field(min_length=1, max_length=64)
    author: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=2000)
    skills: list[str] = Field(default_factory=list)
    style_presets: list[str] = Field(default_factory=list)
    price_tables: list[str] = Field(default_factory=list)

    @field_validator("schema_version", mode="before")
    @classmethod
    def schema(cls, value):
        if type(value) is not int:
            raise ValueError("schema_version 必须是整数 1")
        return value

    @field_validator("id")
    @classmethod
    def valid_id(cls, value):
        return check_id(value, user=True)

    @field_validator("name", "version")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("名称与版本不能为空")
        return value.strip()

    @field_validator("skills", "style_presets", "price_tables")
    @classmethod
    def paths(cls, values, info):
        if len(set(values)) != len(values):
            raise ValueError("清单不能重复声明同一路径")
        for name in values:
            path = relative_path(name)
            if info.field_name == "skills":
                check_id(path.name, user=True)
            elif path.suffix.lower() != ".json":
                raise ValueError(f"预设和报价表必须使用 .json 文件 {name}")
        return values


@dataclass
class Plugin:
    directory: Path
    manifest: PluginManifest
    skills: list[dict]
    presets: dict[str, StyleProfile]

    def read_table(self, name: str) -> list[dict]:
        data = json.loads(asset(self.directory, name).read_text("utf-8-sig"), parse_float=Decimal)
        if isinstance(data, list):
            data = {"price_table": data}
        quotes = CostInputs.model_validate(data).price_table
        if not quotes or len({q.lcsc_part for q in quotes}) != len(quotes):
            raise ValueError(f"{name} 请提供非空、料号唯一的 price_table")
        return [q.model_dump(mode="json") for q in quotes]

    def declared_files(self) -> Path:
        """Publish only validated assets, never bundled executables or auxiliary scripts."""
        target = self.directory.parent / "validated"
        m = self.manifest
        # Validate all prices on install, but never parse large catalogs during LLM planning.
        for name in m.price_tables:
            self.read_table(name)
        files = [
            "plugin.json",
            *(f"{name}/SKILL.md" for name in m.skills),
            *m.style_presets,
            *m.price_tables,
        ]
        for name in files:
            destination = target / relative_path(name)
            destination.parent.mkdir(parents=True, exist_ok=True)
            asset(self.directory, name).rename(destination)
        return target

    def describe(self, state):
        m = self.manifest
        return dict(
            **m.model_dump(exclude={"skills", "style_presets", "price_tables"}),
            manifest=m.model_dump(),
            enabled=m.id not in state.disabled_plugins,
            skills_count=len(self.skills),
            style_presets_count=len(self.presets),
            price_tables_count=len(m.price_tables),
            install_dir=str(self.directory),
        )


def _read_plugin(root):
    try:
        manifest = PluginManifest.model_validate_json(
            asset(root, "plugin.json").read_text("utf-8-sig")
        )
    except ValueError as exc:
        raise ValueError(f"plugin.json 清单错误 · {exc}") from exc
    skills, styles = [], {}
    for name in manifest.skills:
        folder = asset(root, name + "/SKILL.md").parent
        item = parse_skill(folder, "plugin:" + manifest.id)
        if any(other["id"] == item["id"] for other in skills):
            raise ValueError(f"Skill ID 重复 {item['id']}")
        skills.append(item)
    for name in manifest.style_presets:
        profile = StyleProfile.model_validate_json(asset(root, name).read_text("utf-8-sig"))
        key = profile.profile_name
        if (
            not key.strip()
            or len(relative_path(key).parts) != 1
            or key.lower().endswith(".json")
            or key in list_builtin_profiles()
            or key in styles
            or key == "personal"
        ):
            raise ValueError(f"风格预设名称无效或已占用 {key}")
        styles[key] = profile
    return Plugin(root, manifest, skills, styles)


def installed_plugins(registry, *, exclude=()):
    for path in registry.entries("plugins"):
        if path.name in exclude:
            continue
        plugin = _read_plugin(path)
        if path.name != plugin.manifest.id:
            raise ValueError(f"{path.name}/plugin.json 的 ID 与目录不一致")
        yield plugin


def _builtin_modules():
    editions = discover_lceda_editions()
    names = {"mainland": "嘉立创 EDA 大陆版", "international": "EasyEDA Pro 国际版"}
    detected = "、".join(names[k] for k, path in editions.items() if path)
    items = [
        ("嘉立创 / EasyEDA 客户端", detected, "在「桌面与客户端」选择版本或填写客户端路径。"),
        (
            "Arm GCC 固件编译",
            discover_arm_gcc(),
            "安装 arm-none-eabi-gcc 并设置 ARM_GCC_PATH，用于 STM32F030F4P6。",
        ),
        (
            "ngspice 仿真引擎",
            discover_ngspice(),
            "安装 ngspice 并设置 NGSPICE_PATH，用于 RC 仿真。",
        ),
        (
            "CadQuery STEP 精查",
            "cadquery" if find_spec("cadquery") else None,
            "在工作台的 Python 环境安装 eda-persona-layout[step]，用于装配检查。",
        ),
    ]
    result = [
        {"id": key, "name": name, "available": bool(found), "detected": found, "hint": hint}
        for key, (name, found, hint) in zip(BUILTIN_PLUGINS, items, strict=True)
    ]
    result[0]["editions"] = {key: bool(path) for key, path in editions.items()}
    return result


def list_plugins(*, config_dir=None):
    registry = Registry(config_dir)
    with registry_lock:
        state = registry.state()
        installed = [plugin.describe(state) for plugin in installed_plugins(registry)]
    return {"builtin": _builtin_modules(), "installed": installed, "config_dir": str(registry.root)}


def install_plugin(source_path: Path, overwrite: bool = False, *, config_dir=None):
    registry = Registry(config_dir)
    with registry.staging("plugins") as stage:
        copy_package(source_path, stage, allow_zip=True)
        # Support archives containing a single enclosing folder.
        items = list(stage.iterdir())
        if len(items) == 1 and items[0].is_dir():
            nested = stage.parent / "nested"
            items[0].rename(nested)
            stage = nested
        plugin = _read_plugin(stage)
        validated = plugin.declared_files()
        key = plugin.manifest.id
        with registry.edit() as state:
            ids = {item["id"] for item in plugin.skills}
            occupied = {p.name for p in registry.entries("skills")}
            for other in installed_plugins(registry):
                if other.manifest.id == key:
                    for item in other.skills:
                        if item["id"] not in ids:
                            state.toggle("skills", item["id"], True)
                    continue
                occupied.update(item["id"] for item in other.skills)
                if conflicts := other.presets.keys() & plugin.presets.keys():
                    raise ValueError(f"风格预设名称已占用 {sorted(conflicts)}")
            if conflicts := ids & occupied:
                raise ValueError(f"Skill ID 已占用 {sorted(conflicts)}")
            plugin.directory = registry.publish(validated, key, overwrite)
            return plugin.describe(state)


def set_plugin_enabled(plugin_id, enabled: bool, *, config_dir=None):
    registry = Registry(config_dir)
    key = check_id(plugin_id, user=True)
    with registry.edit() as state:
        path = registry.directory("plugins") / key
        if not path.is_dir():
            raise ValueError(f"未安装插件 {key}")
        plugin = _read_plugin(path)
        if plugin.manifest.id != key:
            raise ValueError("清单与安装目录不一致")
        state.toggle("plugins", key, enabled)
        return plugin.describe(state)


def remove_plugin(plugin_id, *, config_dir=None):
    registry = Registry(config_dir)
    key = check_id(plugin_id, user=True)
    with registry.edit() as state:
        plugin = _read_plugin(registry.directory("plugins") / key)
        registry.remove("plugins", key)
        state.toggle("plugins", key, True)
        for item in plugin.skills:
            state.toggle("skills", item["id"], True)
    return {"ok": True}


def _enabled_plugins(config_dir):
    registry = Registry(config_dir)
    return installed_plugins(registry, exclude=registry.state().disabled_plugins)


def get_plugin_presets(*, config_dir=None) -> dict[str, StyleProfile]:
    with registry_lock:
        return {
            name: preset for p in _enabled_plugins(config_dir) for name, preset in p.presets.items()
        }


def _price_sources(config_dir):
    for plugin in _enabled_plugins(config_dir):
        for path in plugin.manifest.price_tables:
            yield f"{plugin.manifest.id}/{path}", plugin, path


def price_table_ids(*, config_dir=None):
    with registry_lock:
        return [key for key, _, _ in _price_sources(config_dir)]


def get_plugin_price_tables(*, config_dir=None, table_id=None) -> dict[str, list[dict]]:
    with registry_lock:
        return {
            key: plugin.read_table(path)
            for key, plugin, path in _price_sources(config_dir)
            if table_id is None or key == table_id
        }


def example_archive() -> bytes:
    """A self-contained template that also exercises the real installation path."""
    manifest = PluginManifest(
        id="bench-demo",
        name="打样示例",
        version="1.0.0",
        description="测试点检查与打样预设",
        skills=["skills/probe-check"],
        style_presets=["styles/bench.json"],
        price_tables=["prices/demo.json"],
    )
    catalog = [
        {
            "lcsc_part": "C100",
            "source": "模板演示，非实际报价",
            "currency": "CNY",
            "valid_until": "2026-01-01",
            "tiers": [[1, "0.12"], [50, "0.09"]],
            "moq": 10,
            "pack_multiple": 5,
        }
    ]
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("plugin.json", manifest.model_dump_json(indent=2))
        archive.writestr(
            "skills/probe-check/SKILL.md",
            "---\nname: 测试点检查\nroles: [architect, critic]\n---\n检查调试接口邻近是否有可触及的地测试点。\n",
        )
        archive.writestr(
            "styles/bench.json",
            StyleProfile(
                profile_name="bench_demo",
                description="打样示例 · 0805",
                preferred_passive_package="0805",
            ).model_dump_json(indent=2),
        )
        archive.writestr("prices/demo.json", json.dumps(catalog, ensure_ascii=False, indent=2))
    return output.getvalue()
