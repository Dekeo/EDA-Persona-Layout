"""Compare two freshly verified new designs without inference or file writes."""

import json
import shutil
from pathlib import Path

import pytest
from test_boardfit_b7_generation_check import payloads
from test_boardfit_b7_modules import SELECTION, WISH, brief, client_for
from test_boardfit_b7_terminals import selection
from typer.testing import CliRunner

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.cli import app


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("generation-pair")
    samples = {
        "base": ("modules", SELECTION),
        "param": ("modules", SELECTION | {"timing_r": "150k"}),
        "reverse": ("modules", SELECTION | {"indicator_series": "LED_R"}),
        "pins": ("terminals", selection()),
        "other": (
            "terminals",
            selection(
                **{"D2.2": "VBUS", "D2.1": "SERIES_MID", "R4.1": "SERIES_MID", "R4.2": "CHRG_SINK"}
            ),
        ),
    }
    for name, (mode, choice) in samples.items():
        with client_for(choice, strategy=mode) as client:
            result = HardwareWorkflowOrchestrator(client).run_wish(brief(), root / name)
        assert result.ok
    return root


def compare(a, b, *flags, ok=True):
    r = CliRunner().invoke(
        app,
        [
            "boardfit-check-generation",
            str(a),
            "--wish-text",
            WISH,
            "--compare-with",
            str(b),
            *flags,
        ],
    )
    assert r.exit_code == int(not ok), r.output
    report = json.loads(r.output)
    assert report["passed"] is ok, report
    if not ok:
        assert not report.get("difference")
    return report


def test_parameter_traces_to_the_recorded_choice_and_bom(outputs, monkeypatch):
    import eda_persona_layout.llm.circuit_gguf as gguf

    monkeypatch.setattr(
        gguf, "offline_model", lambda *a, **kw: pytest.fail("must not run inference")
    )
    original = payloads(outputs)
    result = compare(outputs / "base", outputs / "param")
    assert not result["both_local"]
    assert result["same_wish"] and result["same_method"]
    delta = result["difference"]
    assert delta["bom"] == [{"ref": "R6", "field": "value", "before": "82k", "after": "150k"}]
    assert [(c["key"], c["refs"], c["before"], c["after"]) for c in delta["choices"]] == [
        ("timing_r", ["R6"], "82k", "150k")
    ]
    assert not delta["terminals"] and not delta["layout"]
    assert not delta["copper"]["changed_nets"] and not delta["board_changed"]
    assert len(delta["copper"]["preserved_nets"]) == 14
    assert not delta["copper"]["via_delta"] and delta["copper"]["length_delta_mm"] == 0
    assert payloads(outputs) == original


@pytest.mark.parametrize("a,b", [("base", "reverse"), ("pins", "other")])
def test_order_is_reflected_in_actual_terminals_and_measured_copper(outputs, a, b):
    left = compare(outputs / a, outputs / b, "--other-wish-text", WISH)["difference"]
    right = compare(outputs / b, outputs / a)["difference"]
    assert not left["bom"]
    assert {t["terminal"] for t in left["terminals"]} == {"D2.2", "D2.1", "R4.1", "R4.2"}
    assert all(
        x["before"] == y["after"] and x["after"] == y["before"]
        for x, y in zip(left["terminals"], right["terminals"], strict=True)
    )
    keys = {r["key"] for r in left["choices"]}
    assert keys == ({"indicator_series"} if a == "base" else {"D2.2", "D2.1", "R4.1", "R4.2"})
    assert left["copper"]["length_delta_mm"] == -right["copper"]["length_delta_mm"]
    assert left["copper"]["via_delta"] == -right["copper"]["via_delta"]
    assert {"VBUS", "IND", "CHG"} & set(left["copper"]["changed_nets"])
    assert sorted(left["copper"]["by_net"]) == sorted(left["copper"]["changed_nets"])


def test_cross_method_only_compares_common_fields(outputs):
    compared = compare(outputs / "base", outputs / "pins")
    assert not compared["same_method"]
    assert not compared["difference"]["terminals"]
    assert not compared["difference"]["choices"]
    assert compared["difference"]["common_choices"] == 4


def test_brief_output_keeps_bom_and_terminals_separate(outputs):
    for key, fragments in [
        ("param", ["timing_r", "R6", "82k → 150k", "端子改变 0 个", "铜线几何变化  无"]),
        ("reverse", ["indicator_series", "R_LED → LED_R", "端子改变 4 个", "D2.2", "R4.1"]),
    ]:
        result = CliRunner().invoke(
            app,
            [
                "boardfit-check-generation",
                str(outputs / "base"),
                "--wish-text",
                WISH,
                "--compare-with",
                str(outputs / key),
                "--brief",
            ],
        )
        assert result.exit_code == 0, result.output
        assert "合成应答" in result.output and "本机自启" not in result.output
        assert all(expected in result.output for expected in fragments)


def test_missing_wish_or_local_evidence_blocks_the_pair(outputs):
    a, b = outputs / "base", outputs / "param"
    missing = compare(a, b, "--other-wish-text", WISH + "!", ok=False)
    assert missing["before"]["passed"] and not missing["after"]["passed"]
    simulated = compare(a, b, "--require-local", ok=False)
    assert not simulated["before"]["passed"] and not simulated["after"]["passed"]
    assert not simulated["both_local"]
    invalid = CliRunner().invoke(
        app, ["boardfit-check-generation", str(a), "--wish-text", WISH, "--other-wish-text", WISH]
    )
    assert invalid.exit_code == 2


@pytest.mark.parametrize("target", ["same", "missing", "tamper"])
def test_an_alias_or_missing_evidence_cannot_establish_a_second_run(outputs, tmp_path, target):
    source = outputs / "base"
    other = tmp_path / "other"
    if target == "same":
        other = source / "."
    if target == "tamper":
        shutil.copytree(outputs / "param", other)
        (other / "module_bom.csv").write_bytes(b"")
    assert compare(source, other, ok=False)["error"]


def test_equivalent_replays_do_not_establish_independent_attempts(outputs, tmp_path):
    other = tmp_path / "copy"
    shutil.copytree(outputs / "base", other)
    item = compare(outputs / "base", other)
    assert item["same_artifacts"] and item["same_responses"]
    assert not item["difference"]["choices"]
    assert not item["difference"]["copper"]["changed_nets"]


def test_first_generation_is_rechecked_after_both_have_been_read(outputs, monkeypatch, tmp_path):
    import eda_persona_layout.boardfit.generation_check as check

    a = tmp_path / "first"
    shutil.copytree(outputs / "base", a)
    read = check.read_revision_files

    def concurrent(folder, *args, **kwargs):
        if Path(folder) == outputs / "param":
            (a / "module_bom.csv").write_bytes(b"swapped")
        return read(folder, *args, **kwargs)

    monkeypatch.setattr(check, "read_revision_files", concurrent)
    assert "变化" in compare(a, outputs / "param", ok=False)["error"]
