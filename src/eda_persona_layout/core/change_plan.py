"""Scope confirmed for one revision, and checks against published v0.18 evidence."""

import re
import time
from dataclasses import replace
from math import hypot
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator

from ..firmware.part_db import PACKAGE, PART, PART_DB
from ..placement.constraints import EDGE_ANGLE
from ..placement.extractor import ConstraintExtractor
from ..placement.metrics import edge_gaps
from ..placement.solver import minimum_board_conflict
from .models import CircuitDesign
from .revision_diff import RevisionDiffReport, compare_revisions
from .revision_inputs import RevisionInputs
from .revision_meta import StrictModel, digest

Policy = Literal["notify_on_move", "strict_lock"]
Category = Literal["must_do", "must_not_change", "allowed_side_effect"]
Severity = Literal["hard", "soft"]
TOL = 0.001
EDGE_LABEL = {"right": "右侧", "left": "左侧", "top": "上侧", "bottom": "下侧"}


class ChangeRule(StrictModel):
    rule_id: str = Field(min_length=1)
    category: Category
    severity: Severity
    kind: str
    target: str
    params: dict = Field(default_factory=dict)


class ChangePlan(StrictModel):
    schema_version: Literal[1] = 1
    plan_id: str = Field(min_length=1)
    base_rev: int = Field(ge=1)
    base_hash: str
    instruction: str = Field(min_length=1)
    other_parts_policy: Policy = "notify_on_move"
    rules: list[ChangeRule] = Field(min_length=1)
    conflicts: list[dict] = Field(default_factory=list)
    scope: Literal["current_revision_only"] = "current_revision_only"

    @model_validator(mode="after")
    def unique_ids(self):
        if len({rule.rule_id for rule in self.rules}) != len(self.rules):
            raise ValueError("Duplicate change rule ID")
        return self

    def locked_poses(self, design: CircuitDesign) -> dict[str, dict]:
        movable = {r.target for r in self.rules if r.kind == "edge_position"}
        locks = {}
        if self.other_parts_policy == "strict_lock":
            locks = {
                c.designator: pose(c) for c in design.components if c.designator not in movable
            }
        locks.update({r.target: r.params for r in self.rules if r.kind == "lock_component_pose"})
        return locks


class RuleEvaluation(StrictModel):
    rule_id: str
    category: Category
    severity: Severity
    kind: str
    target: str
    expected: str
    actual: str
    status: Literal["passed", "failed", "needs_confirmation", "conflict"]
    evidence: dict
    message: str


class PlanCheckReport(StrictModel):
    schema_version: Literal[1] = 1
    check_id: str
    plan_id: str
    base_rev: int
    target_rev: int
    base_hash: str
    target_hash: str
    can_accept: bool
    needs_confirmation: bool
    hard_failures: list[RuleEvaluation]
    soft_warnings: list[RuleEvaluation]
    evaluations: list[RuleEvaluation]
    routing_disclosure: str | None = None
    native_reverified: bool = False


class AcceptanceRecord(StrictModel):
    schema_version: Literal[1] = 1
    rev: int = Field(ge=1)
    base_rev: int | None = None
    base_hash: str | None = None
    target_hash: str
    decision: Literal[
        "accepted", "rejected", "generation_failed", "plan_failed", "rollback", "baseline_selected"
    ]
    plan_id: str | None = None
    check_id: str | None = None
    confirmed_soft_warnings: bool = False
    rollback_from_rev: int | None = None
    reason: str = ""
    created_at: float = Field(default_factory=time.time)


def pose(part):
    return {
        "x_mm": part.pcb_pos.x,
        "y_mm": part.pcb_pos.y,
        "rotation_deg": part.pcb_rotation % 360,
        "layer": part.layer,
        "pos_tol_mm": TOL,
        "angle_tol_deg": TOL,
    }


