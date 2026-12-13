"""v0.18 acceptance. Historical measurements come from the frozen, anonymised snapshots."""

import hashlib
import json
import random
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_v10_routing_workspace_desktop import serving
from typer.testing import CliRunner

from eda_persona_layout.cli import app
from eda_persona_layout.core.revision_diff import compare_revisions, load_revision_inputs
from eda_persona_layout.core.revision_meta import (
    META_FILE,
    RevisionContext,
    RevisionError,
    RevisionMeta,
    build_revision_meta,
    module_digests,
)
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
from eda_persona_layout.llm.settings import AppSettings, AppSettingsManager
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.web.workspace import diff_selection

FIXTURES = Path(__file__).parent / "fixtures" / "v18"
BASE = FIXTURES / "rev1_base"
BUG = FIXTURES / "rev2_jtest_bug"
MOVE = FIXTURES / "rev2_move_only"
SNAPSHOT = "design_snapshot.json"
SPEC = "enclosure_spec.json"
MOVED = [
    "C1",
    "C2",
    "C3",
    "C4",
    "C5",
    "J1",
    "J2",
    "Q1",
    "R1",
    "R2",
    "R3",
    "R4",
    "R5",
    "R6",
    "R7",
    "U1",
    "U2",
]
ENDPOINTS = [("GND", "J_TEST", "2"), ("VBUS", "J_TEST", "1")]


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def inputs(folder, rev=2):
    return load_revision_inputs(folder, rev, direct=True)


def compare(folder):
    return compare_revisions(inputs(BASE, 1), inputs(folder))


def hashes(folder):
    return {
        p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in folder.rglob("*")
        if p.is_file() and "diffs" not in p.relative_to(folder).parts
    }


def test_18_01_same_snapshot_shuffled_order_is_zero_diff(tmp_path):
    shuffled = read(BASE / SNAPSHOT)
    rng = random.Random(18)
    rng.shuffle(shuffled["components"])
    rng.shuffle(shuffled["nets"])
    for net in shuffled["nets"]:
        rng.shuffle(net["nodes"])
    for part in shuffled["components"]:
        rng.shuffle(part["pins"])
    rng.shuffle(shuffled["metadata"]["routing"]["tracks"])
    shuffled["metadata"]["created_at"] = 42
    enclosure = read(BASE / SPEC)
    rng.shuffle(enclosure["top_windows"])
    rng.shuffle(enclosure["mounting_bosses"])
    write(tmp_path / SNAPSHOT, shuffled)
    write(tmp_path / SPEC, enclosure)
    report = compare(tmp_path)
    assert report.base_hash != report.target_hash
    assert not any(report.summary_counts.values())
    assert not report.recommended_rechecks and not report.missing_inputs
    assert not report.routing["copper_equivalence_verified"]
    assert report.model_dump_json() == compare(tmp_path).model_dump_json()

    def digests(folder):
        design = inputs(folder).design
        return module_digests(design, read(folder / SPEC), design.metadata["routing"])

    assert digests(tmp_path) == digests(BASE)


def test_18_02_mock_jtest_fixture_detects_added_part_and_endpoints():
    a, b = inputs(BASE, 1), inputs(BUG)
    assert len(a.design.components) == 24 and len(b.design.components) == 25
    forward, reverse = compare_revisions(a, b), compare_revisions(b, a)
    assert forward.added == reverse.removed == ["J_TEST"]
    assert forward.removed == reverse.added == []
    assert forward.endpoints_added == reverse.endpoints_removed == ENDPOINTS
    assert forward.endpoints_removed == reverse.endpoints_added == []
    details = forward.components["added_details"]
    assert details == reverse.components["removed_details"]
    assert details[0]["ref"] == "J_TEST" and details[0]["package"] == "HDR-1x2"
    assert details[0]["lcsc_status"] == "missing" and details[0]["assembly"] == "fitted"
    assert forward.electrical["base_endpoint_count"] == 56
    assert forward.electrical["target_endpoint_count"] == 58
    for diff in (forward, reverse):
        assert diff.electrical["base_net_count"] == diff.electrical["target_net_count"] == 14
        for name in ("added", "removed"):
            assert getattr(diff, name) == diff.components[name]
            assert diff.summary_counts[name] == len(diff.components[name + "_details"])
            key = "endpoints_" + name
            assert getattr(diff, key) == diff.electrical[key]
            assert diff.summary_counts[key] == len(getattr(diff, key))
        assert {c["check"] for c in diff.recommended_rechecks if c["reason"]} == {
            "netlist_erc",
            "schematic_review",
            "bom_cost",
            "pcb_layout_drc",
            "enclosure_cutouts",
            "gerber_pnp",
        }


