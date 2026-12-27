"""Execute the standard scenarios against the production design and project APIs."""

from pathlib import Path

from ..agents.schemas import DesignBrief
from ..agents.topologies import controller
from ..core.models import BoardOutline, CircuitDesign, ComponentSpec, Point2D, origin
from ..critic.critic import DesignCritic
from ..eda.eprj3 import Eprj3IO
from ..persona.profile import get_builtin_profile
from ..persona.schematic_restyler import (
    SchematicRestyler,
    verify_netlist_equivalence,
    verify_pin_connections,
)
from ..placement.constraints import EnclosureProfile
from ..placement.enclosure_handoff import (
    EnclosureSpec,
    build_enclosure_spec,
    export_openscad_shell,
    write_enclosure_spec,
)
from ..placement.metrics import compare_layouts, evaluate_layout
from ..placement.solver import PhysicsEnclosurePlacer, generate_baseline_layout


def _project(design, out):
    project = Eprj3IO.write(design, out)
    return project / (project.name + ".eprj3")


def _workflow(result, record):
    record.exit_code = result.exit_code
    record.artifacts.update(result.artifacts)
    if not result.ok:
        raise ValueError(str(result.critic_report.findings_by_designator))


def wish(case, out, workflow, record):
    result = workflow.run_wish(DesignBrief(**case.input, project_name="555-Breathing-Light"), out)
    record.metrics.update(
        generation=result.provider_info.get("generation", {}),
        local_generation=result.provider_info.get("local_generation"),
        stages=[
            {"agent": t.agent, "status": t.status, "summary": t.summary} for t in result.traces
        ],
        functional_review=result.delivery.get("functional_review"),
        disk_functions=result.delivery.get("disk_functions"),
        copper_verified=result.delivery.get("copper_verified"),
        unrouted_pairs=result.delivery.get("unrouted_pairs"),
    )
    _workflow(result, record)
    record.metrics.update(
        delivery_mode=result.delivery.get("mode"),
        warnings=result.warnings,
        lcsc_resolution=result.delivery.get("lcsc_resolution", {}),
    )
    design = Eprj3IO.read(Path(result.artifacts["eprj3"]).parent)
    report = DesignCritic.audit(design)
    spec = result.enclosure_spec
    usb = {
        c.designator
        for c in design.components
        if c.role == "connector"
        and (
            any(t in (c.name + c.package).lower() for t in ("usb-c", "type-c", "type c", "typec"))
            or {"CC1", "CC2"} <= {pin.name.upper() for pin in c.pins}
        )
    }
    grounds = {r.net_name for r in design.power_rails if r.is_ground}
    battery_ports = [
        c
        for c in design.components
        if c.designator not in usb
        and (c.role == "connector" or "battery" in c.name.lower() or "电池" in c.name)
    ]
    battery_nets = {p.net for c in battery_ports for p in c.pins if p.net and p.net not in grounds}

    def charges_battery(part):
        if part.role not in {"power", "ic"}:
            return False
        name = (part.name + part.value).lower()
        charger = any(t in name for t in ("4056", "charg", "充电", "mcp738"))
        return any(
            p.net in battery_nets and (charger or "BAT" in p.name.upper()) for p in part.pins
        )

    leds = {c.designator for c in design.components if c.role == "led"}
    required = {
        "sch_preview",
        "pcb_preview",
        "enclosure_preview",
        "enclosure_spec",
        "enclosure_shell",
        "eprj3",
    }
    record.metrics.update(
        overlaps=len(design.find_pcb_overlaps()),
        title_intrusions=len(report.title_block_intrusions),
        usb_at_edge=bool(usb)
        and usb <= {s.designator for s in spec.side_cutouts}
        and report.layout_metrics.edge_interface_compliance_rate == 1,
        led_windows=bool(leds) and leds <= {w.designator for w in spec.top_windows},
        timer_555=any("555" in c.name + c.value for c in design.components),
        charging=any(charges_battery(c) for c in design.components),
        delivery_complete=required <= result.artifacts.keys() and report.passed,
    )


