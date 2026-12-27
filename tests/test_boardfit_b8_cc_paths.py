"""USB-C CC evidence follows conductors and actual values, independently per file."""

import pytest
from test_boardfit_b7_functions import rebuild, sample
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.boardfit.generation_evidence import review_requirements

PAIR = "CC1、CC2 各接一只 5.1kΩ 下拉电阻到地"


@pytest.mark.parametrize(
    "clause",
    [
        PAIR,
        "USB-C 的 CC1 和 CC2 各用一个电阻",
        "USB-C 有2根 CC 下拉电阻",
        "Type-C 带 CC 下拉",
        "CC1 和 CC2 分别通过 5100 Ω 电阻接地",
        "CC1、CC2各用一颗5.1kΩ电阻接GND",
        "CC1/CC2 请分别设5.1kΩ下拉",
        "ＣＣ１和ＣＣ２分别接５．１ｋΩ下拉电阻",
        "CC2、CC1各自接一个5.1千欧下拉电阻",
        "CC1 与 CC2 各有独立下拉电阻",
        "不要把 CC1 短路到 CC2",
        "CC1、CC2 不得短接",
    ],
)
def test_declared_cc_branches_are_separate_from_lamp_and_port_counts(clause):
    text = WISH + "。\n🔌 " + clause
    record = inspect_request(text)
    assert not record["problems"]
    row = record["items"]["cc_paths"]
    assert row["source"] == "explicit" and row["expected"] == 2
    (span,) = row["spans"]
    assert text[span["start"] : span["end"]] == clause
    assert record["items"]["main_count"]["source"] == "default"
    assert "usb_port" not in record["items"]


@pytest.mark.parametrize(
    "clause",
    [
        "CC1与CC2短接",
        "CC1 CC2 连在一起",
        "CC1、CC2共用一只下拉电阻",
        "CC1和CC2各接一只5.1kΩ上拉电阻",
        "CC1、CC2各用1k下拉",
        "CC1 和 CC2 都接 10k",
        "CC1、CC2各接一只5.1kΩΩ下拉电阻到地",
        "CC1、CC2各接一只5.Ω1k下拉电阻到地",
        "CC1、CC2各接一只5.1kF下拉电阻到地",
        "CC2 接地",
        "CC1 保持悬空",
        "充电口的两个 CC 一起上拉",
        "CC1 和 CC2 不要放电阻",
        "CC1、CC2 不要分别下拉",
        "❌ CC1、CC2各接5.1kΩ下拉电阻",
        "CC1 与 CC2 各用一个电阻接 VBUS",
        "CC1 与 CC1 各用一个下拉电阻",
        "CC1、CC2 只装一个 5.1kΩ 的下拉电阻",
    ],
)
def test_unclear_or_conflicting_cc_terms_do_not_disappear(clause):
    record = inspect_request(WISH + "。" + clause)
    issue = next(p for p in record["problems"] if p["key"] == "cc_paths")
    assert clause in issue["message"] and "5.1" in issue["message"]
    assert issue["spans"][0]["text"] == clause


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_wrong_cc_cannot_start_an_inference_or_save(tmp_path, strategy):
    result, calls = generate(tmp_path, WISH + "。将 CC1 接到 CC2。", strategy)
    assert not result.ok and not calls and not native(tmp_path)
    assert "CC" in str(result.critic_report)


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_four_observers_find_electrically_distinct_pull_downs(tmp_path, strategy):
    text = WISH + "。" + PAIR + "。J1.A5接CC1，J1.B5接CC2。"
    result, calls = generate(tmp_path, text, strategy)
    assert result.ok and calls == 1, result.critic_report
    report = check_generation(tmp_path, text)
    assert report["passed"], report
    rows = {row["key"]: row for row in report["requirement_check"]["rows"]}
    row = rows["cc_paths"]
    assert row["expected"] == row["actual"] == 2 and row["status"] == "pass"
    assert row["refs"] == ["J1", "R1", "R2"]
    assert set(row["proof"]) == {"logical", "pcb", "schematic", "bom"}
    for evidence in row["proof"].values():
        assert evidence["paths"] == [
            {"port": "J1", "pin": "A5", "net": "CC1", "resistor": "R1", "ohm": 5100, "to": "GND"},
            {"port": "J1", "pin": "B5", "net": "CC2", "resistor": "R2", "ohm": 5100, "to": "GND"},
        ]


def reroute(board, ref, number, dest):
    part = next(p for p in board.components if p.designator == ref)
    pin = next(p for p in part.pins if p.number == number)
    pin.net = dest
    return rebuild(board)


@pytest.mark.parametrize(
    "fault",
    ["short", "same", "extra", "pull_up", "wrong_ohm", "missing", "cc_to_ground"],
)
@pytest.mark.parametrize("source", ["logical", "schematic", "pcb"])
def test_only_the_broken_view_reports_a_fault(source, fault):
    record = inspect_request(WISH + "。" + PAIR)
    board = sample()
    if fault == "wrong_ohm":
        next(p for p in board.components if p.designator == "R1").value = "10k"
    else:
        reroute(
            board,
            *{
                "short": ("J1", "B5", "CC1"),
                "same": ("R1", "1", "CC2"),
                "extra": ("C1", "1", "CC2"),
                "pull_up": ("R2", "2", "VBUS"),
                "missing": ("R2", "1", None),
                "cc_to_ground": ("J1", "A5", "GND"),
            }[fault],
        )
    versions = {"logical": sample(), "pcb": sample(), "schematic": sample()}
    versions[source] = board
    check = review_requirements(record, method="reference", **versions)
    row = next(r for r in check["rows"] if r["key"] == "cc_paths")
    assert not check["passed"]
    assert [k for k, proof in row["proof"].items() if proof["issues"]] == [source]
    assert row["proof"][source]["value"] < 2 and "CC" in row["reason"]


def test_a_bad_default_branch_is_caught_without_a_cc_keyword():
    board = reroute(sample(), "C1", "1", "CC1")
    review = review_requirements(inspect_request(WISH), board, method="reference")
    row = next(r for r in review["rows"] if r["key"] == "battery")
    assert row["status"] == "conflict" and "CC" in row["reason"]


def test_topology_proof_is_not_hardcoded_to_the_label():
    record = inspect_request(WISH + "。" + PAIR)
    board = sample()
    for part in board.components:
        for pin in part.pins:
            if pin.net == "CC1":
                pin.net = "CONFIG_A"
        if part.designator == "R1":
            part.designator = "R41"
    report = review_requirements(record, rebuild(board), method="reference")
    row = next(r for r in report["rows"] if r["key"] == "cc_paths")
    assert row["status"] == "not_run"
    path = row["proof"]["logical"]["paths"][0]
    assert path["net"] == "CONFIG_A" and path["resistor"] == "R41"
