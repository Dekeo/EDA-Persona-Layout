"""Device lists, ranges and ordered assignments must not drop a designator."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation


@pytest.mark.parametrize(
    "tail,bad_ref",
    [
        ("D2、D1 都是呼吸主灯", "D2"),
        ("D2，D1 用作主灯", "D2"),
        ("D2和D1 作为主灯", "D2"),
        ("D3、D1 都作主灯", "D3"),
        ("D2与D1一起呼吸", "D2"),
        ("主灯是 D1、D2", "D2"),
        ("主灯由D1和D3组成", "D3"),
        ("主灯8颗，D1～D8负责呼吸", "D2"),
        ("主灯8颗，主灯采用 D1、D3 至 D8 和 D2", "D2"),
        ("主灯八颗，Ｄ８到Ｄ１作主灯", "D2"),
        ("D2和D1分别作主灯和充电指示灯", "D2"),
        ("主灯与充电指示灯依次为Ｄ２和Ｄ１", "Ｄ２"),
        ("D1、D2 分别负责充电指示和呼吸", "D1"),
        ("充电指示、呼吸主灯分别用 D1、D2", "D1"),
        ("D2负责充电指示且参与呼吸", "D2"),
        ("D2 既要指示充电又要呼吸", "D2"),
        ("D1作为呼吸主灯并指示充电", "D1"),
        ("D1 和 D2 都不作为主灯", "D1"),
        ("D2到D9999999999都作为主灯", "D2"),
        ("D1、D3、D2分别作为呼吸灯和充电指示", "D3"),
    ],
)
def test_wrong_member_or_ambiguous_assignment_stops_before_planning(tail, bad_ref):
    text = WISH + "。" + tail
    record = inspect_request(text)
    assert any(
        p["key"] in {"main_count", "indicator_count"}
        and bad_ref in p["message"]
        and all(text[span["start"] : span["end"]] == span["text"] for span in p["spans"])
        for p in record["problems"]
    )


@pytest.mark.parametrize(
    "tail",
    [
        "D1和D2分别是主灯和充电指示灯",
        "D2、D1 分别负责指示充电和呼吸",
        "主灯和充电指示灯依次为D1与D2",
        "充电指示、呼吸主灯分别用D2、D1",
        "主灯D1和D2指示灯各一颗",
        "D1 为主灯，D2只做充电指示",
        "呼吸主灯采用Ｄ１，另用Ｄ２负责充电指示",
    ],
)
def test_assigned_independent_lamps_keep_both_roles(tail):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    assert record["items"]["main_count"]["required_refs"] == ["D1"]
    assert record["items"]["indicator_count"]["required_refs"] == ["D2"]


@pytest.mark.parametrize(
    "tail",
    [
        "D1、D3至D9都作呼吸灯",
        "主灯用D1和D3-D9",
        "主灯用 D1、D3 至 D9",
        "由 D9 至 D3、D1 共同呼吸",
        "D1，D3，D4，D5，D6，D7，D8，D9 都是主灯",
    ],
)
def test_selected_ring_lists_all_designators_and_does_not_count_them_again(tail):
    text = WISH + "。主灯八颗，" + tail + "，D2只作充电指示"
    record = inspect_request(text)
    assert not record["problems"]
    item = record["items"]["main_count"]
    assert item["expected"] == 8
    assert set(item["required_refs"]) == {"D1", *(f"D{n}" for n in range(3, 10))}
    assert any(tail == span["text"] for span in item["role_spans"])


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_grouped_role_assignment_round_trip(tmp_path, strategy):
    refused = WISH + "。D2与D1分别用作主灯和充电状态指示灯"
    result, calls = generate(tmp_path / "stop", refused, strategy)
    assert not result.ok and not native(tmp_path) and calls == 0
    text = WISH + "。D1与D2分别用作主灯和充电状态指示灯"
    out = tmp_path / "ok"
    result, calls = generate(out, text, strategy)
    assert result.ok and calls == 1 and len(native(tmp_path)) == 3
    review = check_generation(out, text)["requirement_check"]
    rows = {row["key"]: row for row in review["rows"]}
    for key, label in (("main_count", "D1"), ("indicator_count", "D2")):
        row = rows[key]
        assert row["required_refs"] == [label] and row["status"] == "pass"
        assert {tuple(item["refs"]) for item in row["proof"].values()} == {(label,)}
