"""B3, one selected connector in a frozen enclosure.

The preflight operates on an in-memory copy. Only a separately confirmed
plan can write. The verification path never calls the inverse placement solver.
"""

from copy import deepcopy
from dataclasses import dataclass, field, replace
from decimal import Decimal
from math import hypot
from pathlib import Path

from ..core.revision_meta import digest, sha256
from ..eda.board_copy import file_locks
from ..eda.component_dimensions import KEY as MEASUREMENTS
from ..eda.port_exchange import Exchange, compare_pattern, read_identity
from ..eda.saved_pads import Footprints
from ..mechanical.port import Mouth, Placement, evaluate_port, solve_pose
from ..placement.local_revision import apply_target_poses, pose, route_candidate
from .b5_authorization import freeze, require_authorization, travel_mm
from .b5_margins import check_center_limit
from .dimensions import dimensions
from .panel import rules_for
from .pcb_travel import check_disk_travel, disk_displacement
from .planner import extract
from .port_brief import component_wording, explicit_lock, named_models, preview_only, specified_part
from .port_drawing import CALLOUTS
from .port_fit import check_insertion, fit_gaps
from .port_records import (
    AnchoredPattern,
    OriginalAssignment,
    PortRecord,
    inspect_record,
    port_conditions,
)
from .source_page import SourcePage
from .store import StalePlan, guard, local_path

READY = ("direct", "compensated")


def _synthetic_source(record):
    from .b3_examples import DEMO
    from .b5_examples import DRAWINGS

    drawings = DRAWINGS if isinstance(record.pattern, AnchoredPattern) else DEMO
    return next(
        (d for d in drawings.values() if sha256(d.svg().encode()) == record.source.image_sha256),
        None,
    )


@dataclass
class SourceBundle:
    records: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)
    bindings: list = field(default_factory=list)

    def add(self, key, raw, page=None, *, json_file=None):
        if json_file:
            self.bindings.append(
                {
                    "path": str(local_path(json_file[0])),
                    "sha256": json_file[1],
                    "role": key + "-json",
                }
            )
        if isinstance(raw, (Path, str)):
            path = local_path(raw)
            raw, checksum = PortRecord.load(path)
            self.bindings.append({"path": str(path), "sha256": checksum, "role": key + "-json"})
        if isinstance(raw, PortRecord):
            raw = raw.model_dump(mode="json")
        rec = PortRecord.model_validate(raw)
        self.records[key] = rec
        src = rec.source
        if page is not None:
            if isinstance(page, (Path, str)):
                page = SourcePage.read(page, src.page)
            if not isinstance(page, SourcePage):
                raise ValueError("请提供与尺寸匹配的本地页")
            page.check(src)
            ext = "png" if page.mime == "image/png" else "jpg"
            self.files[key + "-drawing." + ext] = page.image
            if page.path:
                self.bindings.append(
                    {"path": page.path, "sha256": page.file_hash, "role": key + "-drawing"}
                )
        elif src.kind == "synthetic":
            from .port_drawing import drawing_pdf

            drawing = _synthetic_source(rec)
            if not drawing or sha256(drawing_pdf(drawing)) != src.sha256 or src.page != 1:
                raise StalePlan("合成图纸摘要与演示记录不一致。")
            self.files[key + "-drawing.svg"] = drawing.svg().encode()
            if isinstance(rec.pattern, AnchoredPattern):
                self.files[key + "-drawing.pdf"] = drawing_pdf(drawing)
        elif src.kind == "drawing" or src.image_sha256 or src.sha256:
            raise ValueError(f"{src.name} 尚未载入所引原图，请选择对应文件和页码")
        return rec

    def checked(self):
        guard({"replacement_inputs": self.bindings})
        return self


def _slot(spec, ref):
    slots = [s for s in spec.side_cutouts if s.designator == ref]
    if len(slots) != 1:
        raise ValueError(f"{ref} 需要唯一绑定的原壳侧孔")
    return slots[0]


def _problems(profile, result, key):
    for problem in profile["issues"]:
        result["issues"].append(
            {
                **problem,
                "record": key,
                "kind": "review",
                "message": ("原件" if key == "old" else "替换件") + " · " + problem["message"],
            }
        )
    for feature, data in profile["structure_checks"].items():
        if not data["message"]:
            continue
        source = profile["record"]["source"]
        result["issues"].append(
            {
                **data,
                "kind": "blocked",
                "record": key,
                "field": "pattern",
                "feature": feature,
                "source": source["name"],
                "page": source["page"],
                "message": f"{result['ref']} {data['message']}",
            }
        )


def _annotate(value, profile):
    source = profile["record"]["source"]
    for item in value["conflicts"]:
        row = next(r for r in profile["rows"] if r["key"] == item["field"])
        item.update(
            source=source["name"],
            page=source["page"],
            annotation=row["annotation"],
            region=row["region"],
        )
    return value


