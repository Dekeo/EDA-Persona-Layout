"""Disambiguate role, cardinality, pack arrangement and quantities in context."""

import pytest
from test_boardfit_b7_modules import WISH

from eda_persona_layout.agents.generation_scope import inspect_request


def inspect(extra):
    return inspect_request(WISH + "。" + extra)


@pytest.mark.parametrize(
    "text,expected,cells,series,parallel",
    [
        ("供电使用 1S1P", "1S", 1, 1, 1),
        ("供电采用两块串联的锂电池", "2S", 2, 2, 1),
        ("电池为２Ｓ", "2S", 2, 2, 1),
        ("电池用两节并联", "1S2P", 2, 1, 2),
        ("锂电池组成 1S2P", "1S2P", 2, 1, 2),
        ("电池一串二并", "1S2P", 2, 1, 2),
        ("供电 ３Ｐ２Ｓ", "2S3P", 6, 2, 3),
        ("三串两并供电", "3S2P", 6, 3, 2),
    ],
)
def test_pack_cells_and_ratios_are_reported_even_when_unsupported(
    text, expected, cells, series, parallel
):
    record = inspect(text)
    item = record["items"]["battery"]
    assert (item["expected"], item["cells"], item["series"], item["parallel"]) == (
        expected,
        cells,
        series,
        parallel,
    )
    assert bool(record["problems"]) == (cells != 1)
    if cells != 1:
        assert text in record["problems"][0]["message"]
        assert expected in record["problems"][0]["message"]


@pytest.mark.parametrize(
    "text",
    [
        "主灯1颗，充电状态灯另加1颗",
        "主灯1颗，其中D1用来呼吸，D2负责指示充电",
        "主灯（D1）一颗，指示灯（D2）一颗",
        "主灯D1和充电指示D2各1颗",
        "一块受保护锂离子电池，J2 是电池座",
        "D2 用作充电指示灯",
        "充电指示灯标号 D2，另一颗 D1 作为主灯",
        "D1 和 D2 为红色",
        "LED一共两颗，其中一盏指示充电",
        "D1呼吸，D2指示充电",
        "主灯1颗，另外要一颗充电状态指示灯",
        "用1颗灯呼吸，另外用1颗显示充电状态",
        "一节 18650，红色 LED 一颗，充电指示灯另计",
        "供电一节，此外主灯选一颗",
    ],
)
def test_numbers_in_designators_and_supported_roles_are_allowed(text):
    result = inspect(text)
    assert not result["problems"], result["problems"]
    assert result["items"]["main_count"]["expected"] == 1


@pytest.mark.parametrize(
    "text",
    [
        "主灯用８颗充电指示灯另外一颗",
        "主灯安装数量不含指示灯为八颗",
        "LED 灯总共9颗，其中主灯8颗",
        "D1 是第1个主灯，主灯共8个",
        "主灯共8颗，D2只做充电指示",
        "总共 9 颗灯，其中一颗显示充电状态，其余八颗负责呼吸",
        "D2不算在内，主灯共八颗",
        "八颗主灯，另有一枚充电指示灯",
        "主灯只做八枚，另有1个灯负责充电指示",
        "主灯原来想用一颗，现在改为八颗",
        "主灯一颗。更正为八颗。充电指示灯另计",
        "八颗呼吸灯，一个充电状态指示灯，供电由一枚电芯提供",
    ],
)
def test_status_not_in_main_number(text):
    result = inspect(text)
    assert not result["problems"], result["problems"]
    assert result["items"]["main_count"]["expected"] == 8
    assert result["items"]["indicator_count"]["expected"] == 1


@pytest.mark.parametrize(
    "text",
    [
        "主灯在1和8之间",
        "一颗和八颗主灯还没决定",
        "主灯要1±1颗",
        "主灯用1颗还是8颗没定",
        "主灯并非一颗",
        "主灯不止一颗",
        "主灯不得少于1颗",
        "主灯要单灯，但也要求8颗",
        "主灯一颗半",
        "主灯-1颗",
        "主灯要1/2颗",
        "主灯只放一颗，另加一颗主灯",
        "主灯要一颗且另外一颗也要做主灯",
        "主灯需要一颗+备用灯1颗",
        "充电指示灯也要呼吸",
        "充电指示灯要一颗，另外加一个工作状态灯",
        "D2 做主灯",
        "D1 和 D2 都是主灯",
        "D1 当作状态指示灯",
        "D1 不要用于呼吸",
        "充电灯用D1，主灯用D2",
        "电池，请给两块",
        "电池1节再接一节",
        "电源只用一节电池，后加一块备用",
        "供电由两块带保护板的锂电池提供",
        "主灯一个，另配两枚充电状态指示灯",
        "两块电池的接线关系不知道",
        "供电用一个电池再加一块电池并联",
    ],
)
def test_unresolved_counts_cannot_be_silently_downgraded(text):
    record = inspect(text)
    assert record["problems"], text
    for problem in record["problems"]:
        for span in problem["spans"]:
            assert record["text"][span["start"] : span["end"]] == span["text"]
