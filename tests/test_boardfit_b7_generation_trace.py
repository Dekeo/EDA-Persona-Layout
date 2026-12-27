"""Restamping a recording cannot convert an offline replay into an observed run."""

import json
import shutil

import pytest
from test_boardfit_b7_generation_check import encode, output, payloads, restamp
from test_boardfit_b7_modules import WISH
from typer.testing import CliRunner

from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.cli import app

__all__ = ["output"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("process_owned", True),
        ("model", "unrelated"),
        ("threads", 0),
        ("context_size", -1),
        ("transport", "external"),
        ("timeout_s", 0),
        ("max_requests", True),
        ("gpu_layers", 1),
        ("temperature", False),
        ("seed", 42.0),
        ("call.fragments", 0),
        ("call.seconds", -1),
        ("call.seconds", 4.9),
        ("call.seconds", 500),
        ("call.first_fragment_s", 900),
        ("call.completion_tokens", 8192),
        ("call.prompt_tokens", -1),
        ("call.prompt_tokens", 4096),
        ("call.http_status", 200.0),
        ("call.end", "2000-01-01T00:00:00+00:00"),
        ("call.end", "2999-01-01T00:00:00+00:00"),
        ("call.start", "missing"),
        ("call.output_bytes", True),
        ("trace.vendor", "another"),
        ("trace.model", "another"),
        ("trace.repair_rounds", 1),
        ("trace.exit_code", False),
        ("trace.call_duplicate", True),
        ("trace.placement", "failed"),
        ("trace.critic", "failed"),
        ("trace.no_schematic", True),
        ("trace.topology", False),
    ],
)
def test_declared_adoption_matches_the_transport_and_steps(output, tmp_path, field, value):
    copy = shutil.copytree(output, tmp_path / "rewritten")
    origin = copy / "module_origin.json"
    report = copy / "workflow_trace.json"
    o, t = json.loads(origin.read_bytes()), json.loads(report.read_bytes())
    if field.startswith("call."):
        o["model_call"][field.split(".")[1]] = value
    elif field in ("trace.vendor", "trace.model"):
        t["provider_info"][field.split(".")[1]] = value
    elif field == "trace.repair_rounds":
        t["repair_rounds"] = value
    elif field == "trace.exit_code":
        t["exit_code"] = value
    elif field in ("trace.placement", "trace.critic"):
        step = next(s for s in t["traces"] if s["agent"].lower() == field.split(".")[1])
        step["status"] = value
    elif field == "trace.no_schematic":
        t["traces"] = [s for s in t["traces"] if s["agent"] != "Schematic"]
    elif field == "trace.topology":
        next(s for s in t["traces"] if s["agent"] == "Schematic")["details"]["equivalent"] = value
    elif field != "trace.call_duplicate":
        o["settings"][field] = value
    # Change both views and rebuild the outer index, so byte comparison of the
    # two copies cannot be the only defense against a mislabeled result.
    t["provider_info"]["local_generation"] = {"calls": [o["model_call"]], "settings": o["settings"]}
    if field == "trace.call_duplicate":
        t["provider_info"]["local_generation"]["calls"] = [dict(o["model_call"], request=True)]
    encode(origin, o)
    encode(report, t)
    restamp(copy)
    before = payloads(copy)
    result = check_generation(copy, WISH, require_local=field == "process_owned")
    assert not result["passed"] and not result["local_evidence"], result
    assert before == payloads(copy)


def test_readable_result_distinguishes_source_and_failed_validation(output):
    cmd = ["boardfit-check-generation", str(output), "--wish-text", WISH, "--brief"]
    status = CliRunner().invoke(app, cmd)
    assert status.exit_code == 0
    assert "合成" in status.output and "端子" in status.output and "24" in status.output
    assert "56" in status.output and "14" in status.output and "原生" in status.output
    rejected = CliRunner().invoke(app, cmd + ["--require-local"])
    assert rejected.exit_code == 1 and "未通过" in rejected.output
    assert "本机自启" in rejected.output and "复核通过" not in rejected.output