def board_target(text, board):
    sizes = {"width_mm": board.width_mm, "height_mm": board.height_mm}
    number = r"(\d+(?:\.\d+)?)"
    pair = re.search(
        rf"{number}\s*(?:mm|毫米)?\s*[x×*]\s*{number}\s*(?:mm|毫米)?", text, re.IGNORECASE
    )
    if pair:
        return dict(zip(sizes, map(float, pair.groups())))
    for field, label in (("width_mm", "宽度?|width"), ("height_mm", "高度?|height")):
        match = re.search(
            rf"(?:{label})[^\d,，;；。]{{0,16}}?{number}(?:\s*(?:mm|毫米)?\s*(?:改为|改成|改到|变为|增加到|增至|调整为|到|至|to|->|→)\s*{number})?",
            text,
            re.IGNORECASE,
        )
        if match:
            sizes[field] = float(match[2] or match[1])
    return sizes


def header_requested(text):
    noun = r"(?:排针|header|test(?:\s*pin)?|i2c)"
    if re.search(
        r"(?:不(?:要|用|需|再|允许|得|可)?|别|禁止|无需|严禁|without|no\b|don't|do not)"
        r"[^,，;；。]{0,20}(?:" + noun + r"|加件|器件|元件)",
        text,
        re.IGNORECASE,
    ):
        return False
    return bool(
        re.search(
            r"(?:加|增|添加|允许|放|补|需要|add|insert|allow)[^,，;；。]{0,18}" + noun,
            text,
            re.IGNORECASE,
        )
    )


def _edge_for(text, part, design):
    if not part:
        return None
    if re.search(r"对侧|另一侧|对边|opposite", text):
        return _opposite(part, design)
    for edge, word in (("left", "左"), ("right", "右"), ("top", "上"), ("bottom", "下")):
        if edge in text.lower() or re.search(
            rf"{word}(?:边|侧|方|沿|面|端|移|$|[，,。；;\s])|(?:到|至|向){word}", text
        ):
            return edge
    return None


def _opposite(part, design):
    gaps = edge_gaps(part.pcb_bbox(), design.board.bbox())
    return {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}[
        min(gaps, key=gaps.get)
    ]