def _project(profile, placement, spec, slot, threshold, reference, conditions):
    result = evaluate_port(
        spec,
        slot,
        placement,
        Mouth.from_mm(profile["mm"]),
        profile["tolerances_mm"],
        center_limit=threshold,
        reference_projection=reference,
        shell_tolerances=conditions.get("tolerances_mm"),
        projection_limit=conditions.get("projection_limit_mm"),
        plug=conditions.get("plug"),
    )
    check_insertion(result, profile, spec, conditions)
    return _annotate(result, profile)


def _scope_inputs(draft, ref, *, anchored, text=None):
    """Only board facts and existing locks, before interpreting the instruction."""
    design = draft.design
    hard, fixed = file_locks(design)
    roles = {"接口": "connector"}
    reference = {}
    if anchored:
        from .brief_dimensions import bind_dimensions

        roles.update({"按键": "button", "指示灯": "led", "安装孔": "mounting_hole"})
        reference = bind_dimensions(draft.spec, ref, text)
    items = draft.items()
    return {
        **reference,
        "refs": sorted(p.designator for p in design.components),
        "groups": {
            label: [r for r, p in items.items() if p["role"] == role]
            for label, role in roles.items()
        },
        "nets": sorted(n.net_name for n in design.nets),
        "direct": sorted(n.net_name for n in design.nets if any(r == ref for r, _ in n.nodes)),
        "fixed_nets": sorted(fixed),
        "file_locks": sorted(hard),
        "panel_locks": sorted(draft.panel_locks),
    }


def _scope(draft, ref, text, locked, protected, *, anchored=False):
    facts = _scope_inputs(draft, ref, anchored=anchored, text=text)
    return _scope_from_inputs(facts, ref, text, locked, protected, anchored=anchored)


def _scope_from_inputs(facts, ref, text, locked, protected, *, anchored):
    refs = set(facts["refs"])
    net_names = set(facts["nets"])
    if (
        not isinstance(text, str)
        or not isinstance(ref, str)
        or ref not in refs
        or not isinstance(locked, (list, tuple, set, frozenset))
        or not isinstance(protected, (list, tuple, set, frozenset))
        or not all(isinstance(n, str) and n.strip() for n in [*locked, *protected])
    ):
        raise ValueError("请提供换型位号、文字要求和有效的锁定清单")
    if anchored:
        from .b5_constraints import check_mandatory_traces, check_trace_scope, constraints

        wording, restrictions = constraints(text, ref, refs, net_names)
    else:
        from .b5_constraints import same_land_limits

        wording = component_wording(text, ref)
        restrictions = {
            "preview_only": preview_only(text, confirm_copy=True, operation="replace"),
            "requested_models": named_models(text, ref),
            "excluded_models": [],
            **same_land_limits(text, ref, refs),
        }
    intent = extract(
        wording,
        refs,
        groups=facts["groups"],
        nets=net_names,
    )
    if not anchored:
        specified_part(text, ref, refs)
    if intent.only_move and set(intent.only_move) != {ref}:
        raise ValueError(f"只允许所选 {ref} 换型，文字允许移动的位号不一致")
    if (
        intent.positions
        or intent.zones
        or intent.translations
        or intent.missing_ranges
        or intent.board_size_mm
        or intent.trace_locks
    ):
        raise ValueError("换型仅按原开孔计算坐标。请先处理新增的位置、板框、限高或线径约束")
    if unknown := set(locked) - refs:
        raise ValueError("锁定位号不存在 " + "、".join(sorted(unknown)))
    direct = set(facts["direct"])
    preserve = (net_names - direct) | set(facts["fixed_nets"])

    def resolve(name):
        matches = [n for n in net_names if n.casefold() == name.casefold()]
        if name in net_names:
            return name
        if len(matches) != 1:
            raise ValueError(f"未能确定保护网络 {name}")
        return matches[0]

    preserve.update(resolve(n) for n in [*protected, *intent.protected_nets])
    if intent.only_route:
        preserve.update(net_names - {resolve(n) for n in intent.only_route})
    if intent.protect_all:
        preserve.update(net_names)
    if anchored:
        check_mandatory_traces(text, preserve, net_names - preserve)
        check_trace_scope(wording, intent, net_names)
    scope = {
        "intent": intent.model_dump(mode="json"),
        "direct": sorted(direct),
        "protected": sorted(preserve),
        "allowed": sorted(net_names - preserve),
        "file_locked": ref in facts["file_locks"],
        "user_locked": ref in set(locked) | set(intent.locks) | set(facts["panel_locks"])
        or explicit_lock(wording, ref),
        **restrictions,
    }
    if anchored:
        from .brief_coverage import coverage_gaps
        from .brief_dimensions import dimension_conflicts
        from .brief_evidence import Brief

        evidence = Brief(text)
        evidence.basis.extend(scope["basis"])
        evidence.circuits(intent)
        scope["basis"] = evidence.ordered()
        if any(item["effect"] == "part_lock" for item in scope["basis"]):
            scope["user_locked"] = True
        scope["clarifications"].extend(dimension_conflicts(facts, scope))
        gaps = coverage_gaps(text, ref, scope)
        scope["coverage_gaps"] = gaps
        scope["clarifications"].extend(dict.fromkeys(gap["reason"] for gap in gaps))
    return scope


