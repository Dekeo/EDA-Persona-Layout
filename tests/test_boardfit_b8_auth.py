"""Original statements bind the copy action independently of the solver and model."""

import pytest

from eda_persona_layout.boardfit import port_brief
from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.brief_update import amendment
from eda_persona_layout.boardfit.replacement import _scope_from_inputs

FACTS = {
    "refs": ["J1", "S1"],
    "groups": {"接口": ["J1"], "按键": ["S1"]},
    "nets": ["VBUS", "CC1", "CC2", "RAMP"],
    "direct": ["CC1", "CC2", "VBUS"],
    "fixed_nets": [],
    "file_locks": [],
    "panel_locks": [],
}
LIMIT = "J1 沿板边最多可挪 0.320 mm。"
REQUEST = "现在允许在新副本中换型。"


def scope(text):
    return _scope_from_inputs(FACTS, "J1", text, (), (), anchored=True)


@pytest.mark.parametrize(
    "targets, statement",
    [
        ({"replace"}, "现在可以在新副本上更换 J1。"),
        ({"replace"}, "你可以在新副本中更换 J1。"),
        ({"replace"}, "仅准在合成副本里换料。"),
        ({"replace"}, "仅限在新副本中替换 J1。"),
        ({"replace"}, "仅可在工程副本里替换接口。"),
        ({"replace"}, "只有这次 J1 换型已获准。"),
        ({"reuse", "replace"}, "我只批准将原工程另存为副本再修改。"),
        ({"reuse", "replace"}, "我确认可以修改旧工程的拷贝。"),
        ({"reuse", "replace"}, "仅允许修改旧板。"),
        ({"new"}, "我确认生成一块新板。"),
        ({"new"}, "仅限生成新的 PCB。"),
        ({"new"}, "我批准新 PCB 设计。"),
        ({"new"}, "我正式授权生成一块全新的电路板。"),
    ],
)
def test_positive_grant_has_an_object_and_cannot_authorize_another_operation(targets, statement):
    for operation in ("new", "reuse", "replace"):
        result = port_brief.write_permission(statement, operation=operation)
        assert result["allowed"] == (operation in targets), (operation, result)
    evidence = scope(LIMIT + statement)
    assert evidence["preview_only"] == ("replace" not in targets)
    if "replace" in targets:
        assert not evidence["coverage_gaps"]


@pytest.mark.parametrize(
    "decision",
    [
        "评估结论：可替换。",
        "技术方案我同意。",
        "我批准技术方案。",
        "已批准量产。",
        "量产审批已经通过。",
    ],
)
def test_assessment_and_manufacturing_do_not_issue_copy_approval(decision):
    text = LIMIT + decision
    for operation in ("replace", "reuse", "new"):
        assert not port_brief.write_permission(text, operation=operation)["allowed"]
    assert scope(text)["preview_only"]
    assert not scope(text + REQUEST)["preview_only"]
    assert port_brief.write_permission(text + "我正式批准设计一块新板。", operation="new")[
        "allowed"
    ]


@pytest.mark.parametrize("raw", ["只允许修改原件。", "本次仅授权写入原工程。"])
def test_explicit_source_only_grant_is_incompatible_with_copy(raw):
    assert not port_brief.write_permission(raw, operation="reuse")["allowed"]
    assert scope(LIMIT + raw)["preview_only"]
    assert port_brief.write_permission("仅授权改动原工程的副本。", operation="reuse")["allowed"]


def test_approval_time_must_be_resolved_before_a_copy_is_requested():
    for prefix, allowed in (("已经批准", True), ("经批准", False), ("须经批准", False)):
        statement = LIMIT + prefix + "，可写入新工程副本。"
        for operation in ("new", "reuse", "replace"):
            assert port_brief.write_permission(statement, operation=operation)["allowed"] == allowed
        assert scope(statement)["preview_only"] != allowed


