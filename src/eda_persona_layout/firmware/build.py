"""Isolated Arm GCC builds and evidence bound to a concrete mapping and source set."""

import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field

from ..core.revision_meta import StrictModel, sha256
from .generate import APP, LINKER, STARTUP, local, sources, write_bytes, write_json
from .pinmap import PinmapReport

INSTALL = "未找到可用的 arm-none-eabi-gcc。请安装 Arm GNU Toolchain，将 ARM_GCC_PATH 指向编译器或将 bin 加入 PATH。"
OUTPUTS = {"elf": "build/firmware.elf", "map": "build/firmware.map", "log": "build/build.log"}
Verification = Literal["not_verified", "passed", "failed"]


class Diagnostic(StrictModel):
    file: str | None = None
    line: int | None = None
    message: str


class Observation(StrictModel):
    board_id: str = Field(min_length=1, max_length=100)
    address: int | None = Field(default=None, ge=0, le=127)
    ack: bool | None = None
    observation: str = Field(min_length=1, max_length=4096)
    hardware_passed: bool | None = None


class ObservationRequest(StrictModel):
    rev: int = Field(ge=1)
    pinmap_hash: str = Field(pattern="^[a-f0-9]{64}$")
    elf_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    evidence: Observation


class BuildReport(StrictModel):
    rev: int | None
    pinmap_hash: str
    pins: dict[str, tuple[str, str]]
    clock: dict
    compiler_version: str | None
    exit_code: int | None = None
    artifacts: dict[str, dict[str, str]] = Field(default_factory=dict)
    source_hashes: dict[str, str] = Field(default_factory=dict)
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    stale: bool = False
    stale_reasons: list[str] = Field(default_factory=list)
    mapping_status: Literal["valid", "stale", "conflict"] = "valid"
    compile_status: Literal["not_run", "passed", "failed"] = "not_run"
    bench_comm_status: Verification = "not_verified"
    hardware_run_status: Verification = "not_verified"
    observation: Observation | None = None


def discover_arm_gcc() -> str | None:
    override = os.environ.get("ARM_GCC_PATH")
    name = "arm-none-eabi-gcc" + (".exe" if os.name == "nt" else "")
    if override:
        path = Path(override).expanduser()
        if path.is_dir():
            path = path / name
        return str(path.resolve()) if path.is_file() else None
    return shutil.which(name)


def _run(args, cwd=None):
    return subprocess.run(
        args,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=60 if cwd else 5,
        stdin=subprocess.DEVNULL,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "LC_ALL": "C", "SOURCE_DATE_EPOCH": "0"},
    )


def compiler_version(gcc):
    if gcc:
        try:
            result = _run([gcc, "--version"])
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip().splitlines()[0]
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None


def _manifest(report, version):
    return BuildReport(
        rev=report.source_rev,
        pinmap_hash=report.pinmap_hash,
        compiler_version=version,
        pins={m.signal: (f"{m.mcu_ref}.{m.physical_pin}", m.port_pin) for m in report.mappings},
        clock=report.clock,
        mapping_status="valid" if report.can_generate else "conflict",
    )


def _diagnostics(log):
    rows = []
    # GNU ld prefixes file:line with the linker and object name. GCC adds a column.
    for line in log.replace("\\", "/").splitlines():
        match = re.search(r"((?:user|generated)/[^:]+):(\d+)(?::\d+)?:\s*(.+)", line)
        if match:
            file, number, message = match.groups()
            rows.append(Diagnostic(file=file, line=int(number), message=message))
    return rows


def _artifact(build, root, key, content):
    name = OUTPUTS[key]
    write_bytes(root / name, content)
    build.artifacts[key] = {"path": name, "sha256": sha256(content)}


def _compile(gcc, stage, build):
    flags = [gcc, "-mcpu=cortex-m0", "-mthumb"]
    # Fixed object names and relative paths keep the map independent of the staging directory.
    commands = [
        [
            *flags,
            "-Os",
            "-Wall",
            "-Wextra",
            "-g1",
            "-ffreestanding",
            "-fno-ident",
            "-fdebug-prefix-map=" + str(stage) + "=.",
            "-Igenerated",
            "-c",
            "generated/board_init.c",
            APP,
            "generated/" + STARTUP,
        ],
        [
            *flags,
            "-nostdlib",
            "-T",
            "generated/" + LINKER,
            "-Wl,--build-id=none,-Map=firmware.map",
            Path(STARTUP).stem + ".o",
            "board_init.o",
            "app_main.o",
            "-lgcc",
            "-o",
            "firmware.elf",
        ],
    ]
    log = ""
    for command in commands:
        result = _run(command, stage)
        log += result.stdout.replace(str(stage), ".")
        build.exit_code = result.returncode
        if result.returncode != 0:
            break
    build.diagnostics = _diagnostics(log)
    if build.exit_code:
        if not build.diagnostics:
            build.diagnostics.append(Diagnostic(message=log.strip() or "Arm GCC 执行失败"))
        return log
    for ext in ("elf", "map"):
        file = local(stage / ("firmware." + ext))
        if not file.is_file() or not file.stat().st_size:
            message = f"编译器未生成非空 {file.name}"
            build.diagnostics.append(Diagnostic(message=message))
            return log + message
    build.compile_status = "passed"
    return log + "Arm GCC: firmware.elf + firmware.map\n"


