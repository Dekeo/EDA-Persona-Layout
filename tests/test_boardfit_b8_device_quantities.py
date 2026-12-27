"""Do not let a special part or an unbound count become a default lamp."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation


@pytest.mark.parametrize(
    "tail,expected",
    [
        ("数量8，均为主灯", 8),
        ("一颗，专作呼吸灯", 1),
        ("八只，都是主灯", 8),
        ("灯的数量8，全部作为呼吸主灯", 8),
        ("数量为八，均为主灯", 8),
    ],
)
def test_only_a_clear_following_role_can_resolve_a_subjectless_count(tail, expected):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    assert record["items"]["battery"]["source"] == "default"
    lamp = record["items"]["main_count"]
    assert lamp["source"] == "explicit" and lamp["expected"] == expected


@pytest.mark.parametrize(
    "tail",
    [
        "一个主灯，第一颗只负责充电",
        "八个主灯，第8颗兼做状态指示",
        "主灯位全部装满，必须8颗",
        "充电用的小灯除外，正面八颗",
        "主灯必须在底层",
        "正面布置8颗主灯",
        "使用普通555定时器",
        "计时芯片改成普通555",
    ],
)
def test_uncovered_role_or_location_is_not_silently_accepted(tail):
    record = inspect_request(WISH + "。" + tail)
    assert record["problems"]
    assert any(s["text"] in tail for p in record["problems"] for s in p["spans"])


@pytest.mark.parametrize(
    "tail,device",
    [
        ("用两颗555芯片", "TLC555"),
        ("两只 TLC555 定时器", "TLC555"),
        ("用 2 个 TP4056", "TP4056"),
        ("充电用两颗 TP4056", "TP4056"),
        ("BCV47 数量为 2 只", "BCV47"),
        ("TLC555用2片", "TLC555"),
        ("驱动器用两个BCV47", "BCV47"),
    ],
)
def test_more_than_one_part_cannot_be_substituted_with_one(tail, device):
    record = inspect_request(WISH + "。" + tail)
    item = record["items"][device]
    assert item["expected"] == 2
    assert any(device in p["message"] and "2" in p["message"] for p in record["problems"])
    assert record["items"]["main_count"]["source"] == "default"
    assert record["items"]["battery"]["source"] == "default"


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_explicit_chip_count_is_measured_in_the_four_artifacts(tmp_path, strategy):
    tail = "U2 需一枚 TLC555，TP4056用1颗，另需1只BCV47"
    text = WISH + "。" + tail
    result, calls = generate(tmp_path / "chip", text, strategy)
    assert result.ok and calls == 1, result.critic_report
    report = check_generation(tmp_path / "chip", text)
    assert report["passed"]
    rows = {r["key"]: r for r in report["requirement_check"]["rows"]}
    for key, ref in [("TP4056", "U1"), ("TLC555", "U2"), ("BCV47", "Q1")]:
        row = rows[key]
        assert row["refs"] == [ref] and row["expected"] == row["actual"] == 1
        assert all(r["value"] == 1 for r in row["proof"].values())
    assert rows["main_count"]["source"] == rows["battery"]["source"] == "default"


def test_two_timers_rejected_without_client_or_export(tmp_path):
    result, calls = generate(tmp_path / "wrong", WISH + "。使用两片TLC555", "modules")
    assert not result.ok and not native(tmp_path) and not calls