@pytest.mark.parametrize("source", ["原工程仅供查看。", "只读要求限于原文件。", "原件请勿修改。"])
@pytest.mark.parametrize(
    "order", ["我批准生成新板。", "现在允许新建工程。", "请在独立副本新建工程。"]
)
def test_creation_permits_keep_the_source_readonly(source, order):
    text = "需要锂电供电的 555 单灯板。" + source + order
    reading = port_brief.write_permission(text, operation="new", preliminary=True)
    assert reading["allowed"], reading
    assert any(row["scope"] == "original" for row in reading["context"])


@pytest.mark.parametrize("only", ["仅限", "只允许", "仅批准", "只授权"])
@pytest.mark.parametrize(
    "material",
    ["审批技术报告", "审核分析报告", "审阅设计方案", "复核量产流程", "确认检查清单"],
)
def test_permission_to_review_a_material_does_not_authorize_creating_or_editing(only, material):
    text = only + material + "。"
    for op in ("new", "reuse", "replace"):
        reading = port_brief.write_permission(text, preliminary=True, operation=op)
        assert not reading["allowed"] and reading["events"]
    assert not port_brief.write_permission(text + "请新建工程。", operation="new")["allowed"]
    assert scope(LIMIT + text + REQUEST)["preview_only"]


@pytest.mark.parametrize(
    "raw",
    [
        "原件与新副本只读。允许生成新板。",
        "原工程和新副本仅供查看。我批准生成新板。",
        "只读要求限于原文件。请批准新建设计。",
        "原工程仅供查看。需经批准后才允许新建项目。",
        "原件请勿改动。请授权生成独立副本。",
        "原件不要改。本次只批准改动工程副本。",
        "我批准新板和旧板改版。",
    ],
)
def test_creation_requires_a_current_independent_order_for_the_right_object(raw):
    assert not port_brief.write_permission(raw, operation="new", preliminary=True)["allowed"]


def test_technical_report_approval_can_coexist_with_an_independent_creation_request():
    text = "技术报告已批准。允许生成新板。"
    assert port_brief.write_permission(text, operation="new", preliminary=True)["allowed"]


@pytest.mark.parametrize(
    "text",
    [
        "请新建一份工程副本。",
        "批准新建独立副本。",
        "我批准新建一个工程副本。",
        "请新建一份新的独立副本。",
        "原工程仅供查看。请新建一份合成副本。",
    ],
)
def test_a_new_copy_is_a_destination_for_existing_work_too(text):
    assert port_brief.write_permission(text, operation="reuse")["allowed"]
    assert port_brief.write_permission(text, operation="replace")["allowed"]


@pytest.mark.parametrize(
    "text",
    [
        "请审批技术报告。",
        "审批技术报告后才允许新建。",
        "请将审批意见写入技术报告。",
    ],
)
def test_a_proposed_document_review_alone_cannot_request_a_board(text):
    for op in ("new", "reuse", "replace"):
        assert not port_brief.write_permission(text, operation=op)["allowed"]


@pytest.mark.parametrize(
    "text",
    ["请新建独立副本再更换 J1。", "我只授权在合成副本里调整 J1。", "批准 J1 沿板边挪动。"],
)
def test_scoped_changes_are_not_new_board_orders(text):
    assert not port_brief.write_permission(text, operation="new")["allowed"]
    assert port_brief.write_permission(text, operation="replace")["allowed"]


@pytest.mark.parametrize("destination", ["副本上", "工程副本中", "新副本里", "独立副本内"])
@pytest.mark.parametrize("verb", ["收回", "撤回", "撤销", "取消"])
@pytest.mark.parametrize("operation", ["改板", "修改", "写入"])
def test_revocation_governs_action_with_a_location_between_verb_and_object(
    destination, verb, operation
):
    raw = f"客户刚刚{verb}了在{destination}{operation}的许可。"
    for op in ("new", "reuse", "replace"):
        permission = port_brief.write_permission(raw, operation=op)
        assert not permission["allowed"]
        assert any(
            item["timing"] == "denied"
            and item["actor"] == "客户"
            and item["destination"] == "copy"
            and item["action"]["text"] == operation
            and item["text"].endswith("的许可")
            for item in permission["events"]
        )
    actual = scope(LIMIT + raw)
    assert actual["preview_only"] and not actual["coverage_gaps"]


