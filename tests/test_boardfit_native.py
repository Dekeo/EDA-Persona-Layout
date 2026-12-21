"""Native desktop evidence must be complete, isolated, and bound to a review."""

import json
from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from math import dist
from pathlib import Path
from shutil import copytree
from threading import Barrier
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit import native_check as native
from eda_persona_layout.boardfit import verification
from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import StalePlan, file_hash, project_hash
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.units import mm_to_pcb_mil
from eda_persona_layout.eda import offline_session as desktop
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.web.boardfit import PanelWorkspace


@pytest.mark.parametrize("invalid", [3, False, None, "0"])
def test_parallel_format_validator_preserves_identity_and_strict_errors(
    tmp_path, monkeypatch, invalid
):
    pair = Barrier(2, timeout=6)
    checked = []

    def validate(self, path):
        assert not self.dry_run
        checked.append(path.name)
        pair.wait()
        return SimpleNamespace(
            ok=True,
            dry_run=False,
            format_summary={"error": 0 if path.suffix == ".esch2" else invalid},
        )

    monkeypatch.setattr(verification, "discover_lceda_executable", lambda: "standin")
    monkeypatch.setattr(LcedaCliBridge, "validate_file_official", validate)
    for name in ("B.epcb2", "A.esch2", "other.ecfg"):
        (tmp_path / name).write_bytes(name.encode())
    a, b = verification.official(tmp_path)
    assert sorted(checked) == ["A.esch2", "B.epcb2"]
    assert a["file"] == "A.esch2" and a["status"] == "passed"
    assert b["file"] == "B.epcb2" and b["status"] == "failed"
    assert b["errors"] == invalid and b["sha256"] == file_hash(tmp_path / "B.epcb2")


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    studio = Studio(tmp_path_factory.mktemp("native"))
    with pytest.MonkeyPatch.context() as m:
        m.setattr(
            "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
        )
        draft = studio.open_template("single", reuse=True)
        plan = studio.plan(draft, "原壳避开横梁", zones=[B_ZONE])
        record = studio.confirm(plan["id"])
    return studio.root, record


def fake(design):
    endpoints = []
    pads = defaultdict(list)
    for net in design.nets:
        for ref, pin in net.nodes:
            endpoints.append([ref + "-" + pin, net.net_name])
            pads[ref].append([pin, net.net_name])
    parts = [
        {
            "ref": c.designator,
            "pads": pads[c.designator],
            "layer": 1 if c.layer == "top" else 2,
            "x": mm_to_pcb_mil(c.pcb_pos.x),
            "y": mm_to_pcb_mil(c.pcb_pos.y),
            "angle": c.pcb_rotation,
        }
        for c in design.components
    ]
    lengths = defaultdict(float)
    for t in Eprj3IO.read_copper(design)["tracks"]:
        lengths[t["net"]] += mm_to_pcb_mil(dist(t["start"], t["end"]))
    lines = {"status": "active", "count": 0, "nets": [], "more": False}
    channels = [[p["ref"], f"$1I{i}"] for i, p in enumerate(parts, 1)]
    return {
        "offline": True,
        "version": "test",
        "passed": True,
        "erc": {"details": [], "passed": True},
        "drc": {
            "state": "passed",
            "totalCount": 0,
            "failedItems": 0,
            "violations": [],
            "groups": [{"name": "Connection Error", "count": 0}],
        },
        "sheet": endpoints,
        "board": deepcopy(endpoints[::-1]),
        "channels": {"sheet": channels, "board": deepcopy(channels[::-1])},
        "lengths": [list(v) for v in lengths.items()],
        "parts": parts,
        "overlaps": {"checkedCount": len(parts), "overlaps": [], "uncheckedComponents": []},
        "before": lines,
        "after": dict(lines),
    }


@pytest.fixture
def measured(project):
    design = Eprj3IO.read(Path(project[1]["candidates"]["local"]["project"]))
    return design, fake(design)


