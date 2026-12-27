"""An offline review can be rebuilt without a browser, EDA, or an archive."""

import json
import runpy
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.cases import run_cases
from eda_persona_layout.boardfit.store import file_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.web.b5_workspace import B5Workspace
from eda_persona_layout.web.server import B5_ASSETS

SCRIPT = Path(__file__).parents[1] / "scripts" / "boardfit_b5_report.py"
review = runpy.run_path(str(SCRIPT))


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    root = tmp_path_factory.mktemp("clean") / "trial"
    with format_edition(None):
        run_cases(root, "B5")
    return root


def decode(data):
    content = data.split("JSON.parse(", 1)[1].split(");\n", 1)[0]
    return json.loads(json.loads(content))


def test_page_is_independent_from_the_workspace(case, tmp_path):
    out = tmp_path / "review"
    out.mkdir()
    extra = out / "proof.txt"
    extra.write_text("本机证据", encoding="utf8")
    listing = tmp_path / "listing.json"
    listing.write_text(
        json.dumps(
            {
                "links": [{"path": extra.name, "title": "<svg>", "description": "辅助核对"}],
                "results": [["本机", "只读", "合成测试"]],
            }
        ),
        encoding="utf8",
    )
    entry = review["build"](case, out, index=listing)
    resources = out / review["ASSET_DIR"]
    html = entry.read_text("utf8")
    assert "connect-src 'none'" in html and "unsafe-inline" not in html
    assert "<svg>" not in html
    assert all(name in html and (resources / name).is_file() for name, _ in B5_ASSETS.values())
    raw = (resources / review["DATA"]).read_text("utf8")
    assert "</" not in raw and str(case).split("\\")[-1] + "\\\\" not in raw
    payload = decode(raw)
    assert payload["links"][0]["sha256"] == file_hash(extra)
    assert payload["links"][0]["title"] == "<svg>"
    assert not payload["catalogue"]["survey"]["full"]
    assert payload["ranking"]["counts"] == {"eligible": 3, "review": 1, "blocked": 3}
    assert "http://" not in raw and "https://" not in raw
    for key, state in payload["reviews"].items():
        assert state["synthetic"] and state["audit"]["passed"]
        assert "project" not in state["audit"]
        assert state["active_hash"] == state["baseline_hash"]
        assert all(r["status"] == "not_run" for r in state["formats"])
        assert state["historical_only"] == state["stale"] == (key != "shift")
        local = out / payload["artifacts"][key]["audit"]
        assert json.loads(local.read_text("utf8")) == state["audit"]
    files = json.loads((resources / "文件清单.json").read_text("utf8"))
    assert all(file_hash(out / name) == value for name, value in files.items())
    with pytest.raises(ValueError, match="已存在"):
        review["build"](case, out)
    assert file_hash(extra) == files[extra.name]
    assert not list(out.rglob("*.eprj3"))


@pytest.mark.parametrize(
    "name",
    ["../file.json", "/file.md", "x:external", "a%2Ffoo.txt", "p.eprj3", "a.html", "c/test.js"],
)
def test_link_is_confined_to_local_evidence(name, tmp_path):
    with pytest.raises(ValueError, match="相对资料"):
        review["attachment"](tmp_path, {"title": "t", "path": name, "description": "v"})


def test_data_remains_literal_and_round_trips_even_with_separators():
    data = {"label": "</script>\u2028x\u2029 & 原件", "__proto__": {"k": 1}}
    text = review["script"](data)
    assert not any(c in text for c in "<>&\u2028\u2029")
    assert decode(text) == data


def test_history_generation_does_not_authorize_an_old_trial(case):
    studio = B5Workspace(case / "B5")
    items = studio.handle("b5-history", {})["reviews"]
    for item in items:
        if item["status"] == "rejected":
            view = studio.handle("b5-resume", {"id": item["id"]})
            assert view["historical_only"] and view["audit"]["passed"]
            with pytest.raises(ValueError):
                studio.handle(
                    "b5-review",
                    {"id": item["id"], "generation": item["generation"], "action": "accept"},
                )