def draft_change_plan(
    instruction,
    base_design,
    *,
    base_rev,
    base_hash,
    base_enclosure=None,
    other_parts_policy="notify_on_move",
) -> ChangePlan:
    rules, conflicts = [], []

    def rule(category, kind, target="*", severity="hard", **params):
        rules.append(
            ChangeRule(
                rule_id=f"R{len(rules) + 1}",
                category=category,
                kind=kind,
                target=target,
                severity=severity,
                params=params,
            )
        )

    text = re.sub(r"(?:usb|type)[\s-]*c|usb\b", "J1", instruction, flags=re.IGNORECASE)
    locks = set()
    for clause in re.split(r"[，,。；;]", text):
        if re.search(
            r"锁(?:定|死|住)?|固定|原位|不动|不变.*(?:坐标|板面)|lock|freeze", clause, re.IGNORECASE
        ):
            for ref in re.findall(
                r"(?<![A-Za-z0-9_])[a-zA-Z]+_?\d+(?![A-Za-z0-9_])|J_TEST", clause, re.IGNORECASE
            ):
                locks.add(ref.upper())
    for ref in sorted(locks):
        if part := base_design.get_component(ref):
            rule("must_not_change", "lock_component_pose", ref, **pose(part))
        else:
            conflicts.append(
                {
                    "kind": "missing_component",
                    "target": ref,
                    "message": f"未找到 {ref}，请核对位号。",
                }
            )

    connectors = [c for c in base_design.components if c.role == "connector"]
    connector = next(
        (
            c
            for c in connectors
            if re.search(
                rf"(?<![a-zA-Z0-9_]){re.escape(c.designator)}(?![a-zA-Z0-9_])", text, re.IGNORECASE
            )
        ),
        None,
    )
    adding = header_requested(instruction)
    if connector is None and connectors and not adding:
        connector = connectors[0]
    edge = _edge_for(text, connector, base_design)
    if edge:
        ref = connector.designator
        if ref in locks:
            conflicts.append(
                {
                    "kind": "lock_vs_move",
                    "target": ref,
                    "message": f"{ref} 同时要求锁定原位与移至板边，请取消锁定或取消移动。",
                }
            )
        rule("must_do", "edge_position", ref, edge=edge)
        if base_enclosure is not None:
            rule("must_do", "cutout_edge", ref, edge=edge)

    size = board_target(instruction, base_design.board)
    if any(abs(getattr(base_design.board, k) - v) > TOL for k, v in size.items()):
        rule("must_do", "board_size_target", "board", **size)
        if re.search(r"(?:保持|保留|锁定|不改)(?:原有?)?板框|板框(?:尺寸)?不变", instruction):
            conflicts.append(
                {
                    "kind": "board_size",
                    "target": "board",
                    "message": "板框不能同时保持不变和改尺寸，请选择一项。",
                }
            )
        design = base_design.model_copy(deep=True)
        design.board.width_mm, design.board.height_mm = size.values()
        if edge:
            design.get_component(connector.designator).edge_preference = edge
        pinned = {r.target: r.params for r in rules if r.kind == "lock_component_pose"}
        if conflict := minimum_board_conflict(design, base_enclosure is not None, pinned):
            conflicts.append(conflict)
    else:
        rule("must_not_change", "preserve_board_size", "board")
    if adding:
        nets = {n.net_name for n in base_design.nets}
        power = next(
            (
                k
                for k in ("VBUS", "VCC", "VIN", "BAT", "3V3", "VDD", "5V")
                if k in instruction.upper()
            ),
            None,
        )
        power = power or (
            "VBUS"
            if "VBUS" in nets
            else next((r.net_name for r in base_design.power_rails if not r.is_ground), "VCC")
        )
        ground = next((r.net_name for r in base_design.power_rails if r.is_ground), "GND")
        if "GND" in instruction.upper():
            ground = "GND"
        if any(re.fullmatch(r"J_TEST\d*", c.designator) for c in connectors) or re.search(
            r"(?:两|二|[2-9])\s*(?:个|组|排)?\s*(?:测试)?排针", text
        ):
            conflicts.append(
                {
                    "kind": "duplicate_header",
                    "target": "J_TEST",
                    "message": "仅允许新增一个测试排针，请核对已有 J_TEST 和数量。",
                }
            )
        require_cutout = base_enclosure is not None or bool(
            re.search("开孔|侧孔|cutout", text, re.IGNORECASE)
        )
        if require_cutout and base_enclosure is None:
            conflicts.append(
                {
                    "kind": "missing_enclosure",
                    "target": "J_TEST",
                    "message": "开孔需要启用外壳，请开启外壳或取消开孔要求。",
                }
            )
        rule(
            "must_do",
            "allow_added_component",
            "J_TEST",
            pins={"1": power, "2": ground},
            require_cutout=require_cutout,
            edge=_edge_for(text, connectors[0], base_design)
            if not connector and connectors
            else None,
        )
    else:
        rule("must_not_change", "no_added_components")
    rule("must_not_change", "no_removed_components")
    # Authorise precisely one endpoint substitution on the explicit firmware sample.
    move = re.fullmatch(
        r"\s*(?:把|将)?\s*TEST_OUT\s*从\s*(PA[56])\s*改接(?:到)?\s*(PA[56])\s*[。.]?\s*",
        instruction,
        re.IGNORECASE,
    )
    mcu = base_design.get_component("U2")
    if move and mcu and (mcu.name, mcu.package) == (PART, PACKAGE):
        pins = {p.port_pin: str(p.pin_number) for p in PART_DB[PART, PACKAGE].values()}
        src, dst = move[1].upper(), move[2].upper()
        if not any(
            p.net == "TEST_OUT" and p.number == pins[src] and p.name == src for p in mcu.pins
        ) or not any(p.number == pins[dst] and p.name == dst and not p.net for p in mcu.pins):
            conflicts.append(
                {
                    "kind": "pin_conflict",
                    "target": "U2",
                    "message": "请核对 TEST_OUT 原脚与目标脚占用情况。",
                }
            )
        rule(
            "must_do",
            "move_test_out",
            "U2",
            from_pin=pins[src],
            to_pin=pins[dst],
            from_port=src,
            to_port=dst,
        )
    else:
        rule("must_not_change", "preserve_endpoints")
    rule(
        "allowed_side_effect",
        "other_components_policy",
        policy=other_parts_policy,
        severity="hard" if other_parts_policy == "strict_lock" else "soft",
    )
    rule("allowed_side_effect", "allow_reroute", "board")
    fields = {
        "instruction": instruction,
        "base_rev": base_rev,
        "base_hash": base_hash,
        "other_parts_policy": other_parts_policy,
        "rules": rules,
        "conflicts": conflicts,
    }
    return ChangePlan(
        plan_id=digest([base_hash, base_rev, instruction, [r.model_dump() for r in rules]]),
        **fields,
    )


