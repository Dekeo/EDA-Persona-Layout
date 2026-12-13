"""Skill documents, role-specific prompt budgets, and external host distribution."""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .. import skill_install
from .registry import HAND, POWER, Registry, asset, check_id, copy_package, registry_lock

Role = Literal["architect", "critic"]
BUDGET = 4000
BUILTINS = Path(__file__).with_name("builtin_skills")


class SkillHeader(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True, coerce_numbers_to_str=True)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    version: str = Field(default="1.0.0", min_length=1, max_length=64)
    roles: list[Role] = Field(default_factory=lambda: ["architect"], min_length=1, max_length=2)


def parse_skill(folder: Path, source: str, *, key=None) -> dict:
    key = check_id(key or folder.name, user=source != "builtin")
    path = asset(folder, "SKILL.md")
    if path.stat().st_size > 256 * 1024:
        raise ValueError(f"{key}/SKILL.md 超过 256 KB")
    content = path.read_text(encoding="utf-8-sig")
    body, fields = content, {}
    if content.startswith("---\n"):
        lines = content.splitlines(keepends=True)
        try:
            end = next(i for i, line in enumerate(lines[1:], 1) if line.rstrip() == "---")
            header = "".join(lines[1:end])
            if len(header) > 8192 or any(
                isinstance(t, yaml.tokens.AliasToken) for t in yaml.scan(header)
            ):
                raise ValueError
            fields = yaml.safe_load(header) or {}
            if not isinstance(fields, dict):
                raise TypeError
            body = "".join(lines[end + 1 :])
        except (StopIteration, TypeError, ValueError, RecursionError, yaml.YAMLError) as exc:
            raise ValueError(f"{key}/SKILL.md 的 YAML 头无效") from exc
    meta = SkillHeader.model_validate({"name": key, **fields})
    body = body.strip()
    if not body or "\x00" in content or len(set(meta.roles)) != len(meta.roles):
        raise ValueError(f"{key}/SKILL.md 需要非空正文和不重复的角色")
    return dict(
        id=key,
        source=source,
        **meta.model_dump(),
        content=content,
        body=body,
        chars=len(body),
        content_chars=len(content),
    )


def _documents(registry, *, active_only=False):
    from .plugins import installed_plugins

    state = registry.state()
    documents = [parse_skill(BUILTINS / key, "builtin") for key in (POWER, HAND)]
    for path in registry.entries("skills"):
        documents.append(parse_skill(path, "user"))
    for plugin in installed_plugins(
        registry, exclude=state.disabled_plugins if active_only else ()
    ):
        documents.extend(plugin.skills)
    for item in documents:
        enabled = item["id"] not in state.disabled_skills
        source, _, plugin_id = item["source"].partition(":")
        blocked = source == "plugin" and plugin_id in state.disabled_plugins
        item.update(
            enabled=enabled,
            effective_enabled=enabled and not blocked,
            disabled_reason="plugin_disabled" if blocked else None if enabled else "skill_disabled",
        )
    return documents


def list_skills(*, config_dir=None):
    with registry_lock:
        return [
            {k: v for k, v in item.items() if k not in ("body", "content")}
            for item in _documents(Registry(config_dir))
        ]


def get_skill(skill_id, *, config_dir=None):
    check_id(skill_id)
    with registry_lock:
        for item in _documents(Registry(config_dir)):
            if item["id"] == skill_id:
                return item
    raise ValueError(f"未找到 Skill {skill_id}")


def set_skill_enabled(skill_id, enabled: bool, *, config_dir=None):
    with Registry(config_dir).edit() as state:
        get_skill(skill_id, config_dir=config_dir)
        state.toggle("skills", skill_id, enabled)
    return get_skill(skill_id, config_dir=config_dir)


def _install(registry, stage, key, overwrite):
    parse_skill(stage, "user", key=key)
    with registry.edit():
        if any(item["id"] == key and item["source"] != "user" for item in _documents(registry)):
            raise ValueError(f"不能覆盖内置或插件 Skill {key}")
        registry.publish(stage, key, overwrite)
    return get_skill(key, config_dir=registry.root)


def import_skill_from_dir(path: Path, overwrite: bool = False, *, config_dir=None):
    registry = Registry(config_dir)
    key = check_id(path.name, user=True)
    with registry.staging("skills") as stage:
        copy_package(path, stage)
        return _install(registry, stage, key, overwrite)


def create_custom_skill(
    skill_id, name, description, roles, body, overwrite: bool = False, *, config_dir=None
):
    key = check_id(skill_id, user=True)
    meta = SkillHeader(name=name, description=description, roles=roles)
    if not isinstance(body, str) or not body.strip():
        raise ValueError("请输入 Skill 正文")
    header = yaml.safe_dump(meta.model_dump(), allow_unicode=True, sort_keys=False)
    registry = Registry(config_dir)
    with registry.staging("skills") as stage:
        (stage / "SKILL.md").write_text(f"---\n{header}---\n{body.strip()}\n", encoding="utf-8")
        return _install(registry, stage, key, overwrite)


def remove_skill(skill_id, *, config_dir=None):
    registry = Registry(config_dir)
    with registry.edit() as state:
        if get_skill(skill_id, config_dir=config_dir)["source"] != "user":
            raise ValueError("只能删除本地 Skill，插件附带的 Skill 请随插件卸载")
        registry.remove("skills", skill_id)
        state.toggle("skills", skill_id, True)
    return {"ok": True}


def _context(documents, role, max_chars):
    active = []
    text = ""
    for item in documents:
        if not item["effective_enabled"] or role not in item["roles"]:
            continue
        heading = f"\n\n[Skill {item['id']} · {item['name']}]\n"
        room = max_chars - len(text) - len(heading)
        if room <= 0:
            break
        text += heading + item["body"][:room]
        active.append({field: item[field] for field in ("id", "name", "source", "roles")})
    return active, text


def collect_active_skill_context(
    role: Role, *, config_dir=None, max_chars=BUDGET
) -> tuple[list[dict], str]:
    with registry_lock:
        return _context(_documents(Registry(config_dir), active_only=True), role, max_chars)


def workflow_skills(*, config_dir=None):
    """Freeze both role prompts and their trace together for the entire run, including retries."""
    with registry_lock:
        docs = _documents(Registry(config_dir), active_only=True)
    architect, design = _context(docs, "architect", BUDGET)
    critic, review = _context(docs, "critic", BUDGET)
    active = {item["id"]: item for item in architect + critic}
    return list(active.values()), design, review


def list_host_skill_targets():
    targets = []
    for host, parent in skill_install.HOSTS.items():
        path = Path.home() / parent / skill_install.NAME
        targets.append(
            {"target": host, "path": str(path), "installed": (path / "SKILL.md").is_file()}
        )
    return targets


def install_bundled_skill(target, dest=None, force=True):
    if type(force) is not bool:
        raise ValueError("force 必须为布尔值")
    return skill_install.install_skill(target, Path(dest) if dest else None, force)