def test_channel_identity_is_independent_of_pin_connectivity(measured):
    design, data = measured
    first = native.summarize(data, design)
    assert first["readback"]["channels_compared"] == len(design.components)
    sheet = next(row for row in data["channels"]["sheet"] if row[0] == "H3")
    old = sheet[1]
    sheet[1] = "$1f23"
    result = native.summarize(data, design)
    assert not result["passed"] and not result["consistent"]
    assert result["readback"]["sheet_match"] and result["readback"]["board_match"]
    assert result["readback"]["channel_differences"] == [
        {"ref": "H3", "sheet": "$1f23", "board": old}
    ]
    sheet[1] = ""
    assert not native.summarize(data, design)["passed"]
    next(r for r in data["channels"]["board"] if r[0] == "H3")[1] = ""
    review = native.summarize(data, design)["readback"]
    assert review["channels_compared"] == len(design.components) - 1
    assert review["unverified_channels"] == ["H3"]


@pytest.mark.parametrize("value", [None, ["H3", True], ["H3", "a"], ["unknown", "x"]])
def test_missing_duplicate_or_invalid_native_channels_do_not_pass(measured, value):
    design, data = measured
    if value is None:
        del data["channels"]
    else:
        data["channels"]["board"].append(value)
    with pytest.raises(desktop.NativeCheckError):
        native.summarize(data, design)


@pytest.mark.parametrize(
    "section,field,value",
    [
        ("before", "count", False),
        ("after", "status", "inactive"),
        ("after", "more", True),
        ("drc", "state", "incomplete"),
        ("drc", "failedItems", 1),
        ("drc", "violations", [{}]),
        ("drc", "totalCount", False),
        ("erc", "passed", "true"),
        ("erc", "details", None),
        ("drc", "groups", []),
    ],
)
def test_incomplete_is_never_green(measured, section, field, value):
    design, data = measured
    data[section][field] = value
    with pytest.raises(desktop.NativeCheckError):
        native.summarize(data, design)


def test_strict_erc_warn_drc_and_flights_are_independent(measured):
    design, data = measured
    assert native.summarize(data, design)["passed"]
    data["erc"] = {"passed": False, "details": [{"type": "warn"}]}
    data["drc"].update(state="failed", totalCount=2, violations=[{}, {}])
    data["drc"]["groups"][0]["count"] = 1
    data["passed"] = False
    data["before"].update(count=1, nets=["RAMP"])
    result = native.summarize(data, design)
    assert not result["passed"] and result["erc"]["issues"] == 1 and result["drc"]["issues"] == 2
    assert result["ratlines"] == [1, 0] and result["open_nets"] == ["RAMP"]


def test_count_preserving_readback_changes_are_localized(measured):
    design, data = measured
    data["sheet"][0][1] = "changed"
    data["board"][1][1] = "changed"
    data["parts"][0]["x"] += 1
    next(p for p in data["parts"] if p["pads"])["pads"][0][1] = "changed"
    data["lengths"][0][1] += 1
    result = native.summarize(data, design)
    check = result["readback"]
    assert not result["passed"] and not result["consistent"]
    assert not (check["board_match"] or check["pads_match"] or check["sheet_match"])
    assert check["pose_differences"] == [data["parts"][0]["ref"]]
    assert check["length_differences"] == [data["lengths"][0][0]]


@pytest.fixture
def adapter(tmp_path, project, monkeypatch):
    root, run = project
    app = PanelWorkspace(root)
    request = {"id": run["id"], "choice": "local", "generation": run["generation"]}
    monkeypatch.setattr(native, "offline_desktop", lambda: (object(), "test"))
    # Give each test its own pointer beside its real reports.
    anchor = root / "native-checks"
    monkeypatch.setattr(
        native, "_receipt", lambda store, row, key: anchor / (tmp_path.name + "-" + key + ".json")
    )

    @contextmanager
    def inspect(client, index):
        assert index.parent != Path(run["candidates"]["local"]["project"])
        yield SimpleNamespace(invoke=lambda *a, **kw: fake(Eprj3IO.read(index.parent)))

    monkeypatch.setattr(native, "inspection_session", inspect)
    return app, request


