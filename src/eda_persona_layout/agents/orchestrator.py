"""Coordinate deterministic design, bounded repairs and transactional project delivery."""

import json
import os
import threading
from concurrent.futures import Future, wait
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter

from ..core.change_plan import verify_revision
from ..core.mcu import verify_breakout_routing, write_pinout
from ..core.models import CircuitDesign, ComponentSpec, PinDef, origin
from ..core.revision_inputs import RevisionInputs, read_revision_files
from ..core.revision_meta import META_FILE, RevisionContext, build_revision_meta
from ..critic.critic import CriticReport, DesignCritic
from ..eda.cli_bridge import (
    ClientUnavailable,
    LcedaCliBridge,
    discover_lceda_executable,
    international_fallback,
    require_closed_in_editors,
)
from ..eda.eprj3 import Eprj3IO, publish_files
from ..eda.library_synth import offline_routing_pads
from ..eda.native_builder import NativeLcedaBuilder
from ..eda.svg_preview import render_enclosure_overlay_svg, render_pcb_svg, render_schematic_svg
from ..extensions.skills import workflow_skills
from ..llm.provider import LLMMessage, UnifiedLLMClient
from ..persona.profile import get_builtin_profile, get_profile, load_profile_safe, save_profile
from ..persona.profiler import StyleProfiler
from ..persona.schematic_restyler import (
    SchematicRestyler,
    verify_netlist_equivalence,
    verify_pin_connections,
)
from ..placement.autorouter import route_board, verify_copper_paths
from ..placement.constraints import EnclosureProfile
from ..placement.enclosure_handoff import (
    build_enclosure_spec,
    export_openscad_shell,
    write_enclosure_spec,
)
from ..placement.extractor import ConstraintExtractor
from ..placement.silkscreen import plan_silkscreen
from ..placement.solver import PhysicsEnclosurePlacer
from .architect import ArchitectAgent, ArchitectureContractError
from .schemas import AgentStepTrace, DesignBrief, WorkflowResult

eda_cli_lock = threading.Lock()


@contextmanager
def _native_build_slot(progress):
    if not eda_cli_lock.acquire(blocking=False):
        progress("正在排队等待本机 EDA 客户端完成上一工程出图…")
        eda_cli_lock.acquire()
    try:
        yield
    finally:
        eda_cli_lock.release()


def _build_client(executable, auto, progress):
    """Choose once, before mode changes, catalogue access or project writes."""
    bridge = LcedaCliBridge(executable, dry_run=False)
    try:
        mode = bridge.run_mode()
    except (ValueError, OSError) as exc:
        other = international_fallback(executable) if auto else None
        if not other:
            raise
        progress(f"大陆版客户端不可用（{exc}），尝试国际版")
        bridge = LcedaCliBridge(other, dry_run=False)
        return bridge, bridge.run_mode()
    if mode == "OFFLINE" and auto and (other := international_fallback(executable)):
        alternate = LcedaCliBridge(other, dry_run=False)
        try:
            other_mode = alternate.run_mode()
        except (ValueError, OSError):
            return bridge, mode
        if other_mode != "OFFLINE":
            progress("大陆版为全离线，改用国际版尝试加载器件库，保留大陆版运行模式")
            return alternate, other_mode
    return bridge, mode


def route_offline_design(design: CircuitDesign):
    """Route the synthesized footprints at their final positions."""
    pads = offline_routing_pads(design)
    routed = route_board(design, pads, ground_plane=False)
    design.metadata["routing"] = asdict(routed)
    design.metadata["silkscreen"] = plan_silkscreen(design, pads, routed.vias)
    return routed


def _directory(path):
    return path.parent if path.is_file() and path.suffix.lower() == ".eprj3" else path


