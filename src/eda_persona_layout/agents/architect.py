import json
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from ..core.models import CircuitDesign
from ..llm.provider import (
    LLMError,
    LLMMessage,
    LLMResponseFormatError,
    LLMTransientError,
    UnifiedLLMClient,
)
from ..persona.profile import StyleProfile
from .normalization import normalize_plan
from .schemas import ArchitecturePlan, DesignBrief
from .topologies import breathing_light, controller


class ArchitectureContractError(LLMResponseFormatError):
    """The architect exhausted its two schema corrections."""


class ArchitectAgent:
    def __init__(
        self, client: UnifiedLLMClient, fallback_clients: list[UnifiedLLMClient] | None = None
    ):
        self.client = client
        self.active_client = client
        self.fallback_clients = fallback_clients or []

    def plan_from_wish(
        self,
        brief: DesignBrief,
        style: StyleProfile,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[ArchitecturePlan, CircuitDesign]:
        clients = iter([self.client, *self.fallback_clients])
        self.active_client = next(clients)
        while True:
            try:
                return self._plan(brief, style, on_event)
            except (ArchitectureContractError, LLMTransientError, ConnectionError, TimeoutError):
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

    def _plan(self, brief, style, on_event):
        cfg = self.active_client.config

        def emit(payload: dict[str, Any]):
            if on_event is not None:
                on_event({"agent": "Architect", **payload})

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
            if any(term in wish for term in ("555", "呼吸灯", "充电")):
                plan = breathing_light(brief.project_name)
            elif any(term in wish for term in ("stm32", "esp32", "最小系统")) and not any(
                term in wish for term in ("buck", "dc-dc")
            ):
                plan = controller(brief.project_name, esp="esp32" in wish)
            else:
                plan = controller(brief.project_name, buck=True)
            design = plan.to_design()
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
        messages = [
            LLMMessage(
                role="system",
                content=(
                    "Return one circuit topology JSON object without commentary or reasoning. Example of a valid plan: "
                    + json.dumps(example, separators=(",", ":"))
                    + ". For the requested circuit omit coordinates, wires, labels, and nets "
                    "(derived from pins). Include project_name and board width_mm/height_mm. "
                    "Use real pin numbers and name every connected net. "
                    "Group parts by module. Roles: mcu, ic, power, passive, decoupling, crystal, "
                    "connector, protection, led, button, sensor, analog, mounting_hole, other. "
                    "Specify voltage/source for rails, capacitor polarity and voltage ratings, "
                    "user-facing LEDs, connector edge preferences and unusual dimensions in mm."
                ),
            ),
            LLMMessage(
                role="user",
                content=json.dumps(
                    {
                        "wish": brief.wish_text,
                        "project_name": brief.project_name,
                        "preferred_passive_package": style.preferred_passive_package,
                        "enclosure": brief.enclosure.model_dump(exclude_defaults=True)
                        if brief.enclosure
                        else None,
                    },
                    ensure_ascii=False,
                ),
            ),
        ]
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
                data = normalize_plan(response.parsed_json)
                if brief.project_name:
                    data["project_name"] = brief.project_name
                plan = ArchitecturePlan.model_validate(data)
                design = plan.to_design()
                if errors := design.validate_integrity():
                    raise ValueError("; ".join(errors))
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
                if "reasoning" in error.lower():
                    current_max_tokens = min(max(current_max_tokens * 2, 16384), 16384)
                    retry_prompt = (
                        "Your previous reply spent all output tokens on reasoning and returned no JSON. "
                        "Keep your reasoning under 200 words and output ONLY the compact JSON object immediately."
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
                            f"第 {attempt + 1} 次输出需修正，自动提升至 {current_max_tokens} tokens "
                            f"重试（第 {attempt + 2}/3 次）…"
                            if "reasoning" in error.lower()
                            else f"第 {attempt + 1} 次校验未通过，正在自动修正重试（第 {attempt + 2}/3 次）…"
                        ),
                    }
                )
                messages.append(LLMMessage(role="user", content=retry_prompt))
