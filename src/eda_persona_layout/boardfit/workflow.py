"""BoardFit AI. Preview, freeze, solve on copies, reread, then review."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from re import fullmatch
from shutil import copytree
from threading import Lock
from time import perf_counter
from uuid import uuid4

from ..agents.orchestrator import route_offline_design
from ..core.copper_diff import compare_copper
from ..core.models import Point2D
from ..core.revision_meta import digest, sha256
from ..eda.board_copy import copper_records, file_locks, write_board_copy
from ..eda.component_dimensions import KEY as MEASUREMENTS
from ..eda.eprj3 import Eprj3IO
from ..eda.saved_pads import Footprints
from ..mechanical.assembly import check_assembly
from ..placement.contact_balance import balance_placement, landing_measurements
from ..placement.copper_clearance import mounting_frame, nearby_copper
from ..placement.enclosure_handoff import EnclosureSpec, build_enclosure_spec
from ..placement.extractor import ConstraintExtractor
from ..placement.local_revision import (
    RepackFailure,
    apply_target_poses,
    enforce_protected,
    mounting_pad_conflicts,
    pose,
    rank,
    route_candidate,
    solve_local,
    solve_whole,
)
from ..placement.metrics import evaluate_layout
from ..placement.solver import PhysicsEnclosurePlacer
from ..placement.wire_sizes import describe_gauges, gauge_locks
from .b5_authorization import (
    bind_confirmed_write,
    comparison_choice,
    require_authorization,
    require_plan,
)
from .dimensions import dimensions
from .panel import (
    Draft,
    PanelPoint,
    merge_zones,
    panel_errors,
    read_shell,
    rules_for,
    shell_fields,
    template,
    validate_zone,
)
from .planner import board_size, design_template, extract
from .port_brief import write_permission
from .port_records import verify_transcription
from .replacement import READY, SourceBundle, assess, exchange_for, route_exchange
from .replacement import preview as replacement_preview
from .store import (
    CheckpointDelayed,
    ReviewStore,
    StalePlan,
    evidence_bytes,
    guard,
    local_path,
    output_path,
    project_hash,
    require_write_instruction,
    verify_artifact,
    verify_project,
    verify_readback,
    verify_record,
)
from .verification import (
    check_candidate,
    geometry,
    read_verified,
    revision,
    save,
    snapshot,
    verify_saved_design,
)


def _inputs(draft):
    return {
        key: str(getattr(draft, key) or "")
        for key in ("source", "shell", "source_hash", "shell_hash", "base", "base_hash")
    }


def _panel_permission(draft, text):
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise ValueError("请输入不超过 4000 字的设计要求")
    return write_permission(text, operation=draft.mode)


def _ordinary_stamp(draft, plan, spec, rules, locks):
    """Seal server-side values, including the solver inputs absent from the UI."""
    return digest(
        [
            draft.key,
            draft.generation,
            _inputs(draft),
            draft.design.model_dump(mode="json"),
            plan,
            spec.model_dump(mode="json"),
            rules.model_dump(mode="json"),
            locks,
        ]
    )


def _read_candidate(artifact):
    """Pose and copper comparisons must also use the bytes in the original review."""
    files = verify_project(artifact["project"], artifact["hash"])
    design, copper = read_verified(artifact["project"])
    verify_readback(design, files)
    return design, copper


def _copy_hash(original_files, written):
    # Windows may preserve different letter casing for an indexed filename.
    replaced = {Path(name) for name in written}
    unchanged = {k: v for k, v in original_files.items() if Path(k) not in replaced}
    return digest({**unchanged, **written})


class _CancelledPlan(StalePlan):
    """A concurrent edit or discard superseded an already running solve."""


def _quarantine(folder, kind, error):
    """A rejected candidate is never published. Keep its files for inspection."""
    directory = local_path(folder)
    target = local_path(directory / kind, must_exist=False)
    if target.parent == directory and target.is_dir():
        quarantine = directory / ("quarantine-" + kind)
        target.rename(quarantine)
        marker = directory / "quarantine.json"
        if marker.exists():
            marker = directory / (quarantine.name + ".json")
        save(
            local_path(marker, must_exist=False),
            {"folder": quarantine.name, "eligible": False, "reason": str(error)},
        )


_DFM_NAMES = {
    "min_trace_width_mm": "线宽",
    "min_trace_spacing_mm": "铜间距",
    "min_copper_to_edge_mm": "铜到板边",
    "min_component_to_edge_mm": "器件到板边",
    "min_component_clearance_mm": "器件间距",
    "min_via_drill_mm": "过孔孔径",
    "min_annular_ring_mm": "环宽",
}


def routing_rules(design):
    missing = sorted(set(_DFM_NAMES) - design.dfm.model_fields_set)
    return {
        "minimum_mm": design.dfm.model_dump(),
        "using_defaults": missing,
        "power_rails": sorted(r.net_name for r in design.power_rails),
        "sizing": "双层网格布线优先沿用原网累计长度最大的线宽与常用过孔，焊盘引出、密集扇出或制造约束可能改变尺寸。以回读结果为准。",
    }


def _poses(design, items):
    origin = design.board.origin
    return {
        ref: {
            **pose(design.get_component(ref)),
            "x": item["x"] + origin.x,
            "y": item["y"] + origin.y,
        }
        for ref, item in items.items()
    }


def _radial_panel(base, locks):
    """An optional companion layout translates the parts inside the ring too."""
    proposal = None
    for group in ConstraintExtractor.extract(base).user_facing_groups:
        if group.align_axis != "radial" or not set(group.designators) <= locks.keys():
            continue
        deltas = {
            (
                round(locks[r]["x"] - base.get_component(r).pcb_pos.x, 6),
                round(locks[r]["y"] - base.get_component(r).pcb_pos.y, 6),
            )
            for r in group.designators
        }
        if len(deltas) == 1:
            dx, dy = deltas.pop()
            if not (dx or dy):
                continue
            center = base.get_component(group.center_designator).pcb_pos
            for c in base.components:
                p = c.pcb_pos
                if (
                    c.designator not in locks
                    and (p.x - center.x) ** 2 + (p.y - center.y) ** 2 < group.radius_mm**2
                ):
                    if proposal is None:
                        proposal = apply_target_poses(base, locks)
                    shifted = proposal.get_component(c.designator)
                    shifted.pcb_pos = Point2D(x=p.x + dx, y=p.y + dy)
    return proposal


def _pack(design, rules, locks):
    result = PhysicsEnclosurePlacer.solve(design, rules, locked_poses=locks)
    if not result.feasible:
        raise ValueError(" / ".join(result.infeasibility_reasons))
    return result.design


class Studio:
    """Draft and preview state is transient. Confirmed candidates survive a restart."""

    def __init__(self, root, model=None):
        self.root = output_path(root)
        self.store = ReviewStore(self.root, publication_check=self._claim_publication)
        self._plans = {}
        self._inflight = {}
        self._comparisons = {}
        self._active = {}
        self._lock = Lock()
        self.model = model

    def open_project(self, project, shell=None):
        source = Eprj3IO.project_root(local_path(project))
        if self.root.is_relative_to(source):
            raise ValueError("输出目录必须独立于原工程")
        source_hash = project_hash(source)
        key = digest(["project", str(source).casefold()])
        generation, head = self.store.head(key)
        base = Path(head["project"]) if head else source
        base_hash = head["hash"] if head else source_hash
        if head:
            previous = self.store.get(head["id"])
            verify_record(previous)
            base_files = verify_artifact(previous["candidates"][head["choice"]])
            if previous["inputs"]["source_hash"] != source_hash:
                raise StalePlan("原工程已改变，请在新的独立副本中开始评审。")
            shell = shell or previous["inputs"]["shell"]
        shell = local_path(shell) if shell else None
        if shell and (shell.suffix.lower() != ".json" or shell.stat().st_size > 1024 * 1024):
            raise ValueError("请选择本地 JSON 原壳文件")
        raw = shell.read_bytes() if shell else None
        fields = shell_fields(raw)
        measurements = fields.pop("component_measurements", None)
        original = Eprj3IO.read(source, measurements=measurements)
        design = Eprj3IO.read(base, measurements=measurements) if head else original
        spec, origin, notes, zones = read_shell(original, fields)
        shell_hash = sha256(raw) if raw is not None else digest(spec.model_dump())
        if head and previous["inputs"]["shell_hash"] != shell_hash:
            raise StalePlan("当前版本绑定的原壳与此次输入不同，请核对原壳或使用另一份工程副本。")
        verify_readback(original, verify_project(source, source_hash))
        if head:
            verify_readback(design, base_files)
        notes.extend(original._eprj3_source.warnings)
        rules = routing_rules(original)
        if rules["using_defaults"]:
            values = "、".join(
                f"{_DFM_NAMES[k]} {rules['minimum_mm'][k]:g}" for k in rules["using_defaults"]
            )
            notes.append(
                f"缺少可核对的原板制造规则，以下最小值暂用默认值（mm）{values}。需核对原生 DRC 与板厂要求。"
            )
        if not rules["power_rails"]:
            notes.append("没有可核对的电源网络分类。请复核电流、阻抗、线宽与过孔载流能力。")
        try:
            verify_saved_design(design)
        except (ValueError, KeyError, TypeError) as exc:
            notes.append("仅预览，请补足原工程证据并复核。" + str(exc))
        else:
            if not Eprj3IO.has_offline_routing(design):
                notes.append("布线由原 PCB 的双层直线、过孔和嵌入封装回读，需复核原生规则与标注")
        fixed, nets = file_locks(design)
        if fixed:
            notes.append("工程内锁定的器件 " + "、".join(sorted(fixed)))
        if nets:
            notes.append("工程内锁定的布线 " + "、".join(sorted(nets)))
        return Draft(
            key,
            "reuse",
            design,
            spec,
            origin,
            notes,
            merge_zones(design, zones),
            source,
            shell,
            source_hash,
            shell_hash,
            generation,
            base,
            base_hash,
            original_fields=fields,
        )

    def open_template(self, name="ring", *, reuse=False, size=None, key=None):
        key = key or uuid4().hex
        if not isinstance(key, str) or not fullmatch("[0-9a-f]{32}", key):
            raise ValueError("无效的模板工作区标识")
        generation, head = self.store.head(key)
        base = None
        previous = self.store.get(head["id"]) if head else self.store.initial(key)
        if previous:
            context = previous.get("context")
            if context and (
                context["template"] != name
                or context["mode"] != ("reuse" if reuse else "new")
                or (size is not None and context["size"] != list(size))
            ):
                raise StalePlan("工作区与模板、板框或工作方式不匹配。")
            baseline_files = verify_record(previous)
            active = previous["candidates"][head["choice"]] if head else previous["baseline"]
            manifest = verify_artifact(active) if head else baseline_files
            base = Path(active["project"])
            design = Eprj3IO.read(base)
            verify_readback(design, manifest)
            source_hash = previous["inputs"]["source_hash"]
            if reuse:
                original = EnclosureSpec.model_validate_json(
                    evidence_bytes(previous["baseline"]["spec"], previous["baseline"]["spec_hash"])
                )
            else:
                original = build_enclosure_spec(design, ConstraintExtractor.extract(design))
        else:
            design = template(name, size)
            original = build_enclosure_spec(design, ConstraintExtractor.extract(design))
            source_hash = digest(design.model_dump())
        return Draft(
            key,
            "reuse" if reuse else "new",
            design,
            original,
            "示例原板与原壳" if reuse else "555 模板与面板草稿",
            [],
            merge_zones(design),
            source_hash=source_hash,
            shell_hash=digest(original.model_dump()),
            generation=generation,
            base=base,
            base_hash=active["hash"] if previous else "",
            template_name=name,
            panel_locks=frozenset(
                r for r, p in previous["plan"]["items"].items() if p.get("locked")
            )
            if head and not reuse
            else frozenset(),
        )

    def _guard(self, draft):
        if self.store.head(draft.key)[0] != draft.generation:
            raise StalePlan()
        guard(_inputs(draft))

    def superseded_panel(self, draft, text, *, submitted_scope):
        """A resize hands the editor a new draft for the same workspace.

        An older tab cannot replace that preview with coordinates from the
        previous layout. A withdrawal or changed protection still cancels
        the specific offer, even during a later validation failure.
        """
        if draft.mode != "new" or draft.base:
            return False
        with self._lock:
            rid = self._active.get(draft.key)
            saved = self._plans.get(rid)
            if not saved:
                return False
            current = saved[0]
            if (
                current.template_name == draft.template_name
                and current.spec.board_size_mm == draft.spec.board_size_mm
            ):
                return False
        try:
            if not _panel_permission(draft, text)["allowed"] or submitted_scope:
                self.discard(rid)
            design_template(text)
        except ValueError:
            self.discard(rid)
            raise
        return True

    def plan(
        self,
        draft,
        text,
        *,
        edits=None,
        zones=(),
        locked=(),
        tolerance=0.1,
        model=False,
        protected=(),
        protect_others=False,
        compare_routing=False,
        balance_contacts=False,
    ):
        # Revoke on receipt, even when input validation or template selection
        # fails. A slower earlier request must never issue a fresh approval.
        revision = object()
        with self._lock:
            self._revoke_preview(draft)
            self._comparisons.pop(draft.key, None)
            self._active[draft.key] = revision
        try:
            return self._evaluate_plan(
                draft,
                text,
                revision,
                edits=edits,
                zones=zones,
                locked=locked,
                tolerance=tolerance,
                model=model,
                protected=protected,
                protect_others=protect_others,
                compare_routing=compare_routing,
                balance_contacts=balance_contacts,
            )
        finally:
            # Validation may fail before any plan can be issued. Do not leave
            # a draft reservation behind or release a newer caller's offer.
            with self._lock:
                if self._active.get(draft.key) is revision:
                    del self._active[draft.key]

    def _evaluate_plan(
        self,
        draft,
        text,
        revision,
        *,
        edits,
        zones,
        locked,
        tolerance,
        model,
        protected,
        protect_others,
        compare_routing,
        balance_contacts,
    ):
        self._guard(draft)
        if type(tolerance) not in (int, float) or not 0 < tolerance <= 1:
            raise ValueError("中心容差应大于 0 且不超过 1 mm")
        for names, label in ((locked, "额外锁定位号"), (protected, "保护网络")):
            if not isinstance(names, (list, tuple, set, frozenset)) or any(
                not isinstance(n, str) or not n.strip() for n in names
            ):
                raise ValueError(f"{label}必须是名称列表")
        if any(type(flag) is not bool for flag in (model, protect_others, compare_routing)):
            raise ValueError("模型选择、无关网络保护和布线对照应使用布尔开关")
        if type(balance_contacts) is not bool or (balance_contacts and draft.mode != "reuse"):
            raise ValueError("留线微调是原壳改版的可选布尔开关")
        if not isinstance(zones, (list, tuple)):
            raise TypeError("限高区必须是矩形列表")
        permission = _panel_permission(draft, text)
        restricted = not permission["allowed"]
        if model and self.model is None and not restricted:
            raise ValueError("尚未连接完全离线的模型，请使用 Mock")
        requested = board_size(text)
        selected = design_template(text)
        switching = bool(selected and draft.template_name and selected != draft.template_name)
        if edits is not None and not isinstance(edits, dict):
            raise ValueError("面板坐标必须按位号提供")
        edits = {
            ref: PanelPoint.model_validate(raw).model_dump(exclude_unset=True)
            for ref, raw in (edits or {}).items()
        }
        if switching or (requested and requested != draft.spec.board_size_mm):
            if draft.mode != "new" or draft.base:
                raise ValueError("文字要求与已冻结的板框或网表冲突，请核对原壳或新建模板")
            previous = draft.items()
            # Retain intentional coordinates. Do not turn old template defaults
            # sent by the form into absolute constraints on a resized board.
            edits = {
                ref: p
                for ref, p in edits.items()
                if ref not in previous
                or p.get("locked")
                or any(abs(p[k] - previous[ref][k]) > 1e-6 for k in ("x", "y"))
            }
            if switching and edits:
                raise ValueError(
                    "切换模板会改变当前已调整或锁定的面板草稿，请保留当前模板或先切换设计起点"
                )
            generation = draft.generation
            draft = self.open_template(
                selected or draft.template_name,
                size=requested or draft.spec.board_size_mm,
                key=draft.key,
            )
            if draft.generation != generation:
                raise StalePlan()
            self._guard(draft)
        design = draft.design
        previous_copper = None
        if draft.mode == "reuse" and not draft.template_name:
            previous_copper = verify_saved_design(design)
        refs = {p.designator for p in design.components}
        panel = draft.items()
        groups = {"面板": sorted(panel)}
        ring = sorted(r for r, p in panel.items() if p["group"])
        if ring:
            groups.update({"灯环": ring, "八灯环": ring, "整组灯位": ring})
        for role, label in (
            ("mounting_hole", "安装孔"),
            ("led", "指示灯"),
            ("button", "按键"),
            ("connector", "接口"),
        ):
            members = [p["ref"] for p in panel.values() if p["role"] == role]
            if members:
                groups[label] = members
        origin = design.board.origin
        positions = {
            c.designator: {"x": c.pcb_pos.x - origin.x, "y": c.pcb_pos.y - origin.y}
            for c in design.components
        }
        net_names = {n.net_name for n in design.nets}
        intent = extract(
            text,
            refs,
            self.model if model and not restricted else None,
            groups=groups,
            panel=positions,
            nets=net_names,
        )
        if intent.board_size_mm and intent.board_size_mm != draft.spec.board_size_mm:
            raise ValueError("文字尺寸与当前板框冲突，请先修改模板板框或核对原壳")
        targets = {}
        for ref, point in intent.positions.items():
            if ref not in panel:
                targets[ref] = {"x": point.x, "y": point.y}
                continue
            current = edits.get(ref, panel[ref])
            locked_edit = current.get("locked", panel[ref]["locked"])
            adjusted = any(abs(current[k] - panel[ref][k]) > 1e-6 for k in ("x", "y"))
            if (locked_edit or adjusted) and any(
                abs(current[k] - getattr(point, k)) > 1e-6 for k in ("x", "y")
            ):
                raise ValueError(
                    f"{ref} 的文字要求与面板{'锁定' if locked_edit else '草稿'}坐标冲突"
                )
            edits[ref] = {**point.model_dump(), "locked": locked_edit or point.locked}
        items, spec = draft.edit(edits)
        if draft.mode == "reuse":
            errors, _ = panel_errors(design, spec, tolerance)
            for issue in check_assembly(design, spec)["issues"]:
                if issue["status"] == "cutout_margin":
                    errors.append(
                        f"{issue['objects'][0]} 侧孔最小余量 {issue['min_clearance_mm']:.5g} mm，要求至少 {issue['required_mm']:g} mm"
                    )
                elif issue["status"] in {"missing_cutout", "cutout_edge_mismatch", "boss_mismatch"}:
                    errors.append(issue["instruction"])
            if errors:
                raise ValueError("原壳锁定项与原板不匹配，请复核开孔测量值。" + " / ".join(errors))
        inputs = list(draft.zones)
        requested_zones = []
        for z in [*zones, *intent.zones]:
            zone = validate_zone(z)
            frozen = [a.max_height_mm for a in draft.zones if a.bbox == zone.bbox]
            if frozen and zone.max_height_mm > min(frozen):
                raise ValueError(
                    f"{zone.name} 不能把已冻结的 {min(frozen):g} mm 限高放宽到 "
                    f"{zone.max_height_mm:g} mm，请核对原壳尺寸"
                )
            if zone.max_height_mm in frozen:
                continue
            prior = next((a for a in requested_zones if a.bbox == zone.bbox), None)
            if prior and prior.max_height_mm != zone.max_height_mm:
                raise ValueError(
                    f"{prior.name} 与 {zone.name} 的限高值冲突 "
                    f"({prior.max_height_mm:g} mm / {zone.max_height_mm:g} mm)，请核对同一矩形"
                )
            if not prior:
                requested_zones.append(zone)
        inputs.extend(requested_zones)
        for height in intent.missing_ranges:
            if not any(abs(z.max_height_mm - height) < 1e-6 for z in inputs):
                raise ValueError(f"限高 {height:g} mm 缺少对应的 X、Y 区间，请在限高表中补全")
        rules = rules_for(design, spec, inputs)
        physical, expanded = mounting_frame(design, rules)
        mount_hits = []
        if expanded and previous_copper is not None:
            mount_hits = nearby_copper(
                physical, [], previous_copper, moved=expanded, reach=design.dfm.min_trace_spacing_mm
            )
            for hit in mount_hits:
                for point in ("pad_xy_mm", "xy_mm", "land_xy_mm"):
                    x, y = hit[point]
                    hit[point] = [round(x - origin.x, 6), round(y - origin.y, 6)]
        if draft.mode == "reuse":
            locks = {ref: pose(design.get_component(ref)) for ref in items}
        else:
            locks = _poses(design, items)
        locks.update(_poses(design, targets))
        fixed_refs, fixed_nets = file_locks(design)
        extra = set(intent.locks) | set(locked) | fixed_refs
        if intent.only_move:
            extra.update(refs - set(intent.only_move))
        if unknown := extra - refs:
            raise ValueError("锁定位号不存在 " + "、".join(sorted(unknown)))
        for ref in sorted(extra):
            original = pose(design.get_component(ref))
            if ref in locks and locks[ref] != original:
                raise ValueError(f"{ref} 位置要求与固定原位冲突")
            locks[ref] = original
            if ref in items and (ref in intent.locks or ref in locked):
                items[ref]["locked"] = True
        start = apply_target_poses(design, locks)
        conflicts = evaluate_layout(start, rules).violations
        if expanded and previous_copper is not None:
            conflicts.extend(mounting_pad_conflicts(start, rules, Footprints.read(design)))
        # Freeze the meaning of "unrelated" before solving. A global re-pack
        # must not reclassify every net as directly affected to bypass the lock.
        involved = {ref for violation in conflicts for ref in violation.designators}
        involved.update(r for r, p in locks.items() if p != pose(design.get_component(r)))
        direct = {n.net_name for n in design.nets if any(r in involved for r, _ in n.nodes)}

        def resolve_net(name):
            matches = [net for net in net_names if net.casefold() == name.casefold()]
            if name in net_names:
                return name
            if len(matches) == 1:
                return matches[0]
            raise ValueError("指定的网络不存在或大小写不唯一 " + name)

        preserve = set(fixed_nets)
        preserve.update(resolve_net(name) for name in [*protected, *intent.protected_nets])
        if protect_others or intent.protect_others:
            preserve.update(net_names - direct)
        if intent.protect_all:
            preserve.update(net_names)
        if intent.only_route:
            rewritable = {resolve_net(name) for name in intent.only_route}
            if conflict := rewritable & preserve:
                raise ValueError("允许重布和保护网络冲突 " + "、".join(sorted(conflict)))
            preserve.update(net_names - rewritable)
        preferred = {resolve_net(name) for name in intent.preferred_nets} - preserve
        gauges = {}
        if intent.trace_locks:
            requested_sizes = {}
            for name, fields in intent.trace_locks.items():
                requested_sizes.setdefault(resolve_net(name), set()).update(fields)
            if previous_copper is not None:
                source_routes = previous_copper
            elif draft.base:
                source_routes = verify_saved_design(design)
            elif draft.mode == "reuse":
                # The self-contained example has no file until confirmation.
                # Preview the template in memory, leaving the user's draft intact.
                preview_board = design.model_copy(deep=True)
                if route_offline_design(preview_board).unrouted_pairs:
                    raise ValueError("初始模板未布通，不能确定原板走线尺寸")
                source_routes = preview_board.metadata["routing"]
            else:
                raise ValueError("面板草稿还没有原板铜线，无法保留原线宽或过孔规格")
            gauges = gauge_locks(source_routes, requested_sizes)
        for hit in mount_hits:
            if hit["net"] in preserve:
                raise ValueError(
                    f"{hit['pad']} 安装禁区与保护网络 {hit['net']} 冲突，原铜线间距 {hit['gap_mm']:g} mm，要求 {design.dfm.min_trace_spacing_mm:g} mm。请复核孔柱规格或明确取消该网保护。"
                )
        for v in conflicts:
            if v.code == "mounting_pad" and set(v.designators) <= locks.keys():
                raise ValueError(v.message + "。禁区或焊盘已锁定，请核对孔柱和器件位置。")
            if v.code == "mounting_keepout" and set(v.designators) <= locks.keys():
                raise ValueError(
                    "、".join(v.designators)
                    + " 安装禁区越界或与其他锁定件冲突，请复核孔柱位置、外径与禁区半径"
                )
            if (
                v.code in {"overlap", "out_of_board", "component_clearance", "edge_margin"}
                and set(v.designators) <= locks.keys()
            ):
                raise ValueError(
                    "、".join(v.designators) + " 的固定位姿冲突或越界，请复核坐标和器件净距"
                )
            if v.code == "height_keepout" and set(v.designators) <= locks.keys():
                raise ValueError(
                    "、".join(v.designators) + " 已锁定且超过限高，请复核高度或调整限高范围"
                )
        pending = [
            *draft.notes,
            *intent.pending,
            *intent.classification_checks,
            "原生 ERC/DRC 和实物装配未运行",
        ]
        pending.extend(
            f"{s.designator} 插头模型缺失，需实测插拔空间"
            for s in spec.side_cutouts
            if s.designator not in design.metadata.get("plug_models", {})
        )
        pending.append("缺少 STEP 实体与实测高度，当前按封装包围盒和标称高度核查")
        free = sorted(refs - locks.keys())
        changes = {}
        for ref, target in sorted(locks.items()):
            old = pose(design.get_component(ref))
            if abs(target["x"] - old["x"]) > 1e-5 or abs(target["y"] - old["y"]) > 1e-5:
                changes[ref] = {
                    k: [round(p["x"] - origin.x, 6), round(p["y"] - origin.y, 6)]
                    for k, p in (("from", old), ("to", target))
                }
        preview = {
            "mode": draft.mode,
            "generation": draft.generation,
            "model": self.model.config.model if model and not restricted else "Mock",
            "template": draft.template_name,
            "requested_moves_mm": changes,
            "intent": intent.model_dump(mode="json"),
            "source_hash": draft.source_hash,
            "shell_hash": draft.shell_hash,
            "component_measurements": deepcopy(design.metadata.get(MEASUREMENTS, {})),
            "dimensions": dimensions(draft, spec=spec, items=items, zones=inputs),
            "routing_rules": routing_rules(design),
            "locks": sorted(locks),
            "protected_nets": sorted(preserve),
            "preferred_nets": sorted(preferred),
            "gauge_locks": gauges,
            "original_conflict_refs": sorted(involved),
            "original_direct_nets": sorted(direct),
            "mounting_copper": mount_hits,
            "mounting_keepouts_mm": {
                r.designator: r.keepout_radius_mm for r in rules.mounting_keepouts
            },
            "items": items,
            "internal_targets": targets,
            "compare_routing": bool(compare_routing),
            "balance_contacts": balance_contacts,
            "board_size_mm": list(spec.board_size_mm),
            "zones": [z.model_dump() for z in inputs],
            "frozen_zone_count": len(draft.zones),
            "instruction": text,
            "write_permission": permission,
            "must_do": [
                *intent.must_do,
                *(f"将 {r} 固定在 ({p['x']:g}, {p['y']:g}) mm" for r, p in targets.items()),
                "按原壳复验并比较局部与整体改版"
                if draft.mode == "reuse"
                else "按面板坐标生成 555 原理图和 PCB",
                f"开孔中心偏差不超过 {tolerance:g} mm，离线铜线全部连通",
            ],
            "must_not_change": [*intent.must_not_change, "板框、网表、锁定位姿与源工程"],
            "allowed": [
                *intent.allowed,
                "可调整位号 " + "、".join(free)
                if free
                else "只执行明确的位置要求，其他器件保持原位",
            ],
            "pending": list(dict.fromkeys(pending)),
            "conflicts": [v.model_dump() for v in conflicts],
            "tolerance_mm": tolerance,
        }
        if preserve:
            preview["must_not_change"].append("保持原铜线与过孔 " + "、".join(sorted(preserve)))
        for label in describe_gauges(gauges):
            preview["must_not_change"].append("保留 " + label)
        if preferred:
            preview["allowed"].append(
                "尽量保留 "
                + "、".join(sorted(preferred))
                + "。若移动件数、其他变化网络数和位移相同，先比较这些网络的保留情况，再比较线长和过孔。"
            )
        if intent.prefer_others:
            preview["allowed"].append(
                "移动件数相同时优先减少其他网络改线，确有必要时可改并逐项标注。"
            )
        for hit in mount_hits:
            preview["must_do"].append(
                f"{hit['pad']} 安装禁区半径 {hit['mount_radius_mm']:g} mm，原 {hit['net']} 铜线间距 {hit['gap_mm']:g} mm。需重布该网并复验净距。"
            )
        if intent.only_route:
            preview["allowed"].append("仅允许重布 " + "、".join(sorted(net_names - preserve)))
        if draft.mode == "new" and ring and _radial_panel(design, locks) is not None:
            preview["allowed"].append("先按窗口尽量少移动器件，另试一版让环内未锁定器件一起平移")
        if compare_routing:
            preview["must_do"].append("保持首选局部位姿，再试一次整板布线并比较净影响")
        if balance_contacts:
            preview["allowed"].append(
                "若保留线从焊盘边缘穿过，另试微调同一未锁定的两脚器件。保持该案全部铜线与过孔，核对两个焊盘。"
            )
        preview["allowed"].append(
            "若移动后部分直连网络仍接通，比较保留与重接两种走线。保护网络保持不动。"
        )
        # Model extraction can take seconds. Do not hand out a usable preview
        # for a source or active revision changed during that call.
        if restricted:
            self._guard(draft)
            with self._lock:
                if self._active.get(draft.key) is not revision:
                    raise StalePlan("分析期间需求已更新或取消。")
                del self._active[draft.key]
            preview["preview_only"] = True
            preview["pending"].insert(0, "仅分析。" + permission["reason"])
            return preview
        preview["id"] = uuid4().hex
        self._remember(draft, preview, spec, rules, locks, {}, revision=revision)
        return preview

    def _remember(self, draft, preview, spec, rules, locks, files, *, request=None, revision=None):
        self._guard(draft)
        with self._lock:
            if request is not None and self._inflight.get(draft.key) is not request:
                raise StalePlan("试算期间需求已更新或取消，未签发旧计划。")
            if request is None and self._active.get(draft.key) is not revision:
                raise StalePlan("分析期间需求已更新或取消，请重新核对。")
            self._check_choice(draft, preview)

            def cost(blobs):
                return sum(map(len, blobs.values()))

            while self._plans and (
                len(self._plans) >= 64
                or sum(cost(p[-1]) for p in self._plans.values()) + cost(files) > 64 * 1024 * 1024
            ):
                old, *_ = self._plans.pop(next(iter(self._plans)))
                self._active.pop(old.key, None)
            # Keep the issued digest outside the mutable plan. Re-hashing a
            # different instruction cannot renew an old confirmation.
            issued = (
                preview["approval_digest"]
                if request is not None
                else _ordinary_stamp(draft, preview, spec, rules, locks)
            )
            self._plans[preview["id"]] = deepcopy(
                (draft, preview, spec, rules, locks, issued, files)
            )
            self._active[draft.key] = preview["id"]

    def discard(self, rid):
        """Cancel a single unconsumed or in-progress plan, never a newer edit."""
        with self._lock:
            self._plans.pop(rid, None)
            for key, current in self._active.items():
                if current == rid:
                    del self._active[key]
                    return True
            return False

    def _require_active(self, key, rid):
        if self._active.get(key) != rid:
            raise _CancelledPlan("本次计划已失效或取消，请按最新要求重新预览。")

    def _claim_publication(self, run):
        # The SQL transaction can still roll back after the last disk read.
        with self._lock:
            self._require_active(run["key"], run["id"])
            del self._active[run["key"]]

    def discard_draft(self, draft, *, plan_id=None, keep_comparison=False):
        """An edit supersedes the prior approval. Back cancels just the displayed plan."""
        with self._lock:
            self._revoke_preview(draft, plan_id)
            if not keep_comparison and plan_id is None:
                self._comparisons.pop(draft.key, None)

    discard_replacements = discard_draft

    def begin_comparison(self, draft, *, session_bound):
        """A submitted workbench comparison lives only in its issuing Studio."""
        with self._lock:
            self._revoke_preview(draft)
            self._comparisons.pop(draft.key, None)
            if not session_bound:
                return None
            ticket = object()
            self._comparisons[draft.key] = ticket
            return ticket

    def finish_comparison(self, draft, ticket, reviewed, choices):
        if ticket is None:
            return
        with self._lock:
            if self._comparisons.get(draft.key) is not ticket:
                raise StalePlan("比选期间需求已更新，旧结果已失效。")
            self._comparisons[draft.key] = (reviewed, frozenset(choices))

    def choose_comparison(self, draft, reviewed):
        """Reserve this choice before any potentially slow validation."""
        with self._lock:
            self._require_comparison(draft, reviewed)
            self._revoke_preview(draft)
            ticket = object()
            self._inflight[draft.key] = ticket
            return ticket

    def release_choice(self, draft, ticket):
        with self._lock:
            if self._inflight.get(draft.key) is ticket:
                self._inflight.pop(draft.key, None)

    def check_comparison(self, draft, reviewed):
        with self._lock:
            self._require_comparison(draft, reviewed)

    def _require_comparison(self, draft, reviewed):
        bound = self._comparisons.get(draft.key)
        if not isinstance(reviewed, str) or not isinstance(bound, tuple) or bound[0] != reviewed:
            raise StalePlan("本次比选已失效，请按新要求重新比选。")
        return bound[1]

    def _check_choice(self, draft, plan):
        """Caller holds the Studio lock at issue or final consumption."""
        if "comparison_digest" not in plan:
            return
        choices = self._require_comparison(draft, plan["comparison_digest"])
        result = plan["replacement"]
        if (
            not result.get("anchored")
            or comparison_choice(result, draft.generation, plan["instruction"]) not in choices
        ):
            raise StalePlan("本次原话、保护范围或候选与比选结果不一致。")

    def _revoke_preview(self, draft, plan_id=None):
        if plan_id is None:
            self._inflight.pop(draft.key, None)
        current = self._active.get(draft.key)
        if plan_id is None or current == plan_id:
            self._active.pop(draft.key, None)
            self._plans.pop(current, None)

    @contextmanager
    def _assessing_replacement(self, draft, comparison_digest, choice):
        # Keep unrelated projects responsive during geometry and route checks.
        # The publication check and all revocations share one critical section.
        request = choice if choice is not None else object()
        with self._lock:
            if choice is not None and self._inflight.get(draft.key) is not choice:
                raise StalePlan("候选已更新或预览已取消，请按最新比选重新确认。")
            if comparison_digest is not None:
                self._require_comparison(draft, comparison_digest)
            else:
                self._comparisons.pop(draft.key, None)
            self._revoke_preview(draft)
            self._inflight[draft.key] = request
        try:
            yield request
        finally:
            self.release_choice(draft, request)

    def plan_replacement(
        self,
        draft,
        text,
        *,
        ref,
        old,
        new,
        approve_scope=False,
        locked=(),
        protected=(),
        tolerance=0.1,
        old_page=None,
        new_page=None,
        json_files=None,
        json_snapshots=None,
        transcriptions=None,
        original_assignment=None,
        b5_advice=None,
        comparison_digest=None,
        amendment=None,
        _choice=None,
    ):
        """Assessment is read-only. A usable ID requires a reviewed, bounded exchange."""
        with self._assessing_replacement(draft, comparison_digest, _choice) as request:
            self._guard(draft)
            bundle = SourceBundle()
            for key, raw, page in (("old", old, old_page), ("new", new, new_page)):
                rec = bundle.add(key, raw, page, json_file=(json_files or {}).get(key))
                if snapshot := (json_snapshots or {}).get(key):
                    bundle.files[key + "-source.json"] = snapshot
                data = (transcriptions or {}).get(key)
                verify_transcription(rec, data)
                if data:
                    import json

                    bundle.files[key + "-vision.json"] = json.dumps(
                        data, ensure_ascii=False, indent=2, allow_nan=False
                    ).encode()
            result, rules, poses = assess(
                draft,
                bundle.checked(),
                ref,
                text,
                original_assignment=original_assignment,
                approve_scope=approve_scope,
                locked=locked,
                protected=protected,
                tolerance=tolerance,
            )
            plan = replacement_preview(draft, result, text, routing_rules(draft.design))
            plan["mounting_keepouts_mm"] = {
                r.designator: r.keepout_radius_mm for r in rules.mounting_keepouts
            }
            self._guard(draft)
            bundle.checked()
            if result["outcome"] in READY:
                require_authorization(result, original=draft.design, spec=draft.spec)
                if comparison_digest is not None:
                    plan["comparison_digest"] = comparison_digest
                if amendment is not None:
                    from .brief_update import verify_amendment

                    plan["amendment"] = deepcopy(amendment)
                    verify_amendment(plan)
                # This stays outside the engineering result. Seal the display-only
                # transcript for this very instruction in the one-use approval.
                if b5_advice is not None:
                    from .b5_reading import frozen_reading

                    if not result.get("anchored") or not result.get("synthetic_fixture"):
                        raise ValueError("本机文字比照仅支持十焊盘合成夹具")
                    reading = frozen_reading(text, result, b5_advice)
                    plan["b5_advice"] = deepcopy(reading["advice"])
                plan["id"] = uuid4().hex
                plan["approval_digest"] = digest(plan)
                self._remember(draft, plan, draft.spec, rules, poses, bundle.files, request=request)
            return plan

    def confirm(self, rid, *, approval_digest=None):
        with self._lock:
            if rid not in self._plans:
                raise ValueError("计划已使用或失效，请重新预览")
            saved = self._plans.pop(rid)
        created = []
        try:
            return self._generate(rid, approval_digest, created, *saved)
        except _CancelledPlan as exc:
            # Only move directories created by this attempt. The ledger has
            # rolled back and no cancelled candidate may look published.
            for target in created:
                _quarantine(target.parent, target.name, exc)
            raise
        finally:
            self.discard(rid)

    def _generate(
        self, rid, approval_digest, created, draft, plan, spec, rules, locks, issued, files
    ):
        require_write_instruction(plan)
        replacement = plan.get("replacement")
        exchange = None
        inputs = _inputs(draft)
        if "replacement" in plan:
            if (
                not isinstance(replacement, dict)
                or plan.get("id") != rid
                or not approval_digest
                or plan.get("approval_digest") != approval_digest
                or digest({k: v for k, v in plan.items() if k != "approval_digest"})
                != approval_digest
            ):
                raise StalePlan("请复核换型目标和尺寸，再明确确认本次换型。")
            if replacement.get("anchored") and plan.get("tolerance_mm") != replacement.get(
                "threshold_mm"
            ):
                raise StalePlan("B5 换型与整体评审的对中限值不一致。")
            if issued != approval_digest:
                raise StalePlan("本次确认与签发时的计划及约束不一致。")
            exchange = exchange_for(replacement)
            inputs["replacement_inputs"] = replacement["bindings"]
            guard(inputs)
            require_plan(plan, locks)
            auth = require_authorization(replacement, original=draft.design, spec=spec)
            if replacement.get("anchored"):
                from .b5_installation import draft_gaps

                if missing := draft_gaps(draft):
                    raise StalePlan("原壳证据不完整 · " + " / ".join(missing))
            exchange = bind_confirmed_write(exchange, auth)
        elif (
            approval_digest is not None
            or plan.get("id") != rid
            or issued != _ordinary_stamp(draft, plan, spec, rules, locks)
        ):
            raise StalePlan("确认内容与签发时的原话、保护范围或对象不一致，请重新预览。")
        self._guard(draft)
        start = perf_counter()
        folder = output_path(self.root) / rid
        with self._lock:
            self._require_active(draft.key, rid)
            if "comparison_digest" in plan:
                self._check_choice(draft, plan)
                self._comparisons.pop(draft.key, None)
            folder.mkdir(parents=True, exist_ok=False)
        evidence = {"plan.json": save(folder / "plan.json", plan)}
        if replacement:
            for key in ("old", "new"):
                name = key + "-connector.json"
                evidence[name] = save(folder / name, replacement[key]["record"])
            for name, data in files.items():
                if sha256(data) != replacement["attachments"][name]:
                    raise StalePlan("换型图纸快照已改变。")
                (folder / name).write_bytes(data)
                evidence[name] = sha256(data)
        evidence["constraints.json"] = save(
            folder / "constraints.json",
            {
                "zones": plan["zones"],
                "inherited": plan["zones"][: plan["frozen_zone_count"]],
                "requested": plan["zones"][plan["frozen_zone_count"] :],
                "poses": locks,
                "protected_nets": plan["protected_nets"],
                "preferred_nets": plan["preferred_nets"],
                "gauge_locks": plan["gauge_locks"],
                "component_measurements": plan["component_measurements"],
                "mounting_keepouts_mm": plan["mounting_keepouts_mm"],
                "dimensions": plan["dimensions"],
                "zone_origin": "PCB lower-left, mm",
                "pose_origin_mm": draft.design.board.origin.model_dump(),
                **(
                    {
                        "authorization": replacement["authorization"],
                        "approval_digest": plan["approval_digest"],
                    }
                    if replacement
                    else {}
                ),
            },
        )
        frozen = folder / "baseline"
        frozen.mkdir()
        if draft.shell:
            raw = draft.shell.read_bytes()
            if sha256(raw) != draft.shell_hash:
                raise StalePlan("原壳已更改。")
            (frozen / "original-shell.json").write_bytes(raw)
        if draft.base:
            project = copytree(draft.base, frozen / draft.base.name)
            source_files = verify_project(project, draft.base_hash)
        else:
            route = route_offline_design(draft.design)
            if route.unrouted_pairs:
                raise ValueError("初始模板未布通，请调整板框尺寸")
            source_files = {}
            project = Eprj3IO.write(
                draft.design, frozen, create_only=True, written_hashes=source_files
            )
        original, copper = read_verified(
            project, measurements=plan["component_measurements"] or None
        )
        gauges = plan["gauge_locks"]
        if gauges and gauge_locks(copper, gauges) != gauges:
            raise StalePlan("原板线宽或过孔规格与计划不一致，请重新预览。")
        footprints = Footprints.read(original)
        baseline = snapshot(
            frozen,
            project,
            original,
            draft.spec,
            ConstraintExtractor.extract(original),
            expected_hash=digest(source_files),
        )
        if draft.shell:
            baseline["evidence"]["original-shell.json"] = draft.shell_hash
        baseline["evidence"]["copper.json"] = save(
            frozen / "copper.json",
            {
                "saved_pad_count": copper["saved_pad_count"],
                "mounting_drills_mm": copper["mounting_drills_mm"],
                "geometry": copper["clearance"],
                "schematic": copper["schematic"],
                "unrouted_pairs": copper["unrouted_pairs"],
            },
        )
        verify_artifact(baseline)
        before = revision(1, original, draft.spec, baseline["hash"], copper)
        base = original.layout_copy()
        run = {
            "id": rid,
            "key": draft.key,
            "generation": draft.generation,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "context": {
                "workspace": draft.key,
                "mode": draft.mode,
                "template": draft.template_name,
                "size": list(spec.board_size_mm),
                "project": str(draft.source or ""),
                "shell": str(draft.shell or ""),
            },
            "inputs": inputs,
            "plan": plan,
            "baseline": baseline,
            "current_project": str(draft.base or project),
            "current_hash": baseline["hash"],
            "status": "pending",
            "candidates": {},
            "failures": {},
        }

        def redraw(board):
            return route_candidate(
                base,
                board,
                partial=False,
                pads_for=footprints,
                protected=plan["protected_nets"],
                gauges=gauges,
                rules=rules,
            )

        modes = ["local", "full"] if draft.mode == "reuse" else ["panel"]
        companions = []
        verified = {}
        modes.extend(("keep", "rejoin"))
        radial = _radial_panel(base, locks) if draft.mode == "new" else None
        if radial is not None:
            modes.append("radial")
        if plan["compare_routing"]:
            modes.append("retrace")
        if plan.get("balance_contacts") and draft.mode == "reuse":
            modes.append("balance")
        if exchange:
            modes = ["local"]
        diagnostics = []
        for kind in modes:
            with self._lock:
                self._require_active(draft.key, rid)
            t = perf_counter()
            created_here = False
            try:
                extra = {}
                routed = None
                parent, parent_files = original, source_files
                if exchange:
                    require_plan(plan, locks)
                    require_authorization(replacement, original=original, spec=spec)
                    new = apply_target_poses(base, locks)
                    routed = route_exchange(
                        original if replacement.get("anchored") else base,
                        new,
                        anchored=replacement.get("anchored", False),
                        pads_for=footprints,
                        protected=plan["protected_nets"],
                        rules=rules,
                    )
                    extra["routing_strategy"] = "selected"
                elif kind in ("local", "panel"):
                    try:
                        new, extra = solve_local(
                            base,
                            rules,
                            locks,
                            geometry_errors=lambda candidate: geometry(
                                candidate, spec, rules, plan["tolerance_mm"]
                            )[0],
                            protected=plan["protected_nets"],
                            pads_for=footprints,
                            companion=companions,
                            gauges=gauges,
                        )
                        extra["routing_strategy"] = "selected"
                    except ValueError as exc:
                        if kind == "local":
                            raise
                        new = apply_target_poses(base, locks)
                        if not evaluate_layout(new, rules).feasible:
                            new = _pack(base, rules, locks)
                        routed = redraw(new)
                        extra.update(routing_strategy="full", routing_fallback=str(exc))
                elif kind == "full":
                    new, routed = solve_whole(
                        base,
                        rules,
                        locks,
                        pads_for=footprints,
                        protected=plan["protected_nets"],
                        verified=verified,
                        gauges=gauges,
                    )
                elif kind in ("keep", "rejoin"):
                    first = run["candidates"].get(modes[0])
                    if not first or not companions:
                        continue
                    routed, new = companions[0]
                    refresh = bool(routed["routing_trace"]["reconnected"])
                    if refresh != (kind == "rejoin"):
                        continue
                    reference, preserved = _read_candidate(first)
                    extra.update(routing_strategy="selected", reference_kind=modes[0])
                elif kind == "balance":
                    first = next(
                        (
                            r
                            for k in ("keep", "local")
                            if (r := run["candidates"].get(k))
                            and len(r["moved"]) == 1
                            and r["moved"][0] not in locks
                            and len(r["checks"]["contact_review"]) == 1
                        ),
                        None,
                    )
                    if not first:
                        run["balance_omitted"] = (
                            "没有只移动一个未锁定器件且有一处留线边缘搭接的方案。"
                        )
                        continue
                    reference, preserved = _read_candidate(first)
                    parent = reference
                    parent_files = verify_project(first["project"], first["hash"])
                    new, landing = balance_placement(
                        reference,
                        preserved,
                        first["checks"]["contact_review"][0],
                        footprints,
                        rules,
                        lambda trial: geometry(trial, spec, rules, plan["tolerance_mm"])[0],
                    )
                    extra.update(
                        reference_kind=first["kind"],
                        routing_strategy="fixed_copper",
                        landing=landing,
                    )
                elif kind == "retrace":
                    first = run["candidates"].get(modes[0])
                    if not first:
                        run["omitted"] = "没有可用的局部位姿，未进行同位置重布"
                        continue
                    reference, preserved = _read_candidate(first)
                    new = reference.layout_copy()
                    routed = redraw(new)
                    delta = compare_copper(preserved, new.metadata["routing"])
                    if delta["changed_nets"] == []:
                        run["omitted"] = "同位置整板布线与原方案几何相同，省略重复候选"
                        continue
                    extra["routing_strategy"] = "same_poses"
                    extra["reference_kind"] = modes[0]
                elif kind == "radial":
                    new = radial
                    if errors := geometry(new, spec, rules, plan["tolerance_mm"])[0]:
                        raise ValueError(" / ".join(errors))
                    try:
                        routed = route_candidate(
                            base,
                            new,
                            partial=True,
                            pads_for=footprints,
                            protected=plan["protected_nets"],
                            gauges=gauges,
                            rules=rules,
                        )
                        extra["routing_strategy"] = "selected"
                    except ValueError as exc:
                        routed = redraw(new)
                        extra.update(routing_strategy="full", routing_fallback=str(exc))
                if routed is not None:
                    enforce_protected(routed, plan["protected_nets"])
                    extra["routing_trace"] = routed["routing_trace"]
                new.metadata["enclosure_profile"] = rules.enclosure.model_dump()
                if exchange and replacement.get("anchored"):
                    new.metadata["enclosure_profile"] = {
                        **original.metadata.get("enclosure_profile", {}),
                        **new.metadata["enclosure_profile"],
                    }
                target = folder / kind
                with self._lock:
                    self._require_active(draft.key, rid)
                    target.mkdir(exist_ok=False)
                    created.append(target)
                created_here = True
                written = {}
                options = {"exchange": exchange} if exchange else {}
                saved = write_board_copy(parent, new, target, written_hashes=written, **options)
                report = check_candidate(
                    kind,
                    target,
                    saved,
                    before,
                    spec,
                    rules,
                    locks,
                    plan["tolerance_mm"],
                    protected=plan["protected_nets"],
                    gauges=gauges,
                    expected_hash=_copy_hash(parent_files, written),
                    replacement=replacement,
                    zones=draft.zones if replacement else (),
                )
                report.update(extra, seconds=round(perf_counter() - t, 3))
                proofs = report.pop("evidence")
                if kind == "balance":
                    actual, checked = _read_candidate(report)
                    ref = landing["ref"]
                    records = copper_records(
                        reference, actual, {n.net_name for n in reference.nets}
                    )
                    if (
                        report["moved"] != first["moved"]
                        or report["changed_nets"] != first["changed_nets"]
                        or report["checks"]["contact_review"]
                        or compare_copper(preserved, checked)["changed_nets"] != []
                        or landing_measurements(ref, footprints(actual), checked["tracks"])
                        != landing["after"]
                    ):
                        raise ValueError("微调后位移、铜线或焊盘接触与试算不符")
                    landing.update(same_copper=True, records=records)
                    proofs["landing.json"] = save(target / "landing.json", landing)
                if kind in ("retrace", "keep", "rejoin"):
                    actual, rerouted = _read_candidate(report)
                    if any(
                        pose(c) != pose(reference.get_component(c.designator))
                        for c in actual.components
                    ):
                        raise ValueError("同位置对照发现位姿变化，已拦截")
                    difference = compare_copper(preserved, rerouted)
                    if difference["status"] != "compared":
                        raise ValueError("两种走线缺少可比较证据")
                    proofs["routing-comparison.json"] = save(
                        target / "routing-comparison.json", difference
                    )
                    report["comparison"] = {
                        "same_poses": True,
                        "changed_between": difference["changed_nets"],
                        "extra_nets": sorted(
                            set(report["changed_nets"]) - set(first["changed_nets"])
                        ),
                        "extra_other": sorted(set(report["other_nets"]) - set(first["other_nets"])),
                        "also_preserved": sorted(
                            set(report["preserved_nets"]) - set(first["preserved_nets"])
                        ),
                        "length_delta_mm": round(
                            report["track_length_mm"] - first["track_length_mm"], 6
                        ),
                        "via_delta": report["via_count"] - first["via_count"],
                    }
                proofs["report.json"] = save(target / "report.json", report)
                report["evidence"] = proofs
                run["candidates"][kind] = report
                if kind == "local" and plan["protected_nets"]:
                    verified = {ref: pose(new.get_component(ref)) for ref in report["moved"]}
            except Exception as exc:
                if created_here and replacement and replacement.get("anchored"):
                    _quarantine(folder, kind, exc)
                if isinstance(exc, StalePlan) or not isinstance(exc, ValueError):
                    raise
                run["failures"][kind] = str(exc)
                diagnostics.append(exc.last if isinstance(exc, RepackFailure) else str(exc))
        try:
            self._guard(draft)
            if replacement and replacement.get("anchored"):
                guard(inputs)
        except Exception as exc:
            if replacement and replacement.get("anchored") and "local" in run["candidates"]:
                _quarantine(folder, "local", exc)
            raise
        if not run["candidates"]:
            save(folder / "failures.json", run["failures"])
            reasons = dict.fromkeys(part for reason in diagnostics for part in reason.split(" / "))
            raise ValueError("本次搜索范围内没有可行方案。" + " / ".join(reasons))

        def preference(key):
            candidate = run["candidates"][key]
            criteria = rank(candidate)
            changed = set(plan["preferred_nets"]).intersection(candidate["changed_nets"])
            return (*criteria[:3], len(changed), *criteria[3:])

        try:
            run["recommended"] = min(run["candidates"], key=preference)
            run["seconds"] = round(perf_counter() - start, 3)
            evidence["comparison.json"] = save(folder / "comparison.json", run)
            run["evidence"] = evidence
            if replacement:
                from .b5_authorization import require_saved_exchange
                from .store import verify_review

                # Creating a new exchange requires a current, measured receipt.
                # The store can still index historical, read-only evidence.
                require_saved_exchange(run, run["recommended"], verify_review(run))
            return self.store.publish(run)
        except CheckpointDelayed:
            # The SQL transaction is already durable. Its references must remain intact.
            raise
        except Exception as exc:
            if replacement and replacement.get("anchored"):
                _quarantine(folder, "local", exc)
            raise

    def review(self, rid, action, choice=None, generation=None):
        return self.store.review(rid, action, choice, generation)
