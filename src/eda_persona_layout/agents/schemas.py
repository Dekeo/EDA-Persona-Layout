from pathlib import Path
from typing import Any, Literal

from pydantic import ConfigDict, Field, model_validator

from ..core.change_plan import ChangePlan, PlanCheckReport
from ..core.models import CircuitDesign, Model
from ..core.passives import passive_issues
from ..core.pin_identity import check_model_pins
from ..critic.critic import CriticReport
from ..persona.profile import StyleProfile
from ..placement.constraints import EnclosureProfile
from ..placement.enclosure_handoff import EnclosureSpec
from ..placement.solver import PlacementResult

WORKFLOW_STAGES = ("Architect", "Schematic", "Placement", "Critic")


class DesignBrief(Model):
    model_config = ConfigDict(extra="forbid")

    change_plan: ChangePlan | None = None
    wish_text: str = Field(min_length=1)
    project_name: str | None = None
    style_preset: str = "modular_netlabel"
    enclosure: EnclosureProfile | None = None
    include_enclosure: bool = True
    allow_dual_side_fallback: bool = False
    max_repair_rounds: int = Field(default=3, ge=0)


class ArchitecturePlan(CircuitDesign):
    """The architect exchanges the complete domain schema, including pin-level connectivity."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def validate_model_parts(cls, value):
        if isinstance(value, dict) and isinstance(value.get("components"), list):
            check_model_pins(value["components"])
            if errors := [msg for _, msg in passive_issues(value["components"])]:
                raise ValueError(" / ".join(errors))
        return value

    def to_design(self) -> CircuitDesign:
        data = self.model_dump()
        check_model_pins(data["components"])
        if errors := [msg for _, msg in passive_issues(data["components"])]:
            raise ValueError(" / ".join(errors))
        return CircuitDesign.model_validate(data)


class AgentStepTrace(Model):
    step_index: int
    agent: str
    status: Literal[
        "ok", "repaired", "warning", "failed", "proposed", "improved", "stalled", "regressed"
    ]
    duration_ms: float
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class WorkflowResult(Model):
    active_skills: list[dict] = Field(default_factory=list)
    plan_check: PlanCheckReport | None = None
    ok: bool
    exit_code: int
    mode: Literal["wish", "upgrade", "revise"]
    design: CircuitDesign | None = None
    style_profile: StyleProfile
    critic_report: CriticReport
    placement_result: PlacementResult | None = None
    enclosure_spec: EnclosureSpec | None = None
    output_dir: Path | None = None
    artifacts: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    delivery: dict[str, Any] = Field(default_factory=dict)
    project_files: list[Path] = Field(default_factory=list, exclude=True, repr=False)
    repair_rounds: int = 0
    traces: list[AgentStepTrace] = Field(default_factory=list)
    provider_info: dict[str, Any] = Field(default_factory=dict)
