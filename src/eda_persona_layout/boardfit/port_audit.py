"""Repeat a B3 measurement from frozen inputs and a local project, with no solver or writer."""

import json
from copy import deepcopy
from math import dist
from pathlib import Path

from ..core.revision_diff import compare_revisions
from ..core.revision_meta import digest
from ..eda.eprj3 import Eprj3IO
from ..eda.port_exchange import read_identity
from ..mechanical.port import Mouth, Placement
from ..persona.schematic_restyler import verify_netlist_equivalence
from ..placement.constraints import HeightKeepoutZone
from ..placement.enclosure_handoff import EnclosureSpec
from ..placement.local_revision import enforce_protected
from .panel import rules_for, shell_fields
from .port_records import PortRecord, inspect_record, port_conditions
from .replacement import plug_for, verify_exchange
from .store import (
    ReviewStore,
    StalePlan,
    evidence_bytes,
    local_path,
    project_files,
    verify_project,
    verify_readback,
    verify_record,
)
from .verification import geometry, mounting_clearance, read_verified, revision


def _read_original(root):
    store = ReviewStore(root.parent)
    saved = store.get(root.name)
    before = saved["baseline"]
    if local_path(Path(before["project"]).parent.parent) != root:
        raise StalePlan("评审编号与冻结的基准目录不匹配。")
    files = verify_record(saved)
    plan = json.loads(evidence_bytes(root / "plan.json", saved["evidence"]["plan.json"]))
    if "replacement" not in plan or plan != saved["plan"]:
        raise ValueError("请选择含完整冻结计划的 B3 评审目录")
    info = deepcopy(plan["replacement"])
    # Deliberately remove the inverse-solver output, including the predicted alignment.
    for key in ("states", "selected", "delta_mm", "routing_preview", "old_plug", "plug"):
        info.pop(key, None)
    for key in ("old", "new"):
        name = key + "-connector.json"
        raw = json.loads(evidence_bytes(root / name, saved["evidence"][name]))
        # Early workspaces saved the record plus its inspection rows.
        record = PortRecord.model_validate(raw.get("record", raw))
        info[key] = inspect_record(record)
    spec = EnclosureSpec.model_validate_json(evidence_bytes(before["spec"], before["spec_hash"]))
    frozen = evidence_bytes(root / "baseline" / "original-shell.json", info["shell_hash"])
    source = port_conditions(shell_fields(frozen)).get(info["ref"], {})
    if source != info.get("conditions", {}):
        raise StalePlan("原壳专项公差或插头依据未能与冻结记录匹配。")
    design, copper = read_verified(
        before["project"], measurements=plan.get("component_measurements") or None
    )
    verify_readback(design, files)
    if before["hash"] != info["base_hash"]:
        raise StalePlan("原板工程与换型基准不符。")
    return saved, info, design, copper, spec


def audit_replacement(review, project=None):
    """Run the forward and electrical checks even if the project digest has changed.

    The reference is the original sealed case, including the very first shell.
    No files in the candidate or report directory are written.
    """
    root = local_path(review)
    saved, info, original, copper_before, spec = _read_original(root)
    candidate = saved["candidates"]["local"]
    folder = Eprj3IO.project_root(
        local_path(project if project is not None else candidate["project"])
    )
    manifest = project_files(folder)
    checksum = digest(manifest)
    ref = info["ref"]
    failures = []
    result = {
        "review": saved["id"],
        "project": str(folder),
        "ref": ref,
        "source_hash": info["source_hash"],
        "base_hash": info["base_hash"],
        "shell_hash": info["shell_hash"],
        "records_digest": info["records_digest"],
        "reviewed_hash": candidate["hash"],
        "observed_hash": checksum,
        "byte_identical": checksum == candidate["hash"],
        "readback_passed": False,
        "electrical_passed": False,
        "issues": failures,
        "limits": "仅复查冻结记录、工程文件、数字几何及离线连通。原生 ERC、DRC 和实物需另外核对。",
    }
    if not result["byte_identical"]:
        failures.append("工程字节与评审版本不同")
    try:
        actual = Eprj3IO.read(folder)
        verify_readback(actual, manifest)
        result["placement"] = vars(Placement.on_board(actual.get_component(ref), actual.board))
        result["identity"] = read_identity(actual, ref)
        report = verify_exchange(original, actual, spec, info)
        result["measured"] = report["measured"]
        result["old_measured"] = report["original"]
        result["readback_passed"] = True
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        failures.append(f"型号与插口复算 · {exc}")
    try:
        actual, copper = read_verified(folder)
        verify_readback(actual, manifest)
        zones = [HeightKeepoutZone.model_validate(z) for z in saved["plan"]["zones"]]
        rules = rules_for(actual, spec, zones)
        errors, _, assembly = geometry(
            actual,
            spec,
            rules,
            info["threshold_mm"],
            mouths={ref: Mouth.from_mm(info["new"]["mm"])},
            plug_overrides=plug_for(info),
        )
        result["assembly"] = assembly["status"]
        result["plug"] = next((v for v in assembly["interfaces"] if v["ref"] == ref), None)
        if errors:
            failures.extend(dict.fromkeys(errors))
        result["clearance"] = mounting_clearance(actual, copper, rules)
        if not verify_netlist_equivalence(original, actual, {}).is_equivalent:
            raise ValueError("网表不等价")
        diff = compare_revisions(
            revision(1, original, spec, info["base_hash"], copper_before),
            revision(2, actual, spec, checksum, copper),
            pos_tol_mm=1e-5,
            angle_tol_deg=1e-5,
        )
        if diff.added or diff.removed or diff.endpoints_added or diff.endpoints_removed:
            raise ValueError("器件清单或原网表端点发生变化")
        if diff.routing["status"] != "compared":
            raise ValueError("逐网铜线证据不足")
        result["moved"] = [m["ref"] for m in diff.layout["moved"]]
        result["changed_nets"] = diff.routing["changed_nets"]
        result["preserved_nets"] = diff.routing["preserved_nets"]
        result["track_length_mm"] = round(
            sum(dist(t["start"], t["end"]) for t in copper["tracks"]), 6
        )
        result["via_count"] = len(copper["vias"])
        result["unrouted_pairs"] = len(copper["unrouted_pairs"])
        enforce_protected(diff.routing, info["scope"]["protected"])
        if set(result["moved"]) - {ref} or set(result["changed_nets"]) - set(
            info["scope"]["allowed"]
        ):
            raise ValueError("超出换型范围")
        result["electrical_passed"] = True
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        failures.append(f"离线核查 · {exc}")
    verify_project(folder, checksum)
    verify_record(saved)
    result["passed"] = not failures
    return result
