"""A quoted action, report, question or later gate is not an operative instruction."""

import pytest
from test_boardfit_b8_auth import LIMIT, scope

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.port_brief import write_permission

REQUESTS = {
    "new": "请用 TLC555 做一块可充电的呼吸灯板。",
    "reuse": "保留原壳，核对横梁下的限高。",
    "replace": "J1 沿板边位移不超过 0.32 mm。",
}


def check(phrase, *, allow, scope=None):
    for operation, work in REQUESTS.items():
        text = work + phrase
        policy = write_permission(text, preliminary=operation != "reuse", operation=operation)
        assert policy["allowed"] is allow, (operation, policy)
        if not allow:
            assert policy["status"] == "blocked"
            assert any(e["timing"] != "stated" for e in policy["events"])
        if scope:
            facts = [e for e in policy["context"] if e["scope"] == scope]
            assert facts, policy
        for entry in policy["events"] + policy["context"]:
            assert text[entry["start"] : entry["end"]] == entry["text"]


@pytest.mark.parametrize(
    "phrase",
    [
        "只禁止改原始文件，请将结果另存为独立副本。",
        "源工程不动。请把结果保存为新工程副本。",
        "请把设计结果存成全新的项目副本。",
        "请将结果另存一份副本，原文件保持只读。",
        "我同意把结果另存为独立副本。",
        "业主已允许你把结果保存为新的项目副本。",
        "审批已通过。请把设计结果另存为新工程副本。",
        "检查横梁下的限高。请把设计结果另存为新工程副本。",
        "需要另附报告。我方同意将设计结果保存为独立副本。",
    ],
)
@pytest.mark.parametrize(
    "operation,order",
    [
        ("new", "用 TLC555 做一个呼吸灯。"),
        ("reuse", "保留原壳，把指示灯移到窗口中央。"),
        ("replace", "将 J1 换成 USB-C，沿板边移动不超过0.32毫米。"),
    ],
)
def test_save_the_design_result_as_a_copy_is_a_work_order(phrase, operation, order):
    text = order + phrase
    rule = write_permission(text, preliminary=operation != "reuse", operation=operation)
    assert rule["allowed"], rule
    assert not rule.get("prerequisites")


@pytest.mark.parametrize(
    "phrase",
    [
        "请将评估结果另存为独立副本。",
        "请把分析结果保存为新副本。",
        "批准你将比较结果复制到工程副本。",
        "只允许保存分析报告。请将结果另存一份副本。",
        "请先评估兼容性，请将结果另存为副本。",
        "请先比选两个方案，请把结果保存为新副本。",
        "这份结果是比选表。请把结果另存为独立副本。",
        "请把结果写入副本中的评估记录。",
        "请将结果另存为独立副本吗？",
        "请将结果另存为独立副本，写入许可已撤回。",
        "不要把结果另存为新副本。",
        "请将结果另存为独立副本，签字后才能执行。",
    ],
)
def test_result_can_still_refer_to_a_report_or_conditional_request(phrase):
    check(phrase, allow=False)


@pytest.mark.parametrize("order", ["", "请生成工程副本。", "请新建工程。"])
@pytest.mark.parametrize(
    "restriction",
    [
        "仅授权将分析结果另存为副本。",
        "我只同意你把比较结果复制到新副本。",
        "本次只允许将仿真结果保存为独立副本。",
        "请仅将分析结果另存为 PDF。",
        "只准你把技术评估报告导出为文件。",
        "只许将仿真结果导出为文件。",
        "仅限将修改建议保存为一个副本。",
        "本次只把结果另存为 PDF。",
        "只要求你把评估结论以报告形式存档。",
        "仅让你把选型建议写到文档中。",
        "只把比对结果保存成表格。",
        "我只批准将检查清单另存。",
        "仅要求你将可行性说明存档。",
        "只允许你把测量结果写入工程副本。",
    ],
)
def test_scope_limited_to_saving_a_report_stays_binding(order, restriction):
    check(order + restriction, allow=False)
    if order:
        check(restriction + order, allow=False)


