"""v0.21 acceptance. Only the subprocess boundary is replaced in the offline suite."""

import csv
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_v10_routing_workspace_desktop import serving
from typer.testing import CliRunner

from eda_persona_layout.agents.topologies import rc_low_pass
from eda_persona_layout.cli import app
from eda_persona_layout.core.models import PinDef
from eda_persona_layout.core.revision_inputs import read_revision_files
from eda_persona_layout.core.revision_meta import RevisionError, sha256
from eda_persona_layout.eda.eprj3 import Eprj3IO, _parts
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.simulation import runner
from eda_persona_layout.simulation.extract import extract_subcircuit
from eda_persona_layout.simulation.metrics import ac_metrics, transient_metrics
from eda_persona_layout.simulation.optimizer import SimulationRequest
from eda_persona_layout.simulation.workflow import list_jobs, run_simulation

# Independent reference data, never derived from measured samples or the production parser.
CUTOFF_HZ = 159.15
TAU_S = 0.001
V_AT_1MS = (0.62, 0.65)
TARGETS_HZ = {15000: 106.10, 16000: 99.47, 18000: 88.42}
CORNERS_HZ = (93.80, 105.76)
SELECT = {"refs": ["R1", "C1"], "input_net": "IN", "output_net": "OUT"}
SEARCH = {
    **SELECT,
    "target_hz": 100,
    "candidates": ["15k", "16k", "18k"],
    "locked_refs": ["C1"],
    "nominal_pct": 1,
    "r_tol_pct": 1,
    "c_tol_pct": 5,
    "tolerance_pct": 3,
}


@pytest.fixture
def folder(tmp_path):
    copy = tmp_path / "rc"
    shutil.copytree(Path(__file__).parent / "fixtures" / "v21", copy)
    return copy


def _plot(name, axis, samples, *, ac=False):
    def number(n):
        return f"{n.real},{n.imag}" if ac else str(n)

    header = [
        "Title: mock RC",
        "Plotname: " + name,
        "Flags: " + ("complex" if ac else "real"),
        "No. Variables: 3",
        f"No. Points: {len(samples)}",
        "Variables:",
        "0 " + axis + " scale",
        "1 v(in) voltage",
        "2 v(out) voltage",
        "Values:",
    ]
    return (
        "\n".join(header + [f"{i}\t" + "\n\t".join(map(number, s)) for i, s in enumerate(samples)])
        + "\n"
    )


@pytest.fixture
def engine(monkeypatch):
    state = {"mode": "ok", "calls": []}
    monkeypatch.setattr(
        runner, "discover_ngspice", lambda: None if state["mode"] == "missing" else "ngspice"
    )

    def invoke(args, cwd, timeout):
        if "--version" in args:
            return subprocess.CompletedProcess(args, 0, b"ngspice-offline-double\n", b"")
        assert args == ["ngspice", "-n", "-b", "-r", "curves.raw", "circuit.cir"]
        assert not (cwd / "curves.raw").exists()
        deck = (cwd / "circuit.cir").read_text("ascii")
        assert ".control" not in deck and ".include" not in deck
        state["calls"].append(cwd)
        if state["mode"] == "timeout":
            raise subprocess.TimeoutExpired(args, timeout, output=b"partial", stderr=b"slow")
        if state["mode"] == "failed":
            return subprocess.CompletedProcess(args, 4, b"", b"engine failure")
        if state["mode"] == "ok":
            # Independent frequency/time response of the two devices actually stamped in the deck.
            r = float(re.search(r"R1 in out (\S+)", deck)[1])
            c = float(re.search(r"C1 out 0 (\S+)", deck)[1])
            load = re.search(r"Rload out 0 (\S+)", deck)
            gain = 1 if not load else 1 / (1 + r / float(load[1]))
            tau = r * c * gain
            stop = 10 if ".ac dec 100 1 10\n" in deck else 100000
            freqs = [10 ** (i / 40) for i in range(201) if 10 ** (i / 40) <= stop]
            ac = [(f, 1, gain / (1 + 2j * math.pi * f * tau)) for f in freqs]
            tran = [
                (t, 1, gain * (1 - math.exp(-t / tau))) for t in (i * 2.5e-5 for i in range(201))
            ]
            raw = (
                _plot("AC Analysis", "frequency", ac, ac=True)
                + _plot("DC transfer characteristic", "v(v-sweep)", [(0, 0, 0), (1, 1, gain)])
                + _plot("Transient Analysis", "time", tran)
            )
            (cwd / "curves.raw").write_text(raw, encoding="ascii")
        return subprocess.CompletedProcess(args, 0, b"done", b"")

    monkeypatch.setattr(runner, "_invoke", invoke)
    return state


