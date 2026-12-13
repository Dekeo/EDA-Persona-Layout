"""Bounded local imports and atomic publication shared by plugins and skills."""

import os
import re
import shutil
import stat
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from threading import RLock
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..llm.store import AtomicConfigStore

ID_PATTERN = r"^[a-z0-9][a-z0-9_-]{1,48}$"
BUILTIN_PLUGINS = (
    "builtin-eda-cli",
    "builtin-stm32-firmware",
    "builtin-spice-sim",
    "builtin-step-assembly",
)
POWER = "power-decoupling-checklist"
HAND = "hand-solder-dfm-guide"
RESERVED = {*BUILTIN_PLUGINS, POWER, HAND, "eda-persona-layout"}
MAX_BYTES = 10 * 1024 * 1024
MAX_ENTRIES = 1024
registry_lock = RLock()


class ExtensionExists(ValueError):
    """Only an existing user installation can be replaced with explicit confirmation."""


def check_id(value: str, *, user=False) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(ID_PATTERN, value)
        or PureWindowsPath(value).is_reserved()
    ):
        raise ValueError("ID 需为 2–49 位小写字母、数字、_ 或 -，以字母或数字开头，不能是设备名")
    if user and value in RESERVED:
        raise ValueError(f"不能覆盖或删除内置扩展 {value}")
    return value


def relative_path(name: str) -> Path:
    # Reject Windows drive letters, ADS, UNC, short-name and trailing-dot aliases
    # even when the archive is imported on a POSIX host.
    parts = name.split("/")
    if len(parts) > 32 or any(
        not p
        or p.endswith((" ", "."))
        or PureWindowsPath(p).is_reserved()
        or re.search(r'[\\:<>|"?*~\x00-\x1f]', p)
        for p in parts
    ):
        raise ValueError(f"不安全的相对路径 {name!r}")
    return Path(*parts)


def reject_link(path: Path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f"不允许符号链接或重解析点 {path.name}")


def asset(root: Path, name: str) -> Path:
    path = root
    reject_link(path)
    for part in relative_path(name).parts:
        path = path / part
        reject_link(path)
    if not path.is_file():
        raise ValueError(f"缺少文件 {name}")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"文件超过 10 MB 限制 {name}")
    return path


class ExtensionState(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    disabled_plugins: list[str] = Field(default_factory=list)
    disabled_skills: list[str] = Field(default_factory=lambda: [HAND])

    def toggle(self, kind: str, key: str, enabled: bool):
        if type(enabled) is not bool:
            raise ValueError("enabled 必须为布尔值")
        items = self.disabled_plugins if kind == "plugins" else self.disabled_skills
        if enabled and key in items:
            items.remove(key)
        if not enabled and key not in items:
            items.append(key)


class Registry(AtomicConfigStore):
    filename = "extensions_state.json"

    def __init__(self, config_dir=None):
        root = Path(
            config_dir or os.getenv("EDA_PERSONA_CONFIG_DIR") or Path.home() / ".eda-persona"
        )
        self.root = root.expanduser().resolve()
        reject_link(self.root / self.filename)
        super().__init__(self.root / self.filename)

    def directory(self, kind: str) -> Path:
        path = self.root / kind
        reject_link(path)
        return path

    def entries(self, kind: str):
        path = self.directory(kind)
        if path.is_dir():
            for child in sorted(path.iterdir()):
                if re.fullmatch(ID_PATTERN, child.name):
                    reject_link(child)
                    if child.is_dir():
                        yield child

    def state(self):
        try:
            return ExtensionState.model_validate_json(self.config_path.read_bytes())
        except FileNotFoundError:
            return ExtensionState()

    @contextmanager
    def edit(self):
        # Serialize read-modify-write across CLI processes as well as HTTP threads.
        with registry_lock, self._locked():
            state = self.state()
            yield state
            self._write(state)

    @contextmanager
    def staging(self, kind: str):
        parent = self.directory(kind)
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".incoming-", dir=parent) as temp:
            stage = Path(temp) / "contents"
            stage.mkdir()
            yield stage

    def publish(self, stage: Path, key: str, overwrite: bool):
        if type(overwrite) is not bool:
            raise TypeError("overwrite 必须为布尔值")
        destination = stage.parent.parent / check_id(key, user=True)
        reject_link(destination)
        backup = stage.parent / "previous"
        if destination.exists():
            if not overwrite:
                raise ExtensionExists(f"{key} 已存在，更新时需确认覆盖")
            destination.rename(backup)
        try:
            stage.rename(destination)
        except OSError:
            if backup.exists():
                backup.rename(destination)
            raise
        return destination

    def remove(self, kind: str, key: str):
        path = self.directory(kind) / check_id(key, user=True)
        reject_link(path)
        if not path.is_dir():
            raise ValueError(f"未安装 {key}")
        shutil.rmtree(path)


def copy_package(source: Path, stage: Path, *, allow_zip=False):
    """Stream every member into a private tree. Never use archive extraction or execute files."""
    source = source.expanduser()
    reject_link(source)
    seen = set()
    remaining = MAX_BYTES

    def copy(name, stream=None):
        nonlocal remaining
        target = stage / relative_path(name)
        if name.casefold() in seen or len(seen) >= MAX_ENTRIES:
            raise ValueError(f"包内路径重复或条目超过 {MAX_ENTRIES} 个 {name}")
        seen.add(name.casefold())
        if stream is None:
            target.mkdir(parents=True, exist_ok=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            while chunk := stream.read(min(65536, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("扩展包解压后超过 10 MB 限制")
                out.write(chunk)

    if source.is_dir():
        if stage.is_relative_to(source.resolve()):
            raise ValueError("源目录不能包含扩展安装目录")
        for path in source.rglob("*"):
            reject_link(path)
            name = path.relative_to(source).as_posix()
            if path.is_dir():
                copy(name)
            elif path.is_file():
                with path.open("rb") as stream:
                    copy(name, stream)
            else:
                raise ValueError(f"不允许特殊文件 {name}")
        return
    if not allow_zip or source.suffix.lower() != ".zip" or not source.is_file():
        raise ValueError("请提供本地插件目录或 .zip 文件" if allow_zip else "请选择 Skill 目录")
    if source.stat().st_size > MAX_BYTES:
        raise ValueError("扩展包超过 10 MB 限制")
    try:
        with zipfile.ZipFile(source) as archive:
            for entry in archive.infolist():
                if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ValueError("仅支持存储或 Deflate 压缩的 ZIP 文件")
                kind = stat.S_IFMT(entry.external_attr >> 16)
                if kind not in (0, stat.S_IFDIR, stat.S_IFREG) or entry.external_attr & 0x400:
                    raise ValueError(f"压缩包内禁止链接和特殊文件 {entry.filename}")
                if entry.orig_filename != entry.filename or entry.flag_bits & 1:
                    raise ValueError("压缩包含非法文件名或加密文件")
                if entry.file_size > remaining:
                    raise ValueError("扩展包解压后超过 10 MB 限制")
                if entry.is_dir():
                    copy(entry.filename[:-1])
                else:
                    with archive.open(entry) as stream:
                        copy(entry.filename, stream)
    except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error) as exc:
        raise ValueError("无效或损坏的 .zip 插件包") from exc