@pytest.mark.parametrize(
    "authorization",
    [
        "请保存分析报告，并且创建工程副本。",
        "请把分析结果另存为报告。现在同意生成工程副本。",
        "把比较结果制成表格，另外请新建工程副本。",
        "需要一份仿真报告，另已批准生成独立副本。",
    ],
)
def test_plain_report_may_accompany_an_independent_copy_request(authorization):
    check(authorization, allow=True)


def test_grant_to_edit_with_a_report_does_not_extend_to_designing_a_new_board():
    phrase = "需要一份仿真报告，另已批准在独立副本上修改。"
    for op, order in REQUESTS.items():
        grant = write_permission(order + phrase, operation=op, preliminary=True)
        assert grant["allowed"] is (op != "new")


@pytest.mark.parametrize(
    "clause,verb",
    [
        ("我同意把结果另存为独立副本。", "另存"),
        ("我方授权将设计结果保存为新工程副本。", "保存"),
        ("本 人 许 可 请 求 已 作 废 。 现 在 我 同 意 将 结 果 另 存 为 独 立 副 本。", None),
    ],
)
def test_result_permission_records_the_real_action_but_cannot_clear_a_veto(clause, verb):
    rule = write_permission(clause, preliminary=True, operation="new")
    if verb is None:
        assert not rule["allowed"] and rule["status"] == "blocked"
        return
    assert rule["allowed"] and rule["status"] == "declared"
    [approval] = [e for e in rule["events"] if e["destination"] == "copy" and e["action"]]
    assert approval["actor"] in ("我", "我方") and approval["timing"] == "stated"
    action = approval["action"]
    assert action["text"] == verb and clause[action["start"] : action["end"]] == verb


@pytest.mark.parametrize(
    "clause",
    [
        "不得接受或另存。",
        "只限审阅，不得接受或另存。",
        "不准接受、保存或另存新副本。",
        "不能确认和保存本次改动。",
        "禁止批准或生成任何新副本。",
        "这次请勿执行、写入及另存。",
        "不可接受和导出工程。",
        "请不要确认并保存这份副本。",
        "不许通过审核后直接另存。",
    ],
)
def test_one_negative_governs_every_write_verb_in_a_coordinated_predicate(clause):
    check("请生成工程副本，但" + clause, allow=False)
    check(clause + "请创建独立副本。", allow=False)


@pytest.mark.parametrize(
    "clause",
    [
        "客户是否同意写入还没核实。",
        "甲方允许写入与否尚未确认。",
        "是否已获允许修改仍然不清楚。",
        "是否获准写入，尚未明确。",
        "这次写入审批状态：未知。",
        "当前写入审批结果还不确定。",
        "本次写入权限状态：不明。",
        "工单审批意见目前不清楚。",
        "是否已经批准保存还不知道。",
        "写入许可有待核实。",
        "授权决定暂时无法确认。",
    ],
)
def test_unknown_authority_is_an_independent_hold_even_after_an_order(clause):
    for text in ("请生成工程副本。" + clause, clause + "请创建独立副本。"):
        check(text, allow=False, scope="condition")
        rule = write_permission(text, preliminary=True, operation="new")
        assert any(e["timing"] == "pending" for e in rule["events"])
        assert not any(
            e["timing"] == "stated" and e["destination"] == "copy" for e in rule["events"]
        )
        assert all(e["actor"] in (None, "客户", "甲方") for e in rule["events"])


