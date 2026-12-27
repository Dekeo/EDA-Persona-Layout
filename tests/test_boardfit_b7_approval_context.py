"""Contrasts for the temporal scope, object and attribution of a sign-off."""

import pytest
from test_boardfit_b7_approval_scope import COPY, LIMIT, parse

from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.brief_update import amendment
from eda_persona_layout.boardfit.port_brief import preview_only


@pytest.mark.parametrize("name", ["所有副本", "任何副本", "副本", "原件和新副本", "工程副本"])
@pytest.mark.parametrize("cap", [None, 0.32])
def test_file_vetoes_do_not_invent_port_travel_limits(name, cap):
    text = "J1 更换需批准。" + (LIMIT if cap else "") + name + "都不能动。"
    scope = parse(text)
    assert scope["preview_only"] and scope["max_shift_mm"] == cap
    assert not any(row["action"] == "shift" and row.get("value") == 0 for row in scope["basis"])


@pytest.mark.parametrize("subject", ["J1 和板边", "开孔和 J1", "J1、按键", "接口以及开关"])
def test_a_group_lock_is_about_location_if_it_includes_the_port(subject):
    text = subject + "均不许动。" + LIMIT + COPY
    assert parse(text)["max_shift_mm"] == 0


@pytest.mark.parametrize(
    "question", ["我授权改副本，可以吗？", "能不能写入副本？", "我授权换型，行吗？"]
)
@pytest.mark.parametrize("order", ["请按批准的范围在新副本换型。", "请在新副本换型。"])
def test_question_does_not_override_a_separate_order_or_a_veto(question, order):
    query = LIMIT + question
    assert parse(query)["preview_only"]
    assert coverage_gaps(query, "J1", parse(LIMIT))
    assert not current_copy_request(query)
    result = parse(query + order)
    assert not result["preview_only"] and not result["clarifications"]
    assert parse(query + "不能写入副本。" + order)["preview_only"]


def test_a_word_ending_in_neng_does_not_release_a_veto():
    assert parse(LIMIT + "编辑功能不能写入副本。" + COPY)["preview_only"]


def test_motion_permission_does_not_answer_an_inquiry_about_write_permission():
    order = "请替换 J1，"
    travel = "，允许在独立副本内沿板边移动最多 0.320 mm。"
    physical = parse(order + "看看原位能不能换" + travel)
    assert not physical["preview_only"] and not physical["clarifications"]
    for question in ("能不能写入副本？", "能不能换", "能不能授权写入？"):
        text = order + question + travel
        assert parse(text)["preview_only"]
        assert not current_copy_request(text)


def update(statement, confirmation):
    old, new = LIMIT + statement, LIMIT + confirmation + COPY
    return amendment(
        "authority", "pending-digest", (old, parse(old)), (new, parse(new)), locked=[], protected=[]
    )


@pytest.mark.parametrize(
    "requirement",
    [
        "在胡工批准以前，不能修改副本。",
        "只有在胡工批准后才可换料。",
        "待胡工给出书面许可，再落盘。",
        "我还没有得到胡工的批准。",
        "尚未得到胡工的同意。",
        "胡工不批准换型。",
        "胡工没有同意更换。",
        "还缺胡工的签字。",
        "胡工签字是换型的前提。",
    ],
)
def test_denial_or_missing_signature_identifies_whose_approval_is_missing(requirement):
    text = LIMIT + requirement
    scope = parse(text)
    assert scope["preview_only"] and not scope["clarifications"]
    assert any(e["actor"] == "胡工" for e in approval_record(text, scope)["events"])
    for other in ["本人", "胡经理", "客户", "主管"]:
        with pytest.raises(ValueError, match="胡工"):
            update(requirement, other + "已批准本次换型。")
    if "书面" in requirement:
        with pytest.raises(ValueError, match="书面"):
            update(requirement, "胡工已批准本次换型。")
        update(requirement, "胡工已书面批准本次换型。")
    else:
        update(requirement, "胡工已批准本次换型。")


def test_new_signature_cannot_erase_an_independent_read_only_instruction():
    with pytest.raises(ValueError, match="仅报告"):
        update("还缺胡工的签字，先看看。", "胡工已签字。")


@pytest.mark.parametrize(
    "party",
    [
        "刘工",
        "周总",
        "袁经理",
        "测试负责人",
        "项目主管",
        "甲方代表",
        "客户A",
        "李华",
        "品控部",
        "工艺组",
        "Alice",
        "@Bob",
        "王总工",
        "顾问",
        "项目业主",
        "设计工程师",
    ],
)
def test_amending_a_signature_cannot_substitute_somebody_else(party):
    condition = f"需等{party}签字后才能更换。"
    before = approval_record(LIMIT + condition, parse(LIMIT + condition))
    assert any(event["actor"] == party for event in before["events"])
    for proof in (
        "我已批准。",
        "客户已批准。",
        "主管已确认。",
        "经理已签字。",
        "赵工已确认。",
        "据说" + party + "已签字。",
        party + "可能已同意。",
        party + "已批准本次报价。",
    ):
        with pytest.raises(ValueError):
            update(condition, proof)
    assert update(condition, party + "已明确批准本次换型。")["kind"] == "authority"


