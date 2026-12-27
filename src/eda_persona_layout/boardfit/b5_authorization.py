"""Bind the original brief to one reviewed connector exchange.

The inverse solver's proposed states and display deltas are deliberately
absent. Both the writer and the reader can enforce the original permission.
"""

import json
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from math import hypot, isfinite
from pathlib import Path
from threading import Lock

from ..core.revision_meta import digest
from ..placement.local_revision import pose
from .brief_approval import approval_record
from .brief_coverage import coverage_gaps
from .brief_dimensions import dimension_conflicts
from .panel import Draft
from .pcb_travel import check_disk_travel, disk_displacement, native_plan
from .store import (
    StalePlan,
    evidence_bytes,
    require_recorded_evidence,
    verify_project,
    verify_readback,
)

VERSION = 2


def travel_mm(ref, origin, destination, cap):
    """Measure in board mm before display rounding or revision-diff cutoffs."""

    def valid(v):
        return (type(v) is int and v.bit_length() <= 1023) or (type(v) is float and isfinite(v))

    if cap is not None and (not valid(cap) or cap < 0):
        raise StalePlan("位移上限必须是非负毫米数，未指定时须明确记录为空。")
    if not all(valid(p[k]) for p in (origin, destination) for k in ("x", "y")):
        raise StalePlan(f"{ref} 位移坐标无效。")
    # Compare exact decimal ratios. 27.00 - 26.68 is exactly 0.32, and
    # even a tiny second axis makes that distance strictly larger.
    dx, dy = (Fraction(str(destination[key])) - Fraction(str(origin[key])) for key in ("x", "y"))
    distance = hypot(dx, dy)
    if not isfinite(distance):
        raise StalePlan(f"{ref} 位移坐标无效。")
    if cap is not None and dx * dx + dy * dy > Fraction(str(cap)) ** 2:
        raise ValueError(
            f"{ref} 实测位移 {distance} mm 超出位移上限 {cap:g} mm"
            f"（ΔX {float(dx)} mm，ΔY {float(dy)} mm，按二维距离比较）"
        )
    return distance


def _revision(info, generation):
    """Only sealed inputs, never a solver result or an advisory model response."""
    return {
        "generation": generation,
        **{
            k: info[k]
            for k in (
                "source_hash",
                "base_hash",
                "shell_hash",
                "shell_digest",
                "conditions_digest",
                "threshold_mm",
            )
        },
        "slot_digest": digest(info["slot"]),
        "inputs_digest": digest([info["bindings"], info["attachments"]]),
    }


def _operation(info, facts):
    ref, scope = info["ref"], info["scope"]
    return {
        "kind": "synthetic_copy" if info.get("anchored") else "same_land_copy",
        "ref": ref,
        "fixed_refs": sorted(set(facts["refs"]) - {ref}),
        "writable_nets": sorted(scope["allowed"]),
        "protected_nets": sorted(scope["protected"]),
    }


def comparison_choice(info, generation, text):
    """Bind a workbench submission to the exact candidate assessed before consent."""
    return digest(
        {
            "revision": _revision(info, generation),
            "instruction": text,
            **{
                field: info[field]
                for field in ("ref", "scope", "records_digest", "selected", "delta_mm")
            },
        }
    )


def _require_basis(text, ref, scope, facts):
    # Do this directly on the supplied evidence. Even if the consuming grammar
    # has the same omission at issue and confirmation, a veto still applies.
    from .port_brief import write_permission

    try:
        permission = write_permission(text, preliminary=True, operation="replace")
        if not permission["allowed"]:
            raise StalePlan("原文含只读约束。" + permission["reason"] + "请重新比选。")
        gaps = coverage_gaps(text, ref, scope)
        if conflicts := dimension_conflicts(facts, scope):
            raise StalePlan(conflicts[0])
        if not any(
            row["action"] == "target" and row["effect"] == "mention" and row["subject"] == ref
            for row in scope["basis"]
        ):
            raise StalePlan("缺少原文中所选器件的位号或接口指称依据。")
        if scope["coverage_gaps"] != [] or gaps:
            detail = gaps[0]["reason"] if gaps else "仍有待澄清的限制。"
            raise StalePlan("原文限制依据不完整。" + detail)
        reading = approval_record(text, scope)
        if reading["state"] != "request":
            raise StalePlan("原文仍有审批条件、只读限制或待澄清事项，不能签发副本计划。")
        return reading
    except StalePlan:
        raise
    except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError) as exc:
        raise StalePlan("原文限制依据不完整或与确认约束不一致。") from exc


