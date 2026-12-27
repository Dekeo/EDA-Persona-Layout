"""Keep exclusions distinct from requests to remove or merge components."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request


@pytest.mark.parametrize(
    "clause,count",
    [
        ("主灯不含充电指示灯，共1颗", 1),
        ("主灯数量不含充电指示灯，共8颗", 8),
        ("主灯八颗，充电指示不要计入主灯", 8),
        ("D1只做主灯，D2不能算主灯", 1),
        ("D1不能当作充电指示灯，指示只用D2", 1),
        ("D2 不要算作呼吸主灯，主灯有八颗", 8),
        ("D2 不属于主灯，单独指示充电", 1),
        ("供电使用1S受保护电池，仅用USB-C充电", 1),
        ("共用电源，但不共用灯，主灯和充电指示各一只", 1),
        ("充电状态灯和主灯分开", 1),
        ("主指示区采用八颗呼吸灯", 8),
        ("同一电池供电，主灯和指示灯各1颗", 1),
    ],
)
def test_count_exclusions_leave_an_independent_status_lamp(clause, count):
    req = inspect_request(WISH + "。" + clause)
    assert not req["problems"]
    assert req["items"]["main_count"]["expected"] == count
    assert req["items"]["indicator_count"]["expected"] == 1


@pytest.mark.parametrize(
    "clause",
    [
        "只用一颗 LED 同时担当主灯和充电指示灯",
        "主灯和指示共用一颗灯",
        "主灯和充电指示灯为同一颗",
        "D2也要渐变",
        "D1和D2一起呼吸",
        "D2不能算作指示灯",
        "D1不要用作主灯",
        "主灯不需要充电指示灯",
        "8颗主灯里面含1颗充电指示",
        "8个呼吸灯，其中一个兼做充电指示灯",
        "充电灯同时担任主灯",
        "用主灯兼任充电状态指示",
        "不要把D1算入主灯",
        "取消充电指示，保留主灯",
    ],
)
def test_shared_or_removed_lights_are_not_two_separate_branches(clause):
    req = inspect_request(WISH + "。" + clause)
    assert req["problems"]
    assert any(
        clause in row["message"] or any(s["text"] in clause for s in row["spans"])
        for row in req["problems"]
    )


@pytest.mark.parametrize(
    "clause",
    [
        "仅使用USB供电",
        "电源只接Type-C",
        "用未带保护的单节电池",
        "要求接裸电芯",
        "只用USB-C供电",
        "主电源仅来自USB口",
    ],
)
def test_contradictory_power_source_or_unprotected_cell_cannot_be_adopted(clause):
    req = inspect_request(WISH + "。" + clause)
    error = next(x for x in req["problems"] if x["key"] == "battery")
    assert "1S" in error["message"] and clause in error["message"]


@pytest.mark.parametrize("clause", ["主灯和充电指示用同一颗LED", "电源只接USB", "D2也要呼吸"])
def test_fixed_reference_is_not_requested_for_explicit_role_conflicts(tmp_path, clause):
    result, calls = generate(tmp_path / "output", WISH + "。" + clause, "modules")
    assert not result.ok and not native(tmp_path)
    assert calls == 0


@pytest.mark.parametrize(
    "tail",
    [
        "只要一颗红色充电指示灯",
        "整板仅有1枚充电指示灯",
        "全板只用一颗状态灯",
        "整板只装一个指示灯",
    ],
)
def test_exclusive_status_lamp_needs_confirmation_of_main_role(tail):
    record = inspect_request(WISH + "。" + tail)
    issue = next(p for p in record["problems"] if p["key"] == "indicator_count")
    assert tail in issue["message"] and "主灯" in issue["message"]
    assert issue["code"] == "REQUIREMENT_UNRESOLVED"


@pytest.mark.parametrize(
    "tail",
    [
        "只要一颗主灯，充电指示另算",
        "主灯8颗，另只要一枚充电指示灯",
        "充电指示灯只要1颗",
        "主灯1只，指示灯单独再加一颗",
        "主灯八颗，只要一颗红色充电指示灯",
        "另外只需要一颗充电状态指示灯",
    ],
)
def test_explicit_main_or_local_modifier_keeps_the_roles_distinct(tail):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    assert record["items"]["indicator_count"]["expected"] == 1