@pytest.mark.parametrize("a,b", [("周工", "赵工"), ("客户", "法务部"), ("项目经理", "测试负责人")])
def test_named_parties_are_bound_individually_even_when_title_suffixes_repeat(a, b):
    old = f"等{a}和{b}都签字以后，再改副本。"
    for evidence in [a + "已经签字。", b + "已同意。", f"{a}已经批准，{b}已确认报价。"]:
        with pytest.raises(ValueError):
            update(old, evidence)
    for evidence in (f"{a}和{b}均已签字。", f"{b}已签字。{a}已确认本次换型。"):
        assert update(old, evidence)["after"]["approval"]["state"] == "request"


@pytest.mark.parametrize(
    "statement",
    [
        "请生成对比报告，并在合成副本里更换接口。",
        "请生成报告并在独立副本里换型。",
        "请提供换型报告同时在新副本中替换接口。",
        "请生成一份评估报告。" + COPY,
        COPY + "请在副本中另存比选报告。",
        "允许在新副本中生成比较报告。" + COPY,
        "请生成对比报告，同时允许在新副本中为 J1 换型。",
        "请生成报告并在独立副本内对连接器进行更换。",
    ],
)
def test_requesting_two_deliverables_is_not_a_report_only_instruction(statement):
    text = LIMIT + statement
    assert not preview_only(text, preliminary=True)
    assert approval_record(text, parse(text))["state"] == "request"


@pytest.mark.parametrize(
    "statement",
    [
        "请生成换型报告。",
        "请在新副本中创建一个换型报告。",
        "请在合成副本内保存换型评估报告。",
        "只允许在合成副本中保存建议。" + COPY,
        "仅生成报告。" + COPY,
        "只生成一份报告并在合成副本内换型。",
        "请生成报告并在新副本中保存报告。",
        "请生成报告并在新副本中换型，可以吗？",
        "请在新副本中为 J1 创建换型报告。",
        "请生成报告，并允许在新副本中为 J1 生成报告。",
        "仅在新副本内为连接器保存报告。" + COPY,
    ],
)
def test_even_a_copy_can_be_only_the_destination_of_a_report(statement):
    text = LIMIT + statement
    assert preview_only(text, preliminary=True) and parse(text)["preview_only"]


@pytest.mark.parametrize("verb", ["暂停", "暂缓"])
def test_a_pause_applies_only_to_the_specified_files(verb):
    instruction = verb + "修改原工程"
    for permission in ("只在副本中换型即可。", COPY):
        statement = LIMIT + instruction + "，" + permission
        assert approval_record(statement, parse(statement))["state"] == "request"
        for both in ("和副本", "，副本亦然", "，副本同样", "，副本也暂停"):
            text = LIMIT + instruction + both + "，" + permission
            assert parse(text)["preview_only"]
            assert coverage_gaps(text, "J1", parse(LIMIT))
    assert not current_copy_request(LIMIT + "只在副本中换型即可。")


@pytest.mark.parametrize(
    "statement",
    [
        "批准文件已被撤销。",
        "客户刚才撤了许可。",
        "同意换型的决定已收回。",
        "前天批准的申请今天作废。",
        "刚才放行，现作废。",
        "主管的授权已于昨晚到期。",
        "批复不再有效。",
        "批复已冻结。",
        "申请刚被退回。",
        "客户明确反对改副本。",
        "没有编辑权限。",
        "写入权限现在已关闭。",
        "审核没过。",
        "签字未集齐。",
        "审批仍没结果。",
        "变更申请正在走流程。",
        "授权书还未到。",
        "签批仍在排队。",
        "还差最后一次许可。",
        "签核还没完成。",
        "客户再确认一下才能写入。",
        "等验收结束，才能改。",
        "审完再动手。",
        "还在等主管下达执行指令。",
        "签名确认后方可改版。",
        "我准备批准在新副本换型。",
        "预计稍后能获批。",
        "下周五才允许在副本换型。",
        "本次批准明天生效。",
        "届时在副本里换型。",
        "审批单下发以前不要做。",
        "这次请暂停副本换型。",
        "我并未授权做任何更改。",
        "同意的仅为预览。",
        "保留原件，副本也无权改。",
        "只让你帮我列一下对比项。",
        "只需提供备选项。",
        "只批准读图。",
        "批准对副本进行检查。",
        "批准在副本中保存对比报告。",
        "请在副本保存一份评估报告。",
        "已批准本轮样品。",
        "现在允许写副本？",
        "批准了没有？",
        "换型获准了？",
        "我同意了吗？",
        "谁允许你在副本换型？",
        "在副本改可以吗？",
        "什么时候允许写入副本？",
        "允许写副本吗",
        "“已批准，现在允许在新副本换型”仅为示范。",
        "以下是例句：“已同意，请在新副本换型”。",
        "我没说过『允许在新副本换型』。",
        "“允许在副本换型”是错误信息。",
        "不要把“允许在新副本换型”当真。",
        "请把‘允许在副本换型’写到说明书里。",
    ],
)
def test_an_action_or_approval_word_does_not_make_a_live_grant(statement):
    text = LIMIT + statement
    scope = parse(text)
    assert scope["preview_only"] and scope["max_shift_mm"] == 0.32
    assert preview_only(text, preliminary=True) and preview_only(text)
    events = approval_record(text, scope)["events"]
    assert any(e["timing"] != "stated" and text[e["start"] : e["end"]] == e["text"] for e in events)
    assert coverage_gaps(text, "J1", parse(LIMIT))