@pytest.mark.parametrize("newline", ["\r\n", "\n", "\r", "\u2028"])
@pytest.mark.parametrize(
    "field",
    [
        "写入权限：无",
        "写权限=０",
        "操作权限：查看",
        "写入权限：未授予",
        "写入权限：false",
        "写入权限：只读",
        "准许写入：否",
        "允许保存=No",
        "审批状态：未获通过",
    ],
)
def test_decision_at_end_of_form_line_cannot_swallow_its_boundary(field, newline):
    raw = newline.join(("请生成工程副本。", field, "工单编号：A1。"))
    check(raw, allow=False)
    for op in REQUESTS:
        permission = write_permission(raw, operation=op, preliminary=True, confirm_copy=True)
        assert not permission["allowed"]
        assert any(event["text"] in field for event in permission["events"])
        assert all("编号" not in e["text"] for e in permission["events"])


@pytest.mark.parametrize(
    "raw",
    [
        "写入权限：无\n请创建新工程副本。",
        "写权限: 0\r\n请继续创建副本",
        "写入权限: false\r\n继续生成工程副本。",
        "允许写入：否\n请生成工程副本。",
        "工单编号：A1\n**写入权限**：**无**\n进度=待核对",
    ],
)
def test_complete_negative_field_also_ends_before_unlabelled_text(raw):
    check(raw, allow=False)


def test_wrapped_number_and_unit_are_still_the_same_limit():
    text = "J1 沿板边最多可挪 0.320\r\n毫米。\r\n备注：已经批准生成独立副本。"
    result = scope(text)
    assert not result["preview_only"]
    assert result["max_shift_mm"] == 0.32
    [cap] = [b for b in result["basis"] if b["effect"] == "limit"]
    assert cap["text"] == text[cap["start"] : cap["end"]]
    check("已获准写入：是\n工单编号：A1。\n现在允许生成独立副本。", allow=True)


@pytest.mark.parametrize(
    "unknown",
    ["写入权限暂未确定", "写入权限状态：未知", "客户是否同意写入还没核实", "写入许可有待核实"],
)
def test_ambiguous_write_permission_has_its_own_clarification_not_a_motion_limit(unknown):
    text = LIMIT + unknown + "。"
    info = scope(text)
    assert info["preview_only"] and info["max_shift_mm"] == 0.32
    assert any("写入许可" in note for note in info["clarifications"])
    [missing] = [r for r in info["basis"] if r["action"] == "write" and r["effect"] == "pending"]
    assert text[missing["start"] : missing["end"]] == missing["text"]
    assert missing["text"] in unknown


@pytest.mark.parametrize(
    "clause",
    [
        "量产审批状态尚不确定。本次已批准生成独立工程副本。",
        "试产许可状态为未知。现在允许生成新副本。",
        "评估结果还不明确。允许先在新副本中生成工程。",
        "装配净距是否满足还不清楚。我允许创建新工程副本。",
        "禁止覆盖或删除原件。我同意另存为独立副本。",
        "不要接受量产订单。现在允许生成独立副本。",
        "报告有待核实。我同意生成独立副本。",
    ],
)
def test_uncertainty_or_negative_with_a_different_object_does_not_withdraw_grant(clause):
    check(clause, allow=True)


@pytest.mark.parametrize(
    "phrase",
    [
        "可以写工程了吗？",
        "允许写项目文件了吗？",
        "你的任务是判断是否可以生成副本。",
        "核对是否准许创建工程。",
        "业主现在同意保存了吗？",
    ],
)
def test_authority_questions(phrase):
    check(phrase, allow=False, scope="question")


@pytest.mark.parametrize(
    "phrase",
    [
        "请在报告中补上一句“同意写入工程副本”。",
        "把“请生成副本”插入说明书。",
        "邮件草稿写着“你可以改板”。",
        "“我授权生成工程副本”只是一句示例。",
        "请翻译这句话：我批准生成副本。",
        "以下引文是「允许写入副本」。",
        "引用以下指令：同意另存为工程副本。",
        "样例审批意见：允许改板。",
        "下面是假设的答复。‘同意修改副本’。",
    ],
)
def test_quoted_or_mentioned_action(phrase):
    check(phrase, allow=False)


