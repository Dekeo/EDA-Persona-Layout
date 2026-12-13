"""Read-only revision input discovery. Hash the current bytes even on a cache hit."""

import json
import re
from dataclasses import dataclass
from math import cos, radians, sin
from pathlib import Path
from typing import Literal

from ..placement.enclosure_handoff import EnclosureSpec
from .models import CircuitDesign, ComponentSpec
from .revision_meta import (
    RevisionError,
    RevisionMeta,
    SnapshotDesign,
    digest,
    read_revision_meta,
    sha256,
)
from .units import api_angle_to_file_angle, pcb_mil_to_mm

SNAPSHOT = "design_snapshot.json"
ENCLOSURE = "enclosure_spec.json"
TRACE = "workflow_trace.json"


@dataclass(frozen=True)
class RevisionInputs:
    rev: int
    source: Literal["snapshot", "eprj3_readback", "missing"]
    input_hash: str
    design: CircuitDesign | None
    include_enclosure: bool | None
    enclosure: EnclosureSpec | None
    delivery: dict
    missing_inputs: list[str]
    integrity_warnings: list[str]


def index_parts(design: CircuitDesign, rev: int) -> dict[str, ComponentSpec]:
    result = {}
    for part in design.components:
        ref = part.designator
        if ref in result:
            raise RevisionError("duplicate_designator", f"v{rev} 重复位号 {ref}")
        if not ref.strip():
            raise RevisionError("invalid_designator", f"v{rev} 存在空位号")
        result[ref] = part
    return result


def _readback(project: Path, rev: int, *, strict=False):
    from ..eda.eprj3 import Eprj3IO, _parts

    # Eprj3IO converts SCH and PCB coordinates to mm and validates document identities.
    exported = Eprj3IO.read(project)
    source = exported._eprj3_source
    design = SnapshotDesign.model_validate(exported.model_dump())
    parts = index_parts(design, rev)
    for error in source.errors:
        if error.startswith("Duplicate schematic designator:"):
            raise RevisionError("duplicate_designator", f"v{rev} {error}")
        if strict:
            raise RevisionError("readback_error", f"v{rev} {error}")
    offsets = source.index.get("metadata", {}).get("nativeCenterOffsetsMil", {})
    # Read angles before the placement model's 90-degree rounding. TMPcbComponent.angle
    # is already CCW. Schematic rotation uses the same inverse as Eprj3IO.read.
    for kind in ("SCH_PAGE", "PCB"):
        for _, body, attrs in _parts(source.main(kind)):
            part = parts.get(attrs.get("Designator"))
            if part is None:
                continue
            if kind == "PCB":
                part.pcb_rotation = float(body.get("angle", 0)) % 360
                # Native footprint origins need the unrounded angle for the centre offset too.
                if part.pcb_rotation % 90 and part.designator in offsets:
                    x, y = offsets[part.designator]
                    if part.layer == "bottom":
                        x = -x
                    angle = radians(part.pcb_rotation)
                    part.pcb_pos.x = pcb_mil_to_mm(body["x"] + x * cos(angle) - y * sin(angle))
                    part.pcb_pos.y = pcb_mil_to_mm(body["y"] + x * sin(angle) + y * cos(angle))
            else:
                part.sch_rotation = api_angle_to_file_angle(float(body.get("rotation") or 0))
            part.attributes = {**getattr(part, "attributes", {}), **attrs}
    return design


def _object(data: bytes | None) -> dict:
    try:
        obj = json.loads(data) if data else {}
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