def test_mismatched_counts_cannot_silently_change_a_report(case, tmp_path):
    saved = case / "B5" / "comparison-cards.json"
    original = saved.read_bytes()
    rows = json.loads(original)
    rows["candidates"][0]["metrics"]["via_count"] += 1
    saved.write_text(json.dumps(rows), encoding="utf8")
    try:
        with pytest.raises(ValueError, match="比选资料"):
            review["build"](case, tmp_path / "tampered")
        assert not (tmp_path / "tampered" / review["ENTRY"]).exists()
    finally:
        saved.write_bytes(original)


def test_frozen_trace_experiment_uses_the_closed_test_copy(case, tmp_path):
    import csv
    from copy import deepcopy
    from itertools import combinations

    from eda_persona_layout.boardfit.b5_protection import snapshot_reference
    from eda_persona_layout.boardfit.store import project_hash

    source = next((case / "B5" / "fixture").rglob("*.eprj3"))
    before = project_hash(source)
    dirs = set(case.rglob("*"))
    out = tmp_path / "protections"
    review["build"](case, out, locks=True)
    assert project_hash(source) == before and set(case.rglob("*")) == dirs
    resources = out / review["ASSET_DIR"]
    payload = decode((resources / review["DATA"]).read_text("utf8"))
    data = payload["protection"]
    assert data == json.loads((resources / "locks.json").read_bytes())
    with (resources / "locks.csv").open(encoding="utf-8-sig", newline="") as stream:
        lines = list(csv.reader(stream))
    assert data["source_hash"] == before
    assert data["direct"] == ["CC1", "CC2", "GND", "SHIELD", "VBUS"]
    full = {tuple(n) for count in range(6) for n in combinations(data["direct"], count)}
    assert len(data["rows"]) == 32
    assert {tuple(r["protected"]) for r in data["rows"]} == full
    assert len(lines) == 225 and all(len(r) == len(lines[0]) for r in lines)
    assert {file.name for file in out.rglob("*.eprj3")} == set()
    needs = {"direct": set(), "negative": {"VBUS"}, "shift": {"CC1", "CC2", "VBUS"}}
    for row in data["rows"]:
        assert row["items"]["unknown"]["status"] == "review"
        for key in ("mismatch", "shoulder", "tall"):
            assert row["items"][key]["status"] == "blocked"
        for key, pads in needs.items():
            c = row["items"][key]
            assert c["collisions"] == sorted(pads.intersection(row["protected"]))
            if c["collisions"]:
                assert c["status"] == "blocked" and c["changed_nets"] is None
            else:
                assert c["status"] == "eligible" and c["changed_nets"] == sorted(pads)
        assert row["eligible"][0] == "direct"
    assert data["stats"]["decisions"] == {"eligible": 52, "review": 32, "blocked": 140}
    assert data["stats"]["denied_previews"] == 44
    shift = data["evidence"]["shift"]
    assert set(shift["disconnected"]) == {"CC1", "CC2"}
    assert len(shift["gaps"]) == 4 and shift["limit_mm"] == 0.26
    gap = next(r for r in shift["gaps"] if r["current"]["pad"] == "J1.B5")
    assert gap["prior"]["gap_mm"] == 0.325 and gap["current"]["gap_mm"] == -0.025
    assert gap["shortfall_mm"] == 0.285
    damaged = deepcopy(payload["reviews"])
    damaged["shift"]["audit"]["necessary_changes"]["required_nets"].pop()
    with pytest.raises(ValueError, match="必要变化网络"):
        snapshot_reference(payload["ranking"], damaged)