def _style(brief):
    warnings = []
    if brief.personal_style is not None:
        return brief.personal_style.model_copy(deep=True), warnings
    if brief.reference_projects:
        extraction = StyleProfiler.extract_from_projects(
            [_directory(p) for p in brief.reference_projects]
        )
        warnings.extend(extraction.warnings)
        if extraction.source_projects:
            return extraction.profile, warnings
    path = Path(brief.style_preset)
    if path.is_file() or path.suffix.lower() == ".json":
        profile, issues = load_profile_safe(path)
        return profile, warnings + issues
    return get_profile(brief.style_preset), warnings


def _repair_connections(design, actions, package):
    nets = {n.net_name: n for n in design.nets}
    for action in actions:
        if action.action_type == "swap_polarity_pins":
            (ref,) = action.target_designators
            c = design.get_component(ref)
            numbers = sorted({p for n in design.nets for r, p in n.nodes if r == ref})
            if len(numbers) != 2:
                raise ValueError(f"Cannot identify both polarity pins of {ref}")
            swap = dict(zip(numbers, reversed(numbers)))
            for n in design.nets:
                n.nodes = [(r, swap[p] if r == ref else p) for r, p in n.nodes]
            connected = {p: n.net_name for n in design.nets for r, p in n.nodes if r == ref}
            for p in c.pins:
                p.net = connected[p.number]
        elif action.action_type == "add_i2c_pullup":
            signal, rail = action.params["net"], action.params["rail"]
            i = 1
            while design.get_component(f"R{i}"):
                i += 1
            ref = f"R{i}"
            owner = next(
                (
                    c
                    for c in design.components
                    if c.designator in action.target_designators
                    and c.role in {"mcu", "ic", "connector"}
                ),
                None,
            )
            dimensions = {"0402": (1, 0.5), "0603": (1.6, 0.8), "0805": (2, 1.25)}
            package = package if package in dimensions else "0603"
            w, d = dimensions[package]
            c = ComponentSpec(
                designator=ref,
                name="I2C pull-up resistor",
                value="4.7k",
                role="passive",
                module=owner.module if owner else "I2C",
                package=package,
                width_mm=w,
                footprint_depth_mm=d,
                height_mm=0.6,
                rated_voltage=25,
                is_series_passive=True,
                sch_pos=origin(),
                pcb_pos=origin(),
                pins=[
                    PinDef(number="1", name="1", net=signal),
                    PinDef(number="2", name="2", net=rail),
                ],
            )
            design.components.append(c)
            for p in c.pins:
                nets[p.net].nodes.append((ref, p.number))
            action.params["added_designator"] = ref


class _Halt(Exception):
    def __init__(self, report):
        self.report = report