def test_18_03_j1_edge_change_and_cutout_diff():
    report = compare(BUG)
    assert report.edge_changes == [{"ref": "J1", "from": "left", "to": "right"}]
    assert report.layout["edge_changes"] == report.edge_changes
    assert report.layout["edge_preference_changes"] == [{"ref": "J1", "from": "any", "to": "right"}]
    assert report.moved_count == report.layout["moved_count"] == 17
    assert [m["ref"] for m in report.layout["moved"]] == MOVED
    j1 = next(m for m in report.layout["moved"] if m["ref"] == "J1")
    assert j1["old"]["edge_preference"] == "any"  # Physical left side is in the spec.
    assert j1["dx_mm"] == 61.1 and j1["dy_mm"] == pytest.approx(-6.9466666667)
    assert j1["d_rot_deg"] == 180 and not j1["layer_changed"]
    assert report.structure["status"] == "compared"
    side = report.structure["side_cutouts"]
    assert not side["removed"]
    assert [(s["designator"], s["edge"]) for s in side["added"]] == [("J_TEST", "right")]
    (changed,) = side["modified"]
    assert changed["designator"] == "J1"
    assert changed["changes"]["edge"] == {"old": "left", "new": "right"}
    assert changed["changes"]["center_along_edge_mm"]["old"] == 24
    assert changed["changes"]["center_along_edge_mm"]["new"] == pytest.approx(17.0533333333)
    assert not any(report.structure["top_windows"].values())
    assert not any(report.structure["mounting_bosses"].values())
    assert report.routing["base"] == {"track_segments": 203, "via_count": 31, "unrouted_pairs": 0}
    assert report.routing["delta"] == {"track_segments": 41, "via_count": -5, "unrouted_pairs": 0}
    assert report.routing["copper_equivalence_verified"] is False


def test_18_04_move_only_fixture_marks_confirmation_not_violation():
    report = compare(MOVE)
    assert report.added == report.removed == report.components["modified"] == []
    assert report.endpoints_added == report.endpoints_removed == []
    assert report.moved_count == 16
    assert [m["ref"] for m in report.layout["moved"]] == [r for r in MOVED if r != "U1"]
    assert all(m["needs_confirmation"] is True for m in report.layout["moved"])
    assert "violation" not in report.model_dump_json()
    assert report.summary_counts["side_cutouts_modified"] == 1
    assert report.summary_counts["side_cutouts_added"] == 0
    assert report.routing["target"] == {"track_segments": 253, "via_count": 25, "unrouted_pairs": 0}
    assert "bom_cost" not in [item["check"] for item in report.recommended_rechecks]


def test_18_05_board_resize_and_360_degree_angle_normalization(tmp_path):
    data = read(BASE / SNAPSHOT)
    data["board"]["width_mm"] = 80
    part = next(c for c in data["components"] if c["designator"] == "J1")
    assert part["pcb_rotation"] == 0
    part["pcb_rotation"] = 360
    write(tmp_path / SNAPSHOT, data)
    write(tmp_path / SPEC, read(BASE / SPEC))
    layout = compare(tmp_path).layout
    assert layout["delta_width_mm"] == 10 and layout["delta_height_mm"] == 0
    assert layout["target_board"]["height_mm"] == 48 and layout["moved_count"] == 0
    data["board"]["origin"] = {"x": -5, "y": 3}
    for c in data["components"]:
        c["pcb_pos"]["x"] -= 5
        c["pcb_pos"]["y"] += 3
    part["pcb_rotation"] = 359.999
    part["pcb_pos"]["x"] += 0.001
    write(tmp_path / SNAPSHOT, data)
    assert not compare(tmp_path).moved_count
    part["pcb_rotation"] = -12.25
    part["layer"] = "bottom"
    write(tmp_path / SNAPSHOT, data)
    layout = compare(tmp_path).layout
    assert layout["origin_shift"] == {"dx_mm": -5, "dy_mm": 3}
    assert layout["layer_flips"] == [{"ref": "J1", "from": "top", "to": "bottom"}]
    (change,) = layout["moved"]
    assert change["layer_changed"] and change["d_rot_deg"] == 12.25
    assert change["new"]["rotation_deg"] == 347.75