def value_change_plan(base: RevisionInputs, ref: str, value: str, *, companion: str) -> ChangePlan:
    """The scope is structured and cannot be expanded by words in a part name or value."""
    old = base.design.get_component(ref).value
    instruction = f"仅将 {ref} 标称值从 {old} 改为 {value}"
    rules = [
        ChangeRule(
            rule_id="value",
            category="must_do",
            severity="hard",
            kind="set_passive_value",
            target=ref,
            params={"old": old, "new": value},
        ),
        ChangeRule(
            rule_id="companion",
            category="must_not_change",
            severity="hard",
            kind="lock_component_pose",
            target=companion,
            params=pose(base.design.get_component(companion)),
        ),
        *[
            ChangeRule(rule_id=k, category="must_not_change", severity="hard", kind=k, target="*")
            for k in (
                "no_added_components",
                "no_removed_components",
                "preserve_endpoints",
                "preserve_board_size",
            )
        ],
        ChangeRule(
            rule_id="poses",
            category="must_not_change",
            severity="hard",
            kind="other_components_policy",
            target="*",
            params={"policy": "strict_lock"},
        ),
    ]
    return ChangePlan(
        base_rev=base.rev,
        base_hash=base.input_hash,
        instruction=instruction,
        plan_id=digest([base.input_hash, base.rev, instruction, [r.model_dump() for r in rules]]),
        other_parts_policy="strict_lock",
        rules=rules,
    )


def _angle_delta(a, b):
    return round(abs((a - b + 180) % 360 - 180), 12)


def _edge_check(part, design, edge):
    if not part or part.role != "connector" or edge not in EDGE_ANGLE:
        return False, {}
    # Compute the expected plug direction for the requested side, independent of
    # the preference string. Native USB libraries may use a different zero angle.
    probe = design.model_copy(deep=True)
    probe.get_component(part.designator).edge_preference = edge
    rules = ConstraintExtractor.extract(probe)
    constraint = next(e for e in rules.edge_constraints if e.designator == part.designator)
    gap = edge_gaps(part.pcb_bbox(), design.board.bbox())[edge]
    delta = _angle_delta(part.pcb_rotation, constraint.expected_rotation)
    ok = (
        abs(gap - constraint.setback_mm) <= TOL
        and delta <= TOL
        and design.board.bbox().contains_box(part.pcb_bbox(), -TOL)
    )
    return ok, {
        "edge": edge,
        "gap_mm": round(gap, 6),
        "setback_mm": constraint.setback_mm,
        "rotation_deg": part.pcb_rotation,
        "expected_rotation_deg": constraint.expected_rotation,
    }