@pytest.mark.parametrize(
    "artifact,why",
    [
        ("teaching-measurement.json", "量测"),
        ("empty-measurement.json", "量测"),
        ("measurement-review.json", "量测"),
        ("unknown-denied.json", "拦截"),
        ("mismatch-denied.json", "拦截"),
        ("tall-denied.json", "拦截"),
        ("shoulder-denied.json", "拦截"),
        ("editable-readback.json", "编辑副本"),
        ("editor-content", "编辑副本"),
        ("new-drawing.svg", "编辑副本"),
        ("constraints.json", "编辑副本"),
        ("original-shell.json", "编辑副本"),
        ("handoff.json", "编辑副本"),
    ],
)
def test_recheck_more_than_the_main_candidate(case, tmp_path, artifact, why):
    folder = case / "B5"
    group = json.loads((case / "B5.json").read_bytes())["B5"]["evidence"]["groups"]["shift"]
    if artifact == "editor-content":
        p = Path(group["editable"]["project"])
    elif artifact in {"new-drawing.svg", "constraints.json", "original-shell.json", "handoff.json"}:
        p = Path(group["editable"]["project"]).parent.parent / artifact
    elif artifact == "editable-readback.json":
        p = folder / group["id"] / artifact
    else:
        p = folder / artifact
    prior = p.read_bytes()
    out = tmp_path / "should-not-exist"
    try:
        if artifact in {
            "editor-content",
            "new-drawing.svg",
            "constraints.json",
            "original-shell.json",
        }:
            p.write_bytes(prior + b"\n")
        else:
            changed = json.loads(prior)
            if artifact == "handoff.json":
                changed["generation"] += 1
            elif artifact.endswith("-denied.json"):
                changed["id"] = "f" * 32
            elif "measurement.json" in artifact:
                changed["opening"]["height_mm"] = 7
            elif artifact == "measurement-review.json":
                changed["copy"]["comparisons"].pop()
            else:
                changed["moved"] = []
            p.write_text(json.dumps(changed), encoding="utf8")
        with pytest.raises(ValueError, match=why):
            review["build"](case, out)
        assert not out.exists()
    finally:
        p.write_bytes(prior)


def test_verifier_regenerates_and_rejects_a_divergent_manifest(case, tmp_path, monkeypatch):
    from eda_persona_layout.boardfit import store

    root = tmp_path / "portable"
    entry = review["build"](case, root)
    assets = root / review["ASSET_DIR"]
    contents = assets / review["DATA"]
    ledger = assets / "文件清单.json"
    files = json.loads(ledger.read_bytes())
    snapshot = {
        p: (p.stat().st_mtime_ns, file_hash(p))
        for base in (case, root)
        for p in base.rglob("*")
        if p.is_file()
    }
    seen = []
    connect = store.sqlite3.connect

    def observe(database, *args, **kwargs):
        seen.append(str(database).rsplit("?", 1)[-1])
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(store.sqlite3, "connect", observe)
    receipt = review["verify"](case, root)
    assert receipt["files_checked"] == len(files)
    assert receipt["entry_sha256"] == file_hash(entry)
    assert receipt["manifest_sha256"] == file_hash(ledger)
    assert receipt["fixture_reviews"] == 3 and receipt["measurement_fields"] == 30
    assert all(p.stat().st_mtime_ns == t and file_hash(p) == v for p, (t, v) in snapshot.items())
    assert {p for base in (case, root) for p in base.rglob("*") if p.is_file()} == set(snapshot)
    contents.write_bytes(contents.read_bytes() + b"\n")
    files[contents.relative_to(root).as_posix()] = file_hash(contents)
    ledger.write_text(json.dumps(files), encoding="utf8")
    with pytest.raises(ValueError, match="本次读数"):
        review["verify"](case, root)
    assert seen and set(seen) == {"mode=ro"}


def test_file_set_does_not_follow_a_foreign_path_in_the_manifest(tmp_path):
    folder = tmp_path / review["ASSET_DIR"]
    folder.mkdir()
    ledger = folder / "文件清单.json"
    entry = tmp_path / review["ENTRY"]
    entry.write_text("test", encoding="utf8")
    known = {entry.name: file_hash(entry)}
    ledger.write_text(json.dumps({**known, "../nonexistent": "d" * 64}), encoding="utf8")
    with pytest.raises(ValueError, match="清单"):
        review["check_files"](tmp_path, known)
