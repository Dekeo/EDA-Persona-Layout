"""Generation evidence is checked against the documents without loading any model."""

import csv
import json
import shutil
from pathlib import Path

import pytest
from test_boardfit_b7_modules import SELECTION, WISH, brief, client_for
from test_boardfit_b7_terminals import selection
from typer.testing import CliRunner

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.cli import app
from eda_persona_layout.core.revision_meta import RevisionContext, build_revision_meta, sha256
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import (
    compact,
    parse_document_blocks,
    serialize_document_blocks,
)


@pytest.fixture(scope="module")
def output(tmp_path_factory):
    target = tmp_path_factory.mktemp("assembled") / "report"
    with client_for(SELECTION) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(brief(), target)
    assert result.ok
    return target


def payloads(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def encode(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")


def restamp(root):
    # Updating the outer file list must not silence substantive validation.
    meta = json.loads((root / "revision_meta.json").read_bytes())
    files = payloads(root)
    meta["raw_hashes"] = {k: sha256(files[k]) for k in meta["raw_hashes"]}
    encode(root / "revision_meta.json", meta)


def test_cli_is_offline_and_does_not_confuse_a_replay_with_a_model(output, monkeypatch):
    import eda_persona_layout.llm.circuit_gguf as gguf

    def forbidden(*args, **kwargs):
        pytest.fail("must not load weights")

    monkeypatch.setattr(gguf, "offline_model", forbidden)
    before = payloads(output)
    cmd = ["boardfit-check-generation", str(output), "--wish-text", WISH]
    for flags, ok in [([], True), (["--require-local"], False)]:
        r = CliRunner().invoke(app, cmd + flags)
        assert r.exit_code == int(not ok), r.output
        data = json.loads(r.output)
        assert data["passed"] is ok
        assert data["source"] == "synthetic" and not data["local_evidence"]
        if ok:
            assert data["response_verified"] and data["parts"] == 24
            assert data["terminals"] == 56 and data["logical_nets"] == 14
            assert data["method"] == "modules" and data["checks"]["copper"]
            assert data["response_sha256"] == sha256(json.dumps(SELECTION).encode())
    assert not check_generation(output, WISH + "。")["passed"]
    assert not check_generation(output / "Session", WISH)["passed"]
    assert before == payloads(output)


def test_raw_terminal_report_covered(tmp_path):
    with client_for(selection(), strategy="terminals") as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(brief(), tmp_path)
    assert result.ok
    data = check_generation(tmp_path, WISH)
    assert data["passed"], data
    assert data["method"] == "terminals"
    assert data["terminals"] == 56 and data["checks"]["schematic"]


@pytest.mark.parametrize(
    "filename",
    [
        "module_origin.json",
        "module_bom.csv",
        "workflow_trace.json",
        "design_snapshot.json",
        "critic_report.json",
        "revision_meta.json",
    ],
)
def test_missing_evidence_is_not_a_pass(tmp_path, output, filename):
    root = shutil.copytree(output, tmp_path / "other", ignore=shutil.ignore_patterns(filename))
    before = payloads(root)
    assert not check_generation(root, WISH)["passed"]
    assert before == payloads(root)


@pytest.mark.parametrize(
    "kind",
    [
        "source",
        "fallback",
        "response",
        "no_raw",
        "parts",
        "selection",
        "settings",
        "bom",
        "link",
        "request",
        "copper",
        "digest",
    ],
)
def test_restamped_inconsistencies_detected(tmp_path, output, kind):
    root = shutil.copytree(output, tmp_path / "other")
    origin = root / "module_origin.json"
    report = root / "workflow_trace.json"
    o, t = json.loads(origin.read_bytes()), json.loads(report.read_bytes())
    p = o["proposal"]
    call = o["model_call"]
    if kind == "source":
        o["input_sha256"] = "1" * 64
    if kind == "fallback":
        p["fallback"] = True
    if kind == "response":
        call["response_json"] += " "
    if kind == "no_raw":
        del call["response_json"]
    if kind == "parts":
        o["readback"]["R6"]["value"] = "150k"
    if kind == "selection":
        p["assembly"]["choices"]["timing_r"] = "150k"
    if kind == "settings":
        o["settings"]["temperature"] = 1
    if kind == "bom":
        bom = root / "module_bom.csv"
        with bom.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        next(r for r in rows if r[0] == "R6")[2] = "150k"
        with bom.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows)
    if kind == "link":
        p["assembly"]["links"]["emitter"] = ["R6"]
    if kind == "request":
        call["prompt_sha256"] = "2" * 64
    if kind == "copper":
        t["delivery"]["copper_verified"] = False
    if kind == "digest":
        o["files"].pop(next(iter(o["files"])))
    t["provider_info"]["generation"]["proposals"] = [p]
    t["provider_info"]["local_generation"] = {"calls": [call], "settings": o["settings"]}
    encode(origin, o)
    encode(report, t)
    restamp(root)
    before = payloads(root)
    data = check_generation(root, WISH)
    assert not data["passed"] and data["error"], data
    assert before == payloads(root)


def test_legacy_limited_proof_explicitly_omits_raw_check(tmp_path, output):
    root = shutil.copytree(output, tmp_path / "other")
    origin = root / "module_origin.json"
    report = root / "workflow_trace.json"
    o, t = json.loads(origin.read_bytes()), json.loads(report.read_bytes())
    o["version"] = 1
    del o["model_call"]["response_json"]
    del o["proposal"]["assembly"]["requested"]
    del t["delivery"]["disk_functions"]["isolated"]
    t["provider_info"]["generation"]["proposals"] = [o["proposal"]]
    t["provider_info"]["local_generation"]["calls"] = [o["model_call"]]
    encode(origin, o)
    encode(report, t)
    restamp(root)
    data = check_generation(root, WISH)
    assert data["passed"] and data["legacy"] and not data["response_verified"]
    assert not check_generation(root, WISH, require_local=True)["passed"]


def rebuild_index(root):
    path = root / "revision_meta.json"
    old = json.loads(path.read_bytes())
    context = RevisionContext(**{k: old[k] for k in RevisionContext.model_fields})
    files = {Path(k): v for k, v in payloads(root).items()}
    index = build_revision_meta(context, files)
    path.write_text(index.model_dump_json(), encoding="utf8")


@pytest.mark.parametrize(
    ("filename", "keys", "change"),
    [
        ("design_snapshot", ("components", 0, "pcb_rotation"), 90),
        ("design_snapshot", ("components", 0, "sch_rotation"), 90),
        ("design_snapshot", ("components", 0, "layer"), "bottom"),
        ("design_snapshot", ("components", 0, "height_mm"), 32),
        ("design_snapshot", ("board", "width_mm"), 78),
        ("design_snapshot", ("dfm", "min_copper_to_edge_mm"), 0.05),
        ("enclosure_spec", ("side_cutouts", 0, "center_along_edge_mm"), 12),
        ("enclosure_spec", ("top_windows", 0, "center_x_mm"), 10),
        ("enclosure_spec", ("outer_size_mm", 0), 85),
        ("critic_report", ("passed",), False),
        ("critic_report", ("layout_metrics", "overlap_pairs"), [["C2", "C3"]]),
        ("critic_report", ("title_block_intrusions",), ["D2"]),
        ("workflow_trace", ("delivery", "track_segments"), 0),
        ("workflow_trace", ("delivery", "via_count"), 1000),
        ("workflow_trace", ("delivery", "functional_review", "errors"), [{"failed": True}]),
    ],
)
def test_reindexed_geometry_and_diagnostics_must_match_the_board(
    tmp_path, output, filename, keys, change
):
    root = shutil.copytree(output, tmp_path / "mutable")
    path = root / f"{filename}.json"
    data = target = json.loads(path.read_bytes())
    for key in keys[:-1]:
        target = target[key]
    assert target[keys[-1]] != change
    target[keys[-1]] = change
    encode(path, data)
    rebuild_index(root)
    before = payloads(root)
    outcome = check_generation(root, WISH)
    assert not outcome["passed"] and outcome["error"], outcome
    assert before == payloads(root)


def alter_footprint(path, fault):
    blocks = parse_document_blocks(path.read_text(encoding="utf8"))
    lands = [p for b in blocks if b.doc_type == "FOOTPRINT" for _, p in b.active("PAD")]
    if fault == "drill":
        hole = next(p["hole"] for p in lands if p.get("hole") and not p.get("plated"))
        hole["width"] = hole["height"] = hole["width"] - 1.0
    elif fault in {"binding", "missing"}:
        pcb = next(b for b in blocks if b.doc_type == "PCB")
        header = next(r.header for r in pcb.records if r.header["type"] == "PAD_NET")
        index = json.loads(header["id"])
        assert index[3]
        index[3] = "different-pad" if fault == "binding" else ""
        header["id"] = compact(index)
    else:
        pad = next(p for p in lands if p["layerId"] == 1)
        if fault == "widen":
            pad["defaultPad"]["width"] += 0.25
        if fault == "move":
            pad["centerX"] += 200
        if fault == "layer":
            pad["layerId"] = 2
        if fault == "number":
            pad["num"] = "wrong-id"
    path.write_text(serialize_document_blocks(blocks), encoding="utf8")


@pytest.mark.parametrize(
    "fault", ["drill", "binding", "missing", "widen", "move", "layer", "number"]
)
def test_saved_lands_cannot_be_replaced_by_recomputed_ideal_pads(output, tmp_path, fault):
    root = shutil.copytree(output, tmp_path / "modified")
    path = next(root.rglob("*.epcb2"))
    alter_footprint(path, fault)
    origin = root / "module_origin.json"
    record = json.loads(origin.read_bytes())
    key = path.relative_to(root).as_posix()
    assert record["files"][key] != sha256(path.read_bytes())
    record["files"][key] = sha256(path.read_bytes())
    encode(origin, record)
    rebuild_index(root)
    before = payloads(root)
    checked = check_generation(root, WISH)
    assert not checked["passed"] and checked["error"], checked
    assert before == payloads(root)


def test_faulty_generated_footprint_blocks_publication(tmp_path, monkeypatch):
    original = Eprj3IO.write

    def wrong_binding(*args, **kwargs):
        project = original(*args, **kwargs)
        alter_footprint(next(project.rglob("*.epcb2")), "binding")
        return project

    monkeypatch.setattr(Eprj3IO, "write", staticmethod(wrong_binding))
    with client_for(SELECTION) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(brief(), tmp_path)
    assert not result.ok and "PAD_NET" in result.model_dump_json()
    assert not list(tmp_path.rglob("*.eprj3"))
    assert not list(tmp_path.rglob("module_origin.json"))
