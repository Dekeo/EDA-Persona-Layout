import json

from pydantic import ValidationError

from ..core.models import CircuitDesign
from ..llm.provider import LLMError, LLMMessage, LLMResponseFormatError, UnifiedLLMClient
from ..persona.profile import StyleProfile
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

        messages = [
            LLMMessage(
                role="system",
                content="Design a circuit using real pin assignments, rail sources, "
                "ratings and mechanical dimensions in mm. Match pin nets to net nodes. Return only a JSON "
                "object satisfying this ArchitecturePlan JSON Schema:\n"
                + json.dumps(ArchitecturePlan.model_json_schema(), ensure_ascii=False),
            ),
            LLMMessage(
                role="user",
                content=json.dumps(
                    {
                        "brief": brief.model_dump(mode="json", exclude={"reference_projects"}),
                        "style": style.model_dump(),
                    },
                    ensure_ascii=False,
                ),
            ),
        ]
        for attempt in range(3):
            response = None
            try:
                response = self.client.chat(messages, expect_json=True)
                plan = ArchitecturePlan.model_validate(response.parsed_json)
                if brief.project_name:
                    plan.project_name = brief.project_name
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