def test_21_01_extract_rc_subcircuit_and_netlist_values(folder):
    design = read_revision_files(folder, 1, direct=True).load().design
    assert design.model_dump() == rc_low_pass().model_dump()
    spec = extract_subcircuit(design, **SELECT)
    assert (spec.r_ohm, spec.c_f) == (10000, 1e-7)
    assert spec.nodes == {
        "IN": [("J1", "1"), ("R1", "1")],
        "OUT": [("C1", "1"), ("R1", "2")],
        "GND": [("C1", "2"), ("J1", "2")],
    }
    assert spec.external_input == [("J1", "1")] and not spec.external_load
    for name, endpoints in spec.nodes.items():
        for ref, pin in endpoints:
            assert any(p.number == pin and p.net == name for p in design.get_component(ref).pins)
    deck = runner.netlist(spec)
    assert '* nodes {"in": "IN", "out": "OUT", "0": "GND"}' in deck
    assert "R1 in out 10000\nC1 out 0 1e-07 IC=0" in deck
    assert ".ac dec 100 1 100k" in deck and ".tran 5u 5m 0 5u uic" in deck
    assert "PULSE(0 1" in deck
    design.get_component("R1").value = "10 kΩ"
    assert runner.netlist(extract_subcircuit(design, **SELECT)) == deck


def test_21_02_ac_sweep_cutoff_within_1pct(folder, engine):
    result = run_simulation(folder, SimulationRequest(**SELECT))
    assert result["status"] == "ok" and result["exit_code"] == 0
    assert "ngspice-offline-double" in result["engine_info"]["version"]
    assert result["metrics"]["cutoff_hz"] == pytest.approx(CUTOFF_HZ, rel=0.01)
    job = folder / "simulation" / result["job_id"]
    assert engine["calls"][0] != job and not engine["calls"][0].exists()
    assert {
        "circuit.cir",
        "params.json",
        "ac_curve.csv",
        "tran_curve.csv",
        "result.json",
        "stdout.log",
        "stderr.log",
    } <= {p.name for p in job.iterdir()}
    assert json.loads((job / "params.json").read_bytes())["engine_info"] == result["engine_info"]
    view = list_jobs(folder, 1, "rc")["jobs"][0]
    for curve, columns in (
        ("ac_curve", "freq_hz,mag_db,mag_linear,phase_deg"),
        ("tran_curve", "time_s,v_in_v,v_out_v"),
    ):
        data = (job / (curve + ".csv")).read_text("ascii").splitlines()
        assert data[0] == columns
        assert view[curve] == [
            {k: float(v) for k, v in row.items()} for row in csv.DictReader(data)
        ]
        assert result["job_id"] in view["csv_links"][curve]


def test_log_frequency_interpolation_and_no_extrapolation():
    # A gain crossing halfway between 10 and 1000 Hz on a log axis lands at 100 Hz.
    points = [{"freq_hz": 10, "mag_linear": 2}, {"freq_hz": 1000, "mag_linear": 0.82842712474619}]
    assert ac_metrics(points)["cutoff_hz"] == pytest.approx(100)
    points[1]["mag_linear"] = 1.9
    assert ac_metrics(points)["cutoff_hz"] is None