def _record_rows(info, ref):
    rows = []
    for prefix, key in (("原件", "old"), ("替换件", "new")):
        profile = info[key]
        for row in profile["rows"]:
            rows.append(
                {
                    "target": prefix + " " + profile["record"]["model"],
                    "field": key + "." + row["key"],
                    "name": row["label"],
                    "value": row["mm"],
                    "source": f"{row['source']} · 第 {row['page']} 页 · {row['annotation']}",
                    "review": bool(row["problems"]),
                    "ref": ref,
                }
            )
    return rows


def _lock_poses(design, ref, position):
    result = {part.designator: pose(part) for part in design.components}
    origin = design.board.origin
    result[ref].update(x=position.x + origin.x, y=position.y + origin.y)
    return result


def _shell_known(draft, ref):
    fields = draft.original_fields or {}
    if not draft.shell or not all(
        k in fields
        for k in (
            "board_thickness_mm",
            "standoff_height_mm",
            "wall_thickness_mm",
            "xy_fit_per_side_mm",
        )
    ):
        return False
    if "enclosure_name" in fields:
        return any(
            s.get("designator") == ref
            and all(
                k in s
                for k in (
                    "edge",
                    "center_along_edge_mm",
                    "width_mm",
                    "height_mm",
                    "z_bottom_mm",
                    "tolerance_mm",
                )
            )
            for s in fields.get("side_cutouts", [])
        )
    return any(
        s.get("designator") == ref
        and all(
            s.get(k) is not None
            for k in ("edge", "x_mm", "y_mm", "width_mm", "height_mm", "z_bottom_mm")
        )
        for s in fields.get("openings", [])
    )


def route_exchange(design, trial, *, anchored, pads_for, protected, rules):
    if anchored:
        from ..eda.port_retention import keep_route_metadata, routing_view

    result = route_candidate(
        routing_view(design) if anchored else design,
        trial,
        partial=True,
        pads_for=pads_for,
        protected=protected,
        rules=rules,
    )
    if anchored:
        keep_route_metadata(design, trial, result["changed_nets"])
    return result


def _bounded_pose(initial, centered, scope):
    """Stay on the line toward alignment, never exceeding a literal shift cap."""
    cap = scope["max_shift_mm"]
    dx, dy = centered.x - initial.x, centered.y - initial.y
    distance = hypot(dx, dy)
    if cap is None or distance <= cap:
        return centered
    if dx == 0 or dy == 0:
        # The connector normally moves along a single edge. Avoid losing
        # digits by scaling the offset out and back at an exact user limit.
        axis, offset = ("x", dx) if dx else ("y", dy)
        position = Decimal(str(getattr(initial, axis))) + Decimal(str(cap if offset > 0 else -cap))
        return replace(initial, **{axis: float(position)})
    return replace(initial, x=initial.x + dx * cap / distance, y=initial.y + dy * cap / distance)