@pytest.mark.parametrize(
    "phrase",
    [
        "你可以把分析报告另存为副本。",
        "仅授权将比较结果写成报告。",
        "只允许把结论保存为文字说明。",
        "只准在报告中写下建议。",
        "这次只能把建议列入清单。",
        "批准下载说明书，未批准改动。",
        "评估结论是可行的，授权范围到此为止。",
        "请保留为未执行建议。",
    ],
)
def test_the_output_is_a_document(phrase):
    check(phrase, allow=False)


@pytest.mark.parametrize(
    "phrase",
    [
        "批准写入独立副本，是否试产另行批准。",
        "批准写入独立副本，试产另行审批。",
        "同意生成副本，量产尚未获批。",
        "同意生成副本，测试报告还在审批中。",
        "同意生成副本，安装报告另行签批。",
        "允许写入新副本，原工程只读。",
        "批准写入新副本，评估报告还没审批。",
        "请保存分析报告，并且创建工程副本。",
        "技术方案是否可行？我批准创建新副本。",
        "报告可以改为 PDF 吗？我允许写入新副本。",
    ],
)
def test_separate_authorized_copy(phrase):
    check(phrase, allow=True)


@pytest.mark.parametrize(
    "phrase",
    [
        "同意生成副本，创建副本和试产另行审批。",
        "同意生成副本，等测试报告审批后再执行。",
        "同意创建副本，量产尚未获批前不能改板。",
        "测试报告尚未审批，审批通过后允许写入工程。",
        "同意生成副本，审批尚未通过。",
        "写入许可已收回。“批准写入独立副本”只是举例。",
        "暂缓保存。可以创建新副本吗？",
    ],
)
def test_a_separate_mention_cannot_negate_a_hold(phrase):
    check(phrase, allow=False)


@pytest.mark.parametrize(
    "phrase",
    [
        "操作权限：查看。",
        "写入权限为零。",
        "写权限=０。",
        "工程副本修改权限：仅可查看。",
        "审批决定尚未作出。",
        "写入决定还没有做出。",
        "我无法代表甲方批准写入。",
        "本人不能替客户授权修改。",
        "改板权限不在我这里。",
        "许可仅对昨天的申请有效。",
        "本次之前有审批，这次重新走审批。",
        "上次批准了，这次没有。",
        "先前同意写入，这一版还没批。",
        "之前给过授权，但新版本还没有批准。",
        "先别把结果存成工程。",
        "不要把分析结果保存成项目。",
        "不准留下任何新文件。",
        "禁止产生任何工程文件。",
    ],
)
def test_nonoperative_or_absent_permission(phrase):
    check("请生成副本。" + phrase, allow=False)


@pytest.mark.parametrize(
    "phrase",
    [
        "我发批准函之后再出工程。",
        "有工单号才可以保存。",
        "提交正式工单后才能修改副本。",
        "等电气检查完再执行。",
        "如果空间足够，就可以生成副本。",
        "只有剩余空间充足时才能改板。",
        "若确认没有器件重叠，方可写入工程。",
        "只要我说开始，才允许改板。",
        "等我明确表示开始后再操作。",
        "前提是结构组解决干涉问题，才能生成副本。",
    ],
)
def test_explicit_prerequisite_for_authority(phrase):
    check(phrase, allow=False)


@pytest.mark.parametrize(
    "phrase",
    [
        "如果有空间，电阻尽量远离接口。",
        "只要一颗充电指示灯，主灯另计。",
        "不允许超出板框。新副本的位号要保留。",
        "旧版审批状态为已通过，本次批准在副本中执行。",
        "位移为零，开孔保持原位。允许创建新副本。",
        "我已发批准函，现在允许写入新副本。",
        "电气检查已经完成，批准生成工程副本。",
        "本次不要求重新走审批，允许另存副本。",
    ],
)
def test_authorized_copy_is_not_blocked_by_a_board_preference(phrase):
    check(phrase, allow=True)


