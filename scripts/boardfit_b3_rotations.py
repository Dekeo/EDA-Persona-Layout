"""Create and reopen routed, cardinally oriented copies of the B3 synthetic single board."""

import argparse
import os
from pathlib import Path

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.b3_examples import B3_TEXT, DEMO, _confirmed_fixture
from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.placement.enclosure_handoff import build_enclosure_spec
from eda_persona_layout.placement.extractor import ConstraintExtractor


def original(turns, folder):
    design = template("single")
    j1 = design.get_component("J1")
    j1.value = DEMO["original"].model
    if not turns:
        # The independent 25.00 mm example also goes through real copper and disk I/O.
        j1.pcb_pos.y = 25
    edges = ("left", "bottom", "right", "top")
    profile = design.metadata["enclosure_profile"]
    profile.update(primary_io_edge=edges[turns], secondary_io_edge=edges[(turns + 2) % 4])
    for _ in range(turns):
        w, h = design.board.width_mm, design.board.height_mm
        design.board.width_mm, design.board.height_mm = h, w
        for item in design.components:
            xy = item.pcb_pos
            xy.x, xy.y = h - xy.y, xy.x
            item.pcb_rotation = (item.pcb_rotation + 90) % 360
    spec = build_enclosure_spec(design, ConstraintExtractor.extract(design))
    if route_offline_design(design).unrouted_pairs:
        raise ValueError("旋转后的合成原板未布通")
    project = Eprj3IO.write(design, folder, create_only=True)
    shell = folder / "shell.json"
    save(shell, spec.model_dump())
    return project, shell


def rotations(root):
    expected = ([4.45, 24.65], [21.35, 4.45], [65.55, 21.35], [26.65, 65.55])
    evidence = []
    for quarter, target in enumerate(expected):
        angle = quarter * 90
        group = root / f"angle-{angle:03}"
        project, shell = original(quarter, group / "source")
        prior = project_hash(project)
        studio = Studio(group / "reviews")
        draft = studio.open_project(project, shell)
        plan = studio.plan_replacement(
            draft,
            B3_TEXT,
            ref="J1",
            old=_confirmed_fixture("original"),
            new=_confirmed_fixture("shift"),
            approve_scope=True,
        )
        if not plan["id"]:
            raise ValueError(str(plan["replacement"]["issues"]))
        run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
        folder = studio.root / run["id"]
        proof = audit_replacement(folder)
        save(group / "readback.json", proof)
        actual = proof["measured"]
        accepted = studio.review(run["id"], "accept", "local")
        editable = studio.store.editable_copy(run["id"], accepted["generation"], "local")
        restored = Studio(studio.root).review(run["id"], "rollback")
        row = {
            "angle": angle,
            "expected": target,
            "origin_mm": actual["origin_mm"],
            "edge": actual["edge"],
            "along_center_mm": actual["slot_center_mm"][0],
            "error_mm": actual["along_error_mm"],
            "original_mm": proof["old_measured"]["origin_mm"],
            "center_mm": actual["center_mm"],
            "source_hash": prior,
            "changed_nets": proof["changed_nets"],
            "unrouted": proof["unrouted_pairs"],
            "review": str(folder),
            "project": editable["project"],
            "passed": proof["passed"]
            and actual["origin_mm"] == target
            and actual["angle"] == angle
            and actual["along_error_mm"] == 0
            and not proof["unrouted_pairs"]
            and project_hash(editable["project"]) == proof["observed_hash"]
            and restored["current_hash"] == project_hash(project) == prior,
        }
        evidence.append(row)
        save(root / "rotations.json", evidence)
        print(angle, row["edge"], row["origin_mm"], row["changed_nets"], row["passed"], flush=True)
        if not row["passed"]:
            raise ValueError("换型副本实际坐标、铜线或摘要有误")
    return evidence


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        ap.error("请开启离线开关")
    rotations(example_folder(args.out))
