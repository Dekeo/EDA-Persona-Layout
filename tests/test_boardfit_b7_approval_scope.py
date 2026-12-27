"""A conditional operation, a status inquiry and a sign-off are different acts."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.brief_update import amendment
from eda_persona_layout.boardfit.port_brief import preview_only
from eda_persona_layout.boardfit.replacement import _scope_from_inputs

FACTS = {
    "refs": ["J1", "C3"],
    "groups": {"接口": ["J1"]},
    "nets": ["VBUS", "GND", "RAMP"],
    "direct": ["VBUS", "GND"],
    "fixed_nets": [],
    "file_locks": [],
    "panel_locks": [],
}
LIMIT = "J1 沿板边最多可挪 0.320 mm。"
COPY = "现在允许在新副本中换型。"


def parse(text):
    return _scope_from_inputs(FACTS, "J1", text, (), (), anchored=True)


@pytest.mark.parametrize(
    "message",
    [
        "客户出具书面许可是前提条件。",
        "保存的前提是经理签字。",
        "等负责人点了头再改板。",
        "同意了再执行换型。",
        "明天才允许在副本换型。",
        "只有我说行才能落板。",
        "写入必须经主管二次批准。",
        "收到许可时再生成副本。",
        "通过评审方能换型。",
        "申请已经递交。",
        "还不清楚是否批准。",
        "审批结果还不明确。",
        "许可到期了。",
        "权限已被撤掉。",
        "写入申请遭到驳回。",
        "我没让你在副本写入。",
        "没有任何人同意改板。",
        "改板请求不予通过。",
        "我从未说过可以写新副本。",
        "客户只签字核对了开孔尺寸。",
        "批准的范围只到评估报告。",
        "我只同意你试算。",
        "授权仅用于查看工程。",
        "只确认连接器尺寸。",
        "签批只针对机械图纸。",
        "许可只给了其他人。",
        "审批只通过了参数。",
    ],
)
def test_original_restriction_survives_a_separate_copy_directive(message):
    text = LIMIT + message + COPY
    scope = parse(text)
    assert preview_only(text) and scope["preview_only"]
    assert scope["max_shift_mm"] == 0.32
    result = approval_record(text, scope)
    assert result["state"] in {"analysis", "pending"}
    assert any(e["timing"] != "stated" for e in result["events"])
    for row in result["events"]:
        assert text[row["start"] : row["end"]] == row["text"]


@pytest.mark.parametrize("subject", ["客户", "主管", "负责人"])
@pytest.mark.parametrize("separator", ["，", "；", "。\n", "，按原方案，", ""])
@pytest.mark.parametrize("timing", ["才准", "方可", "方能", "才能"])
def test_completed_tense_is_required_when_only_a_condition_is_present(subject, separator, timing):
    text = LIMIT + subject + "签核完成" + separator + timing + "在新副本中换型。"
    assert preview_only(text)
    result = approval_record(text, parse(text))
    assert result["state"] != "request"
    assert any(e["actor"] == subject and e["timing"] != "stated" for e in result["events"])


@pytest.mark.parametrize(
    "phrase",
    [
        "请确认客户是否已经授权。",
        "请问谁能批准执行换型？",
        "我只是询问能否在新副本中换型。",
        "客户是否批准在新副本中换型",
        "请问现在允许在新副本中换型吗？",
        "这是举例，“现在允许在新副本中换型”。",
        "图纸已经签核。",
        "我只同意看报告。",
        "审批结果仍不清楚。",
        "没有任何人同意改板。",
        "审批已被驳回。",
        "许可到期。",
        "写入申请还在排队。",
        "授权申请已递交。",
        "收到许可时再执行换型。",
        "主管批准方能保存。",
        "这次写入还须二次确认。",
        "我明天才批准。",
        "以发出授权书为前提。",
    ],
)
def test_even_when_the_first_reader_misses_the_status_the_second_pass_sees_it(phrase):
    incomplete = deepcopy(parse(LIMIT))
    assert not incomplete["preview_only"]
    text = LIMIT + phrase
    assert preview_only(text)
    assert parse(text)["preview_only"]
    assert any(
        x["kind"] in {"wait", "write", "report"} for x in coverage_gaps(text, "J1", incomplete)
    )


@pytest.mark.parametrize(
    "phrase",
    [
        "审批已经完成，客户已明确允许在新副本中换型。",
        "客户已签过字，允许在新副本中换型。",
        "原工程只读，本次授权只限在新副本中换型。",
        "图纸已经签核。现在允许在新副本中换型。",
        "无需再签字，现在批准在新副本里换型。",
        "不再需要我批准，现允许在副本中换型。",
        "授权尚未到期，允许在副本里换型。",
        "当前许可未被撤销，允许在新副本换型。",
        "可以在新副本换型，原件无写入权限。",
        "审批通过了，请在新副本中换型。",
        "请保留开孔尺寸，只在副本换型。",
        "原件必须保留，允许另存再换。",
        "无需主管二次许可，现批准在副本中换型。",
    ],
)
def test_explicit_copy_grant_respects_different_subjects_and_negated_expiry(phrase):
    scope = parse(LIMIT + phrase)
    assert not scope["preview_only"]
    assert not scope["clarifications"]
    assert approval_record(LIMIT + phrase, scope)["state"] == "request"


@pytest.mark.parametrize(
    "phrase",
    [
        "客户是否批准在新副本中换型",
        "假设现在允许在新副本换型。",
        "等我说“现在允许在副本换型”再做。",
        "我没有说过允许在副本中换型。",
        "只允许在副本生成报告。",
        "我同意在新副本生成分析材料。",
        "现在允许在新副本换型吗？",
        "例如“已经确认，现在允许在新副本换型”。",
    ],
)
def test_question_example_or_report_is_not_a_current_change_order(phrase):
    assert not current_copy_request(phrase)


def update(previous, proof):
    old = LIMIT + previous
    new = LIMIT + proof + COPY
    return amendment(
        "authority",
        "f" * 64,
        (old, parse(old)),
        (new, parse(new)),
        locked=[],
        protected=[],
    )


@pytest.mark.parametrize(
    "statement",
    [
        "客户已批准延期。",
        "客户已签字确认原壳尺寸。",
        "客户已批准了报价。",
        "客户已批准本次评估。",
        "客户已批准购置样品。",
        "客户已同意上次换型。",
        "客户已确认另一份副本。",
        "客户已批准 C3 的调整。",
        "客户可能已经签字。",
        "据说客户已同意。",
        "客户已同意吗？",
        "客户已回复说不行。",
        "客户是否已签字还不确定。",
        "客户或主管已签字。",
        "客户已同意更换样品。",
        "客户已同意项目延期，主管已同意本次换型。",
    ],
)
def test_nearby_copy_directive_cannot_borrow_an_unrelated_approval(statement):
    with pytest.raises(ValueError):
        update("须经客户批准。", statement)


@pytest.mark.parametrize(
    "statement",
    [
        "客户已批准。",
        "已获客户批准。",
        "已收到客户的正式批准。",
        "客户已同意更换 J1，",
        "客户已签字同意本次换型。",
        "客户与主管均已签字。",
        "主管已核实尺寸，客户已批准本次改版。",
        "客户已同意在新副本中换型。",
    ],
)
def test_unambiguous_present_approval_of_this_change_counts_for_the_named_party(statement):
    result = update("需客户同意。", statement)
    assert result["after"]["approval"]["state"] == "request"


def test_joint_approvers_must_each_address_the_change():
    old = "客户和主管都签字后才可写入。"
    with pytest.raises(ValueError, match="主管"):
        update(old, "主管已确认尺寸。客户已批准本次改版。")
    with pytest.raises(ValueError, match="客户"):
        update(old, "客户已同意上次换型。主管已签字。")
    assert update(old, "客户已批准本次改版。主管已签字。")


def test_display_does_not_show_the_later_action_as_the_customers_decision():
    text = LIMIT + "客户已签字认可了开孔尺寸。" + COPY
    events = approval_record(text, parse(text))["events"]
    signed = next(e for e in events if e["actor"] == "客户")
    assert signed["object"] in ("开孔", "尺寸")
    assert signed["action"] is None and signed["destination"] == "unspecified"


@pytest.mark.parametrize(
    "restriction",
    [
        "沿板边不得移动",
        "沿板边不许动",
        "顺着板边不准挪动",
        "沿着 PCB 板边的位置不变",
        "沿板边保持原位",
        "沿着板边不允许挪",
        "沿板边方向禁止平移",
        "不准沿板边移动",
        "不得顺着板边挪动",
        "沿边禁止调整位置",
        "和板边均不许动",
        "以及板框不得移动",
        "和板边一起保持原位",
    ],
)
def test_edge_direction_or_shared_lock_applies_to_the_port(restriction):
    clause = "J1 " + restriction
    text = clause + "。" + LIMIT + COPY
    scope = parse(text)
    assert scope["max_shift_mm"] == 0
    assert not scope["preview_only"] and not scope["clarifications"]
    assert any(
        row["subject"] == "J1"
        and row["effect"] == "limit"
        and row["prohibited"]
        and row["text"] in clause
        for row in scope["basis"]
    )


@pytest.mark.parametrize(
    "restriction",
    [
        "沿板边允许移动最多",
        "沿板边可挪动上限",
        "沿着板边可以平移不超过",
        "顺着板边允许偏移不超过",
        "沿着 PCB 板边移动上限",
        "沿板边不允许移动超过",
        "沿板边不得挪动超过",
        "沿板边不准平移大于",
    ],
)
def test_edge_adverb_is_a_direction_and_the_quantity_is_a_limit(restriction):
    text = f"板边不得移动。J1 {restriction} 0.320 mm。" + COPY
    scope = parse(text)
    assert scope["max_shift_mm"] == 0.32
    assert not scope["preview_only"] and not scope["clarifications"]
    assert not scope["user_locked"]


@pytest.mark.parametrize(
    "clause",
    [
        "J1 更换，板边位移上限 0.32 mm",
        "J1 更换，板边允许移动最多 0.32 mm",
        "J1 更换，C3 沿板边允许移动最多 0.32 mm",
        "J1 沿板边允许移动 C3",
        "J1 顺着板边可以挪动整个板框",
        "J1 沿着 PCB 板边移动其他器件",
    ],
)
def test_edge_exception_does_not_grant_actions_for_unrelated_subjects(clause):
    try:
        scope = parse(clause + "。" + COPY)
    except ValueError:
        return
    assert scope["clarifications"] or scope["preview_only"]


def test_independent_review_does_not_accept_a_port_lock_attributed_to_the_edge():
    text = "J1 沿板边不得移动。" + LIMIT + COPY
    scope = parse(text)
    bad = deepcopy(scope)
    bad["max_shift_mm"] = 0.32
    for row in bad["basis"]:
        if row["action"] == "shift" and row["prohibited"]:
            row.update(subject="板边", effect="preserve", scope="structure", unit=None, value=None)
    assert any(gap["action"] == "shift" for gap in coverage_gaps(text, "J1", bad))