def assess(
    draft,
    bundle,
    ref,
    text,
    *,
    approve_scope=False,
    locked=(),
    protected=(),
    tolerance=0.1,
    original_assignment=None,
    comparison_only=False,
):
    """Return all findings, including negative margins. A failed assessment has no plan ID."""
    from .verification import geometry, verify_saved_design

    if draft.mode != "reuse" or not draft.base:
        raise ValueError("请先载入单灯演示原板或关闭后导入已有工程和原壳")
    if (
        type(approve_scope) is not bool
        or type(tolerance) not in (float, int)
        or not 0 < tolerance <= 1
    ):
        raise ValueError("请明确确认换型范围，中心阈值需大于 0 且不超过 1 mm")
    design, spec = draft.design, draft.spec
    old, new = (bundle.records[k] for k in ("old", "new"))
    anchored = any(isinstance(p.pattern, AnchoredPattern) for p in (old, new))
    if anchored:
        check_center_limit(tolerance)
    facts = _scope_inputs(draft, ref, anchored=anchored, text=text)
    scope = _scope_from_inputs(facts, ref, text, locked, protected, anchored=anchored)
    slot = _slot(spec, ref)
    part = design.get_component(ref)
    initial = Placement.on_board(part, design.board)
    conditions = port_conditions(draft.original_fields or {}).get(ref, {})
    result = {
        "ref": ref,
        "threshold_mm": tolerance,
        "approved_scope": (
            approve_scope
            and not comparison_only
            and not scope["preview_only"]
            and not scope.get("clarifications")
        ),
        "old": inspect_record(old),
        "new": inspect_record(new),
        "scope": scope,
        "issues": [],
        "slot": slot.model_dump(),
        "shell_hash": draft.shell_hash,
        "source_hash": draft.source_hash,
        "base_hash": draft.base_hash,
        "attachments": {k: sha256(v) for k, v in bundle.files.items()},
        "shell_digest": digest(spec.model_dump()),
        "conditions": conditions,
        "conditions_digest": digest(conditions),
        "states": {},
        "pattern_checks": {},
        "outcome": "review",
        "bindings": deepcopy(bundle.bindings),
    }
    result["records_digest"] = digest([result[k]["record"] for k in ("old", "new")])
    rules = rules_for(design, spec, draft.zones)
    poses = {}

    def problem(message, field="pattern", *, key="new", kind="blocked", literal=False, **more):
        src = bundle.records[key].source
        literal = anchored and literal
        if more.get("direction", "").startswith("plug_"):
            message += " · 插头依据 " + conditions["evidence"]
        result["issues"].append(
            {
                "kind": kind,
                "record": key,
                "message": message,
                "field": field,
                "source": "用户原话与换型范围" if literal else src.name,
                "page": None if literal else src.page,
                **more,
            }
        )

    # Keep the ordinary pre-consent path free of solver results. B5's
    # read-only comparison must still explain why a candidate does not fit.
    analysis_only = anchored and (scope["preview_only"] or scope["clarifications"])
    if not approve_scope and not comparison_only and not analysis_only:
        problem(f"请先确认仅允许 {ref} 换型及必要直连布线", "scope", kind="review", literal=True)
    fixture_pair = False
    if anchored:
        from .b5_examples import is_fixture_record

        fixture_pair = (
            ref == "J1"
            and design.project_name == "BoardFit-Synthetic-10"
            and all(is_fixture_record(p) for p in (old, new))
        )
        result["anchored"] = True
        result["synthetic_fixture"] = fixture_pair
        if fixture_pair:
            from .b5_installation import draft_gaps

            for gap in draft_gaps(draft):
                problem(gap, "shell", key="old", kind="review")
        for gap in fit_gaps(conditions):
            problem("插接依据待核对 · " + gap, "shell", kind="review")
    if not _shell_known(draft, ref):
        problem(
            "原壳侧孔、板厚、支柱、壁厚或装配余量依据不全，请补全原壳 JSON", "shell", kind="review"
        )
    if new.model and new.model == old.model:
        problem("请指定与原件不同的替换型号", "model", kind="review")
    if new.model.casefold() in {name.casefold() for name in scope.get("excluded_models", ())}:
        problem(f"文字明确排除了 {new.model}，请选择其他型号", "model", key="new")
    for code in scope["requested_models"]:
        if code.casefold() != new.model.casefold():
            problem(
                f"文字指定新型号 {code}，当前选用 {new.model or '未填写'}，请统一文字和图纸。",
                "model",
                kind="review",
            )
    if scope["user_locked"] or scope["file_locked"]:
        problem(
            f"{ref} " + ("工程硬锁" if scope["file_locked"] else "用户锁定") + "，禁止移动或换型",
            "scope",
            literal=not scope["file_locked"],
        )
    for key in ("old", "new"):
        _problems(result[key], result, key)
        record = bundle.records[key]
        if record.source.kind == "synthetic":
            source = _synthetic_source(record)
            if not source or source.model != record.drawing_model or record.unit != "mm":
                problem("合成图号或标注单位与核对记录不符", "model", key=key, kind="review")
    try:
        verify_saved_design(design)
        identity = read_identity(design, ref)
        result["identity"] = identity
        if anchored and fixture_pair:
            from ..eda.port_retention import check_source_index
            from .b5_installation import installation

            check_source_index(design, ref)
            fit = installation(design, spec, ref, conditions=conditions, threshold_mm=tolerance)
            for reason in fit["issues"]:
                problem(reason, "shell", key="old")
            for reason in fit["pending"]:
                problem(reason, "shell", key="old", kind="review")
        if any(i["locked"] for i in identity.values()) and not scope["file_locked"]:
            problem(f"{ref} 的原理图或属性存在工程硬锁", "scope")
        prior = identity["PCB"]["manufacturer_part"] or identity["PCB"]["value"]
        if prior and prior != old.model:
            problem(
                f"{ref} 原工程型号 {prior} 与旧件资料 {old.model} 不同",
                "model",
                key="old",
                kind="review",
            )
        if original_assignment:
            link = OriginalAssignment.model_validate(original_assignment)
            if (
                prior
                or not link.confirmed
                or link.ref != ref
                or link.model != old.model
                or link.base_hash != draft.base_hash
            ):
                problem(
                    f"{ref} 旧料核对依据与原板、位号或旧件型号不一致",
                    "assignment",
                    key="old",
                    kind="review",
                )
            else:
                result["original_assignment"] = link.model_dump()
        elif not prior:
            problem(
                f"{ref} 原工程缺少可回读的型号，需提供旧料标识或 BOM 行号并确认关联",
                "assignment",
                key="old",
                kind="review",
            )
        for key, record in (("old", old), ("new", new)):
            matches, issues = compare_pattern(design, ref, record.pattern, identity)
            result["pattern_checks"][key] = matches
            reported = {i["message"] for i in result["issues"] if i["record"] == key}
            for issue in issues:
                if issue not in reported:
                    problem(issue, key=key)
            mm = result[key]["mm"]
            for name, value in (
                ("body_x", part.width_mm),
                ("body_y", part.footprint_depth_mm),
                ("body_z", part.height_mm),
            ):
                if key == "new" and name == "body_z":
                    continue
                if name in mm and abs(mm[name] - value) > 1e-5:
                    problem(
                        f"{ref} {CALLOUTS[name].title} 与原工程 {value:g} mm 不符，"
                        f"资料为 {mm[name]:g} mm，当前仅支持同平面外形的同焊盘封装",
                        name,
                        key=key,
                    )
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        problem(str(exc))
    if not result["issues"] and all(len(result[k]["mm"]) == len(CALLOUTS) for k in ("old", "new")):
        states = result["states"]
        original, replacement = result["old"], result["new"]
        try:
            baseline = _project(
                original, initial, spec, slot, tolerance, original["mm"]["projection"], conditions
            )
            states["original"] = baseline
            reference = baseline["projection_mm"]
            for issue in baseline["conflicts"]:
                problem(
                    f"原件与原壳不匹配 · {issue['message']}",
                    issue["field"],
                    key="old",
                    direction=issue["direction"],
                    shortfall_mm=issue["shortfall_mm"],
                )
            direct = _project(replacement, initial, spec, slot, tolerance, reference, conditions)
            states["direct"] = direct
            mouth = Mouth.from_mm(replacement["mm"])
            centered = solve_pose(slot, spec.board_size_mm, initial, mouth)
            corrected = _bounded_pose(initial, centered, scope)
            if corrected != centered:
                states["centered"] = _project(
                    replacement, centered, spec, slot, tolerance, reference, conditions
                )
            final = _project(replacement, corrected, spec, slot, tolerance, reference, conditions)
            states["compensated"] = final
            selected = initial if direct["ok"] else corrected
            result["selected"] = "direct" if direct["ok"] else "compensated"
            if not direct["ok"]:
                if not final["ok"] and "centered" in states and states["centered"]["ok"]:
                    from .b5_sweep import lateral_window

                    window = lateral_window(direct)
                    cap = scope["max_shift_mm"]
                    minimum = max(0.0, window["low_mm"], -window["high_mm"])
                    shortfall = float(Decimal(str(minimum)) - Decimal(str(cap)))
                    problem(
                        f"{ref} 位移上限 {cap:g} mm。原壳开孔及公差要求沿 {window['axis']} 轴"
                        f"至少补偿 {minimum:.3f} mm，还差 {shortfall:g} mm。"
                        "可改看满足当前上限的型号，或在明确新要求后重新比选。",
                        "scope",
                        literal=True,
                        shortfall_mm=shortfall,
                        minimum_shift_mm=minimum,
                    )
                for issue in final["conflicts"]:
                    problem(
                        issue["message"],
                        issue["field"],
                        direction=issue["direction"],
                        shortfall_mm=issue["shortfall_mm"],
                    )
            poses = _lock_poses(design, ref, selected)
            result["delta_mm"] = [
                round(selected.x - initial.x, 8),
                round(selected.y - initial.y, 8),
            ]
            if not result["issues"]:
                # Run both orientation and body/plug checks, and preview *actual* routing scope.
                plugs = plug_for(result)
                prior_errors, _, prior_assembly = geometry(
                    design,
                    spec,
                    rules,
                    tolerance,
                    mouths={ref: Mouth.from_mm(original["mm"])},
                    plug_overrides=plugs,
                )
                result["old_plug"] = next(
                    (r for r in prior_assembly["interfaces"] if r["ref"] == ref), None
                )
                if prior_errors:
                    problem(
                        "原板与冻结结构冲突 · " + " / ".join(dict.fromkeys(prior_errors)),
                        "shell",
                        key="old",
                    )
                trial = apply_target_poses(design, poses)
                trial.get_component(ref).height_mm = mouth.body_height
                errors, _, assembly = geometry(
                    trial, spec, rules, tolerance, mouths={ref: mouth}, plug_overrides=plugs
                )
                result["plug"] = next((r for r in assembly["interfaces"] if r["ref"] == ref), None)
                if errors:
                    problem(" / ".join(dict.fromkeys(errors)), "scope")
                if not result["issues"]:
                    try:
                        route = route_exchange(
                            design,
                            trial,
                            anchored=anchored,
                            pads_for=Footprints.read(design),
                            protected=scope["protected"],
                            rules=rules,
                        )
                    except ValueError:
                        if fixture_pair:
                            from .b5_impact import describe_frozen, frozen_copper

                            if proof := frozen_copper(design, trial, ref, scope["protected"]):
                                result["frozen_copper"] = proof
                                for finding in describe_frozen(proof):
                                    problem(field="copper", **finding)
                        raise
                    result["routing_preview"] = {
                        k: route[k]
                        for k in (
                            "moved",
                            "changed_nets",
                            "other_nets",
                            "track_length_mm",
                            "via_count",
                        )
                    }
                    if anchored and fixture_pair:
                        from ..eda.eprj3 import Eprj3IO
                        from .b5_impact import contact_review, copper_witnesses, pending_evidence

                        proof = copper_witnesses(
                            trial,
                            Eprj3IO.read_copper(design),
                            trial.metadata["routing"],
                            ref,
                            route["changed_nets"],
                        )
                        result["contact_review"] = contact_review(proof)
                        for issue in pending_evidence(proof):
                            problem(issue, "copper", kind="review")
                    if anchored and not fixture_pair:
                        problem(
                            "固定脚换型限隔离合成夹具。导入资料只读，原生器件关联需人工复验。",
                            "scope",
                            kind="review",
                        )
                    elif not result["issues"]:
                        result["outcome"] = result["selected"]
        except ValueError as exc:
            problem(str(exc), "scope")
    # Permission is independent of feasibility. Keep the geometry, including
    # the reason a particular part would fail, even on a read-only request.
    if scope["preview_only"]:
        problem(
            "本次只读，仅评估兼容性和试算。需要改板时请更新原文，重新比选并确认。",
            "scope",
            kind="review",
            literal=True,
        )
    for reason in scope.get("clarifications", ()):
        problem(reason, "scope", kind="review", literal=True)
    if any(row["kind"] == "blocked" for row in result["issues"]):
        result["outcome"] = "blocked"
    elif result["issues"]:
        result["outcome"] = "review"
    if result["outcome"] in READY and result["approved_scope"]:
        result["authorization"] = freeze(draft, result, text, locked, protected, poses, facts)
        result["authorization_digest"] = digest(result["authorization"])
    return result, rules, poses