def test_18_06_missing_enclosure_and_bare_board_status(tmp_path):
    data = read(BASE / SNAPSHOT)
    write(tmp_path / SNAPSHOT, data)
    report = compare(tmp_path)
    assert report.structure["status"] == "missing_input"
    assert report.missing_inputs == ["v2: enclosure_spec.json"]
    assert not any(report.structure["side_cutouts"].values())
    data["metadata"]["include_enclosure"] = False
    write(tmp_path / SNAPSHOT, data)
    report = compare(tmp_path)
    assert report.structure["status"] == "mode_changed"
    assert not report.missing_inputs
    write(tmp_path / SPEC, {"mode": "bare_board"})
    bare = compare_revisions(inputs(tmp_path, 1), inputs(tmp_path))
    assert bare.structure["status"] == "not_applicable" and not bare.missing_inputs


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    settings = AppSettingsManager(tmp_path / "private" / "settings.json")
    settings.save(AppSettings(lceda_edition="international", auto_open_in_eda=False))
    return {
        "output_root": tmp_path / "runs",
        "settings_manager": settings,
        "manager": ProviderStoreManager(tmp_path / "private" / "providers.json"),
    }


def legacy_session(root, name, target):
    folder = root / name
    shutil.copytree(BASE, folder)
    shutil.copytree(target, folder / "rev_2")
    for version in (folder, folder / "rev_2"):
        write(version / "workflow_trace.json", {"ok": True, "traces": []})
    write(folder / "ui_summary.json", {"latest_revision": 2})
    return folder


def test_18_07_duplicate_designator_missing_rev_and_cross_session_blocked(workspace):
    root = workspace["output_root"]
    first = legacy_session(root, "first", BUG)
    second = legacy_session(root, "second", MOVE)
    original = hashes(first)
    with serving(**workspace) as client:
        url = "/api/runs/first/diff"

        def error(endpoint, code):
            response = client.get(endpoint)
            assert response.status_code in {400, 404}
            assert response.json()["code"] == code
            assert response.json()["error"]
            return response.json()["error"]

        assert client.get(url).json()["diff"]["added"] == ["J_TEST"]
        assert hashes(first) == original and not (first / META_FILE).exists()
        error("/api/runs/absent/diff", "run_not_found")
        error("/api/runs/%2e%2e%2fsecond/diff", "invalid_run_id")
        error(url + "?base=3", "revision_not_found")
        error(url + "?target=3", "revision_not_found")
        error(url + "?target=1", "revision_not_found")
        for query in ("base=0", "target=second/2", "base=1&base=2", "target=", "target=-1"):
            error(url + "?" + query, "invalid_revision")
        error(url + "?base=1&target=2&target_run_id=second", "invalid_query")
        error(url + "?download=2", "invalid_query")
        for rev, folder in ((1, first), (2, first / "rev_2")):
            snapshot = folder / SNAPSHOT
            data = read(snapshot)
            data["components"].append(
                next(c for c in data["components"] if c["designator"] == "J1")
            )
            write(snapshot, data)
            message = error(url, "duplicate_designator")
            assert "J1" in message and f"v{rev}" in message
            data["components"].pop()
            write(snapshot, data)
        # A physically copied revision from a different run must not be accepted either.
        meta = RevisionMeta(
            run_id=second.name,
            rev=2,
            parent_rev=1,
            generation_mode="revise",
            ok=True,
            exit_code=0,
            created_at=1.0,
            include_enclosure=True,
            raw_hashes={},
            module_digests={},
            checks={},
        )
        write(first / "rev_2" / META_FILE, meta.model_dump())
        error(url, "revision_mismatch")
        (first / "rev_2" / META_FILE).unlink()
        (first / "rev_2" / SNAPSHOT).unlink()
        assert "v2" in error(url, "missing_inputs")


