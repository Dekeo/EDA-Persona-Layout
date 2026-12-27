import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from ..core.change_plan import draft_change_plan, header_requested
from ..core.mcu import F103, chip_in
from ..core.models import CircuitDesign, ComponentSpec, NetConnection, PinDef, origin
from ..extensions.skills import collect_active_skill_context
from ..llm.provider import (
    LLMError,
    LLMMessage,
    LLMResponseFormatError,
    LLMTransientError,
    UnifiedLLMClient,
)
from ..persona.profile import StyleProfile, list_builtin_profiles
from ..placement.constraints import EnclosureProfile
from .breakout import mcu_prompt, prepare_mcu_plan
from .functional_plan import KitConnectionError, assemble_modules, choice_schema, module_messages
from .generation_quantities import RequirementError
from .generation_scope import is_light_brief, requested_light, require_generation_request
from .normalization import normalize_plan
from .repair_review import topology_id
from .schemas import ArchitecturePlan, DesignBrief
from .topologies import breathing_light, controller, rc_low_pass, stm32f103


class ArchitectureContractError(LLMResponseFormatError):
    """The architect exhausted its two schema corrections."""


def design_context(design: CircuitDesign, *, include_enclosure: bool = True) -> dict:
    context = design.model_dump(include={"project_name", "board", "power_rails"})
    context["components"] = [
        c.model_dump(
            include={
                "designator",
                "name",
                "value",
                "role",
                "package",
                "edge_preference",
                "pins",
                "module",
                "width_mm",
                "height_mm",
                "footprint_depth_mm",
            },
            exclude={"pins": {"__all__": {"offset"}}},
        )
        for c in design.components
        if include_enclosure or c.role != "mounting_hole"
    ]
    return context


def _normalize_mounting_holes(
    plan: ArchitecturePlan, brief: DesignBrief, *, restore_mounts: bool = False
) -> None:
    """Apply mechanical policy before the integrity gate, including on revisions."""
    plan.metadata["include_enclosure"] = brief.include_enclosure
    if not brief.include_enclosure:
        plan.metadata.pop("enclosure_profile", None)
    profile = brief.enclosure or EnclosureProfile.model_validate(
        plan.metadata.get("enclosure_profile", {})
    )
    if brief.include_enclosure and profile.fixed_cavity:
        plan.board.width_mm = profile.board_width_mm or plan.board.width_mm
        plan.board.height_mm = profile.board_height_mm or plan.board.height_mm

    holes = [c for c in plan.components if c.role == "mounting_hole"]
    if not holes and not restore_mounts:
        return
    refs = {c.designator for c in holes}
    parts = [c for c in plan.components if c.role != "mounting_hole"]
    occupied = {c.designator for c in parts}
    if refs & occupied:
        raise ValueError("Mounting hole shares an electrical designator")
    # Only a single grounded screw has a legacy conversion to the bare
    # NPTH geometry. Do not let that conversion erase an electrical fault.
    conversions = []
    for hole in holes:
        ref = hole.designator
        if any(rail.source_designator == ref for rail in plan.power_rails):
            raise ValueError(f"{ref}: a power source cannot be replaced by an NPTH")
        nodes = [(num, n.net_name) for n in plan.nets for name, num in n.nodes if name == ref]
        if not nodes and not hole.pins:
            continue
        if (
            len(hole.pins) != 1
            or hole.pins[0].net != "GND"
            or nodes != [(hole.pins[0].number, "GND")]
        ):
            raise ValueError(
                f"{ref}.pins: cannot convert electrical terminals to NPTH. Declared nodes {nodes!r}"
            )
        conversions.append({"ref": ref, "pin": hole.pins[0].number, "net": "GND"})
    if conversions:
        plan.metadata["npth_conversion"] = conversions
    plan.components = parts
    if brief.include_enclosure:
        radius = max(
            profile.mounting_hole_keepout_radius_mm,
            max((c.keepout_radius_mm for c in holes), default=0),
        )
        if len(holes) in (0, 1, 3):
            margin = max(profile.rail_keepout_mm, plan.dfm.min_component_to_edge_mm)
            inset = max(radius, 1.6 + margin)
            gap = max(2 * radius, 3.2 + plan.dfm.min_component_clearance_mm)
            count = 4 if min(plan.board.width_mm, plan.board.height_mm) >= 2 * inset + gap else 2
            names = [f"H{i + 1}" for i in range(count)]
        else:
            names = [c.designator for c in holes]
        if occupied.intersection(names):
            raise ValueError("Reserve H1–H4 for mounting holes")
        generated = set(names) - refs
        for net in plan.nets:
            for ref, number in net.nodes:
                if ref in generated:
                    raise ValueError(f"Net {net.net_name} references unknown pin {ref}.{number}")
        for rail in plan.power_rails:
            if rail.source_designator in generated:
                raise ValueError(f"Unknown power source {rail.source_designator}")
        for ref in names:
            plan.components.append(
                ComponentSpec(
                    designator=ref,
                    name="M3 mounting hole",
                    role="mounting_hole",
                    package="NPTH-3.2",
                    pins=[],
                    module="机械安装孔",
                    width_mm=3.2,
                    footprint_depth_mm=3.2,
                    height_mm=0,
                    keepout_radius_mm=radius,
                    sch_pos=origin(),
                    pcb_pos=origin(),
                )
            )
    kept = []
    for net in plan.nets:
        if net.nodes:
            net.nodes = [node for node in net.nodes if node[0] not in refs]
            if not net.nodes:
                continue
        kept.append(net)
    plan.nets = kept


