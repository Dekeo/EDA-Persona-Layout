"""v0.5 acceptance and protocol regression tests. All HTTP traffic uses MockTransport."""

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from eda_persona_layout import __version__
from eda_persona_layout.agents.architect import ArchitectAgent
from eda_persona_layout.agents.normalization import normalize_plan
from eda_persona_layout.agents.schemas import ArchitecturePlan, DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.cli import app
from eda_persona_layout.eda.cli_bridge import (
    CliExecResult,
    LcedaCliBridge,
    discover_lceda_executable,
)
from eda_persona_layout.eval.cases import discover_cases, run_all_cases, run_case
from eda_persona_layout.eval.model_matrix import ModelMatrixEvaluator
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.persona.profile import get_builtin_profile

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"
CONFIG = ROOT / "benchmarks" / "models.example.json"


def mock_client():
    return UnifiedLLMClient(resolve_provider("mock"))


def test_default_cases_outside_repo_respect_custom_case_directories(tmp_path, monkeypatch):
    expected = [case.case_id for case in discover_cases(CASES)]
    monkeypatch.chdir(tmp_path)
    assert [case.case_id for case in discover_cases(Path("cases"))] == expected
    with pytest.raises(ValueError, match="No case.json"):
        discover_cases(Path("missing-custom-folder"))
    Path("cases").mkdir()
    with pytest.raises(ValueError, match="No case.json"):
        discover_cases(Path("cases"))


def test_normalization_after_feedback(monkeypatch):
    parts = [
        {
            "designator": " J 1",
            "name": "Input",
            "package": "USB-C",
            "role": "usb",
            "pins": [{"number": 1, "net": "VBUS"}, {"number": 2, "net": "GND"}],
        },
        {
            "designator": "U1",
            "name": "Regulator",
            "package": "SOIC-8",
            "role": "ldo",
            "pins": [{"number": 1, "net": "VBUS"}, {"number": 2, "net": "+3V3"}],
        },
        {
            "designator": "R1",
            "name": "Load",
            "package": "0603",
            "role": "resistor",
            "pins": [{"number": 1, "net": "+5V"}, {"number": 2, "net": "GND"}],
        },
    ]
    data = {
        "project_name": "Tiny",
        "board": {"width_mm": 40, "height_mm": 30},
        "components": [*parts, parts[-1]],
    }
    requests = []

    def handle(req):
        body = json.loads(req.content)
        requests.append(body)
        if len(requests) == 1:
            example = body["messages"][0]["content"].split("valid plan: ")[1]
            assert ArchitecturePlan.model_validate(json.JSONDecoder().raw_decode(example)[0])
            reply = {**data, "components": [{k: v for k, v in parts[0].items() if k != "package"}]}
        else:
            assert "package" in body["messages"][-1]["content"]
            reply = data
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "输出\n```json\n" + json.dumps(reply) + "\n```"}}
                ],
                "usage": {"prompt_tokens": 9, "completion_tokens": 21},
            },
        )

    monkeypatch.setenv("OPENAI_API_KEY", "temporary-only")
    client = UnifiedLLMClient(resolve_provider("openai"), httpx.MockTransport(handle))
    _, d = ArchitectAgent(client).plan_from_wish(
        DesignBrief(wish_text="USB"), get_builtin_profile("modular_netlabel")
    )
    assert len(requests) == 2 and not d.validate_integrity()
    assert [
        (c.designator, c.role, c.width_mm, c.footprint_depth_mm, c.height_mm) for c in d.components
    ] == [
        ("J1", "connector", 9, 7.5, 3.2),
        ("U1", "power", 5, 6, 1.75),
        ("R1", "passive", 1.6, 0.8, 0.5),
    ]
    assert {r.net_name: r.nominal_v for r in d.power_rails} == {
        "VBUS": 5,
        "GND": 0,
        "+5V": 5,
        "+3V3": 3.3,
    }
    assert d.nets[0].nodes == [("J1", "1"), ("U1", "1")]
    assert (client.total_prompt_tokens, client.total_completion_tokens) == (18, 42)


def test_ref_consistency_and_conflicting_duplicate():
    data = breathing_light("refs").model_dump(mode="json")
    data["components"][0]["designator"] = " J 1"
    n = next(n for n in data["nets"] if n["net_name"] == "VBUS")
    n["nodes"][0][0] = " J1 "
    data["power_rails"][1]["source_designator"] = "J 1"
    d = ArchitecturePlan.model_validate(normalize_plan(data))
    assert not d.validate_integrity() and d.power_rails[1].source_designator == "J1"
    data["components"].append({**data["components"][0], "name": "other receptacle"})
    with pytest.raises(ValueError, match="Conflicting components"):
        normalize_plan(data)


