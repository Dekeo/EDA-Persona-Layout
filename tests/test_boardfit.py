"""BoardFit AI. Real folder projects from the in-tree 555 templates, no catalogue."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.boardfit.workflow import Studio, project_hash
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.mechanical.assembly import check_assembly
from eda_persona_layout.placement.enclosure_handoff import EnclosureSpec, build_enclosure_spec
from eda_persona_layout.placement.extractor import ConstraintExtractor

ZONE = {
    "name": "壳内横梁",
    "bbox": {"min_x": 40, "max_x": 44, "min_y": 22, "max_y": 26},
    "max_height_mm": 2,
}


@pytest.fixture(scope="module")
def single(tmp_path_factory):
    out = tmp_path_factory.mktemp("single")
    flow = HardwareWorkflowOrchestrator(
        UnifiedLLMClient(resolve_provider("mock")), native_lcsc_build=False
    )
    result = flow.run_wish(DesignBrief(wish_text="555 呼吸灯"), out)
    assert result.ok
    return next(out.rglob("*.eprj3")), out / "enclosure_spec.json"


def test_original_opening_cannot_follow_the_new_connector(single):
    index, file = single
    original = EnclosureSpec.model_validate_json(file.read_bytes())
    design = Eprj3IO.read(index)
    design.get_component("J1").pcb_pos.y += 1
    following = build_enclosure_spec(design, ConstraintExtractor.extract(design))
    assert check_assembly(design, following)["interfaces"][0]["min_clearance_mm"] == pytest.approx(
        0.2
    )
    result = check_assembly(design, original)
    assert result["status"] == "failed"
    assert result["interfaces"][0]["min_clearance_mm"] == pytest.approx(-0.8)


def test_b_search_and_read_back_both_against_frozen_inputs(single, tmp_path):
    index, shell = single
    original_hash = project_hash(index)
    design = Eprj3IO.read(index)
    assert (design.board.width_mm, design.board.height_mm) == (70, 48)
    assert (len(design.components), len(design.nets)) == (24, 14)
    part = design.get_component("C3")
    assert (part.pcb_pos.x, part.pcb_pos.y, part.height_mm) == (42, 24, 5.5)
    studio = Studio(tmp_path / "work")
    draft = studio.open_project(index, shell)
    preview = studio.plan(draft, "保留原壳，避开横梁", zones=[ZONE])
    assert not list(tmp_path.rglob("*.eprj3"))
    assert sorted(preview["locks"]) == ["D1", "D2", "H1", "H2", "H3", "H4", "J1", "S1"]
    run = studio.confirm(preview["id"])
    assert run["recommended"] == "local"
    local, full = (run["candidates"][k] for k in ("local", "full"))
    for case in (local, full):
        assert case["checks"]["unrouted_pairs"] == 0
        assert case["checks"]["netlist_equal"] and not case["checks"]["violations"]
        assert not case["checks"]["lock_drift"]
        assert Eprj3IO.validate(case["project"]).is_valid
        assert json.loads(
            (studio.root / run["id"] / case["kind"] / "enclosure_spec.json").read_bytes()
        ) == json.loads(shell.read_bytes())
    assert local["moved"] == ["C3"]
    assert local["changed_nets"] == ["GND", "RAMP"]
    retained = run["candidates"]["keep"]
    assert retained["moved"] == local["moved"]
    assert retained["other_nets"] == local["other_nets"] == []
    assert retained["changed_nets"] == ["GND"]
    assert retained["comparison"]["same_poses"]
    assert retained["comparison"]["length_delta_mm"] > 0
    assert retained["comparison"]["also_preserved"] == ["RAMP"]
    assert "RAMP" in local["routing_trace"]["reconnected"]
    (hit,) = retained["checks"]["contact_review"]
    assert hit["net"] == "RAMP" and hit["pad"] == "C3.1"
    assert hit["inside_length_mm"] == pytest.approx(2.795)
    assert hit["midpoint_inset_mm"] == pytest.approx(0.0075)
    assert hit["edge_review"]
    assert len(local["moved"]) < len(full["moved"])
    assert len(local["changed_nets"]) < len(full["changed_nets"])
    choice = studio.review(run["id"], "accept", "keep")
    assert choice["current_hash"] == project_hash(retained["project"])
    assert studio.review(run["id"], "rollback")["current_hash"] == original_hash
    assert project_hash(index) == original_hash


def test_geometry_ignores_order_direction_and_small_errors_but_not_missing_data():
    a = {"net": "A", "layer": 1, "start": [2, 3], "end": [2, 4], "width": 0.25}
    b = {"net": "B", "layer": 2, "start": [2, 4], "end": [3, 4], "width": 0.25}
    via = {"net": "B", "center": [2, 4], "diameter": 0.7, "drill": 0.3}
    old = {"tracks": [a, b], "vias": [via]}
    new = {"tracks": [b, dict(a, start=a["end"], end=[2, 3.000001])], "vias": [via]}
    assert compare_copper(old, new)["preserved_nets"] == ["A", "B"]
    for field, value in (("layer", 2), ("start", [3, 3]), ("width", 0.3)):
        changed = deepcopy(old)
        changed["tracks"][0][field] = value
        assert compare_copper(old, changed)["changed_nets"] == ["A"]
    for field, value in (("center", [3, 4]), ("diameter", 0.9), ("drill", 0.4)):
        changed = deepcopy(old)
        changed["vias"][0][field] = value
        assert compare_copper(old, changed)["changed_nets"] == ["B"]
    for missing in (None, {}, {"tracks": [], "vias": []}, {"tracks": [a]}, {"track_segments": 2}):
        assert compare_copper(old, missing)["status"] == "unverified"


def test_a_panel_drives_each_window_and_readback(tmp_path):
    studio = Studio(tmp_path)
    draft = studio.open_template()
    items = draft.items()
    edits = {ref: {"x": w["x"] + 1, "y": w["y"] - 0.5} for ref, w in items.items() if w["group"]}
    assert len(edits) == 8
    plan = studio.plan(draft, "按面板制作 555 八灯环", edits=edits)
    assert not list(tmp_path.iterdir())
    result = studio.confirm(plan["id"])
    candidate = result["candidates"]["panel"]
    assert result["recommended"] == "panel"
    assert set(candidate["moved"]) == set(edits)
    alternate = result["candidates"]["radial"]
    assert set(edits) < set(alternate["moved"])
    assert not alternate["checks"]["unrouted_pairs"]
    assert all(alternate["checks"]["center_offsets_mm"][r] <= 0.1 for r in edits)
    d = Eprj3IO.read(candidate["project"])
    for ref, expected in edits.items():
        pos = d.get_component(ref).pcb_pos
        assert (pos.x, pos.y) == pytest.approx((expected["x"], expected["y"]), abs=1e-5)
        assert candidate["checks"]["center_offsets_mm"][ref] <= 0.1
    assert not d.find_pcb_overlaps() and candidate["checks"]["unrouted_pairs"] == 0
    chosen = studio.review(result["id"], "accept", "radial")
    assert chosen["current_hash"] == alternate["hash"]
    assert studio.review(result["id"], "rollback")["current_hash"] == result["baseline"]["hash"]


def test_c_overlap_rejected_before_write_then_recover(tmp_path):
    studio = Studio(tmp_path)
    draft = studio.open_template("single")
    d2 = draft.items()["D2"]
    with pytest.raises(ValueError, match="D2.*S1|S1.*D2"):
        studio.plan(draft, "调整按键", edits={"S1": {"x": d2["x"], "y": d2["y"]}})
    assert not list(tmp_path.iterdir())
    plan = studio.plan(draft, "S1 移到 (31, 45)")
    run = studio.confirm(plan["id"])
    original = run["baseline"]
    assert run["candidates"]["panel"]["moved"] == ["S1"]
    selected = studio.review(plan["id"], "accept", "panel")
    assert Eprj3IO.read(selected["current_project"]).get_component("S1").pcb_pos.x == 31
    restored = Studio(tmp_path).review(run["id"], "rollback")
    assert restored["current_hash"] == original["hash"] == project_hash(original["project"])
    assert Eprj3IO.read(restored["current_project"]).get_component("S1").pcb_pos.x == 30


def test_variant_excludes_old_answer_and_preserves_other_nets(single, tmp_path):
    studio = Studio(tmp_path)
    draft = studio.open_project(*single)
    plan = studio.plan(draft, "保持原壳。X=40-44，Y=18-26，限高 2 mm。", compare_routing=True)
    run = studio.confirm(plan["id"])
    result = run["candidates"]["local"]
    design = Eprj3IO.read(result["project"])
    assert design.get_component("C3").pcb_pos.y != pytest.approx(19.5)
    assert result["other_nets"] == []
    assert len(result["preserved_nets"]) == 12
    assert result["checks"]["violations"] == []
    diff = json.loads((tmp_path / run["id"] / "local" / "diff.json").read_bytes())
    assert diff["routing"]["changes"]["RAMP"]["affected_refs"] == ["C3"]
    assert diff["routing"]["changes"]["GND"]["removed"]["tracks"]
    assert set(result["routing_impact"]["changed"]) == set(result["changed_nets"])
    assert result["routing_impact"]["changed"]["RAMP"]["moved_refs"] == ["C3"]

    # Unchanged copper retains its original full record IDs as well as geometry.
    def originals(d):
        pcb = d._eprj3_source.main("PCB")
        return [
            (uid, b)
            for kind in ("LINE", "VIA")
            for uid, b in pcb.active(kind)
            if b.get("netName") in result["preserved_nets"]
        ]

    assert originals(design) and originals(design) == originals(Eprj3IO.read(single[0]))
    alternate = run["candidates"]["retrace"]
    check = alternate["comparison"]
    impact = alternate["routing_impact"]
    assert impact == json.loads((tmp_path / run["id"] / "retrace/routing-impact.json").read_bytes())
    assert impact["other_without_pad_conflict"] == alternate["other_nets"]
    assert not impact["other_pad_conflicts"]
    for name in impact["other_without_pad_conflict"]:
        net = impact["changed"][name]
        assert net["category"] == "other" and not net["moved_refs"] and net["connected_refs"]
        assert net["pad_conflict"] is None
    assert sum(r["via_delta"] for r in impact["changed"].values()) == (
        alternate["via_count"] - len(Eprj3IO.read_copper(Eprj3IO.read(single[0]))["vias"])
    )
    assert check["same_poses"] and alternate["moved"] == result["moved"]
    other = Eprj3IO.read(alternate["project"])
    independent = compare_copper(Eprj3IO.read_copper(design), Eprj3IO.read_copper(other))
    assert check["changed_between"] == independent["changed_nets"]
    assert set(check["extra_other"]) == set(alternate["changed_nets"]) - set(
        result["changed_nets"]
    ) - {"GND", "RAMP"}
    assert check["length_delta_mm"] == pytest.approx(
        alternate["track_length_mm"] - result["track_length_mm"]
    )
    assert not alternate["checks"]["unrouted_pairs"]
    selected = studio.review(run["id"], "accept", "retrace")
    assert selected["current_hash"] == alternate["hash"]
    assert studio.review(run["id"], "rollback")["current_hash"] == run["baseline"]["hash"]


@pytest.mark.parametrize("with_index", [True, False])
def test_same_count_disk_edits_ignore_snapshot_and_direction(single, tmp_path, with_index):
    from shutil import copytree

    from eda_persona_layout.core.revision_diff import compare_revisions, load_revision_inputs
    from eda_persona_layout.eda.eprj3 import EXT
    from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks

    source = single[0].parent.parent
    copytree(source, tmp_path / "copy")
    if not with_index:
        # Older projects have an index but no offline routing summary.
        index = next((tmp_path / "copy").rglob("*.eprj3"))
        manifest = json.loads(index.read_bytes())
        manifest["metadata"][EXT]["metadata"].pop("routing")
        index.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf8")
    pcb = next((tmp_path / "copy").rglob("*.epcb2"))
    base = load_revision_inputs(source, 1, direct=True)

    def report():
        return compare_revisions(
            base, load_revision_inputs(tmp_path / "copy", 2, direct=True)
        ).routing

    blocks = parse_document_blocks(pcb.read_text("utf8"))
    block = blocks[-1]
    lines = [
        i
        for i, r in enumerate(block.records)
        if r.header["type"] == "LINE" and r.body.get("netName")
    ]
    i, j = lines[0], lines[-1]
    block.records[i], block.records[j] = block.records[j], block.records[i]
    row = block.records[i].body
    for key in ("X", "Y"):
        row["start" + key], row["end" + key] = row["end" + key], row["start" + key]
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    assert report()["changed_nets"] == []
    assert report()["copper_equivalence_verified"]
    row["width"] += 1
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    result = report()
    assert result["delta"]["track_segments"] == 0
    assert result["changed_nets"] == [row["netName"]]
    assert result["other_nets"] == [row["netName"]]
    row["width"] -= 1
    via = next(block.active("VIA"))[1]
    via["centerY"] += 0.5
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    via_result = report()
    assert via_result["changed_nets"] == [via["netName"]]
    assert via_result["connectivity_failed"]
    via["centerY"] -= 0.5
    # A live component edit must not be hidden by the unmodified snapshot.
    component = next(block.active("COMPONENT"))[1]
    component["x"] += 10
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    pose_diff = compare_revisions(base, load_revision_inputs(tmp_path / "copy", 2, direct=True))
    assert pose_diff.moved_count == 1
    assert pose_diff.layout["moved"][0]["dx_mm"] == pytest.approx(0.254)
    component["x"] -= 10
    # A valid document stream with only one via missing must be detected.
    index = next(i for i, rec in enumerate(block.records) if rec.body is via)
    removed = block.records.pop(index)
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    truncated = report()
    assert truncated["status"] == "unverified"
    assert truncated["changed_nets"] is None
    assert truncated["delta"]["via_count"] == -1
    broken = load_revision_inputs(tmp_path / "copy", 2, direct=True)
    assert broken.saved_copper["connectivity_failed"]
    assert compare_revisions(broken, broken).routing["status"] == "unverified"
    assert compare_revisions(broken, base).routing["changed_nets"] is None
    block.records.insert(index, removed)
    row["layerId"] = 99
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    assert report()["status"] == "unverified"
    pcb.write_text("broken", "utf8")
    assert report()["status"] == "unverified"
    assert report()["changed_nets"] is None
    assert report()["delta"]["track_segments"] is None
    pcb.unlink()
    assert report()["preserved_nets"] is None
    next((tmp_path / "copy").rglob("*.eprj3")).unlink()
    snapshot_only = report()
    assert snapshot_only["status"] == "unverified"
    assert snapshot_only["changed_nets"] is None
    assert snapshot_only["preserved_nets"] is None
    assert not snapshot_only["copper_equivalence_verified"]


def test_geometry_units_matching_and_large_duplicate_net():
    def route(*widths, scale=1, unit="mm"):
        return {
            "unit": unit,
            "tracks": [
                {"net": "A", "layer": 1, "start": [scale, 0], "end": [0, 0], "width": w * scale}
                for w in widths
            ],
            "vias": [],
        }

    assert (
        compare_copper(route(0.2), route(0.2, unit="mil", scale=1 / 0.0254))["changed_nets"] == []
    )
    # Exact-pair-first greedy matching must permit a later reassignment.
    a = route(0.2, 0.200009)
    b = route(0.200009, 0.200018)
    assert compare_copper(a, b)["changed_nets"] == []
    rows = [0.24] * 1500
    change = compare_copper(route(*rows), route(*rows, 0.25))
    assert change["changes"]["A"]["added"]["tracks"][0]["width"] == 0.25
    for broken in [False, float("inf"), -0.3, 0]:
        assert compare_copper(a, route(broken))["changed_nets"] is None


def test_panel_locks_and_changed_baseline_block_before_write(single, tmp_path):
    from shutil import copytree

    from eda_persona_layout.boardfit.store import StalePlan

    original = copytree(single[0].parent.parent, tmp_path / "copy")
    source = next(original.rglob("*.eprj3"))
    spec = original / "enclosure_spec.json"
    studio = Studio(tmp_path / "out")
    draft = studio.open_project(source, spec)
    with pytest.raises(ValueError, match="锁定"):
        studio.plan(draft, "保留", edits={"J1": {"x": 4.45, "y": 28}})
    with pytest.raises(ValueError, match="C3"):
        studio.plan(draft, "锁定 C3", zones=[ZONE])
    with pytest.raises(ValueError, match="超出板框"):
        studio.plan(draft, "避免越界", zones=[{**ZONE, "bbox": {**ZONE["bbox"], "max_x": 80}}])
    plan = studio.plan(draft, "保持原壳", zones=[ZONE])
    spec.write_bytes(spec.read_bytes() + b" ")
    with pytest.raises(StalePlan, match="原壳"):
        studio.confirm(plan["id"])
    draft = studio.open_project(source, spec)
    plan = studio.plan(draft, "保持原壳", zones=[ZONE])
    next(original.rglob("*.esch2")).write_bytes(b"changed")
    with pytest.raises(StalePlan, match="基准"):
        studio.confirm(plan["id"])
    assert not studio.root.exists()


def test_optimistic_commit_and_interrupted_review_recover(single, tmp_path, monkeypatch):
    from eda_persona_layout.boardfit import store
    from eda_persona_layout.boardfit.store import StalePlan

    studio = Studio(tmp_path / "session")
    second = Studio(studio.root)
    draft = studio.open_project(*single)
    a = studio.plan(draft, "仅允许移动 C3", zones=[ZONE])
    b = second.plan(
        second.open_project(*single),
        "仅允许移动 C3",
        zones=[{**ZONE, "bbox": {**ZONE["bbox"], "min_y": 18}}],
    )
    r1 = studio.confirm(a["id"])
    r2 = second.confirm(b["id"])
    assert r2["generation"] == r1["generation"]
    original = store.json.dumps

    def stop_before_commit(value, *args, **kwargs):
        if isinstance(value, dict) and value.get("status") == "accepted":
            raise InterruptedError("interrupt transaction")
        return original(value, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store.json, "dumps", stop_before_commit)
        with pytest.raises(InterruptedError):
            studio.review(a["id"], "accept", "local")
    recovered = Studio(studio.root)
    assert recovered.store.head(draft.key) == (0, None)
    assert recovered.store.get(a["id"])["status"] == "pending"
    assert [event["action"] for event in recovered.store.events(draft.key)] == ["saved", "saved"]
    accepted = recovered.review(a["id"], "accept", "local")
    with pytest.raises(StalePlan, match="基准已更新"):
        second.review(b["id"], "accept", "local")
    assert recovered.store.head(draft.key)[1]["hash"] == accepted["current_hash"]
    assert recovered.open_project(*single).base_hash == accepted["current_hash"]
    recovered.review(a["id"], "rollback")
    with pytest.raises(StalePlan):
        second.review(b["id"], "accept", "local")
    assert project_hash(single[0]) == draft.source_hash


def test_attachments_history_and_second_rollback(single, tmp_path):
    from shutil import copytree

    from eda_persona_layout.boardfit.store import StalePlan

    source = copytree(single[0].parent.parent, tmp_path / "copy")
    index = next(source.rglob("*.eprj3"))
    shell = source / "enclosure_spec.json"
    attachment = index.parent / "assembly" / "mounts.bin"
    attachment.parent.mkdir()
    attachment.write_bytes(b"opaque\x00\xff")
    studio = Studio(tmp_path / "studio")
    assert studio.store.history() == [] and not studio.root.exists()
    draft = studio.open_project(index, shell)
    baseline_hash = project_hash(index)

    def accept(draft, zone):
        plan = studio.plan(draft, "仅允许移动 C3", zones=[zone])
        run = studio.confirm(plan["id"])
        saved = studio.review(run["id"], "accept", "local")
        assert (
            Path(saved["current_project"]) / "assembly/mounts.bin"
        ).read_bytes() == attachment.read_bytes()
        return saved

    first = accept(draft, ZONE)
    second = accept(
        Studio(studio.root).open_project(index),
        {**ZONE, "bbox": {**ZONE["bbox"], "min_y": 18}},
    )
    restarted = Studio(studio.root)
    newest, parent = restarted.store.history()
    assert not newest["stale"] and parent["stale"]
    assert newest["id"] == second["id"] and newest["status"] == "accepted"
    with pytest.raises(StalePlan):
        restarted.review(first["id"], "rollback")
    restarted.review(second["id"], "rollback")
    latest = restarted.store.resume(first["id"])
    assert latest["generation"] == 3 and not latest["stale"]
    with pytest.raises(StalePlan):
        restarted.review(first["id"], "rollback", generation=first["generation"])
    shell.write_bytes(shell.read_bytes() + b" ")
    with pytest.raises(StalePlan, match="原壳"):
        restarted.open_project(index, shell)
    shell.write_bytes(shell.read_bytes()[:-1])
    reverted = restarted.review(first["id"], "rollback", generation=latest["generation"])
    assert reverted["current_hash"] == project_hash(index) == baseline_hash
    assert restarted.store.head(draft.key) == (4, None)
    events = restarted.store.events(draft.key)
    assert [(e["action"], e["generation"]) for e in events] == [
        ("saved", 0),
        ("accept", 1),
        ("saved", 1),
        ("accept", 2),
        ("rollback", 3),
        ("rollback", 4),
    ]
    assert events[-2]["current"] == first["current_hash"]
    assert events[-1]["current"] == baseline_hash


def test_true_process_exit_during_accept_and_tampering(single, tmp_path):
    import subprocess
    import sys

    from eda_persona_layout.boardfit.store import StalePlan
    from eda_persona_layout.web.boardfit import PanelWorkspace

    studio = Studio(tmp_path / "versions")
    draft = studio.open_project(*single)
    plan = studio.plan(draft, "仅允许移动 C3", zones=[ZONE])
    run = studio.confirm(plan["id"])
    # Exit the child while SQLite has written the head but before it can
    # commit the review. No finally blocks or Python cleanup can run.
    program = """