@pytest.mark.parametrize(
    "question",
    [
        "允许在新副本换型？",
        "我说过现在允许在副本换型吗？",
        "我想知道什么时候允许在新副本换型。",
        "‘允许在新副本换型’是错误说法。",
        "我打算允许在新副本换型。",
        "下周三允许在副本换型。",
    ],
)
def test_hypothetical_request_does_not_discharge_an_earlier_condition(question):
    before = LIMIT + "请待批准后再改。"
    after = LIMIT + question
    assert not current_copy_request(after)
    with pytest.raises(ValueError):
        amendment(
            "authority",
            "test",
            (before, parse(before)),
            (after, parse(after)),
            locked=[],
            protected=[],
        )


@pytest.mark.parametrize(
    "instruction",
    [
        "并没有撤回授权。" + COPY,
        "批准未过期。" + COPY,
        "本次许可没有被撤销。" + COPY,
        "审批没有问题。" + COPY,
        "客户会在下周回访。" + COPY,
        "项目明天交付。" + COPY,
        "确认后续方案已经获批。" + COPY,
        "原工程没有编辑权限。" + COPY,
        "旧文件不得覆盖。" + COPY,
        "昨天的报价已到期。" + COPY,
        "上次我只是询问能否换型。" + COPY,
        "我有个问题。" + COPY + "要多少钱？",
        "审批已经通过。" + COPY,
        "主管已批准变更。" + COPY,
        "图纸已确认。" + COPY,
    ],
)
def test_unrelated_schedule_questions_and_narrow_veto_leave_a_separate_request(instruction):
    text = LIMIT + instruction
    scope = parse(text)
    assert not preview_only(text, preliminary=True)
    assert approval_record(text, scope)["state"] == "request" and not scope["coverage_gaps"]
    assert current_copy_request(text)


@pytest.mark.parametrize(
    "statement",
    [
        "我已经批准写入，现作废。",
        "授权尚未生效。",
        "仅批准阅读资料。",
        "我方明确反对换型。",
        "请先暂停新副本改板。",
        "书面批复未到。",
    ],
)
def test_global_veto_still_wins_over_a_positive_in_another_clause(statement):
    for message in (statement + COPY, COPY + statement):
        scope = parse(LIMIT + message)
        assert scope["preview_only"] and not scope["clarifications"]


@pytest.mark.parametrize(
    "restriction",
    [
        "原始文件没有写入权限。",
        "原文件没给写权限。",
        "原板写权限已撤销。",
        "未批准改动源文件。",
        "没有写回原项目的权限。",
        "没许可写原件。",
        "没有对原件的编辑权限。",
        "旧工程只能读图。",
        "原板必须保持只读。",
        "原文件未放行修改。",
        "原文件的改动申请被拒绝。",
        "不准改动原始文件。",
    ],
)
def test_only_the_original_is_protected_when_the_copy_is_separately_requested(restriction):
    for text in (LIMIT + restriction + COPY, LIMIT + COPY + restriction):
        scope = parse(text)
        assert approval_record(text, scope)["state"] == "request"
        assert not scope["clarifications"] and not scope["user_locked"]
        assert scope["max_shift_mm"] == 0.32


@pytest.mark.parametrize(
    "restriction",
    [
        "未授权修改原件和副本。",
        "未获对副本或原文件的写入权限。",
        "不能修改原件或副本。",
        "没有写副本和原文件的权限。",
        "原件没有编辑权限，副本也没有。",
        "原文件不能写，拷贝也不行。",
        "原件未授权。副本亦然。",
        "不得写回原板或另存。",
        "原板不可写。副本同样如此。",
        "原板只能查看，副本也一样。",
        "禁止改原件和新副本。",
        "不能写原件，也不能写副本。",
        "只限原板和副本的检查。",
    ],
)
def test_joint_or_elliptical_copy_veto_cannot_be_scoped_to_the_original(restriction):
    for text in (LIMIT + restriction, LIMIT + restriction + COPY, LIMIT + COPY + restriction):
        scope = parse(text)
        assert scope["preview_only"] and preview_only(text, preliminary=True)
        assert coverage_gaps(text, "J1", parse(LIMIT))
