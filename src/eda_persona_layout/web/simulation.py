"""Version and review gates for simulation. No client-supplied values on apply."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import Field

from ..core.change_plan import value_change_plan, verify_revision
from ..core.revision_inputs import SNAPSHOT, TRACE, read_revision_files
from ..core.revision_meta import META_FILE, RevisionContext, StrictModel, build_revision_meta
from ..eda.eprj3 import Eprj3IO, publish_files
from ..eda.svg_preview import render_pcb_svg, render_schematic_svg
from ..simulation.extract import extract_subcircuit
from ..simulation.optimizer import SimulationRequest, choices
from ..simulation.workflow import CURVES, curve_bytes, run_simulation, saved_result
from .review import ReviewError, next_revision
from .workspace import migrate_copy_metadata


class ApplyRequest(StrictModel):
    rev: int = Field(ge=1)
    job_id: str
    candidate_index: int = Field(ge=0)
    confirmed: bool


def _publish_value(review, base, plan):
    """Publish a value-only copy with the same locks and v0.18 evidence as a v0.19 edit."""
    source = read_revision_files(review.root, base.rev)
    if not source.project or source.input_hash != plan.base_hash:
        raise ReviewError("stale_base", "工程已变化，无法应用调参。", 409)
    rule = plan.rules[0]
    ref, value = rule.target, rule.params["new"]
    design = base.design.model_copy(deep=True)
    design.get_component(ref).value = value
    revision = next_revision(review.root, review.index.latest_revision)
    context = RevisionContext(
        run_id=review.root.name, rev=revision, parent_rev=base.rev, generation_mode="revise"
    )
    folder = review.folder(base.rev)
    files = {
        Path(name): (folder / name).read_bytes()
        for name in source.hashes
        if not (folder / name).is_relative_to(source.project)
    }
    # Do not re-layout, re-route or ask an architect to reinterpret an approved value.
    exported = Eprj3IO.read(source.project)
    target = exported.get_component(ref)
    if not target or target.value != rule.params["old"]:
        raise ReviewError("value_mismatch", "工程与原版快照中的标称值不一致。")
    target.value = value
    with TemporaryDirectory() as temp:
        stage = Path(temp)
        project = Eprj3IO.write(exported, stage)
        if Eprj3IO.read(project).get_component(ref).value != value:
            raise ReviewError("value_mismatch", "新工程读回标称值不符。")
        render_schematic_svg(design, stage / "sch_preview.svg")
        render_pcb_svg(design, stage / "pcb_preview.svg")
        files.update(
            {p.relative_to(stage): p.read_bytes() for p in stage.rglob("*") if p.is_file()}
        )
    files[Path(SNAPSHOT)] = design.model_dump_json().encode()
    trace = json.loads(files[Path(TRACE)])
    trace["mode"] = "revise"
    trace.setdefault("warnings", []).append(
        "仿真调参仅更新标称值，布局、布线和原版检查记录沿用，物料匹配与 DRC 待复核。"
    )
    if trace["delivery"].get("mode") == "native":
        trace["delivery"]["mode"] = "value_only"
    files[Path(TRACE)] = json.dumps(trace, ensure_ascii=False).encode()
    migrate_copy_metadata(files)
    meta = build_revision_meta(context, files)
    files[Path(META_FILE)] = meta.model_dump_json().encode()
    publish_files(review.folder(revision), files)
    after = read_revision_files(review.root, revision).load()
    report = verify_revision(plan, base, after)
    review.publish_candidate(plan, report)
    return revision, report


def apply_simulation(review, body):
    request = ApplyRequest.model_validate(body)
    review.get(request.rev)
    if not request.confirmed:
        return {"cancelled": True, "rev": request.rev}
    job = saved_result(review.folder(request.rev), request.job_id)
    base = review.base({"base_rev": request.rev, "base_hash": job["input_hash"]})
    if (
        job["status"] != "ok"
        or job["rev"] != base.rev
        or request.candidate_index >= len(job["candidates"])
    ):
        raise ReviewError("invalid_candidate", "请选择本版已完成仿真的候选。")
    req = SimulationRequest.model_validate(job["request"])
    spec = extract_subcircuit(base.design, **req.selection())
    for name in CURVES:
        curve_bytes(review.folder(base.rev), job, name)
    row = job["candidates"][request.candidate_index]
    valid = next(
        (
            choice
            for choice in choices(spec, req)
            if not choice["reason"]
            and all(row[k] == choice[k] for k in ("r_ohm", "c_f", "changes"))
        ),
        None,
    )
    if not valid or len(valid["changes"]) != 1:
        raise ReviewError("invalid_candidate", "仅可应用一个已试算且未锁定的标称值。")
    ref, value = next(iter(valid["changes"].items()))
    companion = spec.c_ref if ref == spec.r_ref else spec.r_ref
    plan = value_change_plan(base, ref, value, companion=companion)
    rev, report = _publish_value(review, base, plan)
    result = None
    if report.can_accept:
        verify = req.model_copy(update={"candidates": [], "capacitor_candidates": []})
        result = run_simulation(review.folder(rev), verify, rev=rev)
    return {"rev": rev, "base_rev": base.rev, "simulation": result}
