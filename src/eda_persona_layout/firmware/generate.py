"""Render only audited C identifiers and package-derived constants; never execute project scripts."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import Field

from ..core.revision_meta import RevisionError, StrictModel, sha256
from .pinmap import PinmapReport

TEMPLATES = Path(__file__).with_name("templates")
STARTUP = "startup_stm32f030f4p6.s"
LINKER = "STM32F030F4Px_FLASH.ld"
APP = "user/app_main.c"


class FirmwarePreferences(StrictModel):
    macro_prefix: str = Field(default="BOARD", pattern=r"^[A-Z][A-Z0-9_]{0,30}$")


def local(path: Path) -> Path:
    path = path.absolute()
    if path.resolve() != path or (path.is_file() and path.stat().st_nlink != 1):
        raise RevisionError("unsafe_path", f"固件文件不能重定向到其他位置 ({path.name})")
    return path


def write_bytes(path: Path, content: bytes):
    path = local(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        temp.write(content)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path: Path, model):
    data = json.dumps(model.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, indent=2)
    write_bytes(path, (data + "\n").encode())


def _template(name):
    return (TEMPLATES / name).read_text(encoding="utf-8").rstrip() + "\n"


def _board_sources(report, prefix):
    rows = [row for row in report.mappings if not row.reserved]
    ports = sorted({f"GPIO{row.port_pin[1]}" for row in rows})
    i2c = any(row.alternate_function for row in rows)
    header = ["#pragma once", '#include "stm32f030f4p6.h"', "", "void board_init(void);"]
    clocks = " | ".join(f"RCC_AHBENR_{port}EN" for port in ports)
    init = [
        '#include "board_pins.h"',
        "",
        "void board_init(void)",
        "{",
        f"    RCC_AHBENR |= {clocks};",
        "    (void)RCC_AHBENR;",
    ]
    if i2c:
        init += ["    RCC_APB1ENR |= RCC_APB1ENR_I2C1EN;", "    (void)RCC_APB1ENR;"]
    functions = []
    for row in rows:
        af = row.alternate_function
        name = prefix + "_" + (row.function if af else row.signal)
        port, pin, mask = name + "_PORT", name + "_PIN", name + "_MASK"
        index = int(row.port_pin[2:])
        header += [
            "",
            f"/* {row.port_pin} */",
            f"#define {port} GPIO{row.port_pin[1]}",
            f"#define {pin} {index}",
            f"#define {mask} (1u << {pin})",
        ]
        init += ["", f"    /* {row.port_pin} */"]
        if af:
            header.append(f"#define {name}_AF {int(af[2:])}")
            shift = f"(4u * ({pin} % 8u))"
            reg = f"GPIO_AFR({port}, {pin} / 8u)"
            init += [
                f"    {reg} =",
                f"        ({reg} & ~(15u << {shift})) | ({name}_AF << {shift});",
                f"    GPIO_OTYPER({port}) |= {mask};",
            ]
        else:
            setter = "board_" + row.signal.lower() + "_set"
            header.append(f"void {setter}(bool high);")
            init += [
                f"    GPIO_BSRR({port}) = {mask} << 16;",
                f"    GPIO_OTYPER({port}) &= ~{mask};",
            ]
            functions += [
                "",
                f"void {setter}(bool high)",
                "{",
                f"    GPIO_BSRR({port}) = high ? {mask} : ({mask} << 16);",
                "}",
            ]
        # Configure output type and pull first, then switch the pin into drive mode.
        shift = f"(2u * {pin})"
        mode = 2 if af else 1
        init += [
            f"    GPIO_PUPDR({port}) &= ~(3u << {shift});",
            f"    GPIO_MODER({port}) = (GPIO_MODER({port}) & ~(3u << {shift}))",
            f"        | ({mode}u << {shift});",
        ]
    if i2c:
        header += ["", "bool board_i2c1_probe(uint8_t addr);"]
        init += [
            "",
            "    /* RM0360 Rev 5 Table 75: HSI 8 MHz, 100 kHz, external pull-ups. */",
            "    I2C1_CR1 &= ~I2C_PE;",
            "    I2C1_TIMINGR = 0x10420F13u;",
            "    I2C1_CR1 |= I2C_PE;",
        ]
        functions += ["", _template("i2c_probe.c").rstrip()]
    return {
        "board_pins.h": "\n".join(header + [""]),
        "board_init.c": "\n".join(init + ["}"] + functions + [""]),
    }


def sources(report: PinmapReport, out: Path):
    if not report.can_generate:
        raise ValueError("引脚核对不通过，已阻止生成固件")
    prefs = local(out / "preferences.json")
    settings = (
        FirmwarePreferences.model_validate_json(prefs.read_bytes())
        if prefs.is_file()
        else FirmwarePreferences()
    )
    files = _board_sources(report, settings.macro_prefix)
    for name in ("stm32f030f4p6.h", STARTUP, LINKER):
        files[name] = _template(name)
    return {"generated/" + name: text.encode("ascii") for name, text in files.items()}


def generate_firmware(report: PinmapReport, out: Path) -> list[dict]:
    """Publish deterministic source files. The application is seeded once, exclusively."""
    files = sources(report, out)
    app = local(out / APP)
    app.parent.mkdir(parents=True, exist_ok=True)
    try:
        with app.open("xb") as handle:
            handle.write(_template("app_main.c").encode("ascii"))
    except FileExistsError:
        if not app.is_file():
            raise
    prefs = local(out / "preferences.json")
    if not prefs.exists():
        write_json(prefs, FirmwarePreferences())
    changes = []
    for name, content in files.items():
        path = local(out / name)
        old = path.read_bytes() if path.is_file() else None
        if old != content:
            changes.append(
                {
                    "file": name,
                    "before": sha256(old) if old is not None else None,
                    "after": sha256(content),
                }
            )
            write_bytes(path, content)
    write_json(out / "pinmap.json", report)
    return changes