def test_21_03_transient_step_tau_within_2pct(folder, engine):
    result = run_simulation(folder, SimulationRequest(**SELECT))
    m = result["metrics"]
    assert m["tau_s"] == pytest.approx(TAU_S, rel=0.02)
    assert V_AT_1MS[0] <= m["v_at_1ms"] <= V_AT_1MS[1]
    data = [{"time_s": 0.002, "v_out_v": 0.2}, {"time_s": 0.004, "v_out_v": 0.7}]
    custom = transient_metrics(data, initial_v=0.2, final_v=0.7, start_s=0.002)
    assert custom["tau_s"] == pytest.approx(0.001264)
    assert custom["v_at_1ms"] == pytest.approx(0.45)
    short = transient_metrics(data, initial_v=0.2, final_v=1.2, start_s=0.002)
    assert short["tau_status"] == "out_of_range" and short["tau_s"] is None


def test_21_04_candidate_selection_locks_c1_and_picks_16k(folder, engine):
    req = SimulationRequest(**SEARCH, capacitor_candidates=["100nF", "120nF"])
    result = run_simulation(folder, req)
    rows = result["candidates"]
    assert len(rows) == 3 and len(result["excluded"]) == 3
    assert rows[0]["recommended"] and rows[0]["changes"] == {"R1": "16k"}
    assert [t["abs_error_hz"] for t in rows] == sorted(t["abs_error_hz"] for t in rows)
    for t in rows:
        assert t["c_f"] == 1e-7 and list(t["changes"]) == ["R1"]
        assert t["before"]["cutoff_hz"] == pytest.approx(CUTOFF_HZ, rel=0.01)
        assert t["after"]["cutoff_hz"] == pytest.approx(TARGETS_HZ[t["r_ohm"]], rel=0.01)
        assert t["abs_error_hz"] == pytest.approx(abs(t["cutoff_hz"] - 100))
        assert t["rel_error_pct"] == pytest.approx(t["abs_error_hz"])
        assert t["recommended"] or t["reason"]
    assert len(engine["calls"]) == len(set(engine["calls"])) == 20
    none = run_simulation(folder, SimulationRequest(**SEARCH, r_max_ohm=15000))
    assert len(none["excluded"]) == 2 and not none["candidates"][0]["recommended"]
    assert "最接近" in none["message"]


def test_21_05_worst_case_tolerance_corners_report_out_of_spec(folder, engine):
    result = run_simulation(folder, SimulationRequest(**SEARCH))
    best = result["candidates"][0]
    assert best["nominal_pass"] is True and best["tolerance_pass"] is False
    assert len(best["corners"]) == 4
    assert {(c["r_ohm"], round(c["c_f"] * 1e9)) for c in best["corners"]} == {
        (15840, 95),
        (16160, 95),
        (15840, 105),
        (16160, 105),
    }
    assert (best["min_hz"], best["max_hz"]) == pytest.approx(CORNERS_HZ, rel=0.01)


def test_21_06_missing_ground_unregistered_model_and_narrow_sweep_blocked(folder, engine):
    design = rc_low_pass()
    design.nets = [n for n in design.nets if n.net_name != "GND"]
    (folder / "design_snapshot.json").write_bytes(design.model_dump_json().encode())
    assert run_simulation(folder, SimulationRequest(**SELECT))["code"] == "missing_ground"
    design = rc_low_pass()
    design.metadata["spice_models"] = {"R1": "arbitrary"}
    (folder / "design_snapshot.json").write_bytes(design.model_dump_json().encode())
    assert run_simulation(folder, SimulationRequest(**SELECT))["code"] == "unregistered_model"
    assert not engine["calls"]
    (folder / "design_snapshot.json").write_bytes(rc_low_pass().model_dump_json().encode())
    result = run_simulation(folder, SimulationRequest(**SELECT, sweep={"stop_hz": 10}))
    assert result["status"] == result["metrics"]["cutoff_status"] == "out_of_range"
    assert result["metrics"]["cutoff_hz"] is None
    latest = list_jobs(folder, 1, "rc")["jobs"][0]
    assert not latest["ac_curve"] and not latest["tran_curve"]


