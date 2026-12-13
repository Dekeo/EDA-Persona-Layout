"""Version identities, immutable delivery evidence and stable per-module digests."""

import hashlib
import json
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import CircuitDesign, ComponentSpec

META_FILE = "revision_meta.json"
STRUCTURE_GROUPS = ("side_cutouts", "top_windows", "mounting_bosses")


class SnapshotPart(ComponentSpec):
    # Preserve extra assembly flags and bypass the placement model's quarter-turn snapping.
    model_config = ConfigDict(extra="allow")
    pcb_rotation: float = 0
    sch_rotation: float = 0


class SnapshotDesign(CircuitDesign):
    components: list[SnapshotPart]


class RevisionError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class RevisionContext(StrictModel):
    run_id: str = Field(min_length=1)
    rev: int = Field(ge=1)
    parent_rev: int | None = Field(ge=1)
    generation_mode: Literal["wish", "revise", "restyle", "rollback"]

    @model_validator(mode="after")
    def check_parent(self):
        if self.parent_rev is not None and self.parent_rev >= self.rev:
            raise ValueError("Parent must precede the published revision")
        return self


class RevisionCheck(StrictModel):
    status: Literal[
        "passed", "conflict", "failed", "missing_input", "not_run", "stale", "not_applicable"
    ]
    reason: str = Field(min_length=1)


class RevisionMeta(RevisionContext):
    rollback_from_rev: int | None = Field(default=None, ge=1)
    schema_version: int = Field(default=1, ge=1, le=1)
    status: Literal["candidate", "accepted", "rejected"] = "candidate"
    ok: bool
    exit_code: int | None
    include_enclosure: bool | None
    created_at: float
    raw_hashes: dict[str, str]
    module_digests: dict[str, str]
    checks: dict[str, RevisionCheck]


def read_revision_meta(folder: Path, *, run_id: str | None = None, rev: int | None = None):
    path = folder / META_FILE
    if path.resolve() != path:
        raise RevisionError("unsafe_path", "版本记录不能指向其他目录")
    if not path.exists():
        return None
    try:
        meta = RevisionMeta.model_validate_json(path.read_bytes())
    except (ValueError, OSError) as exc:
        raise RevisionError("invalid_metadata", f"v{rev or '?'} 版本记录无效") from exc
    if (run_id is not None and run_id != meta.run_id) or (rev is not None and rev != meta.rev):
        raise RevisionError("revision_mismatch", f"v{rev} 版本记录与当前会话或版本号不符")
    return meta


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def digest(value) -> str:
    return sha256(_canonical(value).encode("utf-8"))


def assembly_status(part: ComponentSpec, metadata: dict):
    if part.role == "mounting_hole":
        return "mounting_hole"
    ref = part.designator
    for key in ("dnp", "dnp_refs", "dnp_designators"):
        refs = metadata.get(key)
        if isinstance(refs, list) and ref in refs:
            return "dnp"
        if isinstance(refs, dict) and refs.get(ref) is True:
            return "dnp"
    extra = part.model_extra or {}
    sources = [extra, *(extra.get(k) for k in ("metadata", "attributes", "attrs"))]
    for key in ("components", "component_attributes"):
        by_part = metadata.get(key)
        if isinstance(by_part, dict):
            sources.append(by_part.get(ref))
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key, value in source.items():
            name = key.lower().replace(" ", "_")
            flag = str(value).strip().lower()
            if (
                (name in {"dnp", "do_not_populate"} and flag in {"true", "1", "yes", "dnp"})
                or (name in {"fitted", "populate"} and flag in {"false", "0", "no"})
                or (name in {"assembly", "assembly_status"} and flag == "dnp")
            ):
                return "dnp"
    return "fitted"


def module_digests(design: CircuitDesign | None, enclosure: dict | None, routing: dict | None):
    """Order only collections of records. Coordinate pairs and directed paths keep their order."""
    schematic = placement = None
    if design is not None:
        parts, poses = [], []
        for part in sorted(design.components, key=lambda c: c.designator):
            fields = part.model_dump(
                include={
                    "designator",
                    "name",
                    "value",
                    "lcsc_part",
                    "package",
                    "role",
                    "module",
                    "sch_pos",
                    "sch_rotation",
                    "pins",
                }
            )
            fields["pins"].sort(key=_canonical)
            fields["sch_rotation"] %= 360
            fields["assembly"] = assembly_status(part, design.metadata)
            parts.append(fields)
            poses.append(
                part.model_dump(
                    include={
                        "designator",
                        "package",
                        "width_mm",
                        "height_mm",
                        "footprint_depth_mm",
                        "pcb_pos",
                        "pcb_rotation",
                        "edge_preference",
                        "layer",
                        "keepout_radius_mm",
                    }
                )
            )
            poses[-1]["pcb_rotation"] %= 360
        schematic = {
            "parts": parts,
            "nets": sorted((n.net_name, sorted(n.nodes)) for n in design.nets),
            "wires": sorted((w.model_dump() for w in design.wires), key=_canonical),
            "labels": sorted((n.model_dump() for n in design.net_labels), key=_canonical),
            "rails": sorted((r.model_dump() for r in design.power_rails), key=_canonical),
        }
        placement = {
            "board": design.board.model_dump(),
            "poses": poses,
            "dfm": design.dfm.model_dump(),
        }
    if enclosure is not None:
        enclosure = {
            **enclosure,
            **{
                key: sorted(enclosure[key], key=_canonical)
                for key in STRUCTURE_GROUPS
                if key in enclosure
            },
        }
    if routing is not None:
        routing = {
            k: sorted(v, key=_canonical) if isinstance(v, list) else v
            for k in (
                "tracks",
                "vias",
                "routed_nets",
                "track_segments",
                "via_count",
                "unrouted_pairs",
            )
            if (v := routing.get(k)) is not None
        }
    return {
        "placement": digest(placement),
        "routing": digest(routing),
        "schematic": digest(schematic),
        "structure": digest(enclosure),
    }


