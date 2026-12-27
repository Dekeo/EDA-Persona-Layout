"""Verify the ordering of a physical event and a requested copy operation."""

import pytest
from test_boardfit_b7_approval_scope import COPY, LIMIT, parse
from test_boardfit_b7_prerequisites import revise

from eda_persona_layout.boardfit.brief_approval import approval_record
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import preview_only


@pytest.mark.parametrize(
    "event",
    [
        "首件过检",
        "外壳实装通过",
        "首批样品齐套",
        "实物到场",
        "完成耐久性测试",
        "检验报告签发",
        "试装结果达标",
        "供应商交样",
        "插头到货",
        "样板实测过关",
        "客户试装合格",
        "真机验证 OK",
    ],
)
@pytest.mark.parametrize("syntax", ["{event}再写副本。", "但要等待{event}。", "前提是{event}。"])
def test_conditions_on_either_side_of_permission_and_without_a_comma(event, syntax):
    original = LIMIT + COPY + syntax.format(event=event)
    scope = parse(original)
    assert scope["preview_only"] and preview_only(original)
    assert coverage_gaps(original, "J1", parse(LIMIT))
    required = approval_record(original, scope)["prerequisites"]
    assert [e["requirement"] for e in required] == [event.replace(" ", "")]


@pytest.mark.parametrize(
    "advice",
    [
        "允许换型，等本次改版完成后再试装。",
        "试装未出现问题，允许在新副本换型。",
        "不要求再等待实物检验，直接换型。",
        "等样机试装的要求已撤销。现在允许换型。",
        "不等实物了，目前授权新副本换型。",
        "现在直接更换，先改副本，再拿样板测试。",
        "无须等到试装结果，请在新副本写入。",
    ],
)
def test_waiver_and_postchange_testing(advice):
    original = LIMIT + advice
    scope = parse(original)
    assert not preview_only(original) and not scope["clarifications"]
    assert approval_record(original, scope)["state"] == "request"


def test_qualified_timing_is_one_condition_and_invalid_markers_do_not_satisfy_it():
    original = LIMIT + "但需等样机试装合格之后才能在副本中换型。"
    checks = approval_record(original, parse(original))["prerequisites"]
    assert len(checks) == 1
    assert checks[0]["text"] == "等样机试装合格之后"
    for false_claim in ("样机试装合已格。", "样机试装已合格。此说法不实。", "样机试装已合格？"):
        with pytest.raises(ValueError):
            revise(original, false_claim)
    assert revise(original, "样机试装已合格。")["after"]["approval"]["state"] == "request"


def test_pause_is_also_detected_by_the_independent_reader():
    original = LIMIT + "暂时别做任何修改。"
    assert preview_only(original)
    assert coverage_gaps(original, "J1", parse(LIMIT))


@pytest.mark.parametrize("prefix", ["前提是", "等到", "仅在", "只有"])
def test_remeasuring_a_cutout_is_not_drilling(prefix):
    text = LIMIT + COPY + prefix + "开孔复测无误。"
    assert parse(text)["preview_only"]
    assert coverage_gaps(text, "J1", parse(LIMIT))


@pytest.mark.parametrize(
    "instruction",
    [
        "开孔再更换。",
        "开槽。再更换。",
        "请开孔复测。",
        "先开孔复测。",
        "新开孔复测合格后再处理。",
        "请移动开孔再复测。",
        "改大开孔，复测无误后再写。",
        "等到开孔复测无误，还要扩大孔位。",
        "等到开孔复测后，再钻一个新孔。",
    ],
)
def test_a_real_geometry_change_remains_out_of_scope(instruction):
    with pytest.raises(ValueError):
        parse(LIMIT + COPY + instruction)