def test_21_07_missing_engine_timeout_and_empty_data_preserve_old_jobs(folder, engine):
    before = read_revision_files(folder, 1, direct=True).input_hash
    old = run_simulation(folder, SimulationRequest(**SELECT))
    path = folder / "simulation" / old["job_id"]
    hashes = {f: sha256(f.read_bytes()) for f in path.iterdir()}
    for mode, status, code in [
        ("missing", "not_run", None),
        ("timeout", "timeout", None),
        ("empty", "failed", 0),
        ("failed", "failed", 4),
    ]:
        engine["mode"] = mode
        new = run_simulation(folder, SimulationRequest(**SELECT))
        assert new["status"] == status and new["exit_code"] == code
        assert new["error"] and not new["metrics"]
        job = folder / "simulation" / new["job_id"]
        assert not list(job.glob("*.csv"))
        if mode == "timeout":
            assert (job / "stderr.log").read_bytes() == b"slow"
        if mode == "missing":
            assert "NGSPICE_PATH" in new["error"]
        views = list_jobs(folder, 1, "rc")["jobs"]
        assert views[0]["job_id"] == new["job_id"] and views[-1]["job_id"] == old["job_id"]
        assert not views[0]["ac_curve"] and not views[0]["tran_curve"] and not views[0]["csv_links"]
        assert views[-1]["ac_curve"] and views[-1]["tran_curve"]
        assert all(sha256(f.read_bytes()) == h for f, h in hashes.items())
        assert read_revision_files(folder, 1, direct=True).input_hash == before