def test_partial_explicit_nets_and_null_dimensions():
    data = breathing_light("partial").model_dump(mode="json")
    data["nets"] = [{"net_name": "VBUS", "nodes": [[" J1", "A9"]]}]
    data["components"][0]["width_mm"] = None
    plan = ArchitecturePlan.model_validate(normalize_plan(data))
    assert not plan.validate_integrity()
    assert plan.components[0].width_mm == 9
    data["nets"][0]["nodes"].append(["J1", "A12"])  # GND in the pin table
    contradictory = ArchitecturePlan.model_validate(normalize_plan(data))
    assert any("multiple nets" in msg for msg in contradictory.validate_integrity())


def test_standard_suite_offline(tmp_path):
    report = run_all_cases(CASES, tmp_path, mock_client(), verify_official_format=False)
    assert report.passed_normal == report.passed_edge == 3
    assert (tmp_path / "suite_report.json").is_file()
    for r in report.results:
        assert r.passed and r.official_validate_ok is None and r.duration_ms > 0
        assert r.artifacts and all(Path(path).is_file() for path in r.artifacts.values())
    panel = report.results[1]
    assert panel.case_id == "case02_panel_ring"
    assert panel.metrics["windows"] == 8 and panel.metrics["max_offset_mm"] <= 0.1
    assert panel.metrics["equivalent"] and not panel.metrics["unrouted_pairs"]
    assert report.results[2].metrics["reduction_pct"] >= 25
    assert report.results[3].metrics["blocked_exit_code"] == 2
    conflict = report.results[4]
    assert conflict.case_id == "edge02_opening_rollback"
    assert all(conflict.metrics[k] for k in ("intercepted", "accepted", "restored"))
    assert report.results[5].metrics["all_faults_detected"]
    case = discover_cases(CASES)[0]
    case.expected["overlaps"] = 12
    failure = run_case(case, tmp_path, mock_client(), verify_official_format=False)
    assert not failure.passed and failure.exit_code and "overlaps" in failure.errors[0]
    assert failure.artifacts["eprj3"] != report.results[0].artifacts["eprj3"]


@pytest.mark.skipif(discover_lceda_executable() is None, reason="Official EDA CLI unavailable")
def test_suite_official_all_streams(tmp_path):
    report = run_all_cases(CASES, tmp_path, mock_client())
    for r in report.results:
        assert r.passed and r.official_validate_ok, r.errors
        root = tmp_path / r.case_id
        actual = {
            p.relative_to(root).as_posix()
            for p in root.rglob("*")
            if p.suffix in {".esch2", ".ecfg", ".epcb2"}
        }
        assert actual and r.metrics["official_files"].keys() == actual
        assert all(summary["error"] == 0 for summary in r.metrics["official_files"].values())


def test_matrix_protocols_versions_redaction_and_dedup(tmp_path, monkeypatch):
    case = discover_cases(CASES)[0].case_id
    secret = "credential-for-offline-tests"
    monkeypatch.setenv("MATRIX_TEST_CREDENTIAL", secret)
    models = [
        {
            "vendor": vendor,
            "model": model,
            "api_style": style,
            "api_key_env": "MATRIX_TEST_CREDENTIAL",
            "base_url": "https://relay.invalid/" + secret,
        }
        for vendor, model, style in (
            ("Alpha", "compact-2026-01", "openai_compatible"),
            ("alpha", "large-2026-01", "openai_compatible"),
            ("Beta", "b-1.2", "anthropic"),
            ("Gamma", "g-3", "google_gemini"),
        )
    ]
    config = tmp_path / "relay config.json"
    config.write_text(json.dumps({"models": models, "case_ids": [case]}), encoding="utf-8")
    answer = breathing_light("Model-Response").model_dump_json()

    def factory(cfg):
        def handle(req):
            assert secret in str(req.url)
            if cfg.api_style == "anthropic":
                data = {
                    "content": [{"type": "text", "text": answer}],
                    "model": "revision-b",
                    "usage": {"input_tokens": 7, "output_tokens": 17},
                }
            elif cfg.api_style == "google_gemini":
                data = {
                    "candidates": [{"content": {"parts": [{"text": answer}]}}],
                    "modelVersion": "revision-g",
                    "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 17},
                }
            else:
                data = {
                    "choices": [{"message": {"content": answer}}],
                    "model": "revision-a",
                    "usage": {"prompt_tokens": 7, "completion_tokens": 17},
                }
            return httpx.Response(200, json=data)

        return UnifiedLLMClient(cfg, httpx.MockTransport(handle))

    md = tmp_path / "MODEL_COMPATIBILITY.md"
    out = tmp_path / "runs"
    report = ModelMatrixEvaluator(factory).run(
        config, out, cases_dir=CASES, markdown_out=md, verify_official_format=False
    )
    assert report.passed_vendors == report.total_vendors == 3
    root = out / report.run_id
    assert len(json.loads((root / "alpha.json").read_bytes())) == 2
    summary = (root / "summary.json").read_text("utf-8")
    markdown = md.read_text("utf-8")
    for m in report.models:
        assert m.passed_all and m.total_cases == m.passed_cases == m.model_requests == 1
        assert (m.total_prompt_tokens, m.total_completion_tokens) == (7, 17)
        assert m.total_latency_ms > 0 and len(m.reported_models) == 1
        assert Path(m.cases[0].artifacts["eprj3"]).exists()
        assert "--only-model" in m.repro_command and "--case" in m.repro_command
        for value in (m.model, m.reported_models[0], __version__, case, "eda-persona eval-models"):
            assert value in summary and value in markdown
    for path in [*root.glob("*.json"), md]:
        contents = path.read_text("utf-8")
        assert secret not in contents and "relay.invalid" not in contents