def test_receipt_reopens_and_corruption_does_not_replay(adapter, project):
    app, request = adapter
    root, run = project
    check = app.handle("native", request)
    assert check["passed"] and check["hash"] == run["candidates"]["local"]["hash"]
    other = PanelWorkspace(root)
    assert other.handle("detail", request)["native"] == check
    assert other.handle("detail", {**request, "choice": "full"})["native"] is None
    path = Path(check["file"])
    assert file_hash(path) == check["sha256"]
    path.write_bytes(path.read_bytes().replace(b'"passed": true', b'"passed": null', 1))
    assert "warning" in other.handle("detail", request)["native"]
    assert app.handle("resume", request)["status"] == "pending"
    assert project_hash(Path(run["candidates"]["local"]["project"])) == check["hash"]


def test_native_request_is_scoped_to_selected_version(adapter):
    app, request = adapter
    for changes in (
        {"choice": "absent"},
        {"generation": False},
        {"path": "ignored"},
        {"choice": []},
        {"generation": -1},
    ):
        with pytest.raises(ValueError):
            app.handle("native", {**request, **changes})
    with pytest.raises(StalePlan):
        app.handle("native", {**request, "generation": request["generation"] + 1})
    with app._native_lock, pytest.raises(ValueError, match="正在进行"):
        app.handle("native", request)


def test_acceptance_keeps_a_historical_receipt_without_reusing_a_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(verification, "discover_lceda_executable", lambda: None)
    monkeypatch.setattr(native, "offline_desktop", lambda: (object(), "test"))

    @contextmanager
    def inspect(client, index):
        yield SimpleNamespace(invoke=lambda *a, **kw: fake(Eprj3IO.read(index.parent)))

    monkeypatch.setattr(native, "inspection_session", inspect)
    app = PanelWorkspace(tmp_path / "current")
    studio = app.studio
    draft = studio.open_template("single", reuse=True)
    run = studio.confirm(studio.plan(draft, "保留原壳", zones=[B_ZONE])["id"])
    query = {"id": run["id"], "choice": "local", "generation": run["generation"]}
    first = app.handle("native", query)
    accepted = app.handle("review", {**query, "action": "accept"})
    query["generation"] = accepted["generation"]
    before = PanelWorkspace(studio.root).handle("detail", query)["native"]
    assert "passed" not in before and before["previous"] and before["file"] == first["file"]
    latest = app.handle("native", query)
    assert latest["passed"] and latest["file"] != first["file"]
    assert app.handle("detail", query)["native"] == latest
    copy = Path(latest["file"]).parent / "copy"
    next(copy.rglob("*.epcb2")).write_bytes(b"replaced")
    assert "warning" in app.handle("detail", query)["native"]
    restored = app.handle("review", {**query, "action": "rollback"})
    assert restored["current_hash"] == first["baseline_hash"]
    assert app.handle("detail", query)["native"] is None


def test_interruption_preserves_inputs_and_hides_previous_success(adapter, project, monkeypatch):
    app, request = adapter
    good = app.handle("native", request)

    @contextmanager
    def interrupt(client, index):
        def interrupted(*a, **kw):
            raise OSError("disconnected")

        yield SimpleNamespace(invoke=interrupted)

    monkeypatch.setattr(native, "inspection_session", interrupt)
    with pytest.raises(desktop.NativeCheckError):
        app.handle("native", request)
    assert "warning" in PanelWorkspace(project[0]).handle("detail", request)["native"]
    assert file_hash(Path(good["file"])) == good["sha256"]


def test_mutated_inspection_copy_does_not_certify_candidate(adapter, monkeypatch):
    app, request = adapter

    @contextmanager
    def change(client, index):
        result = fake(Eprj3IO.read(index.parent))
        yield SimpleNamespace(invoke=lambda *args, **kw: result)
        next(index.parent.rglob("*.epcb2")).write_bytes(b"edited")

    monkeypatch.setattr(native, "inspection_session", change)
    with pytest.raises(desktop.NativeCheckError, match="内容发生变化"):
        app.handle("native", request)
    assert "warning" in app.handle("detail", request)["native"]