def preview(draft, assessment, text, routing_rules):
    scope = assessment["scope"]
    ref = assessment["ref"]
    board = draft.design
    locks = sorted(c.designator for c in board.components if c.designator != ref)
    data = assessment["states"]
    original = assessment["old"]["record"]["model"]
    model = assessment["new"]["record"]["model"]
    moves = {}
    if assessment.get("delta_mm") and any(assessment["delta_mm"]):
        moves[ref] = {
            "from": data["original"]["origin_mm"],
            "to": data[assessment["selected"]]["origin_mm"],
        }
    return {
        "id": None,
        "mode": "reuse",
        "generation": draft.generation,
        "template": draft.template_name,
        "instruction": text,
        "intent": scope["intent"],
        "model": "本机规则 · 换型",
        "must_do": [
            f"{ref} 从 {original} 换为 {model}，同步原理图及 PCB，逐项回读",
            "按原壳侧孔核对开口、插接面、中心高度和余量",
        ],
        "must_not_change": ["板框、原壳、安装孔、按键、灯窗、其他器件、网表和受保护铜线"],
        "allowed": [
            f"只调整 {ref}，必要时仅可修改直连网络 " + ("、".join(scope["allowed"]) or "（无）")
        ],
        "pending": [
            *draft.notes,
            (
                "已按矩形插头包络做名义扫掠，"
                if (assessment.get("plug") or {}).get("plug_clearance_verified")
                else "插头包络待复核，"
            )
            + (
                "已核对合成插深及包胶止挡，实际壳体、三维模型及实物试装待复核"
                if assessment.get("anchored") and assessment["outcome"] in READY
                else "有效插深、未给出的制造及壳体公差、STEP 和实物试装待复核"
            ),
        ],
        "locks": locks,
        "protected_nets": scope["protected"],
        "preferred_nets": [],
        "items": draft.items(),
        "gauge_locks": {},
        "internal_targets": {},
        "mounting_copper": [],
        "conflicts": [],
        "compare_routing": False,
        "tolerance_mm": assessment["threshold_mm"],
        "component_measurements": deepcopy(board.metadata.get(MEASUREMENTS, {})),
        "board_size_mm": list(draft.spec.board_size_mm),
        "frozen_zone_count": len(draft.zones),
        "dimensions": [*dimensions(draft), *_record_rows(assessment, ref)],
        "zones": [z.model_dump() for z in draft.zones],
        "source_hash": draft.source_hash,
        "shell_hash": draft.shell_hash,
        "routing_rules": routing_rules,
        "original_direct_nets": scope["direct"],
        "original_conflict_refs": [ref] if moves else [],
        "requested_moves_mm": moves,
        "replacement": assessment,
    }