def build_firmware(report: PinmapReport, out: Path) -> BuildReport:
    """Always build in a fresh directory. Publish both outputs or neither."""
    root = local(out)
    gcc = discover_arm_gcc() if report.can_generate else None
    build = _manifest(report, compiler_version(gcc))
    root.mkdir(parents=True, exist_ok=True)
    for relative in OUTPUTS.values():
        local(root / relative).unlink(missing_ok=True)
    if not report.can_generate or not build.compiler_version:
        log = INSTALL if report.can_generate else "存在映射冲突，已阻止编译"
        build.diagnostics.append(Diagnostic(message=log))
    else:
        build.compile_status = "failed"
        try:
            expected = sources(report, root)
            with TemporaryDirectory(dir=root) as temp:
                stage = Path(temp)
                for name in [*expected, APP]:
                    content = local(root / name).read_bytes()
                    if name in expected and expected[name] != content:
                        raise ValueError(f"{name} 与当前映射或模板不一致，请重新生成")
                    build.source_hashes[name] = sha256(content)
                    write_bytes(stage / name, content)
                log = _compile(gcc, stage, build)
                if build.compile_status == "passed":
                    for key in ("elf", "map"):
                        _artifact(build, root, key, (stage / f"firmware.{key}").read_bytes())
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            build.compile_status = "failed"
            build.artifacts.clear()
            log = "Arm GCC 执行超时" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
            build.diagnostics.append(Diagnostic(message=log))
    _artifact(build, root, "log", log.encode())
    write_json(root / "build.json", build)
    return build


def _changed_pins(previous, current):
    messages = []
    for signal in sorted(previous.keys() | current.keys()):
        a, b = previous.get(signal, ["—", "—"]), current.get(signal, ["—", "—"])
        if a != b:
            messages.append(f"{signal} · {a[0]} → {b[0]} · {a[1]} → {b[1]}")
    return messages or ["引脚功能或对端连接变更"]


def inspect_build(report: PinmapReport, out: Path, *, previous: Path | None = None) -> BuildReport:
    """A read-only projection. Never promote a previous revision's files to current artifacts."""
    current = _manifest(report, compiler_version(discover_arm_gcc()))
    manifest = local(out / "build.json")
    if not manifest.is_file() and previous is not None:
        manifest = local(previous / "build.json")
    if not manifest.is_file():
        if not current.compiler_version:
            current.diagnostics.append(Diagnostic(message=INSTALL))
        return current
    try:
        old = BuildReport.model_validate_json(manifest.read_bytes())
    except ValueError:
        current.stale = True
        current.stale_reasons = ["旧构建清单无法校验"]
        if report.can_generate:
            current.mapping_status = "stale"
        return current
    reasons = []
    if old.pinmap_hash != current.pinmap_hash:
        reasons.extend(_changed_pins(old.pins, current.pins))
    if old.clock != current.clock:
        reasons.append(f"时钟变更 {old.clock} → {current.clock}")
    if old.compiler_version != current.compiler_version:
        reasons.append(
            f"Arm GCC {old.compiler_version or '未安装'} → {current.compiler_version or '未安装'}"
        )
    inherited = manifest.parent != out.absolute() or old.rev != report.source_rev
    if old.compile_status == "passed" and not inherited and report.can_generate:
        if old.exit_code != 0 or not old.compiler_version:
            reasons.append("旧构建缺少有效的编译器和退出码记录")
        expected = sources(report, out)
        for name in [*expected, APP]:
            path = local(out / name)
            hashed = sha256(path.read_bytes()) if path.is_file() else None
            if (
                old.source_hashes.get(name) != hashed
                or not hashed
                or (name in expected and hashed != sha256(expected[name]))
            ):
                reasons.append(f"{name} 已变更或缺失")
        for key, name in OUTPUTS.items():
            path = local(out / name)
            artifact = old.artifacts.get(key, {})
            if (
                not path.is_file()
                or not path.stat().st_size
                or artifact.get("path") != name
                or artifact.get("sha256") != sha256(path.read_bytes())
            ):
                reasons.append(f"{name} 已变更或缺失")
    if not reasons and not inherited and report.can_generate:
        return old
    current.stale = bool(reasons)
    current.stale_reasons = reasons
    if reasons and report.can_generate:
        current.mapping_status = "stale"
    if not current.compiler_version:
        current.diagnostics.append(Diagnostic(message=INSTALL))
    return current


def record_observation(
    report: PinmapReport, out: Path, evidence: Observation, *, expected_elf: str | None = None
) -> BuildReport:
    """Attach explicit bench evidence to this build only. No serial or flashing operations."""
    build = inspect_build(report, out)
    if build.compile_status != "passed" or (
        expected_elf and build.artifacts["elf"]["sha256"] != expected_elf
    ):
        raise ValueError("观测记录需要对应当前版本的有效构建")
    if evidence.ack is not None and evidence.address is None:
        raise ValueError("I2C 应答记录需要从机地址")

    def status(value):
        return "not_verified" if value is None else "passed" if value else "failed"

    build.observation = evidence
    build.bench_comm_status = status(evidence.ack)
    build.hardware_run_status = status(evidence.hardware_passed)
    write_json(out / "build.json", build)
    return build
