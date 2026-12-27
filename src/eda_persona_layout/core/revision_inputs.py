"""Read-only revision input discovery. Hash the current bytes even on a cache hit."""

import json
import re
from dataclasses import dataclass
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
from .units import api_angle_to_file_angle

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
    # None denotes snapshot-only evidence. An empty dict marks unreadable PCB data.
    saved_copper: dict | None = None
    # Preserve the historical snapshot for review/verification. Only the diff
    # overlays these independently read poses and PCB endpoints.
    saved_pcb: CircuitDesign | None = None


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
    # Eprj3IO already reads arbitrary PCB angles and rotates native centre offsets.
    # Only schematic symbols snap to quarter turns in the placement model.
    for kind in ("SCH_PAGE", "PCB"):
        for _, body, attrs in _parts(source.main(kind)):
            part = parts.get(attrs.get("Designator"))
            if part is None:
                continue
            if kind == "SCH_PAGE":
                part.sch_rotation = api_angle_to_file_angle(float(body.get("rotation") or 0))
            part.attributes = {**getattr(part, "attributes", {}), **attrs}
    return design


def _object(data: bytes | None) -> dict:
    try:
        obj = json.loads(data) if data else {}
    except ValueError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _read_geometry(project, rev, warnings, *, native_delivery=None):
    from ..eda.eprj3 import Eprj3IO
    from ..eda.saved_pads import Footprints
    from ..placement.autorouter import DisconnectedNet, Pad, verify_copper_paths
    from ..placement.copper_clearance import drill_overlaps

    saved = None
    try:
        saved = Eprj3IO.read(project)
        source = saved._eprj3_source
        if source.errors:
            warnings.extend(f"v{rev} {e}" for e in source.errors)
            return saved, {}
        planes = native_delivery is not None and any(source.main("PCB").active("POUR"))
        if planes:
            copper = Eprj3IO.read_native_delivery_copper(saved, native_delivery)
        else:
            copper = Eprj3IO.read_copper(saved)
        indexed = saved.metadata["routing"] if Eprj3IO.has_offline_routing(saved) else None
        if (
            not any(len(n.nodes) >= 2 for n in saved.nets)
            and not (copper["tracks"] or copper["vias"])
            and not (indexed and (indexed.get("tracks") or indexed.get("vias")))
        ):
            # A mechanical or placement-only project can legitimately have
            # no nets at all. It provides no proof of copper equivalence,
            # but its version and assembly data may still be intact.
            return saved, copper
        # An interrupted save can leave a syntactically valid prefix with
        # at least one segment on every net, including in older folder projects.
        try:
            nets = {n.net_name for n in saved.nets}
            if any(p["net"] not in nets for key in ("tracks", "vias") for p in copper[key]):
                raise ValueError("铜线或过孔缺少可核对的网络归属")
            if planes:
                # Native pad coordinates are the ones returned by the editor, bound
                # to the same index as the planes. Verify every endpoint as well.
                pads = [Pad(**row) for row in saved.metadata["routing_pads"]]
                nodes = {(ref, str(pin), n.net_name) for n in saved.nets for ref, pin in n.nodes}
                if "GND" not in nets or not nodes <= {(p.ref, p.number, p.net) for p in pads}:
                    raise ValueError("原生焊盘与 PCB 网络端点不符")
            else:
                pads = Footprints.read(saved)(saved)
            conflict = next(drill_overlaps(pads, copper), None)
            if conflict:
                involved = " / ".join(
                    f"{obj} ({net or '未连接'})"
                    for obj, net in zip(conflict["objects"], conflict["nets"], strict=True)
                )
                raise ValueError(f"{involved} 钻孔重叠，孔边间距 {conflict['actual_mm']:g} mm")
            verify_copper_paths(saved, pads, copper, only=nets - {"GND"} if planes else None)
            copper["unrouted_pairs"] = indexed.get("unrouted_pairs", []) if indexed else []
        except DisconnectedNet as exc:
            # A via can be displaced, rather than missing. Keep both its
            # geometry and the failure to let the comparison distinguish them.
            warnings.append(f"v{rev} {exc}")
            copper["connectivity_failed"] = True
            copper["disconnected_net"] = exc.net
            copper["continuity_issues"] = exc.failures
            if indexed and any(len(copper[k]) < len(indexed[k]) for k in ("tracks", "vias")):
                copper["incomplete"] = True
        except ValueError as exc:
            warnings.append(f"v{rev} {exc}")
            copper["incomplete"] = True
        return saved, copper
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, IndexError):
        warnings.append(f"v{rev} PCB 铜线证据缺失、格式损坏或超出双层直线模型")
        return saved, {}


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

    def load(self, *, for_manufacturing=False) -> RevisionInputs:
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
        copper = saved = None
        if self.project:
            # Never supply plane-backed evidence to an editable revision or diff.
            bound = for_manufacturing and self.meta and not warnings and trace.get("ok") is True
            saved, copper = _read_geometry(
                self.project, self.rev, warnings, native_delivery=delivery if bound else None
            )
        elif self.meta and any(k.lower().endswith(".epcb2") for k in self.meta.raw_hashes):
            copper = {}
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
            copper,
            saved,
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
        "mcu_pinout.csv",
        "module_origin.json",
        "module_bom.csv",
        "terminal_origin.json",
        "terminal_bom.csv",
        "generation_requirements.json",
        "generation_review.json",
        "generation_bom.csv",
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