def _revision_fields(raw, current):
    # The topology prompt omits editor geometry and project-level engineering settings.
    # Preserve these domain fields before normalization fills generic part defaults.
    raw = (
        current.model_dump(
            include={"sheet_title", "pcb_title", "schematic_title", "dfm", "metadata"}
        )
        | raw
    )
    if not isinstance(raw.get("components"), list):
        return raw
    for part in raw["components"]:
        if not isinstance(part, dict):
            continue
        original = current.get_component(part.get("designator"))
        if original and original.package == part.get("package"):
            for key, value in original.model_dump(exclude={"pins"}).items():
                part.setdefault(key, value)
            if not isinstance(part.get("pins"), list):
                continue
            offsets = {p.number: p.offset.model_dump() for p in original.pins}
            for pin in part["pins"]:
                if isinstance(pin, dict) and str(pin.get("number")) in offsets:
                    pin.setdefault("offset", offsets[str(pin["number"])])
    return raw


def _mock_revision(current_design, instruction, change_plan=None):
    plan = ArchitecturePlan.model_validate(current_design.model_dump())
    scope = change_plan or draft_change_plan(instruction, current_design, base_rev=1, base_hash="")
    allowed = None
    for rule in scope.rules:
        if rule.kind == "board_size_target":
            plan.board.width_mm = rule.params["width_mm"]
            plan.board.height_mm = rule.params["height_mm"]
        elif rule.kind == "edge_position":
            plan.get_component(rule.target).edge_preference = rule.params["edge"]
        elif rule.kind == "allow_added_component":
            allowed = rule
        elif rule.kind == "move_test_out":
            mcu = plan.get_component(rule.target)
            pin = next(p for p in mcu.pins if p.number == rule.params["from_pin"])
            target = next((p for p in mcu.pins if p.number == rule.params["to_pin"]), None)
            if target is None or target.net or pin.net != "TEST_OUT":
                raise ValueError("TEST_OUT 原脚或目标脚不可用")
            net = next(n for n in plan.nets if n.net_name == pin.net)
            index = net.nodes.index((rule.target, pin.number))
            target.net, pin.net = pin.net, None
            net.nodes[index] = (rule.target, target.number)
    if (
        allowed
        and header_requested(instruction)
        and not plan.get_component(allowed.target)
        and not any(r.kind == "no_added_components" for r in scope.rules)
    ):
        ref = allowed.target
        nets = {n.net_name: n for n in plan.nets}
        power, ground = allowed.params["pins"]["1"], allowed.params["pins"]["2"]
        pins = []
        for number, name in (("1", power), ("2", ground)):
            if name not in nets:
                nets[name] = NetConnection(net_name=name, nodes=[])
                plan.nets.append(nets[name])
            pins.append(PinDef(number=number, name=name, net=name))
            nets[name].nodes.append((ref, number))
        plan.components.append(
            ComponentSpec(
                designator=ref,
                name="Test header",
                edge_preference=allowed.params.get("edge") or "any",
                package="HDR-1x2",
                role="connector",
                width_mm=5.08,
                footprint_depth_mm=2.54,
                sch_pos=origin(),
                pcb_pos=origin(),
                pins=pins,
            )
        )
    plan.metadata["revision_note"] = instruction
    return plan