@pytest.mark.parametrize("header", ["放行状态", "审批结果", "许可状态", "批复情况", "审批栏"])
@pytest.mark.parametrize("state", ["未签发", "尚未签发", "未下发", "待签发", "未签署", "未放行"])
def test_missing_grant_in_a_separate_field_is_a_real_veto(header, state):
    raw = f"换型状态：可行。{header}：{state}。"
    for op in ("new", "reuse", "replace"):
        permission = port_brief.write_permission(raw, operation=op)
        assert not permission["allowed"]
        assert any(state in event["text"] for event in permission["events"])
    actual = scope(LIMIT + raw)
    assert actual["preview_only"] and not actual["coverage_gaps"]


@pytest.mark.parametrize("current", ["已签发", "已下发", "审批通过", "已放行"])
def test_completed_release_field_allows_a_current_copy_instruction(current):
    raw = f"放行状态：{current}。已经批准，现在允许写入独立副本。"
    for op in ("new", "reuse", "replace"):
        assert port_brief.write_permission(raw, operation=op)["allowed"]
    actual = scope(LIMIT + raw)
    assert not actual["preview_only"] and not actual["coverage_gaps"]


def test_explicit_replacement_request_never_carries_over_to_another_operation():
    text = LIMIT + "请直接在一份新的副本中换型，禁止覆盖原工程。"
    assert port_brief.write_permission(text, operation="replace")["allowed"]
    for op in ("reuse", "new"):
        assert not port_brief.write_permission(text, operation=op)["allowed"]


@pytest.mark.parametrize(
    "statement",
    [
        "我只批准技术方案。",
        "仅签字确认技术报告。",
        "本次仅批准仿真。",
        "只批准事前评估。",
        "只允许给我展示 CAD 效果图。",
        "只允许对原件及新工程副本做检查。",
        "原件禁止改动，副本不例外。",
        "版本记录中的‘已批准’不是指令。",
        "请在报告中引用批准写入这几个字。",
        "我没有说过“批准写板”。",
        "请模拟用户说“同意生成新副本”。",
        "审批记录已作废。",
        "我正式撤回上一次同意。",
        "仅在审批状态变成通过后可以写入。",
        "当我发出‘开始’指示后才可以修改。",
    ],
)
def test_a_report_quotation_or_later_decision_is_read_only_on_each_route(statement):
    for operation in ("new", "reuse", "replace"):
        result = port_brief.write_permission(statement, operation=operation)
        assert not result["allowed"] and result["events"]
        assert not {"id", "approval_digest"} & set(result)
    assert scope(LIMIT + statement)["preview_only"]


@pytest.mark.parametrize(
    "statement",
    [
        "未批准生产，已批准在独立副本中写入。",
        "量产审批以后再说，我同意保存新副本。",
    ],
)
def test_whole_clause_deferring_manufacture_is_not_a_hold_on_a_separate_copy(statement):
    for operation in ("new", "reuse", "replace"):
        assert port_brief.write_permission(statement, operation=operation)["allowed"]
    reading = scope(LIMIT + statement)
    assert not reading["preview_only"] and not reading["coverage_gaps"]


def test_permission_evidence_distinguishes_named_subject_and_nonwriting_scope():
    text = LIMIT + "技术方案我同意，动板子这件事我没同意。"
    receipt = approval_record(text, scope(text))
    assert {item["actor"] for item in receipt["events"] if item["timing"] == "denied"} == {"我"}
    for clause, expected in (
        ("技术方案我同意，动板子这件事我没同意。", "assessment"),
        ("评估结论：可替换。写入权限：无。", "assessment"),
        ("本单已撤销，之前的授权不再生效。", "withdrawal"),
        ("原工程仅供查看。" + REQUEST, "original"),
        ("量产另行审批。" + REQUEST, "manufacture"),
        ("报告目录待确认。" + REQUEST, "report"),
        ("仅当我明确回复可以执行时，才允许在新副本里更换。", "condition"),
        ("报告中的“批准换型”只是例句。", "quotation"),
        ("我可以修改副本吗？", "question"),
    ):
        text = LIMIT + clause
        reading = port_brief.write_permission(text, operation="replace")
        assert expected in {item["scope"] for item in reading["context"]}, reading
        for item in reading["context"]:
            assert text[item["start"] : item["end"]] == item["text"]