def _fixture_pattern(assessment):
    """Derive the exchange family from the signed-off records, not just UI flags."""
    pair = [PortRecord.model_validate(assessment[key]["record"]) for key in ("old", "new")]
    if any(isinstance(record.pattern, AnchoredPattern) for record in pair) or assessment.get(
        "anchored"
    ):
        from .b5_examples import is_fixture_record

        if (
            assessment.get("anchored") is not True
            or assessment.get("synthetic_fixture") is not True
            or assessment["ref"] != "J1"
            or not all(is_fixture_record(record) for record in pair)
        ):
            raise ValueError("固定脚换型仅限已核对的隔离合成夹具")
        check_center_limit(assessment.get("threshold_mm"))
        return pair[1].pattern
    return None


def require_b3_permission(plan):
    """A current instruction cannot repair a missing or contradictory B3 approval."""
    try:
        assessment = plan["replacement"]
        scope = assessment["scope"]
        if (
            assessment.get("anchored")
            or plan.get("mode") != "reuse"
            or not plan.get("id")
            or plan.get("approval_digest")
            != digest({k: v for k, v in plan.items() if k != "approval_digest"})
        ):
            raise StalePlan("原始换型计划与签发摘要不一致，请重新比选并确认本次换型。")
        if (
            scope.get("preview_only") is not False
            or scope.get("file_locked") is not False
            or scope.get("user_locked") is not False
            or scope.get("clarifications")
            or scope.get("coverage_gaps")
            or plan["tolerance_mm"] != assessment["threshold_mm"]
            or plan["protected_nets"] != scope["protected"]
            or plan["original_direct_nets"] != scope["direct"]
            or plan["intent"] != scope["intent"]
            or plan["source_hash"] != assessment["source_hash"]
            or plan["shell_hash"] != assessment["shell_hash"]
            or assessment["records_digest"]
            != digest([assessment[k]["record"] for k in ("old", "new")])
        ):
            raise StalePlan("换型对象、锁定或只读范围与写入条件不一致，请重新比选并确认。")
        # Use the writer's actual checks, including the pattern type. An
        # anchored exchange cannot fall back to this path by deleting a flag.
        exchange_for(assessment)
    except StalePlan:
        raise
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise StalePlan("换型资料或范围未确认，仅供查看。请核对原件后重新比选。") from exc