class ArchitectAgent:
    def __init__(
        self,
        client: UnifiedLLMClient,
        fallback_clients: list[UnifiedLLMClient] | None = None,
        *,
        skill_context: str | None = None,
    ):
        self.client = client
        self.active_client = client
        self.fallback_clients = fallback_clients or []
        self.skill_context = skill_context
        self.proposals = []
        self.terminal_review = None

    def _record(self, method, design, response=None, *, assembly=None):
        """Only record responses which actually produced a checked domain object."""
        proposal = {
            "method": method,
            "fallback": self.active_client is not self.client,
            "topology_sha256": topology_id(design),
            "response_sha256": None,
            "request": None,
        }
        if response is not None:
            proposal.update(
                response_sha256=hashlib.sha256(response.content.encode()).hexdigest(),
                request=getattr(self.active_client, "request_count", None),
            )
        if assembly is not None:
            proposal["assembly"] = assembly
        if method == "terminals" and self.terminal_review is not None:
            proposal["terminal_review"] = self.terminal_review
        self.proposals.append(proposal)

    def plan_reference(self, brief, selection):
        """An explicit local workbench choice has no model response to claim."""
        if self.client.config.api_style != "mock":
            raise ValueError("离线样板核对不能启用推理模型")
        plan, assembly = assemble_modules(brief, selection)
        design = plan.to_design()
        self._record("reference", design, assembly=assembly)
        return plan, design

    def _constrained(self, brief, emit):
        client = self.active_client
        cfg = client.config
        if client.generation_mode == "terminals":
            from .terminal_plan import assemble_terminals, terminal_messages, terminal_schema

            messages, schema, assemble = (
                terminal_messages(brief),
                terminal_schema(brief),
                assemble_terminals,
            )
            status = "本机模型正在为单灯器件表逐脚选网，并选择阻容参数…"
        else:
            messages, schema, assemble = module_messages(brief), choice_schema(), assemble_modules
            status = "本机模型正在选择功能模块、接口和元件参数…"
        emit(
            {
                "type": "llm_start",
                "model": cfg.redact(cfg.model),
                "vendor": cfg.redact(cfg.vendor),
                "attempt": 1,
                "max_attempts": 2
                if getattr(client, "terminal_review", False) and brief.max_repair_rounds
                else 1,
                "max_tokens": cfg.max_tokens,
                "message": status,
            }
        )
        response = client.chat(messages, expect_json=True, schema=schema)
        try:
            if not response or not isinstance(response.parsed_json, dict):
                raise ValueError("未取得完整功能选择")
            try:
                plan, record = assemble(brief, response.parsed_json)
            except KitConnectionError as exc:
                if (
                    client.generation_mode != "terminals"
                    or not getattr(client, "terminal_review", False)
                    or not brief.max_repair_rounds
                ):
                    raise
                from .terminal_review import TerminalReview

                review = TerminalReview(brief, response.parsed_json, exc.findings)
                self.terminal_review = review.record
                emit(
                    {
                        "type": "llm_start",
                        "model": cfg.redact(cfg.model),
                        "vendor": cfg.redact(cfg.vendor),
                        "attempt": 2,
                        "max_attempts": 2,
                        "max_tokens": cfg.max_tokens,
                        "message": f"首轮端子连接未通过，模型复查 {len(review.record['reviewed'])} 个端子…",
                    }
                )
                response = client.chat(review.messages, expect_json=True, schema=review.schema)
                plan, record = review.apply(response.parsed_json if response else None)
        except RequirementError:
            raise
        except ValueError as exc:
            raise ArchitectureContractError(str(exc)) from None
        design = plan.to_design()
        self._record(client.generation_mode, design, response, assembly=record)
        emit(
            {
                "type": "llm_done",
                "attempt": 2 if self.terminal_review else 1,
                "prompt_tokens": response.prompt_tokens,
                "completion_tokens": response.completion_tokens,
                "latency_ms": response.latency_ms,
                "message": f"已按模型选择展开 {len(design.components)} 件，等待逐脚复核",
            }
        )
        return plan, design

    def plan_from_wish(
        self,
        brief: DesignBrief,
        style: StyleProfile,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[ArchitecturePlan, CircuitDesign]:
        return self._with_fallback(brief, style, on_event)

    def revise_design(
        self,
        current_design: CircuitDesign,
        instruction: str,
        brief: DesignBrief,
        style: StyleProfile,
        history: list[dict] | None = None,
        *,
        on_event=None,
    ) -> tuple[ArchitecturePlan, CircuitDesign]:
        plan, design = self._with_fallback(
            brief, style, on_event, current_design, instruction, history
        )
        if source := getattr(current_design, "_eprj3_source", None):
            design._eprj3_source = source
        return plan, design

    def _with_fallback(
        self, brief, style, on_event, current_design=None, instruction=None, history=None
    ):
        clients = iter([self.client, *self.fallback_clients])
        self.active_client = next(clients)
        while True:
            try:
                return self._plan(brief, style, on_event, current_design, instruction, history)
            except (ArchitectureContractError, LLMTransientError, ConnectionError, TimeoutError):
                if getattr(self.active_client, "terminal_review", False):
                    # A substitute must never finish a review for another process.
                    raise
                previous = self.active_client.config
                fallback = next(clients, None)
                if fallback is None:
                    raise
                self.active_client = fallback
                if on_event:
                    model = fallback.config.redact(fallback.config.model)
                    on_event(
                        {
                            "type": "llm_fallback",
                            "agent": "Architect",
                            "from_model": previous.redact(previous.model),
                            "to_model": model,
                            "message": f"主模型调用失败，自动切换回退模型 {model}",
                        }
                    )

    def _plan(self, brief, style, on_event, current_design, instruction, history):
        cfg = self.active_client.config

        def emit(payload: dict[str, Any]):
            if on_event is not None:
                on_event({"agent": "Architect", **payload})

        if getattr(self.active_client, "generation_mode", "") in {"modules", "terminals"}:
            if current_design is not None:
                raise ArchitectureContractError("组合库只用于生成新板，不能代替增量改版")
            return self._constrained(brief, emit)
        if current_design is None or getattr(self.active_client, "generation_mode", "") == "direct":
            require_generation_request(brief)

        if cfg.api_style == "mock":
            emit(
                {
                    "type": "llm_start",
                    "attempt": 1,
                    "max_attempts": 1,
                    "model": "deterministic",
                    "vendor": "mock",
                    "max_tokens": cfg.max_tokens,
                    "message": "离线 Mock 架构师正在生成确定性电路拓扑…",
                }
            )
            wish = brief.wish_text.lower()
            reserved = ()
            if current_design is not None:
                plan = _mock_revision(current_design, instruction, brief.change_plan)
            elif chip_in(wish) == F103:
                plan = stm32f103(brief.project_name)
            elif re.search(r"\bstm32[a-z]\d{3}", wish) and not chip_in(wish):
                raise ValueError(
                    "离线参考电路仅支持 STM32F103C8T6 和 STM32F030F4P6，请指定完整型号"
                )
            elif re.search(r"rc[\s-]*(?:低通|low[\s-]*pass)", wish):
                plan = rc_low_pass(brief.project_name)
            elif is_light_brief(wish) or "充电" in wish:
                ring = requested_light(brief.wish_text) == "ring8_red"
                plan = breathing_light(brief.project_name, ring=ring)
                plan.metadata["reference_layout"] = "breath555_ring" if ring else "breath555"
                # The reference library keeps USB copper inside both clients' outline clearance.
                plan.dfm.min_copper_to_edge_mm = 0.35
                plan.dfm.min_trace_spacing_mm = 0.26
                plan.dfm.min_via_drill_mm = 0.32
                plan.dfm.min_annular_ring_mm = 0.18
            elif any(term in wish for term in ("stm32", "esp32", "最小系统")) and not any(
                term in wish for term in ("buck", "dc-dc")
            ):
                test = re.search(r"test_out\s*(?:接|=)\s*(pa[56])\b", wish)
                if "stm32f030f4p6" in wish and test:
                    # Keep both alternate pins available for firmware pin-swap revisions.
                    reserved = ("PA5", "PA6")
                plan = controller(
                    brief.project_name,
                    esp="esp32" in wish,
                    test_out=test[1].upper() if "stm32f030f4p6" in wish and test else None,
                )
            else:
                plan = controller(brief.project_name, buck=True)
            if current_design is None and style.profile_name not in list_builtin_profiles():
                # Apply defaults only to generic chip passives on a new draft.
                dimensions = {"0402": (1, 0.5), "0603": (1.6, 0.8), "0805": (2, 1.25)}
                package = style.preferred_passive_package
                for part in plan.components:
                    if (
                        package in dimensions
                        and part.package in dimensions
                        and part.designator.startswith(("R", "C"))
                        and part.role in {"passive", "decoupling"}
                        and not part.lcsc_part
                    ):
                        part.package = package
                        part.width_mm, part.footprint_depth_mm = dimensions[package]
            # The deterministic editor reuses the last snapshot verbatim. Re-enable
            # mounting positions when switching a bare board back to a shell.
            _normalize_mounting_holes(
                plan,
                brief,
                restore_mounts=brief.include_enclosure
                and current_design is not None
                and current_design.metadata.get("include_enclosure") is False,
            )
            prepare_mcu_plan(plan, wish, previous=current_design, reserved=reserved)
            design = plan.to_design()
            self._record("mock", design)
            emit(
                {
                    "type": "llm_done",
                    "attempt": 1,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "message": f"已完成拓扑生成（{len(design.components)} 个器件，{len(design.nets)} 个网络）",
                }
            )
            return plan, design

        example = {
            "project_name": "Input",
            "board": {"width_mm": 40, "height_mm": 30},
            "components": [
                {
                    "designator": "J1",
                    "name": "Power input",
                    "role": "connector",
                    "package": "HDR-2",
                    "edge_preference": "left",
                    "pins": [
                        {"number": "1", "name": "VBUS", "net": "VBUS"},
                        {"number": "2", "name": "GND", "net": "GND"},
                    ],
                    "width_mm": 5,
                    "footprint_depth_mm": 3,
                    "sch_pos": {"x": 0, "y": 0},
                    "pcb_pos": {"x": 0, "y": 0},
                }
            ],
            "nets": [
                {"net_name": "VBUS", "nodes": [["J1", "1"]]},
                {"net_name": "GND", "nodes": [["J1", "2"]]},
            ],
            "power_rails": [
                {"net_name": "VBUS", "nominal_v": 5, "source_designator": "J1"},
                {"net_name": "GND", "nominal_v": 0, "is_ground": True},
            ],
        }
        mechanical = (
            " 考虑外壳装配，按 enclosure 预留导轨禁区、接口插拔净空及顶面开孔。"
            "标明器件高度 height_mm 与朝向，遵守腔体高度限制和局部限高区。"
            "如需安装孔，必须输出 4 颗无电气引脚的 NPTH-3.2 机械孔（pins: []），"
            "严禁将安装孔连到 GND 或只放 1 颗孔。使用 role=mounting_hole、位号 H1–H4，四角对称。"
            if brief.include_enclosure
            else " 本次为裸板 Demo，不要生成机械安装孔（H*）。"
        )
        preferences = {"preferred_passive_package": style.preferred_passive_package}
        if brief.include_enclosure:
            preferences["enclosure"] = (
                brief.enclosure.model_dump(exclude_defaults=True) if brief.enclosure else None
            )
        messages = [
            LLMMessage(
                role="system",
                content=(
                    "Return one circuit topology JSON object without commentary or reasoning. Example of a valid plan: "
                    + json.dumps(example, separators=(",", ":"))
                    + ". For the requested circuit omit coordinates, wires, labels, and nets "
                    "(derived from pins). Include project_name and board width_mm/height_mm. "
                    "Use real pin numbers and name every connected net. "
                    "Use short standard references R1/C1/L1/U1/Q1/D1/J1/SW1, never R_CC1 or "
                    "other descriptive suffixes. Keep the function in name. Always set value "
                    "for resistors, capacitors and inductors (e.g. 5.1k, 100nF, 10uH). "
                    "Use searchable standard LCSC models and packages (TP4056, NE555, "
                    "TYPE-C-16P, 0603, SOIC-8, SOT-23). Prefer basic-library parts. Leave "
                    "lcsc_part empty unless the user explicitly specified a C number (do not guess C numbers). "
                    "Group parts into 3-6 clear functional modules (e.g. USB_Input, Charging, Battery_Switch, Timer_555, LED_Driver) instead of one general block. Roles: mcu, ic, power, passive, decoupling, crystal, "
                    "connector, protection, led, button, sensor, analog, other. "
                    "Specify voltage/source for rails, capacitor polarity and voltage ratings, "
                    "user-facing LEDs, connector edge preferences and unusual dimensions in mm."
                    + mcu_prompt(brief.wish_text)
                    + mechanical
                ),
            ),
            LLMMessage(
                role="user",
                content=json.dumps(
                    {
                        "wish": brief.wish_text,
                        "project_name": brief.project_name,
                        **preferences,
                    },
                    ensure_ascii=False,
                ),
            ),
        ]
        context = self.skill_context
        if context is None:
            _, context = collect_active_skill_context("architect")
        if context:
            messages[0].content += (
                "\nApply these design guidelines within the topology contract." + context
            )
        if current_design is not None:
            messages[0].content += (
                " Revise the supplied current design incrementally. Preserve all unmentioned "
                "designators, pin connections and specifications. Apply only the requested "
                "changes and return the complete valid ArchitecturePlan JSON."
            )
            messages[1].content = json.dumps(
                {
                    "current_design": design_context(
                        current_design, include_enclosure=brief.include_enclosure
                    ),
                    "recent_history": [
                        {"role": item["role"], "content": item["content"][:600]}
                        for item in (history or [])[-6:]
                    ],
                    "instruction": instruction,
                    "change_plan": brief.change_plan.model_dump() if brief.change_plan else None,
                    **preferences,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        # Ensure legacy saved profiles (e.g. 4096) have enough budget for full circuit JSON,
        # and auto-escalate to 16384 if a reasoning model consumes tokens before outputting JSON.
        current_max_tokens = max(cfg.max_tokens, 8192)
        for attempt in range(3):
            response = None
            emit(
                {
                    "type": "llm_start",
                    "attempt": attempt + 1,
                    "max_attempts": 3,
                    "model": cfg.redact(cfg.model),
                    "vendor": cfg.redact(cfg.vendor),
                    "max_tokens": current_max_tokens,
                    "message": (
                        f"正在调用 {cfg.redact(cfg.model)} 生成电路拓扑"
                        f"（第 {attempt + 1}/3 次，预算 {current_max_tokens} tokens）…"
                    ),
                }
            )
            try:
                response = self.active_client.chat(
                    messages,
                    expect_json=True,
                    max_tokens=current_max_tokens,
                    on_event=on_event,
                )
                raw = response.parsed_json
                if not isinstance(raw, dict):
                    raise ArchitectureContractError("Expected a valid JSON object for the topology")
                if current_design is not None:
                    raw = _revision_fields(raw, current_design)
                data = normalize_plan(raw)
                if brief.project_name:
                    data["project_name"] = brief.project_name
                plan = ArchitecturePlan.model_validate(data)
                _normalize_mounting_holes(plan, brief)
                prepare_mcu_plan(plan, brief.wish_text, previous=current_design)
                design = plan.to_design()
                if errors := design.validate_integrity():
                    raise ValueError("; ".join(errors))
                self._record("direct", design, response)
                emit(
                    {
                        "type": "llm_done",
                        "attempt": attempt + 1,
                        "prompt_tokens": response.prompt_tokens,
                        "completion_tokens": response.completion_tokens,
                        "latency_ms": response.latency_ms,
                        "message": f"模型已返回电路方案（{len(design.components)} 个器件，{len(design.nets)} 个网络）",
                    }
                )
                return plan, design
            except ValueError as exc:
                if isinstance(exc, LLMError) and not isinstance(exc, LLMResponseFormatError):
                    raise
                error = (
                    str(exc.errors(include_input=False, include_url=False))
                    if isinstance(exc, ValidationError)
                    else str(exc)
                )
                if attempt == 2:
                    raise ArchitectureContractError(
                        f"ArchitecturePlan invalid after 3 attempts: {error}"
                    ) from None
                escalate = "reasoning" in error.lower() or "valid json object" in error.lower()
                if escalate:
                    current_max_tokens = min(max(current_max_tokens * 2, 16384), 16384)
                    retry_prompt = (
                        f"Validation: {error}. Your previous reply did not finish a valid JSON object "
                        "(likely truncated by token budget). Keep your reasoning under 200 words and "
                        "output ONLY ONE compact, complete valid JSON object immediately."
                    )
                else:
                    if response:
                        messages.append(LLMMessage(role="assistant", content=response.content))
                    retry_prompt = f"Correct the complete JSON object. Validation: {error}"
                emit(
                    {
                        "type": "llm_retry",
                        "attempt": attempt + 1,
                        "next_attempt": attempt + 2,
                        "next_max_tokens": current_max_tokens,
                        "reason": error[:220],
                        "message": (
                            f"第 {attempt + 1} 次输出未完整闭合 JSON，自动提升至 {current_max_tokens} tokens "
                            f"重试（第 {attempt + 2}/3 次）…"
                            if escalate
                            else f"第 {attempt + 1} 次校验未通过，正在自动修正重试（第 {attempt + 2}/3 次）…"
                        ),
                    }
                )
                messages.append(LLMMessage(role="user", content=retry_prompt))
