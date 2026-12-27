"""Rebuild the frozen, same-board comparison without a client or external data."""

import csv
import json
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.cases import run_cases
from eda_persona_layout.boardfit.store import file_hash, project_hash
from eda_persona_layout.boardfit.verification import format_edition


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    root = tmp_path_factory.mktemp("benchmark")
    with pytest.MonkeyPatch.context() as m, format_edition(None):
        m.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
        import boardfit_b5_benchmark as compare
        import boardfit_b5_report as page

        cases = run_cases(root / "cases")
        b5 = run_cases(root / "trial", "B5")
        yield root, cases, b5, compare, page


def test_same_pose_link_and_unrelated_network_denominators(samples, tmp_path):
    root, cases, b5, compare, page = samples
    entry = page.build(root / "trial", tmp_path / "report", cases=root / "cases")
    raw = (entry.parent / page.ASSET_DIR / page.DATA).read_text("utf8")
    contents = json.loads(json.loads(raw.split("JSON.parse(", 1)[1].split(");\n", 1)[0]))
    report = contents["comparison"]
    assert str(root) not in json.dumps(report, ensure_ascii=False)
    assert report["synthetic"] and report["physical_fit"] is report["native_delta"] is None
    groups = report["groups"]
    for k, g in groups.items():
        assert len({r["frozen_sha256"] for r in g["modes"].values()}) == 1
        assert g["before"]["unrouted_pairs"] == 0
        for row in g["modes"].values():
            assert not row["unrouted_pairs"]
            assert len(row["changed_nets"]) + len(row["preserved_nets"]) == row["net_count"]
            assert len(row["projection"]["parts"]) == len(g["before"]["projection"]["parts"])
            assert len(row["projection"]["vias"]) == row["via_count"]
            if k in cases:
                assert row["source"] == "saved"
                assert row["opening"]["worst_remaining_mm"] is None
                candidate = cases[k]["run"]["candidates"][row["mode"]]
                assert project_hash(candidate["project"]) == row["project_sha256"]
                assert candidate["track_length_mm"] == row["track_length_mm"]
    b = groups["B2"]
    assert b["initial_refs"] == ["C3"] and b["initial_nets"] == ["GND", "RAMP"]
    modes = b["modes"]
    local, full, again = (modes[k] for k in ("local", "full", "retrace"))
    assert local["poses_sha256"] == again["poses_sha256"] != full["poses_sha256"]
    assert local["moved"] == again["moved"] == ["C3"]
    assert local["other_nets"] == [] and again["other_nets"] == ["LEDK"]
    assert full["other_nets"] == [] and len(full["outside_original_nets"]) == 12
    assert local["opening"]["closest_zone"] == {"gap_mm": 0.1, "kind": "xy", "ref": "C3"}
    assert local["opening"]["nominal_min_mm"] == 0.2
    for key, v in b5["B5"]["evidence"]["groups"].items():
        g = groups["B5-" + key]
        local = g["modes"]["local"]
        alt = g["modes"]["redraw"]
        assert g["model"] == v["model"]
        assert local["equals_lower_bound"] and local["project_sha256"] == v["candidate_hash"]
        assert local["opening"] == alt["opening"]
        assert alt["poses_sha256"] == local["poses_sha256"]
        assert alt["status"] == "comparison_only" and alt["source"] == "in_memory"
        assert "project_sha256" not in alt
        assert sorted(alt["not_necessary"] + local["changed_nets"]) == alt["changed_nets"]
        assert not set(alt["changed_nets"]) & set(g["protected"])
        assert local["opening"]["worst_remaining_mm"] == pytest.approx(0.05)
    assert groups["B5-shift"]["modes"]["redraw"]["not_necessary"] == ["GND", "SHIELD"]
    compare.write(tmp_path / "export", report)
    with (tmp_path / "export" / "comparison.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == sum(len(g["modes"]) for g in groups.values())
    assert all(row["未布通"] == "0" and row["冻结 SHA-256"] for row in rows)
    assert not list(tmp_path.rglob("*.eprj3"))


def test_readback_rejects_mismatched_frozen_scope(samples):
    root, cases, _, compare, _ = samples
    folder = root / "cases" / "B2"
    rid = cases["B2"]["run"]["id"]
    record = folder / rid / "constraints.json"
    checksum = file_hash(record)
    original = record.read_bytes()
    data = json.loads(original)
    data["poses"]["J1"]["x"] += 0.001
    try:
        record.write_text(json.dumps(data), "utf-8")
        with pytest.raises(ValueError, match="约束"):
            compare.trial(folder, rid, "B2")
    finally:
        record.write_bytes(original)
    assert file_hash(record) == checksum


def test_wrong_summary_cannot_substitute_a_different_board(samples):
    root, _, _, compare, _ = samples
    record = root / "trial" / "B5.json"
    original = record.read_bytes()
    data = json.loads(original)
    groups = data["B5"]["evidence"]["groups"]
    groups["direct"]["id"] = groups["shift"]["id"]
    try:
        record.write_text(json.dumps(data), "utf-8")
        with pytest.raises(ValueError, match="原板或资料"):
            compare.compare(b5=root / "trial")
    finally:
        record.write_bytes(original)
    with pytest.raises(ValueError, match="评审编号"):
        compare.trial(root / "trial" / "B5", "../B5", "B5-shift")