def _cutout_check(part, design, enclosure, edge):
    if not enclosure or not part:
        return False, {}
    spec = enclosure.model_dump() if hasattr(enclosure, "model_dump") else enclosure
    slots = [s for s in spec.get("side_cutouts", []) if s["designator"] == part.designator]
    if len(slots) != 1:
        return False, {"cutout_count": len(slots)}
    cut = slots[0]
    edge = edge or cut["edge"]
    vertical = edge in ("left", "right")
    box = part.pcb_bbox()
    board = design.board
    center = part.pcb_pos.y - board.origin.y if vertical else part.pcb_pos.x - board.origin.x
    width = box.height if vertical else box.width
    ok = (
        cut["edge"] == edge
        and abs(center - cut["center_along_edge_mm"]) <= TOL
        and cut["width_mm"] + TOL >= width
        and cut["height_mm"] + TOL >= part.height_mm
    )
    return ok, cut


def _evaluate(rule, plan, diff, design, base, enclosure):
    params, ref, kind = rule.params, rule.target, rule.kind
    part = design.get_component(ref)
    if kind == "set_passive_value":
        expected = base.model_copy(deep=True)
        expected.get_component(ref).value = params["new"]
        modified = diff.components["modified"]
        ok = (
            modified == [{"ref": ref, "changes": {"value": params}}]
            and expected.model_dump() == design.model_dump()
        )
        return (
            ok,
            f"仅改标称值 {params['old']} → {params['new']}，锁定其余器件",
            "仅目标值变化" if ok else "有额外变化或标称值不符",
            {"modified": modified},
        )
    if kind in ("no_added_components", "no_removed_components"):
        added = kind == "no_added_components"
        refs = diff.added if added else diff.removed
        label = "新增" if added else "删除"
        return (
            not refs,
            f"禁止{label}器件",
            label + " " + "、".join(refs) if refs else "无变化",
            {"refs": refs},
        )
    if kind == "move_test_out":
        old, new = params["from_pin"], params["to_pin"]
        match = (
            part
            and part.name == PART
            and part.package == PACKAGE
            and any(
                p.net == "TEST_OUT" and p.name == params["to_port"] and p.number == new
                for p in part.pins
            )
            and diff.endpoints_added == [("TEST_OUT", ref, new)]
            and diff.endpoints_removed == [("TEST_OUT", ref, old)]
        )
        return (
            bool(match),
            f"仅改接 TEST_OUT {ref}.{old} → {ref}.{new}",
            "已按计划改接" if match else "实体脚或端点变化不符",
            {"added": diff.endpoints_added, "removed": diff.endpoints_removed},
        )
    if kind == "preserve_endpoints":
        allowed = {
            (net, r.target, pin)
            for r in plan.rules
            if r.kind == "allow_added_component"
            for pin, net in r.params["pins"].items()
        }
        added = set(diff.endpoints_added) - allowed
        count = len(added) + len(diff.endpoints_removed)
        return (
            not count,
            "保持原有网络端点",
            f"额外新增 {len(added)}，删除 {len(diff.endpoints_removed)}",
            {"endpoints_added": sorted(added), "endpoints_removed": diff.endpoints_removed},
        )
    if kind in ("preserve_board_size", "board_size_target"):
        expected = diff.layout["base_board"] if kind == "preserve_board_size" else params
        board = diff.layout["target_board"]
        w, h = expected["width_mm"], expected["height_mm"]
        x, y = board["width_mm"], board["height_mm"]
        return (
            max(abs(w - x), abs(h - y)) <= TOL,
            f"{w:g} × {h:g} mm",
            f"{x:g} × {y:g} mm",
            {"width_mm": x, "height_mm": y, "tolerance_mm": TOL},
        )
    if kind == "edge_position":
        ok, evidence = _edge_check(part, design, params["edge"])
        edge_name = EDGE_LABEL[params["edge"]]
        actual = (
            f"距板边 {evidence['gap_mm']:g} mm，{part.pcb_rotation:g}°" if evidence else "缺少接口"
        )
        return ok, edge_name + "，插口朝外", actual, evidence
    if kind == "cutout_edge":
        ok, cut = _cutout_check(part, design, enclosure, params["edge"])
        return (
            ok,
            "侧孔对齐" + EDGE_LABEL[params["edge"]],
            EDGE_LABEL.get(cut.get("edge"), "缺孔或重复开孔"),
            cut,
        )
    if kind == "allow_added_component":
        pins = params["pins"]
        actual = {p.number: p.net for p in part.pins} if part else {}
        endpoints = {(net, ref, pin) for pin, net in pins.items()}
        ok = (
            diff.added == [ref]
            and part is not None
            and part.role == "connector"
            and len(part.pins) == len(pins) == 2
            and pins == actual
            and set(diff.endpoints_added) == endpoints
            and not diff.endpoints_removed
        )
        cut, slot = True, {}
        if params.get("require_cutout"):
            cut, slot = _cutout_check(part, design, enclosure, params.get("edge"))
            cut = cut and _edge_check(part, design, slot["edge"])[0]
        elif params.get("edge"):
            cut, slot = _edge_check(part, design, params["edge"])
        expected = (
            "仅新增 "
            + ref
            + " · "
            + "/".join(pins.values())
            + ("，侧孔对齐" if params.get("require_cutout") else "")
        )
        summary = "、".join(diff.added) or "未新增"
        return (
            ok and cut,
            expected,
            summary
            + " · "
            + "/".join(str(n) for n in actual.values())
            + ("" if cut else "，开孔或位置不符"),
            {"added": diff.added, "pins": actual, "cutout": slot},
        )
    if kind == "lock_component_pose":
        if not part:
            return False, "锁定位姿", "器件缺失", {"ref": ref}
        baseline = base.get_component(ref) if base else None
        old = pose(baseline) if baseline else params
        tol, angle_tol = params.get("pos_tol_mm", TOL), params.get("angle_tol_deg", TOL)
        dist = round(hypot(part.pcb_pos.x - old["x_mm"], part.pcb_pos.y - old["y_mm"]), 12)
        delta = _angle_delta(part.pcb_rotation, old["rotation_deg"])
        change = old["layer"] != part.layer
        result = {
            "ref": ref,
            "dist_mm": dist,
            "displacement_mm": dist,
            "pos_tol_mm": tol,
            "d_rot_deg": delta,
            "angle_tol_deg": angle_tol,
            "layer_changed": change,
            "old": old,
            "new": pose(part),
        }
        return (
            dist <= tol and delta <= angle_tol and not change,
            f"位移 ≤ {tol:g} mm，转角 ≤ {angle_tol:g}°，{old['layer']}",
            f"{dist:g} mm，{delta:g}°，{part.layer}",
            result,
        )
    if kind == "other_components_policy":
        targets = {
            r.target for r in plan.rules if r.kind in ("edge_position", "lock_component_pose")
        }
        moved = [
            {**m, "reason": "整板重新布局时联动移动"}
            for m in diff.layout["moved"]
            if m["ref"] not in targets
        ]
        strict = plan.other_parts_policy == "strict_lock"
        return (
            not moved,
            "其余器件严格锁定" if strict else "移动后提示确认",
            f"{len(moved)} 项联动移动",
            {"moved": moved, "policy": plan.other_parts_policy},
        )
    if kind == "allow_reroute":
        return True, "允许整板重布", "整板重布", diff.routing
    return False, kind, "未知规则，无法核验", {}


