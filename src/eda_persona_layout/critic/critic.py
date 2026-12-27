from collections import defaultdict
from typing import Any, Literal

from pydantic import Field

from ..core.models import BBox, CircuitDesign, Model
from ..core.units import A4_SCH_HEIGHT_UNITS, A4_TITLE_BLOCK_FORBIDDEN, sch_unit_to_mm
from ..eda.eprj3 import schematic_library_geometry
from ..extensions.skills import collect_active_skill_context
from ..llm.provider import LLMMessage, UnifiedLLMClient
from ..persona.profile import StyleProfile
from ..placement.constraints import PlacementConstraintSet
from ..placement.extractor import ConstraintExtractor
from ..placement.metrics import LayoutMetricsReport, evaluate_layout
from ..placement.solver import PhysicsEnclosurePlacer
from .breathing import function_findings, review_breathing
from .electrical_audit import Connectivity, ElectricalFinding, run_electrical_audit


class RepairAction(Model):
    action_type: Literal[
        "swap_polarity_pins",
        "add_i2c_pullup",
        "re_solve_placement",
        "restyle_schematic",
        "fix_series_short",
    ]
    target_designators: list[str]
    params: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


def _counts():
    return dict.fromkeys(("P0", "P1", "P2", "P3"), 0)


class CriticReport(Model):
    exit_code: Literal[0, 1, 2, 3]
    passed: bool
    summary_by_severity: dict[str, int] = Field(default_factory=_counts)
    findings_by_designator: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    electrical_findings: list[ElectricalFinding] = Field(default_factory=list)
    layout_metrics: LayoutMetricsReport | None = None
    title_block_intrusions: list[str] = Field(default_factory=list)
    repair_actions: list[RepairAction] = Field(default_factory=list)
    llm_review_notes: list[str] = Field(default_factory=list)

    @classmethod
    def failure(cls, code, message):
        label = {1: "VIOLATION", 2: "CONTRACT_CONFLICT", 3: "ENV_ERROR"}[code]
        return cls(
            exit_code=code,
            passed=False,
            findings_by_designator={
                "project": [{"code": label, "severity": "P1", "message": message}]
            },
            summary_by_severity={**_counts(), "P1": 1},
        )


def _intrusions(design):
    l, t, r, b = A4_TITLE_BLOCK_FORBIDDEN
    left, bottom, right, top = map(
        sch_unit_to_mm, (l, A4_SCH_HEIGHT_UNITS - b, r, A4_SCH_HEIGHT_UNITS - t)
    )

    def intersects(x1, y1, x2, y2):
        return x1 <= right and x2 >= left and y1 <= top and y2 >= bottom

    geometry, extents = schematic_library_geometry(design)
    abstract = design.metadata.get("sch_pin_layout", {})
    hits = []
    for c in design.components:
        w, h = extents.get(c.designator, (0, 0))
        pins = geometry.get(c.designator, abstract.get(c.designator, {}))
        if c.designator in abstract and c.designator not in extents:
            # Same fallback body used by the schematic symbol writer, in 10 mil units.
            w, h = (
                sch_unit_to_mm(20),
                max(
                    [sch_unit_to_mm(15)]
                    + [abs(pin[1]) + sch_unit_to_mm(5) for pin in pins.values()]
                ),
            )
        w = max([w] + [abs(pin[0]) for pin in pins.values()])
        h = max([h] + [abs(pin[1]) for pin in pins.values()])
        if c.sch_rotation in (90, 270):
            w, h = h, w
        x, y = c.sch_pos.x, c.sch_pos.y
        if intersects(x - w, y - h, x + w, y + h):
            hits.append(c.designator)
    for name, raw in design.metadata.get("module_boxes", {}).items():
        box = BBox.model_validate(raw)
        if intersects(box.min_x, box.min_y, box.max_x, box.max_y):
            hits.append(name)
    for label in design.net_labels:
        if intersects(label.pos.x, label.pos.y, label.pos.x, label.pos.y):
            hits.append(label.net_name)
    for wire in design.wires:
        # Clip the segment's parameter interval to both axes, including boundary contact.
        lo, hi = 0.0, 1.0
        for start, end, a, b in (
            (wire.start.x, wire.end.x, left, right),
            (wire.start.y, wire.end.y, bottom, top),
        ):
            if start == end:
                if not a <= start <= b:
                    hi = -1
                    break
            else:
                first, last = sorted(((a - start) / (end - start), (b - start) / (end - start)))
                lo, hi = max(lo, first), min(hi, last)
        if lo <= hi:
            hits.append(wire.net_name)
    return sorted(set(hits))


