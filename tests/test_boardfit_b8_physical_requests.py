"""Explicit terminal edits and missing pad data must not silently become a default circuit."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation


@pytest.mark.parametrize(
    "sentence",
    [
        "J2.1改接GND",
        "别把J2.1接BAT",
        "J2.1不可接BAT",
        "J2.2不接地",
        "J2.1与GND相连",
        "J2.1走GND",
        "D1接地",
        "D1连接到电源",
        "D1的引脚2与R1相接",
        "D1结点换到R6",
        "D2接充电状态网",
        "R1.1 改到 CC2",
        "J2 1脚改接到地",
        "给U1增加焊盘6",
        "把U2的3脚删除",
        "让NC接地",
        "要求实物验证通过",
        "裸露焊盘直接接地",
        "U2采用DIP-8",
        "U1封装必须为SOIC-8",
        "C2用0603封装",
        "U1用ESOP-8封装并短接EP和地",
        "U1.9直接接地",
        "U1的EP接地",
        "U1.EP 连接地",
        "U2的3脚留空",
        "U2 第3脚 NC",
        "U2留空第3脚",
        "U2 pin3 NC",
        "U2.3留作测试",
        "U1.6必须有焊盘",
        "U2.3 需要焊盘",
    ],
)
def test_missing_or_unsupported_physical_requirement_is_located(sentence):
    text = WISH + "。" + sentence
    record = inspect_request(text)
    assert record["problems"], sentence
    assert any(
        text[s["start"] : s["end"]] == s["text"] == sentence
        for p in record["problems"]
        for s in p["spans"]
    )


@pytest.mark.parametrize(
    "sentence,terminal,net",
    [
        ("J2.1 直接接 BAT", "J2.1", "BAT"),
        ("J2 的 2 号脚接地", "J2.2", "GND"),
        ("J2.2 脚接地", "J2.2", "GND"),
        ("U2 pin6 连接 RAMP", "U2.6", "RAMP"),
        ("U2.6 与 RAMP 相连", "U2.6", "RAMP"),
        ("J1.A5 直接连到 CC1", "J1.A5", "CC1"),
        ("R1.2 和 GND 相接", "R1.2", "GND"),
    ],
)
def test_specific_pin_remains_a_supported_choice(sentence, terminal, net):
    record = inspect_request(WISH + "。" + sentence)
    assert not record["problems"]
    assert record["items"][terminal]["expected"] == net


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_unconfirmed_land_not_sent_to_a_model(tmp_path, strategy):
    text = WISH + "。U1 的 EP 接地，U2 第3脚留空"
    result, calls = generate(tmp_path, text, strategy)
    assert not result.ok and calls == 0 and not native(tmp_path)
    issue = result.critic_report.findings_by_designator["project"][0]
    assert "U1 的 EP 接地" in issue["message"] and "缺证" in issue["message"]


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_drawing_label_can_be_checked_without_granting_physical_approval(tmp_path, strategy):
    text = WISH + "。U1 采用 ESOP-8 封装，Ｕ２封装为 ＳＯＩＣ－８，R1用0603封装，R1取5.1kΩ。"
    result, calls = generate(tmp_path, text, strategy)
    assert calls == 1 and result.ok, result.critic_report
    report = check_generation(tmp_path, text)
    assert report["passed"]
    review = report["requirement_check"]
    by_ref = {r["package_ref"]: r for r in review["rows"] if "package_ref" in r}
    for ref, expected in (("U1", "ESOP-8"), ("U2", "SOIC-8"), ("R1", "0603")):
        row = by_ref[ref]
        assert row["source"] == "explicit" and row["refs"] == [ref]
        assert row["expected"] == row["actual"] == expected
        assert "实物" in row["reason"] and "待核" in row["reason"]
        assert {r["value"] for r in row["proof"].values()} == {expected}
        assert set(row["proof"]) == {"logical", "schematic", "pcb", "bom"}
        assert review["physical"]["parts"][ref]["package"] == expected
        assert not review["physical"]["parts"][ref]["physical_verified"]


@pytest.mark.parametrize(
    "sentence",
    ["R1 5.1kΩ", "R1的值为5.1kΩ", "C2 10µF", "U2用一枚 TLC555", "D2负责充电指示", "J2接口用于电池"],
)
def test_number_or_device_role_is_not_a_net_assignment(sentence):
    record = inspect_request(WISH + "。" + sentence)
    assert not record["problems"]
    assert not any(row.get("endpoint") for row in record["items"].values())