def test_18_08_restart_persistence_readonly_and_cache_invalidation(workspace, monkeypatch):
    with serving(**workspace) as client:
        initial = client.post(
            "/api/wish",
            json={
                "wish_text": "做一块锂电池供电的 555 呼吸灯板，支持 Type-C 充电",
                "model_mode": "mock",
                "include_enclosure": True,
            },
        ).json()
        assert initial["ok"]
        root = Path(initial["output_dir"])
        url = "/api/runs/" + initial["run_id"]
        revised = client.post(
            url + "/chat",
            json={
                "message": "不要增加测试排针，只把 USB-C 移到右边缘",
                "include_enclosure": True,
            },
        ).json()
        assert revised["ok"]
        for rev, folder in ((1, root), (2, root / "rev_2")):
            meta = RevisionMeta.model_validate_json((folder / META_FILE).read_bytes())
            assert meta.run_id == root.name and meta.rev == rev
            assert meta.parent_rev == (None if rev == 1 else 1)
            assert meta.generation_mode == ("wish" if rev == 1 else "revise")
            assert meta.ok and meta.status == "candidate" and meta.include_enclosure
            assert (
                set(meta.checks)
                == set(meta.module_digests)
                == {
                    "schematic",
                    "placement",
                    "structure",
                    "routing",
                }
            )
            assert all(c.reason for c in meta.checks.values())
            assert META_FILE not in meta.raw_hashes
            assert any(p.endswith(".eprj3") for p in meta.raw_hashes)
            assert {SNAPSHOT, SPEC, "workflow_trace.json"} <= meta.raw_hashes.keys()
            for name, value in meta.raw_hashes.items():
                assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == value
            assert revised["revisions"][rev - 1]["snapshot_hash"] == meta.raw_hashes[SNAPSHOT]
        before = hashes(root)
        result = client.get(url + "/diff").json()
        assert set(result) == {"diff", "base_previews", "target_previews", "download_url"}
        report = result["diff"]
        assert (report["base_rev"], report["target_rev"]) == (1, 2)
        assert not report["integrity_warnings"] and not report["missing_inputs"]
        assert result["download_url"] == url + "/diff?base=1&target=2&download=1"
        for side in ("base_previews", "target_previews"):
            assert set(result[side]) == {"sch_preview", "pcb_preview", "enclosure_preview"}
            for link in result[side].values():
                assert link.startswith("/api/artifact?path=") and client.get(link).is_success
        assert result["base_previews"] != result["target_previews"]
        downloaded = client.get(result["download_url"])
        assert downloaded.json() == report
        assert (
            downloaded.headers["content-disposition"]
            == 'attachment; filename="revision_diff_v1_to_v2.json"'
        )
        cache = root / "diffs/diff_v1_to_v2.json"
        assert read(cache) == report and hashes(root) == before

    with serving(**workspace) as client:
        assert client.get(url).json()["revisions"] == revised["revisions"]
        with monkeypatch.context() as hit:

            def no_recompute(*args):
                pytest.fail("Matching cache should have been reused")

            hit.setattr("eda_persona_layout.web.workspace.compare_revisions", no_recompute)
            assert client.get(url + "/diff?base=1&target=2").json() == result
        assert hashes(root) == before
        snapshot = root / "rev_2" / SNAPSHOT
        data = read(snapshot)
        next(p for p in data["components"] if p["designator"] == "J1")["value"] = "edited"
        write(snapshot, data)
        edited = hashes(root)
        updated = client.get(url + "/diff").json()["diff"]
        assert updated["base_hash"] == report["base_hash"]
        assert updated["target_hash"] != report["target_hash"]
        assert any(
            w.startswith("cached_diff_invalidated: target_rev")
            for w in updated["integrity_warnings"]
        )
        assert any(
            m["ref"] == "J1" and m["changes"]["value"]["new"] == "edited"
            for m in updated["components"]["modified"]
        )
        assert hashes(root) == edited and read(cache) == updated
        snapshot.unlink()
        without_snapshot = hashes(root)
        fallback = client.get(url + "/diff").json()["diff"]
        assert fallback["target_source"] == "eprj3_readback"
        assert fallback["endpoints_added"] == report["endpoints_added"]
        assert fallback["moved_count"] == report["moved_count"]
        assert hashes(root) == without_snapshot
        index = next(root.glob("*/*.eprj3"))
        index.write_bytes(index.read_bytes() + b" ")
        fresh = client.get(url + "/diff").json()["diff"]
        assert fresh["base_hash"] != fallback["base_hash"]
        assert any(
            w.startswith("cached_diff_invalidated: base_rev") for w in fresh["integrity_warnings"]
        )