class DesignCritic:
    @staticmethod
    def check_breathing(design: CircuitDesign) -> tuple[CriticReport, dict]:
        """Check essential connections before layout can mask an electrical failure."""
        design.require_integrity()
        evidence = review_breathing(design)
        findings = [*run_electrical_audit(design), *function_findings(evidence)]
        report = CriticReport(exit_code=0, passed=True, electrical_findings=findings)
        for item in findings:
            report.summary_by_severity[item.severity] += 1
            for ref in item.designators or ["project"]:
                report.findings_by_designator.setdefault(ref, []).append(item.model_dump())
            if item.severity in {"P0", "P1"}:
                report.exit_code = 1
                report.passed = False
        return report, evidence

    @staticmethod
    def audit(
        design: CircuitDesign,
        constraints: PlacementConstraintSet | None = None,
        profile: StyleProfile | None = None,
        reviewer_client: UnifiedLLMClient | None = None,
        *,
        skill_context: str | None = None,
        require_breathing: bool = False,
    ) -> CriticReport:
        if issues := design.terminal_issues():
            # No downstream connectivity consumer may coalesce invalid keys.
            grouped = defaultdict(list)
            for ref, message in issues:
                grouped[ref].append({"code": "INTEGRITY", "severity": "P1", "message": message})
            return CriticReport(
                exit_code=1,
                passed=False,
                findings_by_designator=dict(grouped),
                summary_by_severity={**_counts(), "P1": len(issues)},
            )
        rules = constraints or ConstraintExtractor.extract(design)
        layout = evaluate_layout(design, rules)
        findings = run_electrical_audit(design)
        if require_breathing:
            findings.extend(function_findings(review_breathing(design)))
        circuit = Connectivity(design)
        intrusions = _intrusions(design)
        report = CriticReport(
            exit_code=0,
            passed=True,
            electrical_findings=findings,
            layout_metrics=layout,
            title_block_intrusions=intrusions,
        )
        grouped = defaultdict(list)

        def record(item, refs):
            report.summary_by_severity[item["severity"]] += 1
            for ref in sorted(set(refs)) or ["project"]:
                grouped[ref].append(item)

        def repair(kind, refs, reason, **params):
            report.repair_actions.append(
                RepairAction(
                    action_type=kind, target_designators=refs, params=params, reason=reason
                )
            )

        for f in findings:
            record(f.model_dump(), f.designators)
            if f.auto_fixable:
                if f.code == "E6_REVERSE_POLARITY":
                    repair("swap_polarity_pins", f.designators, f.code)
                elif f.code == "E3_I2C_MISSING_PULLUP":
                    net = f.net_names[0]
                    if rail := circuit.pullup_rail(net):
                        repair("add_i2c_pullup", f.designators, f.code, net=net, rail=rail)
        source = getattr(design, "_eprj3_source", None)
        for msg in dict.fromkeys(design.validate_integrity() + (source.errors if source else [])):
            if any(f.code == "E10_INVALID_VALUE" and msg == f.message for f in findings):
                continue
            if any(
                msg.startswith(f"Series passive {f.designators[0]} short:")
                for f in findings
                if f.code == "E2_SERIES_SHORT"
            ):
                continue
            part, marker, _ = msg.partition(".pins[")
            record(
                {"code": "INTEGRITY", "severity": "P1", "message": msg}, [part] if marker else []
            )
        for v in layout.violations:
            record(v.model_dump(), v.designators)
        if layout.violations:
            repair(
                "re_solve_placement",
                sorted({r for v in layout.violations for r in v.designators}),
                "Physical constraints violated",
            )
        for hit in intrusions:
            record(
                {
                    "code": "A4_TITLE_BLOCK",
                    "severity": "P3",
                    "message": f"Title block intersects {hit}",
                },
                [hit],
            )
        if intrusions:
            repair("restyle_schematic", intrusions, "Clear the A4 title block")
        if (
            report.summary_by_severity["P0"]
            or report.summary_by_severity["P1"]
            or layout.violations
            or intrusions
        ):
            report.exit_code = 1
            report.passed = False
        if any(v.code == "unknown_designator" for v in layout.violations):
            report.exit_code = 2
        if layout.violations and rules.enclosure.fixed_cavity and not design.validate_integrity():
            fit = PhysicsEnclosurePlacer.solve(design, rules)
            if not fit.feasible:
                report.exit_code = 2
                record(
                    {
                        "code": "CONTRACT_CONFLICT",
                        "severity": "P1",
                        "message": "; ".join(fit.infeasibility_reasons),
                        "recommended_min_board_mm": fit.recommended_min_board_mm,
                    },
                    [],
                )
        report.findings_by_designator = dict(grouped)
        if reviewer_client:
            try:
                if skill_context is None:
                    _, skill_context = collect_active_skill_context("critic")
                note = reviewer_client.chat(
                    [
                        LLMMessage(
                            role="system",
                            content="Review the hardware audit. Keep the deterministic verdict unchanged."
                            + skill_context,
                        ),
                        LLMMessage(
                            role="user",
                            content="Summarize the following hardware audit in one actionable paragraph.\n"
                            + report.model_dump_json(
                                include={"findings_by_designator", "exit_code"}
                            ),
                        ),
                    ]
                )
                report.llm_review_notes.append(note.content)
            except Exception:  # noqa: BLE001 - optional review cannot change a deterministic verdict
                report.llm_review_notes.append("Optional reviewer unavailable")
        return report
