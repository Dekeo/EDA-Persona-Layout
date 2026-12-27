"""A synthetic reply selects a network on each physical contact of the fixed kit."""

import csv
import hashlib
import json

import pytest
from test_boardfit_b7_modules import WISH, brief, client_for

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.terminal_plan import (
    assemble_terminals,
    terminal_messages,
    terminal_schema,
)
from eda_persona_layout.core.revision_inputs import read_revision_files
from eda_persona_layout.critic.breathing import review_breathing
from eda_persona_layout.eda.eprj3 import Eprj3IO

NETS = {
    "VBUS": "J1.A9 J1.B9 C1.1 U1.4 U1.8 R4.1",
    "CC1": "J1.A5 R1.1",
    "CC2": "J1.B5 R2.1",
    "PROG": "U1.2 R3.1",
    "BAT": "U1.5 J2.1 C2.1 S1.1",
    "SERIES_MID": "R4.2 D2.2",
    "CHRG_SINK": "D2.1 U1.7",
    "SWITCHED": "S1.2 U2.4 U2.8 C5.1 R5.1 D1.2",
    "CONTROL": "U2.5 C4.1",
    "TIMING": "U2.2 U2.6 R6.2 C3.1 Q1.1",
    "DIS": "U2.7 R5.2 R6.1",
    "EMIT": "Q1.2 R7.1",
    "LAMP_K": "Q1.3 D1.1",
    "GND": "J1.A12 J1.B12 R1.2 R2.2 U1.1 U1.3 U1.9 R3.2 J2.2 C1.2 C2.2 U2.1 C3.2 C4.2 C5.2 R7.2",
}
VALUES = {"program": "12k", "timing_r": "82k", "timing_c": "22uF", "emitter": "270"}


def selection(**replace):
    nets = {pad: net for net, pins in NETS.items() for pad in pins.split()} | replace
    return VALUES | {k: nets[k.split("_")[0]] for k in terminal_schema()["required"] if "." in k}


def test_every_terminal_needs_a_choice_and_no_netlist_is_supplied():
    spec = terminal_schema()
    assert spec["additionalProperties"] is False
    assert set(spec["properties"]) == set(spec["required"]) == set(selection())
    assert len(spec["required"]) == 60
    for k, field in spec["properties"].items():
        assert "default" not in field and len(field["enum"]) >= (12 if "." in k else 2)
    messages = terminal_messages(brief())
    assert messages[-1].content == WISH
    assert "R4.1=" not in messages[0].content
    raw = selection()
    for name in raw:
        for omit in (False, True):
            incomplete = dict(raw)
            if omit:
                del incomplete[name]
            else:
                incomplete[name] = " "
            with pytest.raises(ValueError):
                assemble_terminals(brief(), incomplete)
    for extra in ("allow_write", "U1.6", "U2.3"):
        with pytest.raises(ValueError):
            assemble_terminals(brief(), raw | {extra: "GND"})


def test_no_template_heals_a_miswired_pin_or_overrides_a_literal():
    demand = DesignBrief(wish_text=WISH + "，定时电阻 150 kΩ")
    with pytest.raises(ValueError, match="timing_r"):
        assemble_terminals(demand, selection())
    plan, proof = assemble_terminals(demand, selection() | {"timing_r": "150k"})
    assert plan.get_component("R6").value == "150k" and proof["requested"] == {"timing_r": "150k"}
    for pad, bad in (
        ("U2.2", "CONTROL"),
        ("U1.9", "PROG"),
        ("Q1.1", "DIS"),
        ("D1.1", "EMIT"),
        ("R4.2", "VBUS"),
        ("S1.2", "BAT"),
        ("R1.2", "CC2"),
        ("J2.2", "VBUS"),
    ):
        with pytest.raises(ValueError):
            assemble_terminals(brief(), selection(**{pad: bad}))