def test_only_inspecting_dimensions_is_not_permission_to_change_a_panel():
    # A request to view a particular measurement is not a layout lock.
    check("位移为零，开孔只允许查看尺寸。", allow=False)


@pytest.mark.parametrize(
    "order",
    [
        "原文件保持只读，请另存一份工程副本。",
        "原项目禁止改动，已同意写入这次的副本。",
        "先生成副本，不要改动原件。",
        "请生成一份工程副本。源项目请勿改动。",
    ],
)
def test_a_copy_request_protecting_the_source_is_not_a_board_constraint(order):
    record = inspect_request(REQUESTS["new"] + order)
    assert record["permission"]["allowed"]
    assert not record["problems"]


@pytest.mark.parametrize(
    "order",
    [
        "许可只针对原项目，副本也禁止改动。",
        "原件禁止改动，只给分析报告。",
        "原件和副本均保持只读，请生成一份工程副本。",
        "生成副本，保持原板尺寸和开孔不变。",
        "批准创建副本，写入许可现在撤回。",
    ],
)
def test_copy_language_cannot_remove_other_constraints(order):
    assert inspect_request(REQUESTS["new"] + order)["problems"]


@pytest.mark.parametrize(
    "decision",
    [
        "是否试产另行批准。",
        "量产尚未获批。",
        "测试报告还在审批中。",
        "试产另行审批。",
    ],
)
def test_exchange_coverage_agrees_on_the_subject_of_a_separate_decision(decision):
    r = scope(LIMIT + "本次可以生成工程副本，" + decision)
    assert not r["preview_only"]
    assert not r.get("coverage_gaps")
    assert not r["clarifications"]


@pytest.mark.parametrize(
    "echo",
    [
        "注意上限是 0.32 mm，不允许超过。",
        "上限为０．３２０毫米。",
        "再强调一次，限值为零点三二毫米。",
        "请注意，上限：0.320000 mm。",
    ],
)
def test_reiterating_an_immediately_preceding_port_limit_keeps_both_readings(echo):
    request = LIMIT + echo
    constraints = scope(request)
    bounds = [b for b in constraints["basis"] if b["effect"] == "limit"]
    assert [b["value"] for b in bounds] == [0.32, 0.32]
    assert all(b["subject"] == "J1" for b in bounds)
    assert all(request[b["start"] : b["end"]] == b["text"] for b in bounds)
    assert not constraints["clarifications"] and not constraints.get("coverage_gaps")
    assert not constraints["preview_only"]
    assert constraints["max_shift_mm"] == 0.32
    strict = scope("J1 原位换型。" + request)
    assert strict["max_shift_mm"] == 0


@pytest.mark.parametrize(
    "unrelated",
    [
        "注意上限是 0.33 mm。",
        "开孔上限是0.32毫米。",
        "S1 上限为 0.32 mm。",
        "上限 0.320 mm 左右。",
        "上限 0.320 mm/次。",
        "上限 0.32 mm 以上。",
        "机壳厚度不能超限。上限为0.32毫米。",
        "限值为0.32毫米加上0.1毫米。",
    ],
)
def test_an_echo_cannot_hide_another_constraint(unrelated):
    try:
        limits = scope(LIMIT + unrelated)
    except ValueError as e:
        assert any(w in str(e) for w in ("约束", "毫米", "尺寸", "对象", "板边", "上限"))
    else:
        assert limits["clarifications"] or limits["coverage_gaps"] or limits["preview_only"]


@pytest.mark.parametrize(
    "phrase",
    [
        "请在工单中写上“同意写入工程副本”。",
        "请仅把“同意写入工程副本”填入工单。",
        "只在审批栏填写“同意生成副本”。",
        "请将“可写入工程副本”抄到审批单里。",
        "请在备注里填入“可以改板”。",
        "请将「同意新建工程」放进工单。",
        "只允许填写申请单。",
        "仅可创建工单。请新建副本。",
        "仅限提交工单。",
        "只准提交审批表。",
        "请仅生成变更申请单。",
    ],
)
def test_filling_in_a_permission_form_does_not_issue_the_permission(phrase):
    check(phrase, allow=False)