def _checks(trace: dict, critic: dict, spec: dict | None) -> dict[str, RevisionCheck]:
    delivery = trace["delivery"]
    steps = {step["agent"]: step for step in trace["traces"]}
    checks = {}
    for module, agent in (("schematic", "Schematic"), ("placement", "Placement")):
        step = steps.get(agent)
        if not step:
            check = RevisionCheck(status="not_run", reason=f"没有 {agent} 执行记录")
        elif step["status"] == "failed":
            check = RevisionCheck(status="failed", reason=step["summary"])
        elif module == "schematic":
            equivalent = step["details"].get("equivalent")
            if equivalent is None:
                check = RevisionCheck(status="missing_input", reason="缺少网表等价证据")
            elif equivalent and not step["details"].get("title_block_intrusions"):
                check = RevisionCheck(status="passed", reason="原理图网表等价检查通过")
            else:
                check = RevisionCheck(status="conflict", reason="网表或标题栏检查有冲突")
        else:
            feasible = (critic.get("layout_metrics") or {}).get("feasible")
            if feasible is None:
                check = RevisionCheck(status="missing_input", reason="缺少布局可行性证据")
            elif feasible:
                check = RevisionCheck(status="passed", reason="布局可行性检查通过")
            else:
                check = RevisionCheck(status="conflict", reason="布局不可行")
        checks[module] = check
    if delivery.get("include_enclosure") is False:
        checks["structure"] = RevisionCheck(status="not_applicable", reason="裸板模式已关闭外壳")
    elif spec is None:
        checks["structure"] = RevisionCheck(status="missing_input", reason="缺少外壳清单")
    else:
        checks["structure"] = RevisionCheck(status="passed", reason="外壳清单已生成并通过模型校验")
    if delivery.get("unrouted_pairs") or delivery.get("pcb_drc"):
        checks["routing"] = RevisionCheck(status="conflict", reason="有未布通端点或 PCB DRC 问题")
    elif delivery.get("unrouted_pairs") == [] and all(
        type(delivery.get(k)) is int and delivery[k] >= 0 for k in ("track_segments", "via_count")
    ):
        checks["routing"] = RevisionCheck(
            status="passed", reason="走线摘要无未布通端点，仅核对连通统计"
        )
    else:
        checks["routing"] = RevisionCheck(status="missing_input", reason="走线统计不完整")
    return checks


def build_revision_meta(context: RevisionContext, files: dict[Path, bytes]) -> RevisionMeta:
    """Validate a staged delivery before its last file and atomic directory rename."""
    raw = {p.as_posix(): data for p, data in sorted(files.items()) if p.as_posix() != META_FILE}
    required = {"workflow_trace.json", "critic_report.json"}
    if not all(raw.get(name) for name in required):
        raise ValueError("Incomplete revision diagnostics")
    trace = json.loads(raw["workflow_trace.json"])
    critic = json.loads(raw["critic_report.json"])
    delivery = trace["delivery"]
    include = delivery.get("include_enclosure")
    design = spec = routing = None
    if trace["ok"]:
        required.update({"design_snapshot.json", "sch_preview.svg", "pcb_preview.svg"})
        if include:
            required.update(
                {"enclosure_spec.json", "enclosure_preview.svg", "enclosure_shell.scad"}
            )
        suffixes = {p.suffix for p, data in files.items() if data}
        if not all(raw.get(k) for k in required) or not {".eprj3", ".esch2", ".epcb2"} <= suffixes:
            raise ValueError("Incomplete revision delivery")
        design = SnapshotDesign.model_validate_json(raw["design_snapshot.json"])
        if not design.components or len({p.designator for p in design.components}) != len(
            design.components
        ):
            raise ValueError("Empty or ambiguous revision snapshot")
        if include:
            from ..placement.enclosure_handoff import EnclosureSpec

            spec = EnclosureSpec.model_validate_json(raw["enclosure_spec.json"]).model_dump()
        elif include is False:
            spec = {"mode": "bare_board"}
        routing = design.metadata.get("routing") or delivery
    return RevisionMeta(
        **context.model_dump(),
        ok=trace["ok"],
        exit_code=trace.get("exit_code"),
        include_enclosure=include,
        created_at=time.time(),
        raw_hashes={name: sha256(data) for name, data in raw.items()},
        module_digests=module_digests(design, spec, routing),
        checks=_checks(trace, critic, spec),
    )