def exchange_for(assessment):
    if (
        assessment.get("outcome") not in READY
        or assessment.get("approved_scope") is not True
        or assessment.get("issues") != []
    ):
        raise ValueError("换型资料或范围未确认，无法写入")
    pattern = _fixture_pattern(assessment)
    auth = require_authorization(assessment)
    for side in ("old", "new"):
        profile = assessment[side]
        measured = inspect_record(PortRecord.model_validate(profile["record"]))
        if digest(profile.get("mm")) != digest(measured["mm"]):
            raise StalePlan("换型尺寸与已确认的原始记录不一致。")
    target_mil = tuple(float(auth["pcb"]["destination"][k]) for k in ("x", "y"))
    permitted = frozenset(auth["operation"]["writable_nets"])
    return Exchange(
        assessment["ref"],
        assessment["old"]["record"]["model"],
        assessment["new"]["record"]["model"],
        assessment["new"]["mm"]["body_z"],
        unmarked=_unmarked(assessment),
        anchored_pattern=pattern,
        target_mil=target_mil,
        permitted_nets=permitted,
    )


def _unmarked(assessment):
    if not assessment.get("original_assignment"):
        return False
    link = OriginalAssignment.model_validate(assessment["original_assignment"])
    if not (
        link.confirmed
        and link.base_hash == assessment["base_hash"]
        and link.ref == assessment["ref"]
        and link.model == assessment["old"]["record"]["model"]
    ):
        raise StalePlan("旧料标识与冻结原板及型号记录不一致。")
    return True


def plug_for(assessment):
    plug = assessment.get("conditions", {}).get("plug")
    return {assessment["ref"]: plug} if plug else {}