@pytest.mark.parametrize(
    "terminal,wrong",
    [
        ("U1.1", "VBUS"),
        ("U1.2", "GND"),
        ("U1.7", "BAT"),
        ("R3.1", "BAT"),
        ("D2.1", "SERIES_MID"),
    ],
)
def test_parameterized_wish_still_requires_a_complete_charge_circuit(terminal, wrong):
    spec = DesignBrief(wish_text=WISH + "。充电设定电阻 15 kΩ，定时电容 22 µF。")
    good = selection() | {"program": "15k"}
    system, request = terminal_messages(spec)
    assert request.content == spec.wish_text and "15k" in system.content
    plan, proof = assemble_terminals(spec, good)
    assert plan.get_component("R3").value == "15k"
    assert proof["requested"] == {"program": "15k", "timing_c": "22uF"}
    with pytest.raises(ValueError, match="逐脚功能核对|重复|短接|完整"):
        assemble_terminals(spec, selection(**{terminal: wrong}) | {"program": "15k"})


@pytest.mark.parametrize("extra", ["，改原板", "，八颗红色 LED", "，只要评估", "，改用双节电池"])
def test_unsupported_briefs_or_holds_fail_before_inference(tmp_path, extra):
    with client_for(selection(), strategy="terminals") as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(
            DesignBrief(wish_text=WISH + extra), tmp_path
        )
    assert not result.ok and not client.request_count
    assert not list(tmp_path.rglob("*.eprj3"))


@pytest.mark.parametrize("alternate", [False, True])
def test_the_proposed_pins_reach_both_documents_and_the_bom(tmp_path, alternate):
    raw = selection(
        **(
            {"D2.2": "VBUS", "D2.1": "SERIES_MID", "R4.1": "SERIES_MID", "R4.2": "CHRG_SINK"}
            if alternate
            else {}
        )
    )
    with client_for(raw, strategy="terminals") as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(brief(), tmp_path)
    assert (
        result.ok
        and result.delivery["copper_verified"]
        and result.delivery["disk_functions"]["passed"]
    )
    assert client.request_count == 1 and not client.settings["process_owned"]
    assert result.provider_info["generation"]["method"] == "terminals"
    receipt = json.loads((tmp_path / "terminal_origin.json").read_bytes())
    call = receipt["model_call"]
    assert call["selection"] == raw and json.loads(call["response_json"]) == raw
    assert hashlib.sha256(call["response_json"].encode()).hexdigest() == call["response_sha256"]
    proof = receipt["proposal"]["assembly"]
    files = read_revision_files(tmp_path, 1, direct=True)
    assert not files.load().integrity_warnings
    assert not (tmp_path / "module_origin.json").exists()
    with (tmp_path / "terminal_bom.csv").open(encoding="utf-8-sig", newline="") as stream:
        bom = {row["位号"]: row for row in csv.DictReader(stream)}
    assert len(bom) == 24
    assert len(proof["selected_terminals"]) == 56
    pcb, sch = Eprj3IO.read(files.project), Eprj3IO.read_schematic(files.project)
    assert review_breathing(pcb)["passed"]
    for board in [pcb, sch]:
        pads = {f"{c.designator}.{p.number}": p.net for c in board.components for p in c.pins}
        assert pads == proof["selected_terminals"]
        for key, value in raw.items():
            if "." in key:
                pin = key.split("_")[0]
                assert pads[pin] == proof["net_names"][value]
                assert key in bom[pin.partition(".")[0]]["模型选择项"]
    assert pads["D2.2"] == ("VBUS" if alternate else "IND")


@pytest.mark.parametrize("reason", ["short", "wrong", "timeout", "missing"])
def test_rejected_proposal_has_diagnostics_only(tmp_path, reason):
    import httpx

    body = {
        "short": selection(**{"R4.2": "VBUS"}),
        "wrong": selection(**{"U2.6": "CONTROL"}),
        "timeout": httpx.ReadTimeout("private"),
        "missing": VALUES,
    }[reason]
    with client_for(body, strategy="terminals") as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(brief(), tmp_path)
    assert not result.ok and client.request_count == 1
    assert not result.provider_info["generation"]["adopted"]
    assert not list(tmp_path.rglob("*.eprj3")) and not list(tmp_path.glob("*_origin.json"))
    assert (tmp_path / "workflow_trace.json").exists()