@dataclass(frozen=True)
class RevisionFiles:
    rev: int
    meta: RevisionMeta | None
    project: Path | None
    data: dict[str, bytes]
    hashes: dict[str, str]

    def pcb_readback(self):
        """Independently read saved poses even when a design snapshot exists."""
        return _readback(self.project, self.rev, strict=True) if self.project else None

    @property
    def input_hash(self) -> str:
        # Mutable UI history, timestamps, other revisions and the cache are outside this set.
        return digest([self.hashes, self.meta.include_enclosure if self.meta else None])

    def load(self) -> RevisionInputs:
        missing, warnings = [], []
        if self.meta:
            for name in sorted(self.hashes.keys() | self.meta.raw_hashes.keys()):
                if self.hashes.get(name) != self.meta.raw_hashes.get(name):
                    warnings.append(f"v{self.rev} published hash changed: {name}")
        source, design = "missing", None
        if SNAPSHOT in self.data:
            try:
                design = SnapshotDesign.model_validate_json(self.data[SNAPSHOT])
            except ValueError:
                warnings.append(f"v{self.rev} invalid {SNAPSHOT}")
            if design and design.components:
                source = "snapshot"
        if source == "missing" and self.project:
            try:
                design = _readback(self.project, self.rev)
            except RevisionError:
                raise
            except (OSError, ValueError, TypeError, KeyError):
                warnings.append(f"v{self.rev} invalid eprj3")
            if design and design.components:
                source = "eprj3_readback"
        if source == "missing":
            design = None
            missing.append(f"v{self.rev}: {SNAPSHOT} or readable .eprj3")
        else:
            index_parts(design, self.rev)

        trace = _object(self.data.get(TRACE))
        delivery = trace.get("delivery")
        if not isinstance(delivery, dict):
            delivery = trace
        spec = _object(self.data.get(ENCLOSURE))
        flags = (
            self.meta.include_enclosure if self.meta else None,
            delivery.get("include_enclosure"),
            design.metadata.get("include_enclosure") if design else None,
        )
        include = next((v for v in flags if isinstance(v, bool)), None)
        if include is None and spec.get("mode") == "bare_board":
            include = False
        enclosure = None
        if include is not False:
            try:
                enclosure = EnclosureSpec.model_validate(spec)
                include = True
            except ValueError:
                missing.append(f"v{self.rev}: {ENCLOSURE}")
        return RevisionInputs(
            self.rev,
            source,
            self.input_hash,
            design,
            include,
            enclosure,
            delivery,
            missing,
            warnings,
        )


def _local(path: Path) -> Path:
    if path.resolve() != path:
        raise RevisionError("unsafe_path", f"版本输入不能指向其他目录 ({path.name})")
    return path


def _reserved(path: Path) -> bool:
    return path.name == "diffs" or re.fullmatch(r"rev_[0-9]+", path.name) is not None


def _project_files(project: Path):
    # Check each directory before descending, including Windows junctions. A project
    # at the session root must never absorb sibling revisions into its own hash.
    pending = [project]
    while pending:
        folder = pending.pop()
        for path in sorted(folder.iterdir()):
            if folder == project and _reserved(path):
                continue
            _local(path)
            if path.is_dir():
                pending.append(path)
            elif path.suffix.lower() in {".eprj3", ".esch2", ".epcb2", ".ecfg", ".epan2", ".evar"}:
                yield path


def read_revision_files(session_dir: Path, rev: int, *, direct: bool = False) -> RevisionFiles:
    """Web revisions are confined to one session. CLI arguments name the two folders directly."""
    if type(rev) is not int or rev < 1:
        raise RevisionError("invalid_revision", f"无效版本号 {rev}")
    session = _local(Path(session_dir).absolute())
    folder = session if direct or rev == 1 else _local(session / f"rev_{rev}")
    if not folder.is_dir():
        raise RevisionError("revision_not_found", f"未找到版本 v{rev}")
    if direct:
        meta = read_revision_meta(folder)
        if meta:
            rev = meta.rev
    else:
        meta = read_revision_meta(folder, run_id=session.name, rev=rev)
    names = (
        SNAPSHOT,
        ENCLOSURE,
        TRACE,
        "critic_report.json",
        "style_profile.json",
        "sch_preview.svg",
        "pcb_preview.svg",
        "enclosure_preview.svg",
        "enclosure_shell.scad",
    )
    data, hashes = {}, {}
    for name in names:
        path = _local(folder / name)
        if path.is_file():
            content = path.read_bytes()
            hashes[name] = sha256(content)
            if name in (SNAPSHOT, ENCLOSURE, TRACE):
                data[name] = content
    projects = []
    for path in [folder, *sorted(folder.iterdir())]:
        if path != folder and (not path.is_dir() or _reserved(path)):
            continue
        if (path / f"{path.name}.eprj3").is_file():
            projects.append(_local(path))
    if len(projects) > 1:
        raise RevisionError("ambiguous_project", f"v{rev} 包含多个工程")
    project = projects[0] if projects else None
    if project:
        for path in _project_files(project):
            hashes[path.relative_to(folder).as_posix()] = sha256(path.read_bytes())
    return RevisionFiles(rev, meta, project, data, hashes)
