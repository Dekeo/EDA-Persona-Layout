"""Keep model numbers, pack notation and BOM multipliers separate."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request


@pytest.mark.parametrize("role", ["LiPo", "Li-Ion", "电池包", "lithium battery", "锂电"])
@pytest.mark.parametrize("notation,expected", [("２ Ｓ", "2S"), ("1s2P", "1S2P"), ("1 S", "1S")])
@pytest.mark.parametrize("first", [True, False])
def test_cell_tokens_have_boundaries_after_whitespace_normalization(
    role, notation, expected, first
):
    tail = f"{role} {notation}" if first else f"{notation} {role}"
    text = WISH + "。采用 " + tail + " 供电"
    record = inspect_request(text)
    cell = record["items"]["battery"]
    assert cell["source"] == "explicit" and cell["expected"] == expected, record["problems"]
    assert bool(record["problems"]) == (expected != "1S")
    (span,) = cell["spans"]
    assert text[span["quantity_start"] : span["quantity_end"]] == notation


@pytest.mark.parametrize(
    "text",
    [
        "主灯 x 8",
        "主灯x8",
        "主 LED X 8颗",
        "LED × 8",
        "8-LED 呼吸灯",
        "8 x red LED做主灯",
        "呼吸灯 ×8",
        "D1 做主灯，LEDx8",
    ],
)
def test_component_multipliers_are_counts(text):
    record = inspect_request(WISH + "。" + text)
    assert record["items"]["main_count"]["expected"] == 8, record["history"]
    assert not record["problems"]


@pytest.mark.parametrize(
    "tail",
    [
        "TLC555用于定时，D1是主灯，D2只显示充电状态",
        "定时使用TLC555，功率开关位号为S1",
        "J2 用于电池，U1负责充电",
        "R6用100k，D1和D2分工明确",
    ],
)
def test_identifiers_do_not_become_supply_or_led_counts(tail):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    assert not record["history"]


@pytest.mark.parametrize(
    "tail,expected",
    [
        ("主灯从1颗改成八颗", 8),
        ("主灯从八颗改回一颗", 1),
        ("之前主灯八颗，现修订为单颗", 1),
        ("原先主灯一颗，正式修订为8颗", 8),
        ("8颗主灯。更正为1颗。", 1),
    ],
)
def test_replacement_inherits_the_nearest_subject(tail, expected):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    assert record["items"]["main_count"]["expected"] == expected
    assert record["items"]["battery"]["source"] == "default"
    assert any(m["key"] == "main_count" and m["superseded"] for m in record["history"])


@pytest.mark.parametrize(
    "text,subject",
    [
        ("主灯 x 2", "main_count"),
        ("主LED至少使用8个", "main_count"),
        ("电池x2", "battery"),
        ("2P LiPo", "battery"),
        ("供电 LiPo 1S2P", "battery"),
        ("单节电池，主灯 1 到 8 个均可", "main_count"),
        ("电池 1S，LiPo 2S", "battery"),
    ],
)
def test_unavailable_or_uncertain_multiplier_is_not_defaulted(text, subject):
    record = inspect_request(WISH + "。" + text)
    assert record["items"][subject]["source"] == "explicit"
    problem = next(p for p in record["problems"] if p["key"] == subject)
    assert problem["spans"] and all(s["text"] in text for s in problem["spans"])


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
@pytest.mark.parametrize("tail", ["LiPo 2 S", "1S2P Li-ion", "电池 x2", "主灯x2"])
def test_fixed_answers_cannot_hide_explicit_tokens(tmp_path, strategy, tail):
    result, calls = generate(tmp_path / "test", WISH + "。" + tail, strategy)
    assert not result.ok and not native(tmp_path) and calls == 0
    assert tail in str(result.critic_report)
