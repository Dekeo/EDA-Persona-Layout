"""One revision-bound workflow for CLI and workbench. Reading a revision never writes files."""

import json
import re
from pathlib import Path

from ..core.revision_inputs import read_revision_files
from ..core.revision_meta import META_FILE, RevisionCheck, RevisionError, digest
from .build import ObservationRequest, build_firmware, inspect_build, record_observation
from .generate import generate_firmware, local, sources, write_json
from .pinmap import resolve_pins


def _evidence(folder, name):
    path = local(folder / name)
    return json.loads(path.read_bytes()) if path.is_file() else None


def _pins(folder, files):
    inputs = files.load()
    if inputs.design is None:
        raise RevisionError("missing_input", "缺少可读的工程快照或 .eprj3")
    sch = _evidence(folder, "sch_pins.json")
    pads = _evidence(folder, "pcb_pads.json")
    # Never certify generated routing estimates or compare a PCB-derived netlist with itself.
    if (
        pads is None
        and files.project
        and inputs.source == "snapshot"
        and inputs.delivery.get("mode") == "native"
    ):
        from ..eda.eprj3 import Eprj3IO

        board = Eprj3IO.read(files.project)
        pads = [{"ref": r, "pin": p, "net": n.net_name} for n in board.nets for r, p in n.nodes]
    return resolve_pins(
        inputs.design,
        sch_pins=sch,
        pcb_pads=pads,
        source_rev=files.rev,
        source_hash=digest([inputs.input_hash, sch, pads]),
    )


def _check(report, build):
    if report.status == "not_applicable":
        return RevisionCheck(status="not_applicable", reason="工程中没有 MCU")
    if not report.can_generate:
        return RevisionCheck(status="conflict", reason="；".join(e.message for e in report.errors))
    if build.stale:
        return RevisionCheck(status="stale", reason="；".join(build.stale_reasons))
    if build.compile_status == "passed":
        reason = "Arm GCC 编译通过，" + ("焊盘已核对" if report.pcb_verified else "PCB 未核实")
    else:
        reason = build.diagnostics[0].message if build.diagnostics else "尚未运行 Arm GCC"
    return RevisionCheck(status=build.compile_status, reason=reason)


def firmware_check(
    folder: Path,
    *,
    rev: int | None = None,
    out: Path | None = None,
    generate=False,
    build=False,
    earlier=(),
    previews=None,
    observation: ObservationRequest | None = None,
):
    """With rev, folder is the session root. Without it the CLI names an exact revision."""
    folder = local(folder)
    if rev is None:
        match = re.fullmatch(r"rev_([1-9][0-9]*)", folder.name)
        files = read_revision_files(folder, int(match[1]) if match else 1, direct=True)
        if match and out is None:
            earlier = [
                1,
                *(
                    int(m[1])
                    for p in folder.parent.iterdir()
                    if (m := re.fullmatch(r"rev_([1-9][0-9]*)", p.name)) and int(m[1]) < files.rev
                ),
            ]
        session = folder.parent if match else folder
    else:
        session = folder
        files = read_revision_files(session, rev)
        folder = session if rev == 1 else session / f"rev_{rev}"
    root = local(out or folder / "firmware")
    report = _pins(folder, files)
    previous = None
    if not local(root / "build.json").is_file():
        for number in sorted(earlier, reverse=True):
            older = (session if number == 1 else session / f"rev_{number}") / "firmware"
            if number < files.rev and local(older / "build.json").is_file():
                previous = older
                break
    changes = []
    if generate or build:
        if report.can_generate:
            changes = generate_firmware(report, root)
        elif report.status != "not_applicable":
            write_json(root / "pinmap.json", report)
    if observation is not None:
        if observation.rev != files.rev or observation.pinmap_hash != report.pinmap_hash:
            raise RevisionError("stale_build", "映射已变化，请重新核对固件")
        try:
            result = record_observation(
                report, root, observation.evidence, expected_elf=observation.elf_sha256
            )
        except ValueError as exc:
            raise RevisionError("invalid_observation", str(exc)) from exc
    elif build and report.can_generate:
        result = build_firmware(report, root)
    else:
        result = inspect_build(report, root, previous=previous)
    check = _check(report, result)
    if (generate or build) and files.meta:
        files.meta.checks["firmware"] = check
        write_json(folder / META_FILE, files.meta)
    preview = {}
    if report.can_generate:
        preview = {
            Path(name).name: data.decode("ascii")
            for name, data in sources(report, root).items()
            if Path(name).name in {"board_pins.h", "board_init.c"}
        }
    log = ""
    if "log" in result.artifacts:
        path = local(root / "build" / "build.log")
        if path.is_file():
            log = path.read_bytes()[:65536].decode("utf-8", errors="replace")
    return {
        "status": report.status,
        "rev": files.rev,
        "pinmap": report.model_dump(),
        "build": result.model_dump(mode="json"),
        "pcb_sync_status": report.pcb_sync_status,
        "can_deliver": report.can_deliver
        and result.compile_status == "passed"
        and not result.stale,
        "previews": previews or {},
        "sources": preview,
        "source_changes": changes,
        "build_log": log,
        "output_dir": str(root),
        "check": check.model_dump(),
    }