def _permission(info, text, scope, facts):
    if info.get("anchored"):
        return _require_basis(text, info["ref"], scope, facts)
    # A direct B3 order has a separate explicit confirmation step. A B5
    # comparison requires literal part and geometry coverage as well.
    from .port_brief import write_permission

    reading = write_permission(text, confirm_copy=True, operation="replace")
    if not reading["allowed"]:
        raise StalePlan("原文含只读约束。" + reading["reason"] + "请重新比选。")
    return reading


def freeze(draft, info, text, locked, protected, poses, facts):
    scope = info["scope"]
    ref = info["ref"]
    approval = _permission(info, text, scope, facts)
    origin = pose(draft.design.get_component(ref))
    travel_mm(ref, origin, poses[ref], scope["max_shift_mm"])
    return {
        "version": VERSION,
        **(
            {}
            if info.get("anchored")
            else {"family": "same_land", "pose_origin_mm": draft.design.board.origin.model_dump()}
        ),
        # The outer v2 receipt and the approval reading have separate schemas.
        # Pre-reading receipts remain verifiable, never reusable as new plans.
        "approval": approval,
        "revision": _revision(info, draft.generation),
        "operation": _operation(info, facts),
        "basis_digest": digest(scope["basis"]),
        "instruction": text,
        "ref": ref,
        "model": info["new"]["record"]["model"],
        "records_digest": info["records_digest"],
        "locked": sorted(locked),
        "protected": sorted(protected),
        "board": facts,
        "preview_only": scope["preview_only"],
        "max_shift_mm": scope["max_shift_mm"],
        "scope_digest": digest(scope),
        "origin": origin,
        "pcb": native_plan(ref, origin, poses[ref], scope["max_shift_mm"], original=draft.design),
        "destination": deepcopy(poses[ref]),
        "poses_digest": digest(poses),
    }