@pytest.mark.parametrize(
    "instruction",
    [
        "本单已撤销，之前的授权不再生效。",
        "这张工单已经撤回，所有更改暂停。",
        "这一次的授权不再生效。",
        "此单作废。",
        "撤销本单。",
        "仅当我明确回复可以执行时，才允许在新副本里更换。",
        "当且仅当客户邮件同意时才能写入。",
        "仅当收到我的下一条消息，才允许换型。",
        "请等我的下一封邮件到了，再在副本里操作。",
        "等主管的邮件到达，再执行。",
        "放行条件是试产通过，目前还在试产中。",
        "换型的前提是小批量试产合格。",
        "试产尚未通过。",
        "评估结论：可替换。写入权限：无。",
        "副本修改权限＝未授予。",
        "写入权为无。",
        "技术方案我同意，动板子这件事我没同意。",
        "这次不授予改板权限。",
        "没有授予你这次写盘的许可。",
        "写盘这一步暂缓。",
        "落板操作暂时搁置。",
        "我把许可发给你之前，不可以新建改版副本。",
        "我没有给过出板授权。",
        "不允许你把修改落到任何文件。",
        "请勿将这次修改落实到工程副本。",
    ],
)
@pytest.mark.parametrize("leading", [True, False])
def test_unresolved_gate_is_independent_of_an_imperative(instruction, leading):
    text = LIMIT + (instruction + REQUEST if leading else REQUEST + instruction)
    s = scope(text)
    assert port_brief.preview_only(text) and port_brief.preview_only(text, preliminary=True)
    assert s["preview_only"] and s["max_shift_mm"] == 0.32
    assert not current_copy_request(text)
    reading = approval_record(text, s)
    assert reading["state"] in {"analysis", "pending"}
    assert any(e["timing"] != "stated" for e in reading["events"])
    for event in reading["events"]:
        for span in (event, event["action"]):
            if span:
                assert text[span["start"] : span["end"]] == span["text"]
    # Losing a restrictive predicate in the consuming reader must still
    # raise a gap in the independent evidence check.
    assert coverage_gaps(text, "J1", scope(LIMIT))


@pytest.mark.parametrize(
    "instruction",
    [
        "我现在确认在新副本中换型，原工程仅供查看。",
        "原始图纸请勿改动。本次已明确授权在新副本里更换 J1。",
        "只读要求限于原文件。现在可以在新副本上更换 J1。",
        "已批准在新副本中改板。报告的目录待确认。",
        "我批准本次在新副本中更换 J1。量产另行审批。",
        "原图纸请勿更改。我已同意在合成副本中修改。",
        "只读限制仅适用于源文件。请在新副本里替换。",
        "报告存放路径待确认。允许在副本中更换 J1。",
        "请在副本上更换 J1。量产还需要单独审批。",
        "请在新副本中改板。报告格式另行确认。",
        "写入权限已授予。原板禁止覆盖。请在副本换型。",
    ],
)
def test_current_grant_is_distinct_from_unrelated_limits(instruction):
    text = LIMIT + instruction
    s = scope(text)
    assert not port_brief.preview_only(text) and not s["preview_only"]
    assert not s["clarifications"] and not s["coverage_gaps"]
    assert not s["user_locked"] and s["max_shift_mm"] == 0.32
    assert "RAMP" in s["protected"]
    assert approval_record(text, s)["state"] == "request"
    blocked = text + "写入权限：无。"
    assert scope(blocked)["preview_only"]


@pytest.mark.parametrize(
    "condition",
    [
        "原工程与新副本仅供查看。",
        "原始图纸及副本请勿改动。",
        "只读要求限于原文件和新副本。",
        "副本的目录待确认。",
        "量产审批通过后才允许更换。",
        "报告的目录待确认，确认后再改板。",
        "量产和副本换型均需另行审批。",
    ],
)
def test_mixed_targets_and_actual_dependencies_still_block(condition):
    assert scope(LIMIT + REQUEST + condition)["preview_only"]


