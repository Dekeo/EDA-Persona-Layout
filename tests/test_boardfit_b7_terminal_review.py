"""One explicitly requested, model-authored correction, never an automatic net fill."""

import json
import shutil

import httpx
import pytest
from test_boardfit_b7_generation_check import encode, payloads, restamp
from test_boardfit_b7_modules import WISH, brief, client_for
from test_boardfit_b7_terminals import selection
from typer.testing import CliRunner

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.terminal_plan import terminal_schema
from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.cli import app

PIN = "D1.1_cathode_current_sink"
BROKEN = selection(**{"D1.1": "GND"})
GOOD = selection()


def exercise(folder, initial, second, *, rounds=1):
    calls = []

    def transport(payload):
        calls.append(payload)
        assert WISH in payload["prompt"]
        supplied = payload["json_schema"]
        if len(calls) == 1:
            assert supplied == terminal_schema()
            return initial
        assert len(calls) == 2
        assert supplied["additionalProperties"] is False
        keys = supplied["required"]
        assert all(key in GOOD and "." in key for key in keys)
        assert supplied["properties"] == {k: terminal_schema()["properties"][k] for k in keys}
        return second(keys)

    with client_for(transport, strategy="terminals", terminal_review=True) as client:
        b = brief()
        b.max_repair_rounds = rounds
        result = HardwareWorkflowOrchestrator(client).run_wish(b, folder)
        assert client.settings["max_requests"] == 2
        assert client.request_count == len(calls)
    return result, calls


def correct(keys):
    return {k: GOOD[k] for k in keys}


@pytest.fixture(scope="module")
def recovered(tmp_path_factory):
    out = tmp_path_factory.mktemp("terminal-recovery") / "fresh"
    result, calls = exercise(out, BROKEN, correct)
    assert result.ok and result.repair_rounds == 1
    (proposal,) = result.provider_info["generation"]["proposals"]
    assert proposal["assembly"]["choices"] == GOOD
    assert not proposal["fallback"]
    assert len(calls) == 2
    terms = {k.partition("_")[0] for k in calls[-1]["json_schema"]["required"]}
    assert terms == {"D1.2", "D1.1", "Q1.3"}
    assert '"D1.1_cathode_current_sink"' not in calls[-1]["prompt"]
    assert calls[0]["prompt"] != calls[1]["prompt"]
    return out


def test_a_complete_replacement_has_two_reproducible_model_sources(recovered):
    before = payloads(recovered)
    origin = json.loads(before["terminal_origin.json"])
    assert origin["version"] == 3
    first, second = origin["initial_call"], origin["model_call"]
    assert json.loads(first["response_json"]) == BROKEN and first["request"] == 1
    assert len(second["selection"]) == 3 and second["request"] == 2
    assert first["selection"] | json.loads(second["response_json"]) == GOOD
    check = check_generation(recovered, WISH)
    assert check["passed"] and check["response_verified"]
    assert check["choices"] == GOOD
    assert check["response_hashes"] == [first["response_sha256"], second["response_sha256"]]
    reviewed = check["terminal_review"]
    assert reviewed["changed"] == {PIN: ["GND", "LAMP_K"]}
    assert reviewed["status"] == "verified" and reviewed["findings"]
    assert not check_generation(recovered, WISH, require_local=True)["passed"]
    assert check["source"] == "synthetic"
    assert before == payloads(recovered)


@pytest.mark.parametrize(
    "flag", ["base", "patch", "combined", "status", "payload", "order", "round"]
)
def test_restamping_files_does_not_fake_a_successful_repair(recovered, tmp_path, flag):
    folder = tmp_path / "copy"
    shutil.copytree(recovered, folder)
    receipt = json.loads((folder / "terminal_origin.json").read_bytes())
    trace = json.loads((folder / "workflow_trace.json").read_bytes())
    generation = trace["provider_info"]["generation"]
    local = trace["provider_info"]["local_generation"]
    if flag == "base":
        receipt["initial_call"]["response_json"] += " "
    elif flag == "patch":
        receipt["model_call"]["selection"][PIN] = "DIS"
    elif flag == "combined":
        receipt["proposal"]["assembly"]["choices"][PIN] = "DIS"
    elif flag == "status":
        generation["terminal_review"]["status"] = "stalled"
    elif flag == "payload":
        receipt["model_call"]["payload_sha256"] = "e" * 64
    elif flag == "order":
        local["calls"].reverse()
    elif flag == "round":
        trace["repair_rounds"] = 0
    if flag != "order":
        local["calls"] = [receipt["initial_call"], receipt["model_call"]]
    generation["proposals"] = [receipt["proposal"]]
    encode(folder / "terminal_origin.json", receipt)
    encode(folder / "workflow_trace.json", trace)
    restamp(folder)
    assert not check_generation(folder, WISH)["passed"]


@pytest.mark.parametrize(
    "kind", ["no_change", "wrong", "partial", "extra", "blank", "timeout", "value"]
)
def test_one_attempt_cannot_replace_a_function_with_a_partial_or_out_of_scope_reply(tmp_path, kind):
    def response(keys):
        data = correct(keys)
        if kind == "no_change":
            data[PIN] = "GND"
        elif kind == "wrong":
            data[PIN] = "DIS"
        elif kind == "partial":
            del data[PIN]
        elif kind == "extra":
            data["U1.1_TEMP_disable_low"] = "VBUS"
        elif kind == "blank":
            return None
        elif kind == "timeout":
            return httpx.ReadTimeout("private")
        else:
            data["program"] = "10k"
        return data

    result, calls = exercise(tmp_path, BROKEN, response)
    assert not result.ok and len(calls) == 2
    generation = result.provider_info["generation"]
    assert not generation["adopted"] and not generation["proposals"]
    assert result.repair_rounds == 1
    state = generation["terminal_review"]
    assert state["status"] == {"no_change": "stalled", "wrong": "regressed"}.get(kind, "rejected")
    assert not list(tmp_path.rglob("*.eprj3")) and not list(tmp_path.glob("*_origin.json"))


@pytest.mark.parametrize(
    "initial,rounds",
    [
        (None, 1),
        ({"program": "12k"}, 1),
        (GOOD | {PIN: " "}, 1),
        (GOOD | {"approve_scope": True}, 1),
        (BROKEN, 0),
        (GOOD, 1),
    ],
)
def test_incomplete_input_and_first_pass_success_do_not_trigger_review(tmp_path, initial, rounds):
    result, calls = exercise(tmp_path, initial, correct, rounds=rounds)
    assert len(calls) == 1 and result.repair_rounds == 0
    assert result.ok == (initial == GOOD)
    if result.ok:
        assert check_generation(tmp_path, WISH)["passed"]


@pytest.mark.parametrize("mode", ["modules", "direct", None])
def test_recheck_is_limited_to_a_local_terminal_request(tmp_path, monkeypatch, mode):
    import eda_persona_layout.llm.circuit_gguf as gguf

    monkeypatch.setattr(gguf, "offline_model", lambda *a, **k: pytest.fail("must not open model"))
    flags = ["--local-model", "qwen3-vl:4b", "--generation", mode] if mode else []
    target = tmp_path / "result"
    result = CliRunner().invoke(
        app, ["wish", WISH, "--out", str(target), "--review-terminals", *flags]
    )
    assert result.exit_code == 3 and "逐脚" in result.output
    assert not target.exists()
