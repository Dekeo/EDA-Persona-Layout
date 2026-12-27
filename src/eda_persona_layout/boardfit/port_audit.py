"""Repeat a B3 or B5 measurement from frozen inputs, with no solver or writer."""

import json
from copy import deepcopy
from datetime import datetime
from math import dist
from pathlib import Path

from ..core.revision_diff import compare_revisions
from ..core.revision_meta import digest
from ..eda.board_copy import copper_records
from ..eda.eprj3 import Eprj3IO
from ..eda.port_exchange import read_identity
from ..mechanical.port import Mouth, Placement
from ..persona.schematic_restyler import verify_netlist_equivalence
from ..placement.constraints import HeightKeepoutZone
from ..placement.enclosure_handoff import EnclosureSpec
from ..placement.local_revision import enforce_protected, pose
from .b5_authorization import require_receipt, travel_mm
from .b5_constraints import constraints
from .brief_approval import approval_record
from .panel import rules_for, shell_fields
from .pcb_travel import check_disk_travel, disk_displacement
from .port_brief import write_permission
from .port_records import PortRecord, inspect_record, port_conditions
from .replacement import plug_for, verify_exchange
from .store import (
    ReviewStore,
    StalePlan,
    evidence_bytes,
    file_hash,
    guard,
    local_path,
    project_files,
    require_write_instruction,
    verify_project,
    verify_readback,
    verify_record,
    verify_review,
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
        raise ValueError("请选择含完整冻结计划的 B3 或 B5 评审目录")
    info = deepcopy(plan["replacement"])
    permission_issue = None
    if info.get("anchored"):
        from .b5_margins import check_center_limit

        check_center_limit(info.get("threshold_mm"))
        if plan.get("tolerance_mm") != info["threshold_mm"]:
            raise StalePlan("B5 换型与整体评审的对中限值不一致。")
        try:
            require_receipt(saved)
        except StalePlan as exc:
            # An old review is still readable. Never synthesize the permission
            # it would have needed under today's parser or rewrite its files.
            permission_issue = exc.reason
    else:
        try:
            require_write_instruction(plan)
            require_receipt(saved)
        except StalePlan as exc:
            # Still measure the archived geometry and verify the actual nets.
            # The grant is a separate conclusion about accepting or exporting.
            permission_issue = exc.reason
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
    fields = shell_fields(frozen)
    source = port_conditions(fields).get(info["ref"], {})
    if source != info.get("conditions", {}):
        raise StalePlan("原壳专项公差或插头依据未能与冻结记录匹配。")
    design, copper = read_verified(
        before["project"], measurements=plan.get("component_measurements") or None
    )
    verify_readback(design, files)
    if info.get("anchored"):
        from .b5_installation import check_mount_source

        zones = [HeightKeepoutZone.model_validate(z) for z in plan["zones"]]
        if missing := check_mount_source(design, spec, fields, zones):
            raise StalePlan("冻结的原壳记录缺少安装依据 · " + " / ".join(missing))
    if before["hash"] != info["base_hash"]:
        raise StalePlan("原板工程与换型基准不符。")
    return saved, info, design, copper, spec, permission_issue


def audit_replacement(review, project=None):
    """Run the forward and electrical checks even if the project digest has changed.

    The reference is the original sealed case, including the very first shell.
    No files in the candidate or report directory are written.
    """
    root = local_path(review)
    saved, info, original, copper_before, spec, permission_issue = _read_original(root)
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
    # Preserve the historical receipt verbatim. Re-read the text separately
    # even for older, non-anchored exchanges without an authorization object.
    anchored = bool(info.get("anchored"))
    instruction = saved["plan"].get("instruction")
    if isinstance(instruction, str) and instruction.strip() and len(instruction) <= 4000:
        current = write_permission(
            instruction, preliminary=anchored, confirm_copy=not anchored, operation="replace"
        )
    else:
        current = {"allowed": False, "reason": "缺少可核对的完整原话。", "events": []}
    if not current["allowed"]:
        permission_issue = current["reason"]
    result["permission_recheck"] = {
        "passed": not permission_issue,
        "current": current,
        "reason": permission_issue,
        "next_step": "请核对原板与完整授权原话，重新比选并手动确认本次副本。"
        if permission_issue
        else None,
    }
    if permission_issue and not anchored:
        failures.append("写入授权复核 · " + permission_issue)
    if not result["byte_identical"]:
        failures.append("工程字节与评审版本不同")
    if info.get("anchored"):
        try:
            guard(saved["inputs"])
            result["original_unchanged"] = True
        except StalePlan as exc:
            result["original_unchanged"] = False
            failures.append(str(exc))
        frozen_files = project_files(saved["baseline"]["project"])
        result["file_differences"] = sorted(
            k
            for k in frozen_files.keys() | manifest.keys()
            if frozen_files.get(k) != manifest.get(k)
        )
        result["attachments"] = {
            k: frozen_files.get(k) == manifest.get(k)
            for k in sorted(frozen_files.keys() | manifest.keys())
            if Path(k).suffix.lower() not in (".esch2", ".epcb2", ".eprj3")
        }
        for path, ok in result["attachments"].items():
            if not ok:
                failures.append(f"附件或配置已改变 · {path}")
    try:
        actual = Eprj3IO.read(folder)
        verify_readback(actual, manifest)
        result["placement"] = vars(Placement.on_board(actual.get_component(ref), actual.board))
        result["identity"] = read_identity(actual, ref)
        if not info.get("anchored"):
            origin, observed = (pose(d.get_component(ref)) for d in (original, actual))
            result["travel_mm"] = travel_mm(ref, origin, observed, None)
            result["pcb_displacement"] = disk_displacement(original, actual, ref)
            if permission_issue:
                # The historic geometry is still evidence, never a replacement
                # for the missing grant. Leave the actual receipt untouched.
                info.pop("authorization", None)
                from .b5_constraints import same_land_limits

                try:
                    literal = same_land_limits(
                        instruction, ref, {c.designator for c in original.components}
                    )
                    result["unconfirmed_limits"] = literal
                    cap = literal["max_shift_mm"]
                    travel_mm(ref, origin, observed, cap)
                    check_disk_travel(ref, result["pcb_displacement"], cap)
                except (KeyError, TypeError, ValueError) as exc:
                    failures.append(f"原文复核 · {exc}")
            else:
                result["max_shift_mm"] = info["authorization"]["max_shift_mm"]
                result["approval_evidence"] = info["authorization"]["approval"]
                result["approval_digest"] = saved["plan"]["approval_digest"]
        if info.get("anchored"):
            origin, observed = (pose(d.get_component(ref)) for d in (original, actual))
            result["travel_mm"] = travel_mm(ref, origin, observed, None)
            result["pcb_displacement"] = disk_displacement(original, actual, ref)
            result["authorization_version"] = info.get("authorization", {}).get("version")
            # An interpretation made today is not evidence of a past grant.
            result["approval_evidence"] = info.get("authorization", {}).get("approval")
            if permission_issue:
                # A measurement and today's interpretation can explain a
                # legacy failure. Neither is evidence of past consent.
                try:
                    _, literal = constraints(
                        saved["plan"]["instruction"],
                        ref,
                        {c.designator for c in original.components},
                        {n.net_name for n in original.nets},
                    )
                    result["unconfirmed_limits"] = literal
                    result["current_interpretation"] = approval_record(
                        saved["plan"]["instruction"],
                        {
                            **literal,
                            "user_locked": info["scope"].get("user_locked", False),
                            "file_locked": info["scope"].get("file_locked", False),
                        },
                    )
                    if literal["preview_only"]:
                        failures.append("原文限定只读，未授权改版副本。")
                    travel_mm(ref, origin, observed, literal["max_shift_mm"])
                    check_disk_travel(ref, result["pcb_displacement"], literal["max_shift_mm"])
                except (KeyError, ValueError) as exc:
                    failures.append(f"原文复核 · {exc}")
                raise ValueError(permission_issue)
            result["max_shift_mm"] = info["authorization"]["max_shift_mm"]
            result["preview_only"] = info["authorization"]["preview_only"]
            result["approval_digest"] = saved["plan"]["approval_digest"]
        frozen_zones = [HeightKeepoutZone.model_validate(z) for z in saved["plan"]["zones"]]
        report = verify_exchange(original, actual, spec, info, zones=frozen_zones)
        result["measured"] = report["measured"]
        result["old_measured"] = report["original"]
        if info.get("anchored"):
            result["pads"] = report["pads"]
            result["library_blocks"] = report["library_blocks"]
            result["retention"] = report["retention"]
            result["installation"] = report["installation"]
            result["fixed_components"] = len(original.components) - 1
            result["worst_remaining_mm"] = min(
                item["remaining_mm"] for item in report["measured"]["margins"].values()
            )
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
        result["assembly_reason"] = assembly.get("reason")
        result["step_coverage"] = assembly["coverage"]
        result["full_assembly_plug_verified"] = assembly["plug_clearance_verified"]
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
        if info.get("anchored"):
            from .b5_impact import contact_review, copper_witnesses, pending_evidence

            result["schematic"] = copper["schematic"]
            result["net_count"] = len(original.nets)
            result["drills_mm"] = copper["mounting_drills_mm"]
            result["other_nets"] = diff.routing["other_nets"]
            result["displacement_mm"] = result["travel_mm"]
            result["records"] = copper_records(original, actual, result["preserved_nets"])
            if result["readback_passed"]:
                proof = copper_witnesses(actual, copper_before, copper, ref, result["changed_nets"])
                result["necessary_changes"] = proof
                result["connector_trace_review"] = contact_review(proof)
                failures.extend(pending_evidence(proof))
            if not (result["plug"] or {}).get("plug_clearance_verified"):
                failures.append("插头扫掠未通过")
            if copper["mounting_drills_mm"] != copper_before["mounting_drills_mm"]:
                failures.append("固定安装孔孔径发生变化")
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


def recheck(review, project=None, *, strict=False):
    """Report the forward calculation and sealed file integrity independently."""
    errors = (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError)
    try:
        result = audit_replacement(review, project)
    except errors as exc:
        result = {"passed": False, "issues": [str(exc)]}

    result["project_passed"] = result["passed"]
    result["project_scope"] = (
        "指定工程与冻结基准、回读、几何及离线连通。"
        if project is not None
        else "评审工程与冻结基准、回读、几何及离线连通。"
    )
    integrity = {
        "checked": strict,
        "passed": None,
        "issues": [],
        "scope": "评审目录的冻结基准、计划、约束、全部候选工程及登记的评审文件。"
        if strict
        else "未核验全部评审文件。加 --strict 可核验评审目录。",
    }
    result["review_integrity"] = integrity
    if strict:
        try:
            root = local_path(review)
            saved = ReviewStore(root.parent).get(root.name)
            if local_path(Path(saved["baseline"]["project"]).parent.parent) != root:
                raise StalePlan("评审编号与冻结的基准目录不匹配。")
            verify_review(saved)
            required = {"exchange.json", "checks.json", "routing-impact.json"}
            for kind, artifact in saved["candidates"].items():
                missing = required - set(artifact.get("evidence", {}))
                if missing:
                    raise StalePlan(f"候选目录 {kind} 缺少评审摘要 " + "、".join(sorted(missing)))
            integrity["passed"] = True
        except errors as exc:
            integrity["passed"] = False
            integrity["issues"].append(str(exc))
            result["issues"].append(f"评审文件核验 · {exc}")
            result["passed"] = False
    return result


def audit_handoff(review, copy):
    """Recheck a B5 handoff against the sealed review, even after a rollback.

    Only walk the exact synthetic handoff folder from this trial. A moved
    or modified working project cannot be counted as the original receipt.
    """
    try:
        root = local_path(review)
        record = ReviewStore(root.parent).get(root.name)
        old = record["baseline"]
        candidate = record["candidates"]["local"]
        replacement = record["plan"]["replacement"]
        if not replacement.get("synthetic_fixture"):
            raise ValueError("仅核对合成试验的移交记录")
        _, references = verify_review(record)
        project_name = Path(candidate["project"]).name
        index = Path(project_name) / (project_name + ".eprj3")
        supplied = Path(copy["project"])
        # Neither the receipt nor the editable copy gets to choose a file
        # outside the known handoff directory.
        base = root.parent / "editable"
        folder = supplied.parent.parent
        if folder.parent != base or supplied != folder / index:
            raise ValueError("不在本次合成评审的移交目录")
        folder = local_path(folder)
        receipt_file = local_path(folder / "handoff.json")
        receipt_hash = file_hash(receipt_file)
        receipt = shell_fields(evidence_bytes(receipt_file, receipt_hash))
        created = datetime.fromisoformat(receipt["created"])
        expected = {
            "enclosure_spec.json": candidate["spec_hash"],
            "constraints.json": record["evidence"]["constraints.json"],
            "original-shell.json": old["evidence"]["original-shell.json"],
            "exchange.json": candidate["evidence"]["exchange.json"],
            **{
                k: record["evidence"][k]
                for k in ("old-connector.json", "new-connector.json", *replacement["attachments"])
            },
        }
        generation = record["plan"]["generation"] + 1
        binding = {
            "created": receipt["created"],
            "review": root.name,
            "generation": generation,
            "choice": "local",
            "index": index.as_posix(),
            "hash": candidate["hash"],
            "baseline_hash": old["hash"],
            "source_hash": record["inputs"]["source_hash"],
            "shell_hash": record["inputs"]["shell_hash"],
            "attachments": expected,
        }
        if (
            created.tzinfo is None
            or not folder.name.startswith(created.strftime("%Y%m%d-%H%M%S-"))
            or digest(receipt) != digest(binding)
            or copy["hash"] != candidate["hash"]
            or copy["files"] != len(references["local"])
        ):
            raise ValueError("移交清单与已接受版本不符")
        manifest = verify_project(local_path(folder / project_name), candidate["hash"])
        if manifest != references["local"]:
            raise ValueError("交付工程与冻结候选的文件清单不同")
        result = audit_replacement(root, folder / index)
        if not result["passed"]:
            raise ValueError(" / ".join(result["issues"]))
        for key, checksum in {**expected, "handoff.json": receipt_hash}.items():
            evidence_bytes(folder / key, checksum)
        result["handoff"] = {
            "receipt_sha256": receipt_hash,
            "attachments": expected,
            "generation": generation,
            "project_files": len(manifest),
        }
        return result
    except (ValueError, OSError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise StalePlan(f"编辑副本复核未通过 · {exc}") from exc