def panel_review(case, out, workflow, record):
    """Replay the production panel workflow. run_case validates all saved streams."""
    from ..boardfit.cases import example
    from ..boardfit.verification import format_edition
    from ..boardfit.workflow import Studio

    key = case.input["example"]
    if key not in {"A", "C"}:
        raise ValueError("Unknown panel review example")
    studio = Studio(out)
    with format_edition(None):
        result = example(studio, key)
    run, evidence = result["run"], result["evidence"]
    candidate = run["candidates"][run["recommended"]]
    folder = Path(candidate["project"])
    before = Eprj3IO.read(run["baseline"]["project"])
    actual = Eprj3IO.read(folder)
    record.artifacts.update(
        evidence=str(studio.root / run["id"] / "case.json"),
        eprj3=str(folder / (folder.name + ".eprj3")),
    )
    record.metrics.update(
        overlaps=len(actual.find_pcb_overlaps()),
        unrouted_pairs=candidate["checks"]["unrouted_pairs"],
        equivalent=verify_netlist_equivalence(before, actual, {}).is_equivalent,
        title_intrusions=len(DesignCritic.audit(actual).title_block_intrusions),
        pin_errors=len(verify_pin_connections(actual)),
    )
    if key == "A":
        windows = evidence["windows"]
        record.metrics.update(windows=len(windows), max_offset_mm=max(windows.values()))
    else:
        record.metrics.update(
            intercepted=all(ref in evidence["intercepted"] for ref in ("S1", "D2")),
            accepted=evidence["accepted_hash"] == candidate["hash"] != run["baseline"]["hash"],
            restored=evidence["restored_hash"] == run["baseline"]["hash"],
        )


def placement(case, out, workflow, record):
    design = CircuitDesign.model_validate_json(case.asset("design").read_bytes())
    enclosure = EnclosureProfile.model_validate_json(case.asset("enclosure").read_bytes())
    fit = PhysicsEnclosurePlacer.solve(design, enclosure=enclosure)
    if not fit.feasible:
        raise ValueError(str(fit.infeasibility_reasons))
    project = _project(fit.design, out)
    actual = Eprj3IO.read(project.parent)
    metrics = evaluate_layout(actual, fit.constraints)
    baseline = evaluate_layout(generate_baseline_layout(design), fit.constraints)
    comparison = compare_layouts(baseline, metrics)
    spec = build_enclosure_spec(actual, fit.constraints)
    spec_path = write_enclosure_spec(spec, out / "enclosure_spec.json")
    scad = export_openscad_shell(spec, out / "enclosure_shell.scad")
    comparison_path = out / "layout_comparison.json"
    comparison_path.write_text(comparison.model_dump_json(indent=2), encoding="utf-8")
    record.artifacts.update(
        eprj3=str(project),
        enclosure_spec=str(spec_path),
        enclosure_shell=str(scad),
        comparison=str(comparison_path),
    )
    record.metrics.update(
        components=len(actual.components),
        board_mm=list(spec.board_size_mm),
        reduction_pct=comparison.ratline_reduction_pct,
        violations=len(metrics.violations),
        edge_rate=metrics.edge_interface_compliance_rate,
        decoupling_rate=metrics.decoupling_compliance_rate,
        cluster_rate=metrics.cluster_compliance_rate,
        io_edges=len(metrics.used_io_edges),
        handoff_valid=EnclosureSpec.model_validate_json(spec_path.read_bytes()) == spec
        and "module lid()" in scad.read_text(encoding="utf-8"),
    )