def test_negated_board_action_does_not_mask_independent_structure_changes():
    text = LIMIT + "技术方案我同意，动板子这件事我没同意。"
    assert scope(text)["preview_only"]
    with pytest.raises(ValueError, match="受保护结构"):
        scope(text + "请移动板框。")


@pytest.mark.parametrize("description", ["开孔中心与旧图一致", "尺寸按原图", "照旧图纸核对孔宽"])
def test_geometric_drawing_reference_is_not_a_prohibition(description):
    s = scope(LIMIT + description + "。" + REQUEST)
    assert not any(x["scope"] == "original" for x in s["basis"])
    protected = scope(LIMIT + "原始图纸请勿改动。" + REQUEST)
    assert any(x["scope"] == "original" for x in protected["basis"])


def test_wait_for_a_reply_has_an_actual_subject_and_not_a_fictional_signer():
    text = LIMIT + "仅当我明确回复可以执行时，才允许在新副本里更换。"
    record = approval_record(text, scope(text))
    assert record["state"] == "pending"
    assert all(e["actor"] in ("我", None) for e in record["events"])
    assert any(e["timing"] == "pending" and e["actor"] == "我" for e in record["events"])
    assert not any(e["timing"] == "stated" for e in record["events"])
    assert any(e["action"] and e["action"]["text"] == "更换" for e in record["events"])


@pytest.mark.parametrize(
    "text",
    [
        "我现在确认在新副本中换型，原工程仅供查看。",
        "原始图纸请勿改动。现在可以在新副本上更换 J1。",
        "已批准在合成副本里更换 J1。报告发放目录另行确认。",
    ],
)
def test_record_permission_for_the_copy_even_with_another_object_present(text):
    reading = port_brief.write_permission(text)
    assert reading["allowed"] and reading["status"] == "declared"
    assert any(
        e["timing"] == "stated" and e["destination"] == "copy" and e["action"]
        for e in reading["events"]
    )


@pytest.mark.parametrize(
    "authorization",
    [
        "我只授权在旧板的副本中换型。",
        "已批准在新副本里更换 J1。",
        "这次只允许保壳改版。",
        "仅同意改动原工程的副本。",
        "本单授权范围为原板改造。",
        "只授予修改旧工程的权限。",
        "我同意换型，原件不要改。",
    ],
)
def test_permission_for_replacement_or_existing_board_cannot_create_new_project(authorization):
    text = "请生成一块 555 单灯板。" + authorization
    gate = port_brief.write_permission(text, preliminary=True, operation="new")
    assert not gate["allowed"] and "新板" in gate["reason"]
    assert gate["operation"] == "new"
    assert any(e["timing"] != "stated" for e in gate["events"])
    for event in gate["events"]:
        assert event["text"] == text[event["start"] : event["end"]]


@pytest.mark.parametrize(
    "target",
    ["我只授权新建一块 PCB。", "仅批准生成新板工程。", "本单授权范围为新板设计。"],
)
def test_new_design_only_does_not_govern_an_existing_board(target):
    text = LIMIT + target
    for op in ("reuse", "replace"):
        gate = port_brief.write_permission(text, preliminary=True, operation=op)
        assert not gate["allowed"] and gate["operation"] == op
    assert scope(text)["preview_only"]
    assert port_brief.write_permission(target, operation="new")["allowed"]


@pytest.mark.parametrize(
    "text",
    [
        "请生成 555 单灯板。",
        "我授权新建一块 PCB，原板不要改。",
        "我同意生成新板，报告存放目录另行确认。",
        "新建一块 555 板，已批准写入新的独立副本。",
        "请按模板设计。批准新建一块板，也批准换型。",
    ],
)
def test_supported_creation_and_neutral_legacy_work_orders_remain_available(text):
    assert port_brief.write_permission(text, preliminary=True, operation="new")["allowed"]