def require_authorization(info, *, original=None, spec=None, receipt=False):
    """Fail closed on missing keys, including the distinction between null and zero."""
    from .replacement import _fixture_pattern, _scope_from_inputs, _scope_inputs

    auth = info.get("authorization")
    if not isinstance(auth, dict):
        group = "B5" if info.get("anchored") else "B3"
        raise StalePlan(f"缺少 {group} 原文与位移约束的确认证据。旧评审仅供只读查阅，请重新比选。")
    try:
        scope = info["scope"]
        ref = info["ref"]
        text = auth["instruction"]
        model = auth["model"].casefold()
        version = auth.get("version")
        if type(version) is not int or (version != VERSION and not (receipt and version == 1)):
            raise StalePlan("旧授权只可按原版本复核，不能签发新计划。请重新比选。")
        same_land = auth.get("family") == "same_land"
        if same_land:
            if (
                version != VERSION
                or "anchored" in info
                or "synthetic_fixture" in info
                or _fixture_pattern(info) is not None
                or "approval" not in auth
                or not isinstance(auth.get("pose_origin_mm"), dict)
            ):
                raise StalePlan("原封装换型与已确认的资料类别不一致。")
        elif info["anchored"] is not True or info["synthetic_fixture"] is not True:
            raise StalePlan("固定脚换型仅限当前核对的合成夹具。")
        if (
            digest(auth) != info.get("authorization_digest")
            or not isinstance(scope, dict)
            or digest(scope) != auth["scope_digest"]
            or ref != auth["ref"]
            or info["new"]["record"]["model"] != auth["model"]
            or info["records_digest"] != auth["records_digest"]
            or digest([info[k]["record"] for k in ("old", "new")]) != auth["records_digest"]
            or info["approved_scope"] is not True
            or info["issues"] != []
            or scope["clarifications"] != []
            or scope["user_locked"] is not False
            or scope["file_locked"] is not False
            or any(name.casefold() != model for name in scope["requested_models"])
            or any(name.casefold() == model for name in scope["excluded_models"])
            or scope["preview_only"] is not False
            or auth["preview_only"] is not False
            or digest(scope["max_shift_mm"]) != digest(auth["max_shift_mm"])
        ):
            raise StalePlan("换型对象、只读、位移上限或保护范围与已确认约束不一致。")
        # The standalone writer only has the frozen board facts. Confirmation
        # and disk readback also have a board, so independently derive them.
        facts = auth["board"]
        if version == VERSION:
            approval = _permission(info, text, scope, facts)
            if (not receipt or "approval" in auth) and digest(auth.get("approval")) != digest(
                approval
            ):
                raise StalePlan("审批依据缺失或与原文不一致。请按当前要求重新比选。")
            if (
                digest(auth["revision"]) != digest(_revision(info, auth["revision"]["generation"]))
                or digest(info["conditions"]) != info["conditions_digest"]
                or digest(auth["operation"]) != digest(_operation(info, facts))
                or auth["basis_digest"] != digest(scope["basis"])
            ):
                raise StalePlan("原板、原壳版本、换型依据或操作范围与已确认约束不一致。")
        if (
            any(
                auth["origin"][key] != auth["destination"][key] for key in ("layer", "pcb_rotation")
            )
            or not set(scope["allowed"]) <= set(facts["direct"])
            or set(scope["protected"]) != set(facts["nets"]) - set(scope["allowed"])
        ):
            raise StalePlan("换型不能改变器件朝向、板面或放宽走线保护范围。")
        if original is not None:
            draft = Draft(
                "", "reuse", original, spec, "", [], [], panel_locks=frozenset(facts["panel_locks"])
            )
            facts = _scope_inputs(draft, ref, anchored=not same_land, text=text)
            if (
                digest(facts) != digest(auth["board"])
                or digest(spec.model_dump()) != info["shell_digest"]
                or pose(original.get_component(ref)) != auth["origin"]
                or (same_land and original.board.origin.model_dump() != auth["pose_origin_mm"])
            ):
                raise StalePlan("原板的器件、网络或起始位置与确认约束不一致。")
        rebuilt = _scope_from_inputs(
            facts, ref, text, auth["locked"], auth["protected"], anchored=not same_land
        )
        if version == 1:
            # V1 did not persist spans. Its stored digest was checked above.
            # Require today's safety checks first, then project only the two
            # derived fields away for comparison. Never mutate the record.
            _require_basis(text, ref, rebuilt, facts)
            rebuilt = {k: v for k, v in rebuilt.items() if k not in ("basis", "coverage_gaps")}
        if digest(rebuilt) != auth["scope_digest"]:
            raise StalePlan("按冻结原文和原板复算的只读、位移上限或换型约束不一致。")
        travel_mm(ref, auth["origin"], auth["destination"], auth["max_shift_mm"])
        if version == VERSION:
            expected = native_plan(
                ref,
                auth["origin"],
                auth["destination"],
                auth["max_shift_mm"],
                original=original,
                origin_mil=auth["pcb"]["origin"],
            )
            if expected != auth["pcb"]:
                raise StalePlan("原始 PCB 坐标与已确认的位移约束不一致。")
    except StalePlan:
        raise
    except ValueError as exc:
        raise StalePlan(f"原文或位移约束复核失败。{exc}") from exc
    except (KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        raise StalePlan("B5 换型约束缺失或格式不符，不能视作无限制。") from exc
    return auth


def require_plan(plan, poses):
    """The positions supplied to the writer are stored separately from the preview."""
    info = plan["replacement"]
    auth = info.get("authorization")
    if not isinstance(auth, dict):
        raise StalePlan("旧评审或计划缺少 B5 原文和位移约束确认证据，仅供只读查阅。")
    if (
        plan.get("approval_digest")
        != digest({k: v for k, v in plan.items() if k != "approval_digest"})
        or auth.get("instruction") != plan.get("instruction")
        or auth.get("poses_digest") != digest(poses)
        or not isinstance(poses, dict)
        or poses.get(info.get("ref")) != auth.get("destination")
        or plan.get("protected_nets") != info["scope"]["protected"]
        or plan.get("original_direct_nets") != info["scope"]["direct"]
        or plan.get("intent") != info["scope"]["intent"]
        or plan.get("source_hash") != info["source_hash"]
        or plan.get("shell_hash") != info["shell_hash"]
        or plan.get("locks") != sorted(set(auth["board"]["refs"]) - {info["ref"]})
        or set(poses) != set(auth["board"]["refs"])
        or (
            auth.get("version") == VERSION
            and auth.get("revision", {}).get("generation") != plan.get("generation")
        )
    ):
        raise StalePlan("原文、确认摘要、目标位置或保护约束与计划不一致。")
    if "amendment" in plan:
        from .brief_update import verify_amendment

        verify_amendment(plan)


def bind_confirmed_write(exchange, authorization):
    """Issue one transient writer check after Studio consumes the confirmation.

    Never serialize this capability. A valid historical receipt, a bare pattern
    or a copy of the plan must not be enough to call the low-level writer.
    """
    expected = deepcopy(exchange)
    auth = deepcopy(authorization)
    lock = Lock()
    used = False

    def check(actual, original, new):
        nonlocal used
        with lock:
            if used:
                raise StalePlan("本次换型写入授权已使用，请重新比选。")
            used = True
        if actual != expected:
            raise StalePlan("待写入的型号、尺寸、位置或网络范围与确认记录不一致。")
        files = verify_project(original._eprj3_source.root, auth["revision"]["base_hash"])
        verify_readback(original, files)
        ref = auth["ref"]
        positions = {c.designator: pose(c) for c in new.components}
        if (
            pose(original.get_component(ref)) != auth["origin"]
            or positions.get(ref) != auth["destination"]
            or digest(positions) != auth["poses_digest"]
        ):
            raise StalePlan("写入前核对失败，器件位置、板面或朝向与确认方案不一致。")
        cap = auth["max_shift_mm"]
        travel_mm(ref, auth["origin"], positions[ref], cap)
        if native_plan(ref, auth["origin"], positions[ref], cap, original=original) != auth["pcb"]:
            raise StalePlan("原板 PCB 的实际读数与确认坐标不一致。")

    return replace(exchange, write_guard=check)


def require_receipt(run):
    """A historical review can be inspected without gaining new write authority."""
    plan = run["plan"]
    info = plan.get("replacement", {})
    if "replacement" not in plan:
        return
    root = Path(run["baseline"]["project"]).parent.parent
    try:
        raw = evidence_bytes(root / "constraints.json", run["evidence"]["constraints.json"])
        record = json.loads(raw)
        require_plan(plan, record["poses"])
        auth = require_authorization(info, receipt=True)
        require_recorded_evidence(run)
        if (
            run["id"] != plan["id"]
            or run["baseline"]["hash"] != info["base_hash"]
            or any(run["inputs"][k] != info[k] for k in ("source_hash", "base_hash", "shell_hash"))
            or record["approval_digest"] != plan["approval_digest"]
            or digest(record["authorization"]) != info["authorization_digest"]
            or record["protected_nets"] != plan["protected_nets"]
            or record["zone_origin"] != "PCB lower-left, mm"
            or ("pose_origin_mm" in auth and record["pose_origin_mm"] != auth["pose_origin_mm"])
            or run["inputs"]["replacement_inputs"] != info["bindings"]
        ):
            raise StalePlan("磁盘上的换型约束和确认摘要不一致。")
    except (KeyError, TypeError, AttributeError) as exc:
        group = "B5" if info.get("anchored") else "B3"
        raise StalePlan(f"缺少 {group} 约束确认证据，旧评审仅供只读查阅。") from exc


def require_saved_exchange(run, choice, manifests):
    """Accept or export only a verified candidate measured from its actual PCB."""
    from ..eda.eprj3 import Eprj3IO
    from ..placement.enclosure_handoff import EnclosureSpec

    require_receipt(run)
    if choice != "local":
        raise StalePlan("接口换型只能使用已复核的局部副本。")
    try:
        before, candidates = manifests
        baseline = run["baseline"]
        spec = EnclosureSpec.model_validate_json(
            evidence_bytes(baseline["spec"], baseline["spec_hash"])
        )
        original = Eprj3IO.read(baseline["project"])
        actual = Eprj3IO.read(run["candidates"][choice]["project"])
        verify_readback(original, before)
        verify_readback(actual, candidates[choice])
        info = run["plan"]["replacement"]
        auth = require_authorization(info, original=original, spec=spec, receipt=True)
        ref, cap = auth["ref"], auth["max_shift_mm"]
        check_disk_travel(
            ref, disk_displacement(original, actual, ref), cap, sealed=auth.get("pcb")
        )
        target = pose(actual.get_component(ref))
        travel_mm(ref, auth["origin"], target, cap)
        if target != auth["destination"]:
            raise StalePlan("换型副本位置与确认约束不一致。")
    except StalePlan:
        raise
    except (OSError, KeyError, ValueError, TypeError, AttributeError, ArithmeticError) as exc:
        raise StalePlan(f"无法复验原板和换型副本的位移约束。{exc}") from exc
