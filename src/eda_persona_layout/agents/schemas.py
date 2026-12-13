from pathlib import Path
from typing import Any, Literal

from pydantic import ConfigDict, Field

from ..core.change_plan import ChangePlan, PlanCheckReport
from ..core.models import CircuitDesign, Model
from ..critic.critic import CriticReport
from ..persona.profile import StyleProfile
from ..placement.constraints import EnclosureProfile
from ..placement.enclosure_handoff import EnclosureSpec
from ..placement.solver import PlacementResult


class DesignBrief(Model):
    change_plan: ChangePlan | None = None
    wish_text: str = Field(min_length=1)
    project_name: str | None = None
    style_preset: str = "modular_netlabel"
    personal_style: StyleProfile | None = None
    reference_projects: list[Path] = Field(default_factory=list)
    enclosure: EnclosureProfile | None = None
    include_enclosure: bool = True
    allow_dual_side_fallback: bool = False
    max_repair_rounds: int = Field(default=3, ge=0)


class ArchitecturePlan(CircuitDesign):
    """The architect exchanges the complete domain schema, including pin-level connectivity."""

    model_config = ConfigDict(extra="forbid")

    def to_design(self) -> CircuitDesign:
        return CircuitDesign.model_validate(self.model_dump())


class AgentStepTrace(Model):
    step_index: int
    agent: str
    status: Literal["ok", "repaired", "warning", "failed"]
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
    provider_info: dict[str, str | dict[str, str]] = Field(default_factory=dict)