def test_21_08_cancel_preserves_hash_and_apply_creates_v19_candidate_reverified(
    tmp_path, engine, monkeypatch
):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    config = {
        "output_root": tmp_path / "runs",
        "manager": ProviderStoreManager(tmp_path / "providers.json"),
    }
    with serving(**config) as client:
        wish = client.post(
            "/api/wish",
            json={
                "wish_text": "单极点 RC 低通",
                "model_mode": "mock",
                "require_acceptance": True,
                "include_enclosure": False,
            },
        ).json()
        assert wish["ok"]
        folder = Path(wish["output_dir"])
        root = "/api/runs/" + wish["run_id"]
        url = root + "/simulation"
        before = read_revision_files(folder, 1)
        history = client.get(url + "?rev=1").json()
        assert not history["jobs"] and history["subcircuits"][0]["r_ref"] == "R1"
        assert client.get(url + "?rev=1&rev=2").status_code == 400
        assert client.get(url + "?rev=2").status_code == 404
        for bad in (
            {"script": ".control"},
            {"netlist": "arbitrary"},
            {"sweep": {"points_per_decade": -1}},
        ):
            assert client.post(url + "/run", json={"rev": 1, **SEARCH, **bad}).status_code == 400
        assert not engine["calls"]
        run = client.post(url + "/run", json={"rev": 1, **SEARCH}).json()
        assert run["status"] == "ok" and run["check"]["status"] == "conflict"
        assert client.get(url + "?rev=1").json()["jobs"][0] == run
        for key, link in run["csv_links"].items():
            response = client.get(link)
            assert response.is_success
            assert (
                response.content
                == (folder / "simulation" / run["job_id"] / (key + ".csv")).read_bytes()
            )
        assert client.get(run["result_url"]).json()["metrics"] == run["metrics"]
        assert (
            client.get(run["result_url"].replace("result.json", "params.json")).status_code == 400
        )
        assert (
            client.get(run["result_url"].replace("result.json", "../params.json")).status_code
            == 400
        )
        assert client.get(run["result_url"].replace(run["job_id"], "..")).status_code == 400
        data = {"job_id": run["job_id"], "rev": 1, "candidate_index": 0}
        assert client.post(url + "/apply", json=data).status_code == 400
        assert (
            client.post(
                url + "/apply", json={**data, "confirmed": True, "value": "12k"}
            ).status_code
            == 400
        )
        assert client.post(url + "/apply", json={**data, "confirmed": False}).json()["cancelled"]
        assert not (folder / "rev_2").exists()
        assert read_revision_files(folder, 1).hashes == before.hashes
        count = len(engine["calls"])
        response = client.post(url + "/apply", json={**data, "confirmed": True})
        assert response.is_success, response.text
        applied = response.json()
        assert applied["accepted_revision"] == 1 and applied["revision"] == 2
        assert applied["status"] == "candidate" and applied["plan_check"]["can_accept"]
        assert applied["change_plan"]["other_parts_policy"] == "strict_lock"
        assert any(
            r["kind"] == "lock_component_pose" and r["target"] == "C1"
            for r in applied["change_plan"]["rules"]
        )
        assert len(engine["calls"]) == count + 5
        assert read_revision_files(folder, 1).input_hash == before.input_hash
        target = read_revision_files(folder, 2)
        assert target.meta.checks["simulation"].status == "conflict"
        assert target.meta.checks["change_plan"].status == "passed"
        assert target.load().design.get_component("C1").value == "100nF"
        project = Eprj3IO.read(target.project)
        for suffix in (".esch2", ".epcb2"):
            original = next(before.project.rglob("*" + suffix))
            revised = target.project / original.relative_to(before.project)
            changes = [
                (old, new)
                for old, new in zip(
                    original.read_bytes().splitlines(),
                    revised.read_bytes().splitlines(),
                    strict=True,
                )
                if old != new
            ]
            assert len(changes) == 1
            assert changes[0][0].replace(b'"10k"', b'"16k"') == changes[0][1]
        for kind in ("SCH_PAGE", "PCB"):
            parts = {
                a.get("Designator"): a.get("Value")
                for _, _, a in _parts(project._eprj3_source.main(kind))
            }
            assert parts["R1"] == "16k" and parts["C1"] == "100nF"
        diff = client.get(root + "/diff?base=1&target=2").json()["diff"]
        assert diff["components"]["modified"] == [
            {"ref": "R1", "changes": {"value": {"old": "10k", "new": "16k"}}}
        ]
        assert (
            not diff["moved_count"]
            and not diff["endpoints_added"]
            and not diff["endpoints_removed"]
        )
        verified = applied["simulation"]
        assert verified["job_id"] != run["job_id"] and verified["input_hash"] == target.input_hash
        assert verified["metrics"]["cutoff_hz"] == pytest.approx(TARGETS_HZ[16000], rel=0.01)
        assert (
            verified["assessment"]["nominal_pass"] and not verified["assessment"]["tolerance_pass"]
        )
        assert len(verified["assessment"]["corners"]) == 4
        assert (
            client.post(
                root + "/revisions/2/recheck", json={"other_parts_policy": "notify_on_move"}
            ).status_code
            == 400
        )
    with serving(**config) as client:
        assert client.get(url + "?rev=2").json()["jobs"][0]["job_id"] == verified["job_id"]
        accepted = client.post(root + "/revisions/2/accept", json={})
        assert accepted.json()["accepted_revision"] == 2
        assert client.post(url + "/apply", json={**data, "confirmed": True}).status_code == 409


@pytest.mark.skipif(runner.discover_ngspice() is None, reason="ngspice not installed")
def test_21_real_ngspice_ac_and_transient(folder):
    result = run_simulation(folder, SimulationRequest(**SEARCH))
    assert result["status"] == "ok", (result.get("error"), result.get("exit_code"))
    assert result["exit_code"] == 0 and result["engine_info"]["version"]
    m = result["metrics"]
    assert m["cutoff_hz"] == pytest.approx(CUTOFF_HZ, rel=0.01)
    assert m["tau_s"] == pytest.approx(TAU_S, rel=0.02)
    assert V_AT_1MS[0] <= m["v_at_1ms"] <= V_AT_1MS[1]
    for row in result["candidates"]:
        assert row["cutoff_hz"] == pytest.approx(TARGETS_HZ[row["r_ohm"]], rel=0.01)
    best = result["candidates"][0]
    assert (best["min_hz"], best["max_hz"]) == pytest.approx(CORNERS_HZ, rel=0.01)