@pytest.mark.parametrize("finish", [False, True])
def test_older_inspector_cannot_overwrite_a_later_attempt(adapter, project, monkeypatch, finish):
    first, request = adapter
    other = PanelWorkspace(project[0])
    completed = []
    active = []

    @contextmanager
    def overlapping(client, index):
        def invoke(*args, **kw):
            if not active:
                active.append(index)
                if finish:
                    completed.append(other.handle("native", request))
                else:
                    with pytest.raises(desktop.NativeCheckError):
                        other.handle("native", request)
            else:
                assert index != active[0]
                if not finish:
                    raise OSError("interrupted")
            return fake(Eprj3IO.read(index.parent))

        yield SimpleNamespace(invoke=invoke)

    monkeypatch.setattr(native, "inspection_session", overlapping)
    with pytest.raises(StalePlan, match="其他窗口"):
        first.handle("native", request)
    latest = PanelWorkspace(project[0]).handle("detail", request)["native"]
    if finish:
        assert latest == completed[0]
    else:
        assert "warning" in latest and "passed" not in latest


def test_unexpected_index_replacement_is_not_formatting(adapter, monkeypatch):
    app, request = adapter

    @contextmanager
    def change(client, index):
        yield SimpleNamespace(invoke=lambda *args, **kw: fake(Eprj3IO.read(index.parent)))
        index.write_text('{"profile":{}}', encoding="utf8")

    monkeypatch.setattr(native, "inspection_session", change)
    with pytest.raises(desktop.NativeCheckError, match="内容发生变化"):
        app.handle("native", request)
    assert "warning" in app.handle("detail", request)["native"]


@pytest.mark.parametrize("mode", ["HALF_OFFLINE", "ONLINE"])
def test_refuse_before_open_when_desktop_can_sync(monkeypatch, mode):
    monkeypatch.setattr(desktop, "discover_lceda_executable", lambda *args: "test")
    monkeypatch.setattr(LcedaCliBridge, "run_mode", lambda self: mode)
    monkeypatch.setattr(LcedaCliBridge, "run_command", lambda *a: pytest.fail("must not open"))
    with pytest.raises(desktop.NativeCheckError, match="完全离线"):
        desktop.offline_desktop()


def test_no_client_can_still_use_offline_checks(monkeypatch):
    monkeypatch.setattr(desktop, "discover_lceda_executable", lambda *a: None)
    with pytest.raises(desktop.NativeCheckError, match="LCEDA_PRO_PATH"):
        desktop.offline_desktop()


@pytest.mark.parametrize("conflict", ["opened", "different", "lost", "ok", "invoke_error"])
def test_closes_only_owned_session(tmp_path, monkeypatch, conflict):
    index = tmp_path / "Check.eprj3"
    index.write_text("{}")
    bridge = LcedaCliBridge("offline", dry_run=False)
    monkeypatch.setattr(bridge, "run_mode", lambda: "OFFLINE")
    rows = [
        {
            "sessionId": "gui",
            "origin": "gui",
            "path": str(index if conflict == "opened" else tmp_path / "User.eprj3"),
        }
    ]
    closed = []

    def simulate(client, argv, msg):
        if argv[1:3] == ["session", "list"]:
            return rows
        if argv[1] == "open":
            row = {"path": str(index), "headless": True, "origin": "cli", "sessionId": "owned"}
            rows.append(row)
            return {**row, "path": str(tmp_path / "User.eprj3")} if conflict == "different" else row
        assert argv[1:3] == ["session", "close"]
        closed.append(argv[4])
        rows.pop()

    monkeypatch.setattr(desktop, "_request", simulate)

    def check():
        with desktop.inspection_session(bridge, index) as handle:
            assert handle.session_id == "owned"
            if conflict == "lost":
                rows[-1]["origin"] = "gui"
            if conflict == "invoke_error":
                raise OSError("failure")

    if conflict == "ok":
        check()
    else:
        with pytest.raises(OSError if conflict == "invoke_error" else desktop.NativeCheckError):
            check()
    assert closed == (["owned"] if conflict in ("ok", "invoke_error") else [])