def small_enclosure(case, out, workflow, record):
    width, depth, height = case.input["part_size_mm"]
    tiny_w, tiny_h = case.input["tiny_mm"]
    design = CircuitDesign(
        project_name="Passive-Array",
        board=BoardOutline(width_mm=tiny_w, height_mm=tiny_h),
        nets=[],
        components=[
            ComponentSpec(
                designator=f"R{i + 1}",
                name="Chip resistor",
                role="passive",
                package="SMD",
                width_mm=width,
                footprint_depth_mm=depth,
                height_mm=height,
                pcb_pos=origin(),
                sch_pos=origin(),
            )
            for i in range(case.input["part_count"])
        ],
    )
    enclosure = EnclosureProfile(fixed_cavity=True)
    source = _project(design, out / "input")
    blocked = workflow.run_upgrade(source.parent, out / "blocked", enclosure=enclosure)
    record.artifacts["conflict_report"] = blocked.artifacts["critic_report"]
    fit = blocked.placement_result
    recommendation = fit.recommended_min_board_mm if fit else None
    design.board.width_mm, design.board.height_mm = case.input["compact_mm"]
    single = PhysicsEnclosurePlacer.solve(design, enclosure=enclosure)
    dual = PhysicsEnclosurePlacer.solve(design, enclosure=enclosure, allow_dual_side_fallback=True)
    if not dual.feasible:
        raise ValueError(str(dual.infeasibility_reasons))
    project = _project(dual.design, out / "packed")
    actual = Eprj3IO.read(project.parent)
    bottom = [c for c in actual.components if c.layer == "bottom"]
    record.artifacts["eprj3"] = str(project)
    record.metrics.update(
        blocked_exit_code=blocked.exit_code,
        blocked_without_project=not any(blocked.output_dir.rglob("*.eprj3")),
        recommended_min_board_mm=recommendation,
        recommended_expansion=bool(
            recommendation and (recommendation[0] > tiny_w or recommendation[1] > tiny_h)
        ),
        single_side_infeasible=not single.feasible,
        both_layers={c.layer for c in actual.components} == {"top", "bottom"},
        low_passives_flipped=bool(bottom)
        and all(c.role == "passive" and c.height_mm <= 1.2 for c in bottom),
        overlaps=len(actual.find_pcb_overlaps()),
        violations=len(evaluate_layout(actual, dual.constraints).violations),
    )


def self_heal(case, out, workflow, record):
    design = controller("STM32-Faults").to_design()
    cap = design.get_component(case.input["electrolytic"])
    cap.name, cap.package, cap.polarity = "Electrolytic capacitor", "SMD-CAN-4", "pin1_anode"
    cap.width_mm, cap.footprint_depth_mm, cap.height_mm = 4.3, 4.3, 5.5
    design = SchematicRestyler.apply(design, get_builtin_profile("modular_netlabel")).design
    fit = PhysicsEnclosurePlacer.solve(design)
    if not fit.feasible:
        raise ValueError(str(fit.infeasibility_reasons))
    design = fit.design
    cap = design.get_component(cap.designator)
    a, b = cap.pins
    a.net, b.net = b.net, a.net
    swap = {a.number: b.number, b.number: a.number}
    pullup = case.input["pullup"]
    design.components = [c for c in design.components if c.designator != pullup]
    for net in design.nets:
        net.nodes = [
            (r, swap[p] if r == cap.designator else p) for r, p in net.nodes if r != pullup
        ]
    bypass = design.get_component(case.input["decoupling"])
    bypass.pcb_pos = Point2D(x=58, y=35)
    usb = design.get_component(case.input["usb"])
    usb.pcb_pos = Point2D(x=design.board.width_mm - usb.pcb_pos.x, y=usb.pcb_pos.y)
    usb.pcb_rotation += 180
    faulty = _project(design, out / "faulty")
    record.artifacts["faulty"] = str(faulty)
    fixed = workflow.run_upgrade(faulty.parent, out / "repaired")
    _workflow(fixed, record)
    initial = next(
        t.details["findings"] for t in fixed.traces if t.summary == "Input project audit"
    )

    def detected(ref, code, severity=None):
        return any(
            f["code"] == code and (not severity or f["severity"] == severity)
            for f in initial.get(ref, [])
        )

    signals = {
        k
        for k, findings in initial.items()
        if any(
            f["code"] == "E3_I2C_MISSING_PULLUP"
            and f["severity"] == "P1"
            and "SDA" in f["net_names"]
            for f in findings
        )
    }
    audit = DesignCritic.audit(Eprj3IO.read(Path(fixed.artifacts["eprj3"]).parent))
    record.exit_code = audit.exit_code
    record.metrics.update(
        initial_findings=initial,
        all_faults_detected=bool(signals)
        and detected(cap.designator, "E6_REVERSE_POLARITY", "P0")
        and detected(bypass.designator, "decoupling_distance")
        and detected(usb.designator, "edge_interface"),
        repair_rounds=fixed.repair_rounds,
        violations=sum(audit.summary_by_severity.values()),
    )


SCENARIOS = {f.__name__: f for f in (wish, panel_review, placement, small_enclosure, self_heal)}