def test_cli_suite_matrix_and_invalid_selection(tmp_path):
    runner = CliRunner()
    cid = "edge02_opening_rollback"
    args = [
        "run-cases",
        "--cases-dir",
        str(CASES),
        "--case",
        cid,
        "--out",
        str(tmp_path / "suite"),
        "--skip-official-validate",
    ]
    ok = runner.invoke(app, args)
    assert ok.exit_code == 0 and "1/1 passed" in ok.output
    assert runner.invoke(app, [*args, "--case", "unknown"]).exit_code != 0
    md = tmp_path / "compat.md"
    matrix = [
        "eval-models",
        "--config",
        str(CONFIG),
        "--out",
        str(tmp_path / "runs"),
        "--case",
        cid,
        "--cases-dir",
        str(CASES),
        "--markdown-out",
        str(md),
        "--skip-official-validate",
    ]
    ok = runner.invoke(app, [*matrix, "--only-vendor", "mock"])
    assert ok.exit_code == 0 and cid in md.read_text("utf-8")
    assert runner.invoke(app, [*matrix, "--only-vendor", "missing"]).exit_code != 0


def test_cli_project_tools(tmp_path, monkeypatch):
    calls = []
    project = tmp_path / "index.eprj3"
    project.write_text("{}")

    def run(self, cmd):
        calls.append(cmd)
        failure = cmd[-1].endswith("bad.ecfg")
        data = {
            "ok": True,
            "value": {
                "ok": not failure,
                "summary": {"error": int(failure), "warning": 0, "info": 1},
            },
        }
        return CliExecResult(True, cmd, 0, json.dumps(data), "", False, data)

    runner = CliRunner()
    preview = runner.invoke(app, ["open-in-eda", str(tmp_path), "--headless"])
    assert preview.exit_code == 0 and "--headless true" in preview.output
    monkeypatch.setattr(LcedaCliBridge, "run_command", run)
    live = runner.invoke(app, ["open-in-eda", str(project), "--live"])
    assert live.exit_code == 0 and calls[-1][1:] == ["open", "--path", str(project)]
    assert runner.invoke(app, ["format-check", str(tmp_path)]).exit_code != 0
    (tmp_path / "pcb.epcb2").touch()
    good = runner.invoke(app, ["format-check", str(tmp_path)])
    assert good.exit_code == 0 and "pcb.epcb2" in good.output and "warning" in good.output
    (tmp_path / "bad.ecfg").touch()
    bad = runner.invoke(app, ["format-check", str(project)])
    assert bad.exit_code != 0 and "FAIL" in bad.output


@pytest.mark.parametrize(
    "value",
    [None, [], {"summary": None}, {"summary": {"error": False}}, {"summary": {"error": "0"}}],
)
def test_format_check_rejects_invalid_validation_reports(tmp_path, monkeypatch, value):
    (tmp_path / "board.epcb2").touch()

    def run(self, cmd):
        data = {"ok": True, "value": value}
        return CliExecResult(True, cmd, 0, json.dumps(data), "", False, data)

    monkeypatch.setattr(LcedaCliBridge, "run_command", run)
    result = CliRunner().invoke(app, ["format-check", str(tmp_path)])
    assert result.exit_code == 1 and "FAIL" in result.output
    assert "board.epcb2" in result.output