class HardwareWorkflowOrchestrator:
    def __init__(
        self,
        primary_client: UnifiedLLMClient,
        critic_client: UnifiedLLMClient | None = None,
        *,
        fallback_clients: list[UnifiedLLMClient] | None = None,
        role_models: dict[str, str] | None = None,
        role_clients: dict[str, UnifiedLLMClient] | None = None,
        native_lcsc_build: bool = True,
        lceda_path: str | None = None,
    ):
        self.native_lcsc_build = native_lcsc_build
        self.lceda_path = lceda_path
        self.primary_client = primary_client
        self.critic_client = critic_client
        self.fallback_clients = fallback_clients or []
        self.role_clients = role_clients or {}
        self.role_models = dict.fromkeys(
            ("style_profiler", "architect", "schematic", "placement", "critic"), "确定性算法"
        )
        for role, client in {
            **self.role_clients,
            "architect": primary_client,
            "critic": critic_client,
        }.items():
            if client:
                self.role_models[role] = self.model_label(client)
        self.role_models.update(role_models or {})

    @staticmethod
    def model_label(client):
        cfg = client.config
        return cfg.redact(f"{cfg.name or cfg.vendor} / {cfg.model}")

    def run_wish(
        self,
        brief: DesignBrief,
        output_dir: Path,
        *,
        on_trace=None,
        on_event=None,
        revision: RevisionContext | None = None,
    ) -> WorkflowResult:
        return self._run(brief, Path(output_dir), None, on_trace, on_event, revision=revision)

    def run_revision(
        self,
        current_design: CircuitDesign,
        instruction: str,
        brief: DesignBrief,
        output_dir: Path,
        *,
        history=None,
        on_trace=None,
        on_event=None,
        revision: RevisionContext | None = None,
    ) -> WorkflowResult:
        plan = brief.change_plan
        if plan and plan.conflicts:
            raise ValueError("改板计划存在未解决的冲突")
        result = self._run(
            brief,
            Path(output_dir),
            None,
            on_trace,
            on_event,
            current_design=current_design,
            instruction=instruction,
            history=history,
            revision=revision,
        )
        if result.ok and plan:
            # Read back the final published footprint, side openings and native DRC,
            # after all repairs and any fallback to offline delivery.
            if revision:
                folder = result.output_dir.parent
                base = read_revision_files(folder, plan.base_rev).load()
                target = read_revision_files(folder, revision.rev).load()
            else:
                base = RevisionInputs(
                    plan.base_rev,
                    "snapshot",
                    plan.base_hash,
                    current_design,
                    brief.include_enclosure,
                    None,
                    {},
                    [],
                    [],
                )
                target = read_revision_files(result.output_dir, 1, direct=True).load()
                target = replace(target, rev=plan.base_rev + 1)
            result.plan_check = verify_revision(plan, base, target)
        return result

    def run_upgrade(
        self,
        project_dir: Path,
        output_dir: Path,
        style_preset_or_path: str | None = None,
        reference_projects: list[Path] | None = None,
        enclosure: EnclosureProfile | None = None,
        allow_dual_side_fallback: bool = False,
        max_repair_rounds: int = 3,
        *,
        on_trace=None,
        on_event=None,
    ) -> WorkflowResult:
        brief = DesignBrief(
            wish_text="Upgrade existing project",
            style_preset=style_preset_or_path or "modular_netlabel",
            reference_projects=reference_projects or [],
            enclosure=enclosure,
            allow_dual_side_fallback=allow_dual_side_fallback,
            max_repair_rounds=max_repair_rounds,
        )
        return self._run(
            brief, Path(output_dir), _directory(Path(project_dir)).resolve(), on_trace, on_event
        )

    def _run(
        self,
        brief,
        output_dir,
        source,
        on_trace=None,
        on_event=None,
        *,
        current_design=None,
        instruction=None,
        history=None,
        revision=None,
    ):
        out = output_dir.resolve()
        cfg = self.primary_client.config
        labels = dict(self.role_models)
        result = WorkflowResult(
            ok=False,
            exit_code=3,
            mode="upgrade" if source else "revise" if current_design is not None else "wish",
            output_dir=out,
            delivery={"include_enclosure": brief.include_enclosure},
            style_profile=get_builtin_profile("modular_netlabel"),
            critic_report=CriticReport(exit_code=3, passed=False),
            provider_info={
                "profile": cfg.redact(cfg.name or cfg.vendor),
                "vendor": cfg.redact(cfg.vendor),
                "model": cfg.redact(cfg.model),
                "api_style": cfg.api_style,
                "role_models": labels,
            },
        )
        if self.critic_client:
            result.provider_info.update(
                critic_vendor=self.critic_client.config.redact(self.critic_client.config.vendor),
                critic_model=self.critic_client.config.redact(self.critic_client.config.model),
            )
        agent = "Style Profiler"
        start = perf_counter()
        advisors = {}
        active_architect = self.primary_client

        def advise(context):
            role = agent.lower().replace(" ", "_")
            client = self.role_clients.get(role)
            if client is None:
                return
            note = advisors[agent] = Future()
            prompt = f"Give one short actionable {agent} engineering suggestion.\n{context}"

            def request():
                try:
                    reply = client.chat([LLMMessage(role="user", content=prompt)], max_tokens=180)
                    note.set_result(client.config.redact(reply.content)[:1200])
                except Exception:  # noqa: BLE001 -- optional advice cannot stop deterministic design
                    note.set_result("辅助模型暂不可用")

            Thread(target=request, daemon=True).start()

        def collect_notes():
            if advisors:
                # Advice runs alongside the deterministic stages and never gates delivery.
                wait(advisors.values(), timeout=0.1)
                for step in result.traces:
                    if note := advisors.get(step.agent):
                        step.details["advisor_note"] = (
                            note.result() if note.done() else "本次交付前未收到辅助模型建议"
                        )
            result.provider_info.update(active_architect.reasoning_info())
            participants = {
                "primary": self.primary_client,
                **{f"fallback_{i}": c for i, c in enumerate(self.fallback_clients, 1)},
                **self.role_clients,
                "critic": self.critic_client,
            }
            result.provider_info["reasoning_roles"] = {
                role: {"model": self.model_label(client), **client.reasoning_info()}
                for role, client in participants.items()
                if client and (client is active_architect or client.request_count)
            }

        def emit(kind, **payload):
            if on_event is not None:
                if kind == "phase_start":
                    payload["role_models"] = labels.copy()
                on_event({"type": kind, "agent": agent, **payload})

        def trace(status, summary, **details):
            nonlocal start
            now = perf_counter()
            if (note := advisors.get(agent)) and note.done():
                details["advisor_note"] = note.result()
            result.traces.append(
                AgentStepTrace(
                    step_index=len(result.traces) + 1,
                    agent=agent,
                    duration_ms=(now - start) * 1000,
                    status=status,
                    summary=summary,
                    details=details,
                )
            )
            if on_trace is not None:
                on_trace(result.traces[-1])
            emit(
                "phase_done",
                status=status,
                summary=summary,
                duration_ms=result.traces[-1].duration_ms,
            )
            start = now

        def constraints(design):
            return ConstraintExtractor.extract(
                design, brief.enclosure, include_enclosure=brief.include_enclosure
            )

        locks = (
            brief.change_plan.locked_poses(current_design)
            if brief.change_plan and current_design
            else {}
        )

        def place(design):
            rules = constraints(design)
            fit = PhysicsEnclosurePlacer.solve(
                design,
                rules,
                allow_dual_side_fallback=brief.allow_dual_side_fallback,
                locked_poses=locks,
            )
            result.placement_result = fit
            if not fit.feasible:
                width, height = fit.recommended_min_board_mm
                reason = "; ".join(fit.infeasibility_reasons)
                raise _Halt(
                    CriticReport.failure(
                        2, f"{reason}. Recommended board size {width:g} x {height:g} mm"
                    )
                )
            if brief.include_enclosure:
                fit.design.metadata["enclosure_profile"] = fit.constraints.enclosure.model_dump()
            return fit.design

        # Failure diagnostics must never be written into the source project.
        may_publish = not source or not out.is_relative_to(source)
        try:
            if not may_publish:
                raise ValueError("Choose an output directory separate from the source project")
            result.active_skills, design_skills, review_skills = workflow_skills()
            architect = ArchitectAgent(
                self.primary_client, self.fallback_clients, skill_context=design_skills
            )
            emit(
                "phase_start", stage_index=1, total_stages=5, message="正在分析原理图个人风格模板…"
            )
            advise(f"{brief.style_preset}\n{brief.wish_text}")
            result.style_profile, warnings = _style(brief)
            if not result.style_profile.avoid_a4_title_block:
                result.style_profile.avoid_a4_title_block = True
                warnings.append("The workflow reserves the calibrated A4 title block")
            trace(
                "warning" if warnings else "ok",
                result.style_profile.profile_name,
                warnings=warnings,
            )
            agent = "Architect"
            emit(
                "phase_start",
                stage_index=2,
                total_stages=5,
                message="架构师正在基于当前设计执行增量修改…"
                if current_design is not None
                else "架构师正在规划电路拓扑与选型…",
            )
            if source:
                design = Eprj3IO.read(source)
                if source.is_relative_to((out / design.project_name).resolve()):
                    may_publish = False
                    raise ValueError("Project destination overlaps the source project")
                warnings = design._eprj3_source.warnings
            else:

                def architect_event(event):
                    nonlocal active_architect
                    if event.get("type") == "llm_fallback":
                        active_architect = architect.active_client
                        active = architect.active_client.config
                        labels["architect"] = self.model_label(architect.active_client)
                        result.provider_info.update(
                            profile=active.redact(active.name or active.vendor),
                            vendor=active.redact(active.vendor),
                            model=active.redact(active.model),
                            api_style=active.api_style,
                            role_models=labels.copy(),
                        )
                        event = {**event, "role_models": labels.copy()}
                    if on_event:
                        on_event(event)

                callback = architect_event if self.fallback_clients or on_event else None
                if current_design is None:
                    _, design = architect.plan_from_wish(
                        brief, result.style_profile, on_event=callback
                    )
                else:
                    _, design = architect.revise_design(
                        current_design,
                        instruction,
                        brief,
                        result.style_profile,
                        history,
                        on_event=callback,
                    )
                    Eprj3IO.prepare_generated_revision(design)
                warnings = []
            result.design = design
            trace(
                "warning" if warnings else "ok",
                design.project_name,
                components=len(design.components),
                warnings=warnings,
            )
            llm_repaired = False

            def electrical_revision(report):
                nonlocal llm_repaired
                findings = [
                    f
                    for f in report.electrical_findings
                    if f.severity in {"P0", "P1"} and not f.auto_fixable
                ]
                if (
                    not findings
                    or llm_repaired
                    or cfg.api_style == "mock"
                    or result.repair_rounds >= brief.max_repair_rounds
                ):
                    return None
                llm_repaired = True
                codes = ", ".join(sorted({f.code for f in findings}))
                emit(
                    "repair_start",
                    message=f"Critic 检出 {codes}，正在自动通知 Architect 修正电路连接…",
                )
                instruction = "仅修复以下电气问题，保留无关连接、器件与板框。\n" + "\n".join(
                    f.model_dump_json() for f in findings
                )
                _, revised = architect.revise_design(
                    result.design, instruction, brief, result.style_profile, on_event=on_event
                )
                revised.board = result.design.board.model_copy(deep=True)
                result.repair_rounds += 1
                return revised

            input_actions = []
            if source or design.validate_integrity():
                agent = "Critic"
                original = DesignCritic.audit(design, constraints(design))
                trace(
                    "ok" if original.passed else "warning",
                    "Input project audit",
                    findings=original.findings_by_designator,
                )
                input_actions = original.repair_actions
                if source and design._eprj3_source.errors:
                    raise _Halt(original)
                if design.validate_integrity():
                    design = electrical_revision(original)
                    if design is None or design.validate_integrity():
                        raise _Halt(original)
            agent = "Schematic"
            emit(
                "phase_start",
                stage_index=3,
                total_stages=5,
                message="正在按风格重排原理图并校验网表等价…",
            )
            advise(
                f"{design.project_name}, {len(design.nets)} nets, style: {result.style_profile.profile_name}. {brief.wish_text}"
            )
            styled = SchematicRestyler.apply(design, result.style_profile)
            result.design = styled.design
            restyled = [
                a.model_dump() for a in input_actions if a.action_type == "restyle_schematic"
            ]
            trace(
                "repaired" if restyled else "ok",
                "Restyled schematic",
                actions=restyled,
                equivalent=styled.equivalence.is_equivalent,
                title_block_intrusions=styled.title_block_intrusions,
            )
            agent = "Placement"
            emit(
                "phase_start",
                stage_index=4,
                total_stages=5,
                message="正在执行物理约束与板壳协同布局…"
                if brief.include_enclosure
                else "正在执行裸板物理布局…",
            )
            advise(
                f"{design.project_name}, board: {design.board.width_mm} × {design.board.height_mm} mm, {len(design.components)} parts. {brief.wish_text}"
            )
            result.design = place(result.design)
            placed = [
                a.model_dump() for a in input_actions if a.action_type == "re_solve_placement"
            ]
            trace(
                "repaired" if placed else "ok",
                "Solved enclosure placement"
                if brief.include_enclosure
                else "Solved bare board placement",
                actions=placed,
                score=result.placement_result.metrics.overall_score,
            )
            agent = "Critic"
            emit(
                "phase_start",
                stage_index=5,
                total_stages=5,
                message="正在审查电气连接、MCU 引脚和布局约束…",
            )
            while True:
                report = DesignCritic.audit(
                    result.design,
                    result.placement_result.constraints,
                    result.style_profile,
                    self.critic_client,
                    skill_context=review_skills,
                )
                result.critic_report = report
                trace(
                    "ok" if report.passed else "warning",
                    "Deterministic audit",
                    round=result.repair_rounds,
                    findings=report.findings_by_designator,
                )
                if report.passed:
                    break
                if report.exit_code != 2 and (candidate := electrical_revision(report)) is not None:
                    styled = SchematicRestyler.apply(candidate, result.style_profile)
                    result.design = place(styled.design)
                    trace(
                        "repaired",
                        "Architect revised electrical connections",
                        round=result.repair_rounds,
                    )
                    continue
                if (
                    not report.repair_actions
                    or result.repair_rounds >= brief.max_repair_rounds
                    or report.exit_code == 2
                ):
                    raise _Halt(report)
                actions = report.repair_actions
                # Keep the last audited design intact if the proposed repair cannot be placed.
                candidate = result.design.model_copy(deep=True)
                _repair_connections(
                    candidate, actions, result.style_profile.preferred_passive_package
                )
                if any(a.action_type != "re_solve_placement" for a in actions):
                    candidate = SchematicRestyler.apply(candidate, result.style_profile).design
                result.design = place(candidate)
                result.repair_rounds += 1
                trace(
                    "repaired",
                    "Applied repairs and regenerated dependent geometry",
                    round=result.repair_rounds,
                    actions=[a.model_dump() for a in actions],
                )
            result.ok, result.exit_code = True, 0
            agent = "Delivery"
            emit(
                "phase_start",
                stage_index=5,
                total_stages=5,
                message="正在生成立创EDA工程与3D外壳文件…"
                if brief.include_enclosure
                else "正在生成立创EDA裸板工程…",
            )
            collect_notes()
            self._deliver(
                result, brief=brief, on_event=on_event, revision=revision, locked_poses=locks
            )
            return result
        except _Halt as exc:
            result.critic_report = exc.report
        except (ValueError, OSError) as exc:
            code = (
                2
                if isinstance(exc, ArchitectureContractError)
                or (agent == "Schematic" and isinstance(exc, ValueError))
                else 3
            )
            result.critic_report = CriticReport.failure(code, str(exc))
        result.ok, result.exit_code = False, result.critic_report.exit_code
        trace("failed", "Workflow stopped", findings=result.critic_report.findings_by_designator)
        collect_notes()
        if may_publish:
            try:
                self._deliver(result, revision=revision)
            except (OSError, ValueError) as exc:
                result.exit_code = 3
                result.critic_report = CriticReport.failure(3, str(exc))
                trace("failed", "Cannot publish diagnostics", error=str(exc))
        return result

    def _native_delivery(self, result, stage, brief, on_event, locked_poses):
        result.delivery["mode"] = "upgrade" if result.mode == "upgrade" else "offline"
        if result.mode == "upgrade":
            return None
        if not self.native_lcsc_build or os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1":
            result.delivery["fallback_reason"] = "已禁用原生建图，仅生成离线工程"
            return None

        def progress(message):
            if on_event:
                on_event({"type": "delivery_progress", "agent": "Delivery", "message": message})

        executable = self.lceda_path or discover_lceda_executable()
        if not executable:
            result.delivery["fallback_reason"] = "未检测到嘉立创EDA客户端"
            result.warnings.append("未检测到嘉立创EDA客户端，已生成离线工程")
            progress(result.warnings[-1])
            return None

        def build(bridge, mode):
            if mode == "OFFLINE":
                progress(
                    "检测到客户端为全离线模式，正在自动切换至半离线模式以加载立创器件库与铺铜…"
                )
                try:
                    bridge.switch_run_mode("half_offline")
                    if bridge.run_mode() == "OFFLINE":
                        raise ValueError("切换后客户端仍处于全离线模式")
                except (OSError, ValueError) as exc:
                    raise ClientUnavailable(f"全离线自动切换至半离线模式失败：{exc}") from exc
            with TemporaryDirectory(dir=stage.parent) as native_tmp:
                native_stage = Path(native_tmp)
                evidence = {}
                with _native_build_slot(progress):
                    project, fit = NativeLcedaBuilder(bridge).build(
                        result.design,
                        native_stage,
                        result.style_profile,
                        result.placement_result.constraints.enclosure,
                        brief.allow_dual_side_fallback if brief else False,
                        on_progress=progress,
                        evidence=evidence,
                        **({"locked_poses": locked_poses} if locked_poses else {}),
                    )
                # On Windows a closed editor can briefly retain a directory handle.
                # Publish the verified files together without renaming that directory.
                files = {
                    p.relative_to(native_stage): p.read_bytes()
                    for p in project.rglob("*")
                    if p.is_file()
                }
                svg = native_stage / "sch_preview.svg"
                if svg.exists():
                    files[Path(svg.name)] = svg.read_bytes()
                return stage / project.name, fit, evidence, files

        try:
            bridge, mode = _build_client(executable, not self.lceda_path, progress)
            try:
                project, fit, evidence, files = build(bridge, mode)
            except ClientUnavailable as exc:
                # Retry only in a new, isolated workspace. Never replay an editor transaction.
                other = international_fallback(bridge.executable) if not self.lceda_path else None
                if not other:
                    raise
                progress(f"大陆版未能启动工程或连接中断（{exc}），尝试国际版")
                bridge, mode = _build_client(other, False, progress)
                project, fit, evidence, files = build(bridge, mode)
            publish_files(stage, files)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            result.delivery["fallback_reason"] = str(exc)
            result.warnings.append(f"已降级为离线工程：{exc}")
            progress(result.warnings[-1])
            return None
        result.placement_result = fit
        result.design = fit.design
        result.critic_report.layout_metrics = fit.metrics
        result.delivery.update(evidence)
        if isinstance(edition := getattr(bridge, "edition", None), str):
            result.delivery["edition"] = edition
        result.delivery["mode"] = "native"
        if result.delivery["erc"]:
            result.warnings.append("原理图 ERC 有检查项，详见 workflow_trace.json")
            progress(result.warnings[-1])
        for warning in result.delivery.get("pcb_warnings", []):
            result.warnings.append(warning)
            progress(warning)
        if result.delivery.get("pcb_drc") or result.delivery.get("unrouted_pairs"):
            warning = "PCB 有 DRC 检查项或未布通的焊盘，详见 workflow_trace.json"
            result.warnings.append(warning)
            progress(warning)
        return project

    def _deliver(self, result, *, brief=None, on_event=None, revision=None, locked_poses=None):
        out = result.output_dir
        artifacts = {}
        with TemporaryDirectory() as tmp:
            stage = Path(tmp)
            if result.ok:
                project = self._native_delivery(result, stage, brief, on_event, locked_poses)
                design = result.design
                if project is None:
                    reroute = result.delivery["mode"] == "offline" or Eprj3IO.has_offline_routing(
                        design
                    )
                    if reroute:
                        routed = route_offline_design(design)
                        result.delivery.update(
                            track_segments=len(routed.tracks),
                            via_count=len(routed.vias),
                            unrouted_pairs=routed.unrouted_pairs,
                        )
                        if routed.unrouted_pairs:
                            result.warnings.append(
                                f"离线 PCB 有 {len(routed.unrouted_pairs)} 对焊盘未布通"
                            )
                    project = Eprj3IO.write(design, stage)
                    written = Eprj3IO.read(project)
                    if reroute:
                        Eprj3IO.verify_offline_routing(written, design.metadata["routing"])
                    equivalent = verify_netlist_equivalence(design, written, {})
                    errors = [*equivalent.diff_errors, *verify_pin_connections(written)]
                    if errors:
                        raise ValueError("Export verification: " + "; ".join(errors))
                verify_breakout_routing(design, result.delivery)
                if design.metadata.get("mcu_breakout") and result.delivery["mode"] == "offline":
                    verify_copper_paths(
                        written, offline_routing_pads(written), design.metadata["routing"]
                    )
                if summary := write_pinout(design, stage / "mcu_pinout.csv"):
                    result.delivery["mcu_pinout"] = summary
                (stage / "design_snapshot.json").write_text(
                    design.model_dump_json(), encoding="utf-8"
                )
                save_profile(result.style_profile, stage / "style_profile.json")
                if result.delivery["mode"] != "native" or not (stage / "sch_preview.svg").exists():
                    render_schematic_svg(design, stage / "sch_preview.svg")
                render_pcb_svg(design, stage / "pcb_preview.svg")
                if result.delivery["include_enclosure"]:
                    constraints = result.placement_result.constraints
                    spec = build_enclosure_spec(design, constraints)
                    result.enclosure_spec = spec
                    render_enclosure_overlay_svg(
                        design, constraints, spec, stage / "enclosure_preview.svg"
                    )
                    write_enclosure_spec(spec, stage / "enclosure_spec.json")
                    export_openscad_shell(spec, stage / "enclosure_shell.scad")
                else:
                    (stage / "enclosure_spec.json").write_text(
                        '{"mode":"bare_board"}', encoding="utf-8"
                    )
                artifacts["eprj3"] = str(out / project.name / f"{project.name}.eprj3")
            (stage / "critic_report.json").write_text(
                result.critic_report.model_dump_json(indent=2), encoding="utf-8"
            )
            trace = result.model_dump(
                mode="json",
                include={
                    "ok",
                    "exit_code",
                    "mode",
                    "provider_info",
                    "active_skills",
                    "repair_rounds",
                    "traces",
                    "delivery",
                    "warnings",
                },
            )
            (stage / "workflow_trace.json").write_text(
                json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            files = {p.relative_to(stage): p.read_bytes() for p in stage.rglob("*") if p.is_file()}
            if revision is not None and out.exists():
                raise ValueError("Revision destination already exists")
            if result.mode != "upgrade":
                context = revision or RevisionContext(
                    run_id=out.name, rev=1, parent_rev=None, generation_mode=result.mode
                )
                # publish_files writes this marker last, then renames the complete directory.
                meta = build_revision_meta(context, files)
                files[Path(META_FILE)] = meta.model_dump_json(indent=2).encode()
            if result.ok and Path(artifacts["eprj3"]).exists():
                require_closed_in_editors(Path(artifacts["eprj3"]).parent, self.lceda_path)
            publish_files(out, files)
            if result.ok:
                result.project_files = [out / rel for rel in files if rel.parts[0] == project.name]
            artifacts.update(
                {p.stem: str(out / p) for p in files if len(p.parts) == 1 and p.name != META_FILE}
            )
            result.artifacts = artifacts
