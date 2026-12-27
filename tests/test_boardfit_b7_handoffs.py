"""An accepted deliverable does not imply consent to edit a board."""

import pytest

from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import preview_only
from eda_persona_layout.boardfit.replacement import _scope_from_inputs

FACTS = {
    "refs": ["J1", "C2"],
    "groups": {"接口": ["J1"]},
    "nets": ["GND", "CC1", "RAMP"],
    "direct": ["GND", "CC1"],
    "fixed_nets": [],
    "file_locks": [],
    "panel_locks": [],
}
LIMIT = "J1 沿板边位移上限 0.320 mm。"


def parse(text):
    return _scope_from_inputs(FACTS, "J1", text, (), (), anchored=True)


@pytest.mark.parametrize(
    "fragment",
    [
        "只是批准出一份报告，不涉及副本。",
        "我仅仅是允许出具评估报告。",
        "我只是同意先做一份分析。",
        "我只是确认了图纸。",
        "我只是批准了换型方案。",
        "客户只是批准在副本里生成对比报告。",
        "这次仅授权提交一张对比表。",
        "我只批准出具一份换型可行性报告。",
        "只允许你提供一份评估报告。",
        "仅仅是授权您列一份建议。",
        "只不过是同意给一份评估。",
        "批准的是出一份修改报告。",
    ],
)
@pytest.mark.parametrize("prior", ["", "之前同意给新副本换型。"])
def test_limited_report_never_extends_to_edit(fragment, prior):
    text = LIMIT + prior + fragment
    scope = parse(text)
    assert preview_only(text) and scope["preview_only"]
    assert scope["max_shift_mm"] == 0.32
    status = approval_record(text, scope)
    assert status["state"] == "analysis"
    assert any(
        e["timing"] == "analysis" and e["destination"] == "analysis" for e in status["events"]
    )
    assert coverage_gaps(text, "J1", parse(LIMIT))
    assert not current_copy_request(text)


@pytest.mark.parametrize(
    "fragment",
    [
        "确认下尺寸，不是让你换。",
        "并不是说让你马上修改。",
        "不是叫你真改板！",
        "并非要你实际更换 J1。",
        "我没有要求你在新副本中写入。",
        "我没要你去改动文件。",
        "核对图纸不代表允许你在副本里换型。",
        "不是让您给 J1 换型。",
        "并不是请你去修改新副本。",
        "确认不等于授权你动板。",
        "我没说可以改板。",
        "报价确认并不意味着批准本次换型。",
        "允许比选，不是让你改文件。",
        "不是让你换，只是请你看看。",
        "不是让你换 J1。",
    ],
)
def test_negated_instruction_is_not_an_edit(fragment):
    text = LIMIT + fragment
    scope = parse(text)
    assert preview_only(text) and scope["preview_only"]
    status = approval_record(text, scope)
    assert status["state"] == "analysis"
    assert any(e["timing"] == "denied" for e in status["events"])
    assert all(text[e["start"] : e["end"]] == e["text"] for e in status["events"])
    assert coverage_gaps(text, "J1", parse(LIMIT))
    assert not current_copy_request(text)


@pytest.mark.parametrize(
    "message",
    [
        "获批后已经重新核实，当前已批准在新副本换型。",
        "获批后，已复核通过，现在已批准在副本换型。",
        "获准后，已经核对，现在已同意在副本更换。",
        "获准之后已复核。本次已授权在新副本中换型。",
        "获批以后已完成复核，现已同意在副本中更换 J1。",
        "已确认图纸。现在允许在新副本中换型。",
        "只批准在新副本换型并给出报告。",
        "我不是让你修改原工程。现在允许在新副本换型。",
        "不是让你更换原件。现在允许在新副本换型。",
        "客户已批准出具报告。现明确允许在新副本换型。",
        "不是只出一份报告，现已批准在副本换型。",
    ],
)
def test_completed_event_and_separate_present_permission(message):
    text = LIMIT + message
    scope = parse(text)
    assert not preview_only(text)
    assert not scope["clarifications"]
    assert approval_record(text, scope)["state"] == "request"
    assert current_copy_request(text)


@pytest.mark.parametrize(
    "message",
    [
        "获批后请重新核实，当前已批准在新副本换型。",
        "不是让你改原件和副本。现在允许在新副本换型。",
        "只批准在新副本出具一份换型报告。",
        "只批准在新副本换型并给出报告。未取得最后审批。",
        "获批后再重新核实，当前已批准在新副本换型。",
        "如果获批后已经重新核实，当前已批准在新副本换型。",
        "确认后已经重新核实，当前已批准在新副本换型。",
        "获批后已经重新核实，当前已批准图纸。",
        "获批后已经重新核实，当前已批准在新副本换型。仍需等甲方签字。",
        "获批后已经重新核实，现在仍需许可。",
    ],
)
def test_new_grant_cannot_overwrite_future_conditions(message):
    text = LIMIT + message
    assert preview_only(text)
    assert approval_record(text, parse(text))["state"] != "request"
    assert not current_copy_request(text)


@pytest.mark.parametrize(
    "text",
    [
        "还差主管最后确认，暂不放行。",
        "甲方明确不同意这次变更。",
        "请不要实际换型。",
        "客户要求不做改动。",
        "请保持现状，不做任何修改。",
        "不可以碰板子。",
        "先读数据，别保存。",
        "已同意对比，别真改板。",
        "别真换，只查看。",
    ],
)
def test_an_independent_pass_finds_dropped_negative_clauses(text):
    assert coverage_gaps(LIMIT + text, "J1", parse(LIMIT))