def test_field_changes_dnp_holes_and_rename_hints(tmp_path):
    data = read(BASE / SNAPSHOT)
    parts = {c["designator"]: c for c in data["components"]}
    parts["J1"]["designator"] = "USB1"
    for net in data["nets"]:
        for node in net["nodes"]:
            if node[0] == "J1":
                node[0] = "USB1"
    parts["R1"].update(name="new name", lcsc_part="C123", attributes={"DNP": "yes"})
    data["metadata"]["dnp_refs"] = ["R2"]
    parts["H1"]["role"] = "other"
    write(tmp_path / SNAPSHOT, data)
    report = compare(tmp_path)
    assert report.removed == ["J1"] and report.added == ["USB1"]
    assert report.components["possible_renames"] == [{"from": "J1", "to": "USB1"}]
    changed = {m["ref"]: m["changes"] for m in report.components["modified"]}
    assert changed["R1"]["lcsc_status"] == {"old": "missing", "new": "present"}
    assert changed["R1"]["name"]["new"] == "new name"
    assert changed["R1"]["assembly"] == changed["R2"]["assembly"] == {"old": "fitted", "new": "dnp"}
    assert changed["H1"]["assembly"]["old"] == "mounting_hole"

    data = read(BASE / SNAPSHOT)
    next(n for n in data["nets"] if n["net_name"] == "VBUS")["net_name"] = "USB_POWER"
    data["metadata"].pop("routing")
    write(tmp_path / SNAPSHOT, data)
    report = compare(tmp_path)
    assert report.electrical["net_rename_hints"] == {"VBUS": "USB_POWER"}
    assert report.endpoints_added and report.endpoints_removed
    assert report.routing["status"] == "unverified"
    assert not report.routing["copper_equivalence_verified"]
    write(
        tmp_path / "workflow_trace.json",
        {"delivery": {"track_segments": 205, "via_count": 31, "unrouted_pairs": [["a", "b"]]}},
    )
    assert compare(tmp_path).routing["delta"] == {
        "track_segments": 2,
        "via_count": 0,
        "unrouted_pairs": 1,
    }


def test_windows_bosses_and_cutout_sizes(tmp_path):
    spec = read(BASE / SPEC)
    spec["side_cutouts"][0]["width_mm"] += 1
    spec["side_cutouts"][0]["height_mm"] += 1
    spec["top_windows"][0]["kind"] = "other"
    spec["mounting_bosses"][0]["hole_diameter_mm"] += 0.1
    write(tmp_path / SPEC, spec)
    write(tmp_path / SNAPSHOT, read(BASE / SNAPSHOT))
    changes = compare(tmp_path).structure
    assert set(changes["side_cutouts"]["modified"][0]["changes"]) == {"width_mm", "height_mm"}
    assert len(changes["top_windows"]["added"]) == len(changes["top_windows"]["removed"]) == 1
    assert "hole_diameter_mm" in changes["mounting_bosses"]["modified"][0]["changes"]


def test_publication_requires_complete_evidence_and_strict_metadata():
    context = RevisionContext(run_id="run", rev=1, parent_rev=None, generation_mode="wish")
    trace = {"ok": True, "traces": [], "delivery": {"include_enclosure": False}}
    files = {
        Path("critic_report.json"): b"{}",
        Path("workflow_trace.json"): json.dumps(trace).encode(),
    }
    with pytest.raises(ValueError, match="Incomplete"):
        build_revision_meta(context, files)
    trace.update(ok=False, exit_code=3)
    files[Path("workflow_trace.json")] = json.dumps(trace).encode()
    meta = build_revision_meta(context, files)
    assert meta.checks["structure"].status == "not_applicable"
    assert all(c.status != "passed" for c in meta.checks.values())
    for changes in ({"ok": "false"}, {"unexpected": 1}, {"checks": {"routing": {"status": "ok"}}}):
        with pytest.raises(ValidationError):
            RevisionMeta.model_validate(meta.model_dump() | changes)
    revisions = [{"rev": i, "ok": i == 1} for i in (1, 2, 4)]
    assert diff_selection(revisions, {}) == (revisions[0], revisions[-1])
    assert diff_selection(revisions[1:], {}) == (revisions[1], revisions[-1])