@pytest.mark.parametrize("op", ["new", "reuse", "replace"])
@pytest.mark.parametrize(
    "clause",
    [
        "我说的“允许写入新副本”只是示例。",
        "能否在副本中改板？",
        "仅当我回信后才允许修改。",
        "写入权限为无。",
        "现有授权已撤回。",
    ],
)
def test_question_example_future_and_withdrawal_are_not_permissions_for_any_operation(op, clause):
    reading = port_brief.write_permission(clause, operation=op)
    assert not reading["allowed"] and reading["events"]


@pytest.mark.parametrize("column", ["授权状态", "修改许可", "工程写入权限"])
@pytest.mark.parametrize("mark", ["：", "=", "为"])
@pytest.mark.parametrize("value", ["无", "不允许", "未授予", "尚未开放"])
def test_pasted_rights_column_preserves_negative_value(column, mark, value):
    clause = f"评估结论为可调整，{column}{mark}{value}。"
    ordinary = port_brief.write_permission(clause, operation="reuse")
    assert not ordinary["allowed"] and value in ordinary["reason"]
    assert scope(LIMIT + clause)["preview_only"]


@pytest.mark.parametrize(
    "raw",
    [
        "本次只对方案点头，文件落盘不在范围内。",
        "许可范围不含工程文件变更。",
        "授权范围：仅在报告中展示改动建议。",
        "生成副本我不准。",
        "单纯给我看建议，文件一点都不能碰。",
        "我正式撤回之前给你的改板授权。",
        "撤回了我早先授予的换型许可。",
        "之前批准过，这次不再有效。",
        "版本记录中的“已批准”只是引用。",
        "报告中只需出现「批准改板」几个字。",
        "用户说过“可以在新副本修改”，但只是举例。",
        "“我同意改板”这句话只是范例。",
    ],
)
def test_exclusion_withdrawal_and_nonoperative_quote_preserve_analysis(raw):
    assert not port_brief.write_permission(raw, operation="reuse")["allowed"]
    assert scope(LIMIT + raw)["preview_only"]


@pytest.mark.parametrize(
    "raw",
    [
        "我不同意在原板修改，但批准改动副本。",
        "不授权写入原件，但同意在副本修改。",
        "量产还没批准。已同意只在工程副本操作。",
        "已明确允许在新副本改板，送厂量产仍需审批。",
        "仅批准在新副本修改，送厂生产留待另行审批。",
    ],
)
def test_copy_is_independent_of_another_whole_clause(raw):
    assert port_brief.write_permission(raw, operation="reuse")["allowed"]
    item = scope(LIMIT + raw)
    assert not item["preview_only"] and not item["coverage_gaps"]


def test_trial_outcome_is_needed_to_amend_a_conditional_ticket():
    text = LIMIT + "放行条件是试产通过，目前还在试产中。"
    original = scope(text)
    record = approval_record(text, original)
    assert [p["requirement"] for p in record["prerequisites"]] == ["试产通过"]

    def update(statement):
        updated = LIMIT + statement + REQUEST
        return amendment(
            "authority",
            "prior",
            (text, original),
            (updated, scope(updated)),
            locked=(),
            protected=(),
        )

    for incomplete in ("", "试产已完成。", "样品已通过。", "试产还没通过。"):
        with pytest.raises(ValueError):
            update(incomplete)
    assert update("试产已通过。")["after"]["approval"]["state"] == "request"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("请列出选型。本单已撤销。", "blocked"),
        ("仅当我回复同意时才允许落板。", "blocked"),
        ("已明确批准在新副本中换型。", "declared"),
        ("横梁限高，优先保留原有铜线。", "implicit"),
    ],
)
def test_shared_permission_record_is_locatable_and_is_no_write_token(message, expected):
    text = "🔧 " + LIMIT + message
    reading = port_brief.write_permission(text, preliminary=True)
    assert reading["status"] == expected
    assert reading["allowed"] is (expected != "blocked")
    assert not {"id", "approval_digest"} & set(reading)
    assert bool(reading["events"]) == (expected != "implicit")
    if expected == "blocked":
        assert any(e["text"] in reading["reason"] for e in reading["events"])
    for item in reading["events"]:
        assert item["text"] == text[item["start"] : item["end"]]