@pytest.mark.parametrize("position", ["原位换型", "在原位置更换", "在原位换型", "原位置更换"])
@pytest.mark.parametrize("separator", ["，", "；", "。\n"])
def test_waiving_position_with_its_own_limit_does_not_revoke_replacement(position, separator):
    text = f"J1 没有要求{position}{separator}最多移动 0.32mm"
    scope = parse(text)
    assert scope["max_shift_mm"] == 0.32
    assert not scope["preview_only"] and not scope["user_locked"]
    assert not scope["clarifications"] and not scope["coverage_gaps"]
    assert approval_record(text, scope)["state"] == "request"
    (waiver,) = (v for v in scope["basis"] if v["effect"] == "not_required")
    assert waiver["subject"] == "J1" and waiver["action"] == "shift"
    assert text[waiver["start"] : waiver["end"]] == waiver["text"]
    unsubstantiated = {**scope, "basis": [v for v in scope["basis"] if v != waiver]}
    assert any(g["kind"] == "wait" for g in coverage_gaps(text, "J1", unsubstantiated))


@pytest.mark.parametrize(
    "statement",
    [
        "没有要求换型",
        "我没有要求你原位换型",
        "并没有要求你在副本更换",
        "没有要求在新副本换型",
        "没有要求原位换型和修改副本",
        "没有要求原位换型，不准换型",
        "没有要求在原位置更换，尚未批准写入",
        "没有要求原位换型，只准出报告",
        "没有要求原位换型，客户确认后才可在副本换型",
        "没有要求原位换型，我没让你在副本写入",
        "没有要求原位换型，不能改板",
    ],
)
def test_position_waiver_does_not_cancel_denial_or_create_a_write_order(statement):
    scope = parse(f"J1 {statement}，最多移动 0.32 mm")
    assert scope["preview_only"] or scope["clarifications"] or scope["user_locked"]


@pytest.mark.parametrize("actor", ["客户", "甲方", "工程师还", "我并", "我", "我方", "原话是我"])
def test_reported_speech_cannot_be_dismissed_as_position_waiver(actor):
    text = f"J1，{actor}没有要求原位换型，最多移动0.32mm"
    scope = parse(text)
    assert scope["preview_only"] or scope["clarifications"]
    assert scope["max_shift_mm"] == 0.32


@pytest.mark.parametrize(
    "opener",
    ["无需只出报告", "别只出报告", "不用只出报告", "不必只出报告", "无须只出报告", "请勿只出报告"],
)
@pytest.mark.parametrize(
    "order", ["可以在新副本上更换并移动最多 0.320 mm", "在副本上给我换掉，位移上限 0.320 mm"]
)
def test_waived_report_only_phrase_preserves_separate_order(opener, order):
    text = f"请替换 J1，{opener}，{order}。"
    parsed = parse(text)
    assert parsed["max_shift_mm"] == 0.32
    assert not parsed["preview_only"] and not parsed["clarifications"]
    assert approval_record(text, parsed)["state"] == "request"


@pytest.mark.parametrize(
    "statement",
    [
        "只出报告，可以在新副本上更换",
        "无需只出报告，未经批准不能实际换型",
        "只准出报告，在副本上给我换掉",
        "别只出报告，确认后可在新副本换型",
        "别只出报告，目前不允许写入副本",
        "无需只出报告，先别改板",
        "别只出报告，客户批准后可在副本换型",
        "无需只出报告，可以在新副本上更换。撤回授权。",
        "无需只出报告，在副本上给我换掉。并不是说让你真换。",
    ],
)
def test_no_edit_by_negating_a_report_request_alone(statement):
    parsed = parse(f"请替换 J1，{statement}，最多移动 0.32 mm")
    assert parsed["preview_only"] or parsed["clarifications"]


@pytest.mark.parametrize(
    "statement",
    [
        "板框暂时不做修改，允许在新副本换型",
        "不要只出报告，允许在独立副本内沿板边移动最多 0.320 mm",
        "不需要只出报告，允许保存新副本并更换J1",
        "请不要只提供一份兼容性报告，要在新副本上更换J1",
    ],
)
def test_mechanical_holds_and_waived_reports_need_separate_scope(statement):
    text = f"请替换 J1，{statement}。J1 位移上限 0.320 mm。"
    accepted = parse(text)
    assert accepted["max_shift_mm"] == 0.32
    assert not accepted["preview_only"] and not accepted["clarifications"]
    for veto in ("本次不做修改", "未经批准不得改板", "这次只出报告", "不允许写入副本"):
        limited = parse(text + veto + "。")
        assert limited["preview_only"] or limited["clarifications"]


@pytest.mark.parametrize(
    "scope",
    [
        "本次暂时不做修改",
        "板框、J1 暂时不做修改",
        "不需要只出报告，确认后允许保存新副本并更换J1",
        "请不要只提供一份兼容性报告，未获授权改板",
        "不要只出报告，客户批准后允许在副本内沿板边移动最多 0.32 mm",
    ],
)
def test_edit_prohibition_is_not_a_mechanical_exception(scope):
    order = parse(f"请替换 J1，{scope}。")
    assert order["preview_only"] or order["clarifications"]