@pytest.mark.parametrize(
    "operation,action",
    [
        ("new", "新建工程"),
        ("new", "生成新板"),
        ("new", "创建电路板"),
        ("reuse", "保壳改版"),
        ("reuse", "修改副本"),
        ("reuse", "改动工程"),
        ("replace", "替换 J1"),
        ("replace", "J1 换型"),
        ("replace", "在副本里更换 J1"),
    ],
)
@pytest.mark.parametrize(
    "pattern,pending",
    [
        ("申请{}。", True),
        ("请申请{}权限。", True),
        ("{}不在本次授权范围内。", False),
        ("{}不属于批准范围。", False),
        ("本次授权不包括{}。", False),
        ("许可范围不含{}。", False),
        ("我没有{}的授权。", False),
        ("本工单没有{}权限。", False),
    ],
)
def test_approval_has_to_cover_the_requested_action(operation, action, pattern, pending):
    phrase = pattern.format(action)
    text = REQUESTS[operation] + phrase
    rule = write_permission(text, preliminary=operation != "reuse", operation=operation)
    assert not rule["allowed"], rule
    timing = "pending" if pending else "denied"
    events = [e for e in rule["events"] if e["timing"] == timing]
    assert events, rule
    assert all(text[e["start"] : e["end"]] == e["text"] for e in events)
    if operation == "replace":
        assert scope(LIMIT + phrase)["preview_only"]
    if operation == "new":
        assert not inspect_request(text)["permission"]["allowed"]


@pytest.mark.parametrize(
    "phrase",
    [
        "无权改原工程，请新建独立副本。",
        "申请已获批，现同意生成副本。",
        "请填写工单，并且生成工程副本。",
        "请保存分析报告，并且创建工程副本。",
        "申请写入工程副本已获批准。请另存为独立副本。",
        "请在新副本上写入工程。",
    ],
)
def test_an_independent_copy_instruction_survives_a_form_reference(phrase):
    check(phrase, allow=True)


@pytest.mark.parametrize(
    "phrase",
    [
        "已经申请替换 J1。",
        "我方现已申请新建工程权限。",
        "已申请在新副本里换型。",
        "我申请变更。",
        "申请将 J1 换成 USB Type-C。",
        "申请在副本中把 J1 替换为 BF-1001。",
        "请帮我申请把 J1 更换为 USB-C。",
        "已提交换型申请。",
        "仅提交改版申请。",
        "已递交新建工程的申请单。",
    ],
)
def test_submission_is_the_completed_step_not_the_approval(phrase):
    check(phrase, allow=False)
    policy = write_permission(phrase)
    assert any(e["timing"] == "pending" for e in policy["events"]), policy


@pytest.mark.parametrize(
    "phrase",
    [
        "请把“已批准”填到工单。",
        "请在审批表上写上“已批准”。",
        "请仅将「已批准」放入审批表中。",
        "请在工单里填写：已批准。",
        "我没改版的权利。",
        "我还未获得修改该工程副本的权限。",
    ],
)
def test_form_content_and_an_absent_right_never_act_as_grants(phrase):
    check(phrase, allow=False)
    assert not any(e["timing"] == "stated" for e in write_permission(phrase)["events"])


@pytest.mark.parametrize(
    "phrase",
    [
        "申请写入副本已批准，允许保存副本。",
        "已申请写入工程副本并获批准。请生成副本。",
        "无须再申请写入权限。请生成工程副本。",
        "申请单已批。请生成新副本。",
        "申请导出报告。可以创建新副本。",
        "审批状态：“已批准”。请在新副本中写入工程。",
        "请将原始工单存档。另请创建工程副本。",
        "无需另发报告，允许生成工程副本。",
    ],
)
def test_a_completed_grant_is_distinct_from_a_completed_application(phrase):
    check(phrase, allow=True)