def check_plan(
    plan: ChangePlan,
    diff_report: RevisionDiffReport,
    target_design: CircuitDesign,
    *,
    base_design=None,
    target_enclosure=None,
    native_delivery=None,
) -> PlanCheckReport:
    evaluations = []
    for rule in plan.rules:
        try:
            ok, expected, actual, evidence = _evaluate(
                rule, plan, diff_report, target_design, base_design, target_enclosure
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            ok, expected, actual, evidence = False, rule.kind, "证据或规则参数不完整", {}
        severity = rule.severity
        if rule.kind == "other_components_policy":
            severity = "hard" if plan.other_parts_policy == "strict_lock" else "soft"
        status = "passed" if ok else "failed" if severity == "hard" else "needs_confirmation"
        evaluations.append(
            RuleEvaluation(
                **rule.model_dump(exclude={"params", "severity"}),
                severity=severity,
                status=status,
                expected=expected,
                actual=actual,
                evidence=evidence,
                message=f"{rule.target} · {expected}，实测 {actual}",
            )
        )

    def gate(kind, expected, actual, evidence, passed=False):
        evaluations.append(
            RuleEvaluation(
                rule_id=kind,
                category="must_not_change",
                severity="hard",
                kind=kind,
                target="*",
                expected=expected,
                actual=actual,
                evidence=evidence,
                status="passed" if passed else "conflict",
                message=actual,
            )
        )

    if plan.conflicts:
        gate("plan_conflict", "无矛盾约束", "改板计划尚有冲突", {"conflicts": plan.conflicts})
    if (diff_report.base_rev, diff_report.base_hash) != (plan.base_rev, plan.base_hash):
        gate("stale_base", "基准版本和哈希一致", "基准已变化，请重新对照", {})
    if diff_report.integrity_warnings:
        gate(
            "integrity",
            "已发布文件哈希一致",
            "版本文件已变化",
            {"warnings": diff_report.integrity_warnings},
        )
    if native_delivery is not None:
        evidence = {
            k: native_delivery.get(k)
            for k in ("pcb_drc", "unrouted_pairs", "ratline_count", "format_errors")
        }
        passed = (
            evidence["pcb_drc"] == []
            and evidence["unrouted_pairs"] == []
            and not evidence["ratline_count"]
            and not evidence["format_errors"]
        )
        gate(
            "native_drc",
            "原生 DRC 通过且无未布通端点",
            "通过" if passed else "原生 DRC 或连通检查异常或证据缺失",
            evidence,
            passed,
        )
    failures = [
        r for r in evaluations if r.severity == "hard" and r.status in ("failed", "conflict")
    ]
    warnings = [r for r in evaluations if r.status == "needs_confirmation"]
    return PlanCheckReport(
        check_id=uuid4().hex,
        plan_id=plan.plan_id,
        base_rev=diff_report.base_rev,
        target_rev=diff_report.target_rev,
        base_hash=diff_report.base_hash,
        target_hash=diff_report.target_hash,
        can_accept=not failures,
        needs_confirmation=bool(warnings) and not failures,
        hard_failures=failures,
        soft_warnings=warnings,
        evaluations=evaluations,
        routing_disclosure="仅调整标称值，未重布。请复核物料型号和 DRC。"
        if any(r.kind == "set_passive_value" for r in plan.rules)
        else "本次已整板重布，未锁定其他区域铜线，请复核走线和 DRC。",
        native_reverified=native_delivery is not None,
    )


def verify_revision(plan: ChangePlan, base: RevisionInputs, target: RevisionInputs):
    """Always rebuild from evidence, never trust a browser-supplied verdict or cached diff."""

    # Check the declared design independently. An edited snapshot and an edited
    # PCB can each violate a rule, and neither is allowed to mask the other.
    def evaluate(a, b):
        return check_plan(
            plan,
            compare_revisions(a, b),
            b.saved_pcb or b.design,
            base_design=a.saved_pcb or a.design,
            target_enclosure=b.enclosure,
            native_delivery=b.delivery if b.delivery.get("mode") == "native" else None,
        )

    if base.saved_pcb is None and target.saved_pcb is None:
        return evaluate(base, target)
    declared = evaluate(replace(base, saved_pcb=None), replace(target, saved_pcb=None))
    physical = evaluate(base, target)
    for field in ("hard_failures", "soft_warnings"):
        rows = getattr(declared, field)
        for rule in getattr(physical, field):
            if rule not in rows:
                rows.append(rule)
                declared.evaluations.append(rule)
    declared.can_accept = not declared.hard_failures
    declared.needs_confirmation = bool(declared.soft_warnings) and declared.can_accept
    return declared
