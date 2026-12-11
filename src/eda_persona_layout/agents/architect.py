import json

from pydantic import ValidationError

from ..core.models import CircuitDesign
from ..llm.provider import LLMError, LLMMessage, LLMResponseFormatError, UnifiedLLMClient
from ..persona.profile import StyleProfile
from .normalization import normalize_plan
from .schemas import ArchitecturePlan, DesignBrief
from .topologies import breathing_light, controller


class ArchitectureContractError(LLMResponseFormatError):
    """The architect exhausted its two schema corrections."""


class ArchitectAgent:
    def __init__(self, client: UnifiedLLMClient):
        self.client = client

    def plan_from_wish(
        self, brief: DesignBrief, style: StyleProfile
    ) -> tuple[ArchitecturePlan, CircuitDesign]:
        if self.client.config.api_style == "mock":
            wish = brief.wish_text.lower()
            if any(term in wish for term in ("555", "呼吸灯", "充电")):
                plan = breathing_light(brief.project_name)
            elif any(term in wish for term in ("stm32", "esp32", "最小系统")) and not any(
                term in wish for term in ("buck", "dc-dc")
            ):
                plan = controller(brief.project_name, esp="esp32" in wish)
            else:
                plan = controller(brief.project_name, buck=True)
            return plan, plan.to_design()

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
        for attempt in range(3):
            response = None
            try:
                response = self.client.chat(messages, expect_json=True)
                data = normalize_plan(response.parsed_json)
                if brief.project_name:
                    data["project_name"] = brief.project_name
                plan = ArchitecturePlan.model_validate(data)
                design = plan.to_design()
                if errors := design.validate_integrity():
                    raise ValueError("; ".join(errors))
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
                if response:
                    messages.append(LLMMessage(role="assistant", content=response.content))
                messages.append(
                    LLMMessage(
                        role="user",
                        content=f"Correct the complete JSON object. Validation: {error}",
                    )
                )