def test_untrusted_models_values_and_load_confirmation(folder, engine):
    threat = {**SEARCH, "candidates": ["15k", "16k\n.include exploit.inc"]}
    assert run_simulation(folder, SimulationRequest(**threat))["code"] == "unparseable_value"
    assert not engine["calls"]
    design = rc_low_pass()
    design.get_component("R1").value = "10k\n.control\nshell command"
    with pytest.raises(RevisionError) as ex:
        extract_subcircuit(design, **SELECT)
    assert ex.value.code == "unparseable_value"
    design = rc_low_pass()
    design.get_component("R1").name = "Unknown"
    with pytest.raises(RevisionError) as ex:
        extract_subcircuit(design, **SELECT)
    assert ex.value.code == "unregistered_model"
    design = rc_low_pass()
    design.get_component("J1").pins.append(PinDef(number="3", name="OUT", net="OUT"))
    next(n for n in design.nets if n.net_name == "OUT").nodes.append(("J1", "3"))
    (folder / "design_snapshot.json").write_bytes(design.model_dump_json().encode())
    assert run_simulation(folder, SimulationRequest(**SELECT))["code"] == "load_unconfirmed"
    assert not engine["calls"]
    result = run_simulation(
        folder, SimulationRequest(**SELECT, load_confirmed=True, load_ohm=10000)
    )
    assert result["metrics"]["final_v"] == pytest.approx(0.5)
    assert result["metrics"]["tau_s"] == pytest.approx(0.0005, rel=0.02)
    assert result["spec"]["external_load"] == [["J1", "3"]]


def test_invalidated_csv_or_revision_never_displays_old_curves(folder, engine):
    job = run_simulation(folder, SimulationRequest(**SELECT))
    path = folder / "simulation" / job["job_id"]
    (path / "tran_curve.csv").write_bytes(b"partial")
    damaged = list_jobs(folder, 1, "rc")["jobs"][0]
    assert damaged["status"] == "failed"
    assert not damaged["ac_curve"] and not damaged["tran_curve"]
    with pytest.raises(RevisionError) as error:
        runner.run_batch(path, extract_subcircuit(rc_low_pass(), **SELECT), runner.Sweep())
    assert error.value.code == "existing_job"
    run_simulation(folder, SimulationRequest(**SELECT))
    design = rc_low_pass()
    design.get_component("R1").value = "18k"
    (folder / "design_snapshot.json").write_bytes(design.model_dump_json().encode())
    stale = list_jobs(folder, 1, "rc")["jobs"][0]
    assert stale["status"] == "stale"
    assert not stale["ac_curve"] and not stale["tran_curve"]


def test_net_names_stay_inside_a_single_mapping_comment():
    name = 'out\n.control\nshell arbitrary\n.endc\n.include "unsafe"'
    design = rc_low_pass()
    for c in design.components:
        for pin in c.pins:
            if pin.net == "OUT":
                pin.net = name
    next(net for net in design.nets if net.net_name == "OUT").net_name = name
    params = {**SELECT, "output_net": name}
    deck = runner.netlist(extract_subcircuit(design, **params))
    assert len(deck.splitlines()) == len(
        runner.netlist(extract_subcircuit(rc_low_pass(), **SELECT)).splitlines()
    )
    assert not any(
        token in line
        for line in deck.splitlines()
        if not line.startswith("*")
        for token in (".control", "shell", ".include")
    )


def test_cli_and_locked_resistor(folder, engine):
    command = [
        "simulate-rc",
        str(folder),
        "--refs",
        "R1,C1",
        "--input",
        "IN",
        "--output",
        "OUT",
        "--target-hz",
        "100",
        "--lock",
        "R1",
        "--capacitor-candidates",
        "150nF,160nF,180nF",
        "--out",
        str(folder.parent / "external"),
    ]
    result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, result.output
    job = json.loads(result.stdout)
    assert job["candidates"][0]["changes"] == {"C1": "160nF"}
    assert (Path(job["job_dir"]) / "result.json").is_file()
    assert not (folder / "simulation").exists()