import json, os, sys
from eda_persona_layout.boardfit.workflow import Studio
original = json.dumps
def abrupt(value,*args,**kwargs):
    if isinstance(value,dict) and value.get('status') == 'accepted':
        os._exit(77)
    return original(value,*args,**kwargs)
json.dumps = abrupt
Studio(sys.argv[1]).review(sys.argv[2], "accept", "local")
"""
    child = subprocess.run(
        [sys.executable, "-c", program, str(studio.root), run["id"]], timeout=30, check=False
    )
    assert child.returncode == 77
    server = PanelWorkspace(studio.root)
    assert server.handle("history", {})["reviews"][0]["status"] == "pending"
    assert server.handle("resume", {"id": run["id"]})["generation"] == 0
    assert server.studio.store.head(draft.key) == (0, None)
    for filename in [
        "local/diff.json",
        "local/routing-impact.json",
        "baseline/original-shell.json",
        "local/checks.json",
        "constraints.json",
        "plan.json",
        "comparison.json",
    ]:
        path = studio.root / run["id"] / filename
        prior = path.read_bytes()
        path.write_bytes(prior + b" ")
        assert server.handle("resume", {"id": run["id"]})["stale"]
        with pytest.raises(StalePlan):
            server.handle("detail", {"id": run["id"], "choice": "local"})
        with pytest.raises(StalePlan):
            server.studio.review(run["id"], "accept", "local")
        path.write_bytes(prior)
    accepted = server.studio.review(run["id"], "accept", "local")
    assert accepted["generation"] == 1 and accepted["status"] == "accepted"
    assert project_hash(single[0]) == draft.source_hash


def test_partial_dimensions_provenance_and_bad_original_window(single, tmp_path):
    from eda_persona_layout.boardfit.panel import read_shell

    d = Eprj3IO.read(single[0])
    full = json.loads(single[1].read_bytes())
    shell = {
        "outer_size_mm": [76, 54, 15],
        "wall_thickness_mm": 2.5,
        "openings": [{"designator": "J1", "x_mm": 4.45, "y_mm": 28, "edge": "left"}],
        "height_keepout_zones": [ZONE],
    }
    file = tmp_path / "measured.json"
    file.write_text(json.dumps(shell))
    workspace = Studio(tmp_path / "work")
    draft = workspace.open_project(single[0], file)
    assert draft.spec.inner_size_mm == (71, 49, 10)
    assert draft.zones[0].bbox.min_y == 22
    assert "开孔清单" in draft.origin and any("H4" in warning for warning in draft.notes)
    with pytest.raises(ValueError, match="J1.*偏差"):
        workspace.plan(draft, "沿用原壳")
    assert not workspace.root.exists()
    for invalid, match in [
        (dict(shell, inner_size_mm=[55, 44, 9]), "内外尺寸"),
        (dict(shell, outer_size_mm=[74, 54, 13]), "内腔"),
        (dict(shell, outer_size_mm=[77, 54, 8]), "净高"),
        (dict(shell, openings=[dict(shell["openings"][0], edge="top")]), "朝向"),
        (dict(shell, openings=[dict(shell["openings"][0], x_mm=70)]), "J1.*板边"),
        (dict(shell, openings=[dict(shell["openings"][0], y_mm=True)]), "y_mm"),
        (dict(shell, wall_thickness_mm=True), "毫米数值"),
        (dict(shell, openings={}), "开孔清单"),
        (dict(full, board_thickness_mm=True), "board_thickness_mm"),
        (dict(full, side_cutouts=[dict(full["side_cutouts"][0], units="mil")]), "未知字段"),
        (dict(full, coordinate_system="inch"), "坐标"),
        (
            dict(
                full,
                mounting_bosses=[
                    dict(full["mounting_bosses"][0], hole_diameter_mm=7),
                    *full["mounting_bosses"][1:],
                ],
            ),
            "孔径",
        ),
        (dict(full, board_size_mm=[71, 48]), "板框"),
    ]:
        with pytest.raises(ValueError, match=match):
            read_shell(d, json.dumps(invalid))
    with pytest.raises(ValueError, match="重复"):
        read_shell(d, '{"openings":[],"openings":[]}')
    with pytest.raises(TypeError, match="矩形列表"):
        read_shell(d, dict(shell, height_keepout_zones={}))
    projected = dict(shell, openings=[dict(shell["openings"][0], x_mm=0, y_mm=27)])
    assert read_shell(d, projected)[0].side_cutouts[0].center_along_edge_mm == 27
    with pytest.raises(ValueError):
        read_shell(d, b"")


def test_original_zones_nonzero_board_origin_and_changed_shell_height(single):
    from eda_persona_layout.boardfit.panel import read_shell, rules_for
    from eda_persona_layout.placement.metrics import evaluate_layout

    d = Eprj3IO.read(single[0])
    d.board.origin.x, d.board.origin.y = 17.5, -38
    for p in d.components:
        p.pcb_pos.x += 17.5
        p.pcb_pos.y -= 38
    p = d.get_component("C1")
    d.components[d.components.index(p)] = type(p).model_validate(
        p.model_dump(exclude={"height_mm"})
    )
    physical = deepcopy(ZONE)
    physical["bbox"] = {"min_x": 57.5, "max_x": 61.5, "min_y": -16, "max_y": -12}
    d.metadata["enclosure_profile"]["height_keepout_zones"] = [physical]
    spec, _, notes, zones = read_shell(d, single[1].read_bytes())
    assert any("C1" in warning and "高度" in warning for warning in notes)
    assert zones[0].model_dump()["bbox"] == ZONE["bbox"]
    rules = rules_for(d, spec, zones)
    assert len(rules.enclosure.height_keepout_zones) == 1
    assert rules.enclosure.height_keepout_zones[0].bbox.min_y == -16
    assert [v.designators for v in evaluate_layout(d, rules).violations] == [["C3"]]


def test_protected_copper_cannot_be_bypassed_by_moving_more_parts(single, tmp_path):
    studio = Studio(tmp_path)
    draft = studio.open_project(*single)
    with pytest.raises(ValueError, match="UNKNOWN"):
        studio.plan(draft, "保护网络 UNKNOWN")
    plan = studio.plan(draft, "不要改动无关网络，禁止重布 LEDK、CC1", zones=[ZONE])
    assert plan["original_conflict_refs"] == ["C3"]
    assert plan["original_direct_nets"] == ["GND", "RAMP"]
    assert len(plan["protected_nets"]) == 12
    run = studio.confirm(plan["id"])
    assert run["recommended"] == "local"
    full = run["candidates"]["full"]
    # The ordinary repack would break a protected trace. Its retry must
    # instead constrain every endpoint and preserve all 12 original nets.
    assert full["routing_trace"]["placement_retries"]
    assert full["routing_trace"]["strategy"] == "protected_full"
    assert full["moved"] == ["C3"]
    assert full["preserved_nets"] == plan["protected_nets"]
    assert set(full["routing_trace"]["released"]) == set(plan["original_direct_nets"])
    case = run["candidates"]["local"]
    assert case["checks"]["protected_nets"] == case["preserved_nets"]
    assert case["routing_trace"]["fixed"] == case["preserved_nets"]
    assert case["other_nets"] == []


def test_failed_net_first_routes_around_locked_port(single):
    from eda_persona_layout.boardfit.panel import rules_for
    from eda_persona_layout.core.models import CircuitDesign
    from eda_persona_layout.placement.constraints import HeightKeepoutZone
    from eda_persona_layout.placement.local_revision import pose, solve_local

    d = Eprj3IO.read(single[0])
    base = CircuitDesign.model_validate(d.model_dump())
    spec = EnclosureSpec.model_validate_json(single[1].read_bytes())
    z = HeightKeepoutZone(
        name="开孔旁筋条",
        bbox={"min_x": 16, "max_x": 21, "min_y": 26, "max_y": 33},
        max_height_mm=1.5,
    )
    rules = rules_for(base, spec, [z])
    refs = {s.designator for s in [*spec.side_cutouts, *spec.top_windows, *spec.mounting_bosses]}
    result, search = solve_local(base, rules, {r: pose(base.get_component(r)) for r in refs})
    assert search["alternatives"][0]["moved"] == ["U1"]
    assert search["alternatives"][0]["other_nets"] == []
    assert not result.metadata["routing"]["unrouted_pairs"]
    passes = search["routing_trace"]["passes"]
    assert passes[0]["unrouted_pairs"] and "GND" in passes[-1]["priority"]
    assert not passes[-1]["unrouted_pairs"]


def test_readback_uses_embedded_pad_locations(single, tmp_path):
    from shutil import copytree

    from eda_persona_layout.boardfit.verification import read_verified
    from eda_persona_layout.eda.eprj3 import _parts
    from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks

    source = copytree(single[0].parent.parent, tmp_path / "copy")
    index = next(source.rglob("*.eprj3"))
    pcb = next(source.rglob("*.epcb2"))
    d, copper = read_verified(index)
    assert copper["saved_pad_count"] and copper["clearance"]["status"] == "passed"
    blocks = parse_document_blocks(pcb.read_text("utf8"))
    fp = next(a["Footprint"] for _, _, a in _parts(blocks[-1]) if a.get("Designator") == "C3")
    pads = next(b for b in blocks if b.uuid == fp)
    pad = next(pads.active("PAD"))[1]
    pad["centerX"] += 300
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    assert Eprj3IO.read(index).metadata["routing"] == d.metadata["routing"]
    with pytest.raises(ValueError, match="缺少连续铜连接|不同网络"):
        read_verified(index)
    pad["centerX"] -= 300
    pad["num"] = "missing"
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    with pytest.raises(ValueError, match="C3.*焊盘"):
        read_verified(index)


def test_interlayer_crossing_via_clearance_and_short(single):
    from eda_persona_layout.placement.copper_clearance import inspect_copper, require_clearance

    d = Eprj3IO.read(single[0])
    line = {"net": "A", "start": (20, 20), "end": (30, 30), "layer": 1, "width": 0.25}
    crossing = {"net": "B", "start": (20, 30), "end": (30, 20), "layer": 2, "width": 0.25}
    different = {"tracks": [line, crossing], "vias": []}
    assert require_clearance(d, [], different)["status"] == "passed"
    crossing["layer"] = 1
    with pytest.raises(ValueError, match="不同网络接触"):
        require_clearance(d, [], different)
    crossing["layer"] = 2
    via = {"net": "A", "center": (25, 25), "drill": 0.32, "diameter": 0.68}
    different["vias"].append(via)
    assert inspect_copper(d, [], different)["issues"][0]["nets"] == ["B", "A"]
    via["center"] = (26, 26)
    assert require_clearance(d, [], different)["status"] == "passed"
    via["drill"] = 0.5
    with pytest.raises(ValueError, match="孔环宽度"):
        require_clearance(d, [], different)


def test_legacy_project_without_copper_summary_round_trips_with_editor_locks(single, tmp_path):
    from shutil import copytree

    from eda_persona_layout.eda.board_copy import write_board_copy
    from eda_persona_layout.eda.eprj3 import EXT, _parts
    from eda_persona_layout.eda.eprj3_stream import (
        StreamRecord,
        parse_document_blocks,
        serialize_document_blocks,
    )

    source = copytree(single[0].parent.parent, tmp_path / "legacy")
    index = next(source.rglob("*.eprj3"))
    manifest = json.loads(index.read_bytes())
    manifest["metadata"][EXT]["metadata"].pop("routing")
    manifest["localFixture"] = {"preserve": "untouched"}
    index.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf8")
    pcb = next(source.rglob("*.epcb2"))
    sch = next(source.rglob("*.esch2"))
    blocks = parse_document_blocks(pcb.read_text("utf8"))
    main = blocks[-1]
    main.records[0].body["client"] = "local-test-fixture"
    main.records.append(
        StreamRecord({"type": "LINE", "id": "deleted", "ticket": 92345}, None, True)
    )
    fixed = next(body for _, body, attrs in _parts(main) if attrs.get("Designator") == "U2")
    fixed["locked"] = True
    retained = next(
        (uid, body) for uid, body in main.active("LINE") if body.get("netName") == "LEDK"
    )
    retained[1]["locked"] = True
    pcb.write_text(serialize_document_blocks(blocks), encoding="utf8")
    original = project_hash(index)
    studio = Studio(tmp_path / "out")
    draft = studio.open_project(index, single[1])
    assert not Eprj3IO.has_offline_routing(draft.design)
    plan = studio.plan(draft, "保留原壳", zones=[ZONE])
    assert "U2" in plan["locks"] and "LEDK" in plan["protected_nets"]
    run = studio.confirm(plan["id"])
    result = run["candidates"]["local"]
    assert result["changed_nets"] == ["GND", "RAMP"]
    saved = Path(result["project"])
    out = Eprj3IO.read(saved)
    assert out.get_component("U2").pcb_pos == draft.design.get_component("U2").pcb_pos
    assert next(saved.rglob("*.esch2")).read_bytes() == sch.read_bytes()
    assert out._eprj3_source.index["localFixture"] == manifest["localFixture"]
    new_stream = next(saved.rglob("*.epcb2")).read_text("utf8")
    assert "|||" in new_stream
    after = parse_document_blocks(new_stream)
    assert serialize_document_blocks(after[:-1]) == serialize_document_blocks(blocks[:-1])
    assert dict(after[-1].active("LINE"))[retained[0]] == retained[1]
    assert project_hash(index) == original
    with pytest.raises(ValueError, match="独立工程"):
        write_board_copy(draft.design, out, saved.parent)
    assert project_hash(saved) == result["hash"]


def test_text_panel_translation_resize_and_conflicting_inputs(tmp_path):
    from eda_persona_layout.web.boardfit import PanelWorkspace

    service = PanelWorkspace(tmp_path)
    initial = service.handle("open", {"template": "ring"})
    edits = {
        r: {k: p[k] for k in ("x", "y")} for r, p in initial["items"].items() if not p["locked"]
    }
    request = {
        "draft": initial["id"],
        "edits": edits,
        "text": "板框为 80×50 mm，八灯环整体向右移动 1 mm、再向下 0.5 mm",
    }
    result = service.handle("plan", request)
    updated = result["resized_draft"]
    assert result["board_size_mm"] == [80, 50] and updated["board"]["height"] == 50
    assert not list(tmp_path.iterdir())
    for ref, p in result["items"].items():
        old = updated["items"][ref]
        expected = (1, -0.5) if old["group"] else (0, 0)
        assert (p["x"] - old["x"], p["y"] - old["y"]) == pytest.approx(expected)
    with pytest.raises(ValueError, match="D1.*冲突"):
        service.handle("plan", dict(request, edits={"D1": {"x": 40, "y": 39, "locked": True}}))
    with pytest.raises(ValueError, match="草稿"):
        service.handle(
            "plan", dict(request, text="按键右移 1 mm", edits={"S1": {"x": 32, "y": 45}})
        )
    with pytest.raises(ValueError, match="本机离线"):
        service.handle("plan", dict(request, model="external"))
    output = service.handle("confirm", {"id": result["id"]})
    candidate = output["candidates"]["panel"]
    saved = Eprj3IO.read(candidate["project"])
    assert saved.board.width_mm == 80 and not candidate["checks"]["unrouted_pairs"]
    for ref, row in result["items"].items():
        point = saved.get_component(ref).pcb_pos
        assert (point.x, point.y) == pytest.approx((row["x"], row["y"]), abs=1e-5)


def test_review_text_scope_and_model_cross_checks(single, tmp_path):
    from types import SimpleNamespace

    from eda_persona_layout.boardfit.planner import extract

    studio = Studio(tmp_path)
    draft = studio.open_project(*single)
    plan = studio.plan(draft, "锁定 H1–H4、J1、S1，只有 C3 可以移动", zones=[ZONE])
    assert len(plan["locks"]) == 23 and "C3" not in plan["locks"]
    plan = studio.plan(draft, "C3 向下移动 4.5 mm，保护网络 LEDK", zones=[ZONE])
    assert plan["internal_targets"] == {"C3": {"x": 42, "y": 19.5}}
    assert plan["protected_nets"] == ["LEDK"]
    for text, match in [
        ("限高 3 mm", "缺少"),
        ("固定 C3，C3 下移 4.5 mm", "冲突"),
        ("C3 下移 1 mm，X40~44、Y22~26、限高2mm", "限高"),
        ("板框 80x50 mm", "冻结"),
        ("S1 移到 (31, 45)，S1 移到 (32, 45)", "矛盾"),
        ("锁定 H1-H5", "H5"),
        ("仅允许移动 U1，C3 下移 4.5 mm", "冲突"),
    ]:
        with pytest.raises(ValueError, match=match):
            studio.plan(draft, text)
    refs = {"C3", "U1", "S1"}
    for text, answer in [
        ("板框70×48 mm", {"board_size_mm": [72, 48]}),
        ("只允许移动 C3", {"only_move": ["U1"]}),
        ("将 S1 移到 (31,45)", {"positions": {"S1": {"x": 30, "y": 45}}}),
        ("X40-44、Y22-26限高2mm", {"zones": [dict(ZONE, max_height_mm=3)]}),
    ]:

        def fake(messages, expect_json=True, answer=answer):
            return SimpleNamespace(parsed_json=answer)

        with pytest.raises(ValueError, match="模型提取"):
            extract(text, refs, SimpleNamespace(chat=fake))
    assert not list(tmp_path.iterdir())


def test_new_board_history_points_to_original_after_two_rollbacks(tmp_path):
    from eda_persona_layout.boardfit.store import StalePlan

    studio = Studio(tmp_path)
    draft = studio.open_template("single")
    plan = studio.plan(draft, "S1 移到 (31,45)")
    first = studio.confirm(plan["id"])
    studio.review(first["id"], "accept", "panel")
    newer = studio.open_template("single", key=draft.key)
    assert newer.source_hash == draft.source_hash
    assert newer.base_hash == first["candidates"]["panel"]["hash"]
    with pytest.raises(StalePlan):
        studio.open_template("single", key=draft.key, reuse=True)
    second = studio.confirm(studio.plan(newer, "S1 移到 (32,45)")["id"])
    studio.review(second["id"], "accept", "panel")
    studio.review(second["id"], "rollback")
    studio.review(first["id"], "rollback")
    restarted = Studio(tmp_path)
    history = restarted.store.resume(second["id"])
    original = first["baseline"]
    assert history["stale"]
    assert history["current_hash"] == original["hash"]
    assert history["current_project"] == original["project"]
    restored = restarted.open_template("single", key=draft.key)
    assert restored.source_hash == draft.source_hash
    assert restored.base_hash == original["hash"]
    assert restored.design.get_component("S1").pcb_pos.x == 30


def test_simultaneous_approvals_are_serialized(single, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from eda_persona_layout.boardfit.store import StalePlan

    apps = [Studio(tmp_path) for _ in range(2)]
    runs = []
    for app, lower in zip(apps, [22, 18], strict=True):
        draft = app.open_project(*single)
        zone = {**ZONE, "bbox": {**ZONE["bbox"], "min_y": lower}}
        proposal = app.plan(draft, "仅允许移动 C3", zones=[zone])
        runs.append(app.confirm(proposal["id"]))
    barrier = Barrier(2, timeout=20)

    def commit(i):
        barrier.wait()
        try:
            return apps[i].review(runs[i]["id"], "accept", "local", generation=0)
        except StalePlan:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(commit, [0, 1]))
    (winner,) = [row for row in answers if row is not None]
    reopened = Studio(tmp_path)
    generation, active = reopened.store.head(draft.key)
    assert generation == 1 and active["id"] == winner["id"]
    assert project_hash(active["project"]) == winner["current_hash"]
    losing = reopened.store.resume(runs[answers.index(None)]["id"])
    assert losing["status"] == "pending" and losing["stale"]
    assert losing["current_hash"] == active["hash"]
    assert project_hash(single[0]) == draft.source_hash
    assert [e["action"] for e in reopened.store.events(draft.key)] == ["saved", "saved", "accept"]


def test_database_and_file_must_describe_same_candidate(single, tmp_path):
    import sqlite3
    from contextlib import closing

    from eda_persona_layout.boardfit.store import StalePlan

    app = Studio(tmp_path)
    draft = app.open_project(*single)
    plan = app.plan(draft, "仅允许移动 C3", zones=[ZONE])
    run = app.confirm(plan["id"])
    rid = run["id"]
    original = app.store.get(rid)
    modified = deepcopy(original)
    modified["candidates"]["local"]["other_nets"].append("unreviewed")

    def replace_record(data):
        with closing(sqlite3.connect(app.store.path)) as db, db:
            db.execute("UPDATE reviews SET data=? WHERE id=?", (json.dumps(data), rid))

    replace_record(modified)
    with pytest.raises(StalePlan, match="候选汇总"):
        app.review(rid, "accept", "local", 0)
    assert app.store.head(draft.key) == (0, None)
    assert app.store.resume(rid)["stale"]
    replace_record(original)
    assert app.review(rid, "reject", generation=0)["status"] == "rejected"
    with pytest.raises(StalePlan, match="其他窗口"):
        app.review(rid, "accept", "local", 0)
    assert [e["action"] for e in app.store.events(draft.key)] == ["saved", "reject"]
    assert app.store.head(draft.key) == (0, None) and project_hash(single[0]) == draft.source_hash


def test_exit_before_publish_does_not_create_a_review(single, tmp_path):
    import subprocess
    import sys

    before = project_hash(single[0])
    # The child has staged all files including comparison.json but its SQLite
    # transaction is still open. Restart must never promote a directory by name.
    program = """