def verify_exchange(original, actual, spec, assessment, *, zones=()):
    """Read the actual geometry and the original brief without invoking the solver."""
    if digest(spec.model_dump()) != assessment["shell_digest"]:
        raise StalePlan("原壳开孔或高度基准与计划不一致。")
    conditions = assessment.get("conditions", {})
    if digest(conditions) != assessment.get("conditions_digest", digest({})):
        raise StalePlan("原壳公差或插头包络与计划不一致。")
    if original.board != actual.board or original.nets != actual.nets:
        raise ValueError("回读板框或网表与原板不同")
    ref = assessment["ref"]
    profiles = []
    for key in ("old", "new"):
        record = PortRecord.model_validate(assessment[key]["record"])
        review = inspect_record(record)
        if review["issues"] or any(s["message"] for s in review["structure_checks"].values()):
            raise ValueError("冻结尺寸未通过重新核对")
        profiles.append(review)
    old, new = profiles
    if digest([old["record"], new["record"]]) != assessment["records_digest"]:
        raise StalePlan("独立复算时发现尺寸已变更。")
    exchange = Exchange(
        ref,
        old["record"]["model"],
        new["record"]["model"],
        new["mm"]["body_z"],
        unmarked=_unmarked(assessment),
        anchored_pattern=_fixture_pattern(assessment),
    )
    before = exchange.check_source(original)
    after = exchange.check_saved(actual)
    library_blocks = {}
    if assessment.get("anchored"):
        for document in ("SCH_PAGE", "PCB"):
            left, right = (d._eprj3_source.docs[document][:-1] for d in (original, actual))
            if [b._original for b in left] != [b._original for b in right]:
                raise ValueError(f"{document} 前置库块未原样保留")
            library_blocks[document] = {
                "count": len(left),
                "sha256": sha256("".join(b._original for b in right).encode()),
            }
        _, defects = compare_pattern(
            original, ref, PortRecord.model_validate(old["record"]).pattern, before
        )
        if defects:
            raise ValueError("原板封装复核失败 · " + " / ".join(defects))
    for key in ("SCH_PAGE", "PCB"):
        for name in ("footprint", "device", "symbol", "unique_id", "locked"):
            if before[key][name] != after[key][name]:
                raise ValueError(f"{ref} 的 {key} 库引用、关联或锁定发生变化")
    comparisons, defects = compare_pattern(
        actual, ref, PortRecord.model_validate(new["record"]).pattern, after
    )
    if defects:
        raise ValueError(" / ".join(defects))
    location = actual.get_component(ref)
    source = original.get_component(ref)
    if location.pcb_rotation != source.pcb_rotation or location.layer != source.layer:
        raise ValueError(f"{ref} 朝向或板面发生变化")
    permission = {}
    displacement_error = None
    if assessment.get("anchored") or "authorization" in assessment:
        auth = require_authorization(assessment, original=original, spec=spec, receipt=True)
        cap = auth["max_shift_mm"]
        try:
            travel = travel_mm(ref, pose(source), pose(location), cap)
            measured = disk_displacement(original, actual, ref)
            check_disk_travel(ref, measured, cap, sealed=auth.get("pcb"))
            if pose(location) != auth["destination"]:
                raise ValueError(f"{ref} 回读位置与确认位置不一致")
            permission = {
                "travel_mm": travel,
                "max_shift_mm": cap,
                "preview_only": False,
                "pcb_displacement": measured,
            }
        except ValueError as exc:
            # Report the actual aperture conflict too, even when the raw
            # coordinates already prove that this is not the approved pose.
            displacement_error = exc
    if any(
        original.get_component(c.designator) != c for c in actual.components if c.designator != ref
    ):
        raise ValueError("换型以外的器件或属性发生变化")
    slot = _slot(spec, ref)
    limit = assessment["threshold_mm"]
    prior = _project(
        old,
        Placement.on_board(source, original.board),
        spec,
        slot,
        limit,
        old["mm"]["projection"],
        conditions,
    )
    computed = _project(
        new,
        Placement.on_board(location, actual.board),
        spec,
        slot,
        limit,
        prior["projection_mm"],
        conditions,
    )
    if not prior["ok"] or not computed["ok"]:
        reasons = " / ".join(p["message"] for p in prior["conflicts"] + computed["conflicts"])
        if displacement_error:
            reasons += f" / {displacement_error}"
        raise ValueError(f"{ref} 回读插口复算不符 · " + reasons)
    if displacement_error:
        raise displacement_error
    retention = {}
    mounts = {}
    if assessment.get("anchored"):
        from ..eda.port_retention import check_retained
        from .b5_installation import compare_installations

        expected = rules_for(original, spec, zones).enclosure.model_dump(mode="json")
        retention = check_retained(original, actual, ref, assessment["scope"]["allowed"], expected)
        mounts = compare_installations(
            original,
            actual,
            spec,
            ref,
            before=prior,
            after=computed,
            conditions=conditions,
            threshold_mm=limit,
        )
    return {
        "ref": ref,
        "identity": after,
        **({"library_blocks": library_blocks, "retention": retention} if library_blocks else {}),
        **({"installation": mounts} if mounts else {}),
        "prior_identity": before,
        "conditions": conditions,
        "original_assignment": assessment.get("original_assignment"),
        "pads": comparisons,
        "original": prior,
        "measured": computed,
        **permission,
        "model": exchange.model,
        "passed": True,
        "shell_digest": assessment["shell_digest"],
        "records_digest": assessment["records_digest"],
        "source": "SCH_PAGE + PCB · 独立重读器件属性、朝向、板面和坐标，使用原壳复算",
    }