CLI = discover_lceda_executable("international")


@pytest.fixture
def local_desktop(monkeypatch):
    monkeypatch.setenv("EASYEDA_PRO_PATH", CLI)
    monkeypatch.delenv("LCEDA_PRO_PATH", raising=False)
    try:
        bridge = LcedaCliBridge(CLI, dry_run=False)
        mode = bridge.run_mode()
    except ValueError:
        pytest.skip("Cannot verify a running offline client")
    if mode != "OFFLINE":
        pytest.skip("Native verification requires a fully offline desktop")
    return bridge


@pytest.mark.skipif(not CLI, reason="Requires local EasyEDA Pro international desktop")
def test_real_offline_desktop_copy(project, local_desktop):
    root, run = project
    request = {"id": run["id"], "choice": "local", "generation": run["generation"]}
    result = PanelWorkspace(root).handle("native", request)
    assert result["passed"] and result["ratlines"] == [0, 0]
    assert result["readback"]["length_mm"] == run["candidates"]["local"]["track_length_mm"]
    assert json.loads(Path(result["file"]).read_bytes())["result"]["hash"] == result["hash"]
    assert PanelWorkspace(root).handle("detail", request)["native"] == result


@pytest.mark.skipif(not CLI, reason="Requires local EasyEDA Pro international desktop")
def test_first_desktop_save_validates_without_rewriting_the_saved_stream(
    project, tmp_path, local_desktop
):
    _, run = project
    item = run["candidates"]["keep"]
    source = Path(item["project"])
    copy = copytree(source, tmp_path / source.name)
    index = copy / (copy.name + ".eprj3")
    profile = json.loads(index.read_bytes())["profile"]
    (pcb,) = profile["pcbs"]
    (sheet,) = profile["sheets"]
    with desktop.inspection_session(local_desktop, index) as editor:
        with pytest.raises(ValueError, match="open in the EDA client"):
            local_desktop.require_closed_project(copy)
        saved = editor.invoke(
            """
          if(!eda.sys_Environment.isClient() || !eda.sys_Environment.isOfflineMode() ||
             eda.sys_Environment.isHalfOfflineMode()) throw Error("offline only");
          const ready=[];
          for(let attempt=0;attempt<60;attempt++){
            const state=await eda.dmt_Project.getReadyState();
            ready.push(state);
            if(state==="failed") throw Error("Editor failed to load this copy");
            if(state==="ready" && await eda.dmt_Project.waitForReady(undefined,3000)) break;
            if(attempt===59) throw Error("Not ready: "+[...new Set(ready)].join(","));
            await new Promise(resolve=>setTimeout(resolve,300));
          }
          async function open(id){
            const tab=await eda.dmt_EditorControl.openDocument(id);
            if(!tab || !await eda.dmt_EditorControl.activateDocument(tab) ||
               !await eda.dmt_EditorControl.waitForDocumentReady(tab)) throw Error("not ready");
          }
          await open(input.sheet);
          if(!(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error("inconsistent");
          const sheetSaved=await eda.sch_Document.save();
          await open(input.pcb);
          const boardSaved=await eda.pcb_Document.save();
          await new Promise(resolve=>setTimeout(resolve,600));
          return {sheetSaved,boardSaved};
        """,
            {"pcb": pcb, "sheet": sheet},
        )
        assert saved == {"sheetSaved": True, "boardSaved": True}
    assert project_hash(source) == item["hash"]
    checks = local_desktop.validate_project_official(copy)
    assert len(checks) == 3
    for _, result in checks:
        assert result.ok and result.format_summary["error"] == 0
    design, _ = native.read_verified(copy)
    assert Eprj3IO.read_copper(design) == Eprj3IO.read_copper(Eprj3IO.read(source))