import os, sys
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit import store
from contextlib import contextmanager
app=Studio(sys.argv[1])
draft=app.open_project(*sys.argv[2:])
plan=app.plan(draft, '仅允许移动 C3', zones=[B_ZONE])
original = store.ReviewStore._write
@contextmanager
def abrupt(self):
    with original(self) as db:
        yield db
        assert db.execute('SELECT COUNT(*) FROM reviews').fetchone() == (1,)
        os._exit(78)
store.ReviewStore._write = abrupt
app.confirm(plan['id'])
"""
    child = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path), *map(str, single)],
        timeout=60,
        check=False,
    )
    assert child.returncode == 78
    (interruption,) = list(tmp_path.glob("*/comparison.json"))
    rid = interruption.parent.name
    reopened = Studio(tmp_path)
    draft = reopened.open_project(*single)
    assert reopened.store.history() == []
    assert reopened.store.events(draft.key) == []
    assert reopened.store.head(draft.key) == (0, None)
    with pytest.raises(ValueError, match="不存在|中断"):
        reopened.store.resume(rid)
    with pytest.raises(ValueError, match="不存在|中断"):
        reopened.review(rid, "accept", "local")
    resumed = reopened.confirm(reopened.plan(draft, "仅允许移动 C3", zones=[ZONE])["id"])
    assert resumed["status"] == "pending"
    assert reopened.store.head(draft.key) == (0, None)
    assert project_hash(single[0]) == before


@pytest.mark.parametrize(
    ("ref", "target", "expected"),
    [("R4", (18.5, 23), {"R3", "R4"}), ("C2", (32, 24), {"C1", "C2", "Q1", "U1"})],
)
def test_projected_neighbours_instead_of_whole_region(single, ref, target, expected):
    from eda_persona_layout.boardfit.panel import rules_for
    from eda_persona_layout.core.models import CircuitDesign
    from eda_persona_layout.eda.saved_pads import Footprints
    from eda_persona_layout.placement.local_revision import pose, solve_local
    from eda_persona_layout.placement.metrics import evaluate_layout

    src = Eprj3IO.read(single[0])
    original = CircuitDesign.model_validate(src.model_dump())
    spec = EnclosureSpec.model_validate_json(single[1].read_bytes())
    rules = rules_for(original, spec, [])
    refs = [s.designator for s in [*spec.side_cutouts, *spec.top_windows, *spec.mounting_bosses]]
    locks = {r: pose(original.get_component(r)) for r in refs}
    locks[ref] = {**pose(original.get_component(ref)), "x": target[0], "y": target[1]}
    design, search = solve_local(original, rules, locks, pads_for=Footprints.read(src))
    winner = search["alternatives"][0]
    assert evaluate_layout(design, rules).feasible
    assert set(winner["moved"]) == set(winner["scope"]) == expected
    assert all(pose(design.get_component(r)) == v for r, v in locks.items())
    assert not winner["other_nets"] and not design.metadata["routing"]["unrouted_pairs"]
    assert search["pruned"] > 0
    if ref == "C2":
        assert "C1" not in search["affected"]
        assert any("C1" in scope for scope in search["scopes"])


def test_mounting_drill_readback_and_copper_keepout(single, tmp_path):
    from shutil import copytree

    from eda_persona_layout.boardfit.verification import read_verified
    from eda_persona_layout.eda.eprj3 import _parts
    from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
    from eda_persona_layout.placement.copper_clearance import require_clearance

    source = copytree(single[0].parent.parent, tmp_path / "holes")
    index = next(source.rglob("*.eprj3"))
    pcb = next(source.rglob("*.epcb2"))
    d, copper = read_verified(index)
    assert copper["mounting_drills_mm"] == pytest.approx({f"H{i}": 3.2 for i in range(1, 5)})
    center = d.get_component("H1").pcb_pos
    line = {
        "net": "GND",
        "layer": 2,
        "width": 0.25,
        "start": (center.x, center.y),
        "end": (center.x + 6, center.y),
    }
    with pytest.raises(ValueError, match="H1.*禁区"):
        require_clearance(d, [], {"tracks": [line], "vias": []})
    docs = parse_document_blocks(pcb.read_text("utf8"))
    fp = next(a["Footprint"] for _, _, a in _parts(docs[-1]) if a["Designator"] == "H1")
    pad = next(next(b for b in docs if b.uuid == fp).active("PAD"))[1]
    pad["hole"]["width"] = pad["hole"]["height"] = 2.8 / 0.0254
    pcb.write_text(serialize_document_blocks(docs), "utf8")
    studio = Studio(tmp_path / "studio")
    original = studio.open_project(index, single[1])
    with pytest.raises(ValueError, match=r"H1.*2\.8.*3\.2"):
        studio.plan(original, "保留原壳")
    assert not studio.root.exists()
    inferred = studio.open_project(index)
    assert inferred.spec.mounting_bosses[0].hole_diameter_mm == pytest.approx(2.8)
    assert any("非金属化钻孔" in note for note in inferred.notes)
    pad["hole"]["width"] = 0
    pcb.write_text(serialize_document_blocks(docs), "utf8")
    with pytest.raises(ValueError, match="H1.*孔径"):
        read_verified(index)


def test_round_pad_bounding_corner_is_not_connected():
    from types import SimpleNamespace

    from eda_persona_layout.placement.autorouter import Pad, verify_copper_paths

    pins = [("P1", "1"), ("P2", "2")]
    d = SimpleNamespace(nets=[SimpleNamespace(net_name="GND", nodes=pins)])
    line = {"net": "GND", "start": (0.91, 0.91), "end": (5, 0), "width": 0.1, "layer": 1}
    route = {"tracks": [line], "vias": []}
    end = Pad("P2", "2", "GND", (5, 0), 1, 1, (1,))
    for shape in ("ELLIPSE", "OVAL"):
        begin = Pad.from_footprint("P1", "1", "GND", (0, 0), 2, 2, (1,), 0, shape=shape)
        with pytest.raises(ValueError, match="缺少连续铜连接"):
            verify_copper_paths(d, [begin, end], route)
        assert begin.contains(0.7, 0.7, 0)
    start = Pad.from_footprint("P1", "1", "GND", (0, 0), 2, 2, (1,), 0)
    verify_copper_paths(d, [start, end], route)
    angled = Pad.from_footprint("P1", "1", "GND", (0, 0), 4, 1, (1,), 45, shape="OVAL")
    assert angled.contains(1.2, 1.2, 45)
    assert not angled.contains(1.2, -1.2, 45)


def test_editor_lock_and_endpoint_reversal_survive_generated_projects(single, tmp_path):
    from shutil import copytree

    from eda_persona_layout.boardfit.verification import read_verified
    from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks

    folder = copytree(single[0].parent.parent, tmp_path / "edited")
    pcb = next(folder.rglob("*.epcb2"))
    index = next(folder.rglob("*.eprj3"))
    docs = parse_document_blocks(pcb.read_text("utf8"))
    block = docs[-1]
    uid, line = next((uid, b) for uid, b in block.active("LINE") if b["netName"] == "LEDK")
    for axis in ("X", "Y"):
        line["start" + axis], line["end" + axis] = line["end" + axis], line["start" + axis]
    line["locked"] = True
    pcb.write_text(serialize_document_blocks(docs), "utf8")
    original = project_hash(index)
    app = Studio(tmp_path / "review")
    draft = app.open_project(index, single[1])
    assert Eprj3IO.has_offline_routing(draft.design)
    preview = app.plan(draft, "固定其他器件，仅允许移动 C3", zones=[ZONE])
    assert "LEDK" in preview["protected_nets"]
    run = app.confirm(preview["id"])
    info = run["candidates"]["local"]
    assert "LEDK" in info["preserved_nets"]
    candidate, _ = read_verified(info["project"])
    assert dict(candidate._eprj3_source.main("PCB").active("LINE"))[uid] == line
    assert project_hash(index) == original
    # Adding an editor flag must not also excuse a real dimensional change.
    line["width"] += 10
    pcb.write_text(serialize_document_blocks(docs), "utf8")
    with pytest.raises(ValueError, match="几何不一致"):
        read_verified(index)


def test_noop_candidate_pcb_is_a_byte_copy(single, tmp_path):
    app = Studio(tmp_path)
    draft = app.open_project(*single)
    proposal = app.plan(draft, "锁定面板，禁止改动其他网络")
    run = app.confirm(proposal["id"])
    candidate = run["candidates"]["local"]
    assert candidate["moved"] == candidate["changed_nets"] == []
    assert (
        next(Path(candidate["project"]).rglob("*.epcb2")).read_bytes()
        == next(single[0].parent.rglob("*.epcb2")).read_bytes()
    )


def test_measured_missing_height_and_xy_restore_an_editable_legacy_copy(single, tmp_path):
    from shutil import copytree

    from eda_persona_layout.boardfit.store import StalePlan
    from eda_persona_layout.boardfit.verification import read_verified
    from eda_persona_layout.eda.component_dimensions import KEY
    from eda_persona_layout.eda.eprj3 import EXT, _parts
    from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
    from eda_persona_layout.web.boardfit import PanelWorkspace

    folder = copytree(single[0].parent.parent, tmp_path / "input")
    index = next(folder.rglob("*.eprj3"))
    pcb = next(folder.rglob("*.epcb2"))
    blocks = parse_document_blocks(pcb.read_text("utf8"))
    part = next(b for _, b, a in _parts(blocks[-1]) if a["Designator"] == "C3")
    old_height = part["metadata"][EXT].pop("height_mm")
    old_width = part["attrs"].pop("WidthMm")
    pcb.write_text(serialize_document_blocks(blocks), encoding="utf8")
    original_hash = project_hash(index)
    root = tmp_path / "output"
    ui = PanelWorkspace(root)
    draft = ui.handle("open", {"project": str(index)})
    original_c = next(p for p in draft["board"]["parts"] if p["ref"] == "C3")
    assert "待补录" in original_c["height_source"]
    assert any("C3" in info and "高度" in info for info in draft["notes"])
    with pytest.raises(ValueError, match="封装尺寸"):
        ui.handle("plan", {"draft": draft["id"], "text": "避开横梁", "zones": [ZONE]})
    assert not root.exists()

    shell = tmp_path / "dimensions.json"
    measured = {
        "C3": {
            "height_mm": old_height,
            "width_mm": old_width,
            "footprint_depth_mm": part["attrs"]["HeightMm"],
            "source": "自包含测试夹具原始尺寸",
        }
    }

    def record(data):
        shell.write_text(
            json.dumps({"component_measurements": data}, ensure_ascii=False), encoding="utf8"
        )

    record(measured)
    paths = {"project": str(index), "shell": str(shell)}
    restored = ui.handle("open", paths)
    assert any("自包含测试夹具原始尺寸" in info for info in restored["notes"])
    request = {"draft": restored["id"], "text": "保持原壳，避开横梁", "zones": [ZONE]}
    preview = ui.handle("plan", request)
    assert preview["original_conflict_refs"] == ["C3"]
    assert preview["component_measurements"] == measured
    assert not root.exists()
    record({"C3": {**measured["C3"], "height_mm": 0.5}})
    with pytest.raises(StalePlan):
        ui.handle("confirm", {"id": preview["id"]})
    assert not root.exists()

    record(measured)
    preview = ui.handle("plan", request)
    result = ui.handle("confirm", {"id": preview["id"]})
    candidate = result["candidates"]["local"]
    assert candidate["moved"] == ["C3"]
    saved, _ = read_verified(candidate["project"])
    assert saved.get_component("C3").height_mm == old_height
    assert saved.metadata[KEY] == measured
    assert project_hash(result["baseline"]["project"]) == project_hash(index) == original_hash
    # Even if the external measurement later disappears, the immutable review
    # uses its own sealed copy and cannot be applied against the new inputs.
    shell.unlink()
    new_ui = PanelWorkspace(root)
    view = new_ui.handle("detail", {"id": result["id"], "choice": "local"})
    for board in ("before", "after"):
        visible = next(p for p in view[board]["parts"] if p["ref"] == "C3")
        assert visible["height_source"] == measured["C3"]["source"]
        assert visible["z"] == old_height and visible["w"] == old_width
    assert new_ui.handle("resume", {"id": result["id"]})["stale"]
    with pytest.raises(StalePlan):
        new_ui.handle(
            "review", {"id": result["id"], "action": "accept", "generation": 0, "choice": "local"}
        )
    assert project_hash(index) == original_hash


def test_measured_values_must_not_contradict_recorded_or_override_pins(single, tmp_path):
    shell = tmp_path / "shell.json"
    for ref, values in [
        ("C3", {"height_mm": 2}),
        ("C3", {"height_mm": True}),
        ("C3", {"width_mm": 4}),
        ("C3", {"width_mm": 3, "footprint_depth_mm": 4}),
        ("C3", {"height_mm": 5.5, "source": "  "}),
        ("U3", {"height_mm": 1.5}),
        ("J1", {"edge": "right"}),
        ("C3", {"role": "led"}),
        ("C3", {"pins": [], "height_mm": 5.5}),
        ("C3", {"layer": "bottom"}),
    ]:
        shell.write_text(
            json.dumps({"component_measurements": {ref: {"source": "fixture", **values}}}),
            encoding="utf8",
        )
        with pytest.raises(ValueError, match=ref):
            Studio(tmp_path / "work").open_project(single[0], shell)
        assert not (tmp_path / "work").exists()
    shell.write_text(
        json.dumps({"component_measurements": {"J1": {"source": "fixture", "edge": "left"}}}),
        encoding="utf8",
    )
    loaded = Studio(tmp_path / "work").open_project(single[0], shell)
    assert loaded.items()["J1"]["edge"] == "left"