def test_cli_matches_report_and_rejects_writes_to_inputs(tmp_path):
    runner = CliRunner()
    args = ["diff-revisions", str(BASE), str(BUG)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    report = compare(BUG).model_dump(mode="json")
    assert json.loads(result.stdout) == report
    reverse = runner.invoke(app, ["diff-revisions", str(BUG), str(BASE)])
    assert json.loads(reverse.stdout) == compare_revisions(inputs(BUG), inputs(BASE, 1)).model_dump(
        mode="json"
    )
    out = tmp_path / "diff.json"
    assert runner.invoke(app, args + ["--out", str(out)]).exit_code == 0
    assert read(out) == report
    copy = tmp_path / "copy"
    shutil.copytree(BASE, copy)
    original = hashes(copy)
    result = runner.invoke(
        app, ["diff-revisions", str(copy), str(MOVE), "--out", str(copy / SNAPSHOT)]
    )
    assert result.exit_code != 0 and hashes(copy) == original
    missing = inputs(tmp_path)
    assert missing.source == "missing" and missing.missing_inputs
    with pytest.raises(RevisionError, match="v2"):
        compare_revisions(inputs(BASE, 1), missing)


def test_readback_preserves_non_cardinal_angles_and_falls_back_from_bad_snapshot(tmp_path):
    base = inputs(BASE, 1)
    project = Eprj3IO.write(base.design, tmp_path)
    pcb = next(project.rglob("*.epcb2"))
    blocks = parse_document_blocks(pcb.read_text(encoding="utf-8"))
    body = next(
        body for _, body in blocks[-1].active("COMPONENT") if body["attrs"]["Designator"] == "J1"
    )
    body["angle"] = 12.25
    pcb.write_text(serialize_document_blocks(blocks), encoding="utf-8")
    write(tmp_path / SPEC, read(BASE / SPEC))
    (tmp_path / SNAPSHOT).write_text("{", encoding="utf-8")
    before = hashes(tmp_path)
    report = compare(tmp_path)
    assert report.target_source == "eprj3_readback"
    assert not report.endpoints_added and not report.endpoints_removed
    (item,) = report.layout["moved"]
    assert item["ref"] == "J1" and item["new"]["rotation_deg"] == 12.25
    assert item["dist_mm"] == 0 and item["d_rot_deg"] == 12.25
    assert hashes(tmp_path) == before


def test_partial_publication_is_ignored_without_rewriting_legacy_history(workspace):
    session = legacy_session(workspace["output_root"], "archive", MOVE)
    for rev in (3, 4):
        partial = session / f"rev_{rev}"
        partial.mkdir()
        write(partial / "workflow_trace.json", {"ok": True, "traces": []})
    write(partial / META_FILE, {"rev": 4})
    before = hashes(session)
    with serving(**workspace) as client:
        url = "/api/runs/archive"
        assert [v["rev"] for v in client.get(url).json()["revisions"]] == [1, 2]
        assert client.get(url + "/diff?target=3").status_code == 404
        assert client.get(url + "/diff?target=4").status_code == 404
        assert client.get(url + "/diff").json()["diff"]["target_rev"] == 2
    assert hashes(session) == before


def test_changed_unrouted_pairs_with_equal_totals():
    a, b = inputs(BASE, 1), inputs(BASE)
    a.design.metadata["routing"]["unrouted_pairs"] = [["GND", "R1.1", "C1.2"]]
    b.design.metadata["routing"]["unrouted_pairs"] = [["GND", "R1.1", "C2.2"]]
    report = compare_revisions(a, b)
    assert report.routing["delta"]["unrouted_pairs"] == 0
    assert report.routing["unrouted_pairs_added"] == [("GND", "R1.1", "C2.2")]
    assert report.routing["unrouted_pairs_removed"] == [("GND", "R1.1", "C1.2")]
    assert "pcb_layout_drc" in [c["check"] for c in report.recommended_rechecks]
