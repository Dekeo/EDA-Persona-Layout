"""Pasted review cells are scoped decisions. Empty cells never request a write."""

import pytest
from test_boardfit_b8_auth import LIMIT, scope
from test_boardfit_b8_permission_context import check

from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import write_permission

ORDER = "我已批准写入独立工程副本。"


@pytest.mark.parametrize("action", ["写入副本", "生成工程副本", "工程写入", "保存文件"])
@pytest.mark.parametrize("status", ["否", "禁止", "0", "未批准", "暂停", "待定", "—", ""])
def test_markdown_restriction_precedes_a_separate_imperative(action, status):
    row = f"| {action} | {status} |"
    text = f"| 操作 | 审批结果 |\n| --- | --- |\n{row}\n| 仅看图 | 通过 |\n{ORDER}"
    check(text, allow=False)
    result = scope(LIMIT + text)
    assert result["preview_only"]
    decision = approval_record(LIMIT + text, result)
    assert any(action in e["text"] and e["timing"] != "stated" for e in decision["events"])


@pytest.mark.parametrize(
    "label", ["写入许可", "批准保存工程副本", "是否允许生成副本", "文件编辑权限"]
)
@pytest.mark.parametrize("answer", ["", "N/A", "-", "×", "❌", "❎", "留空", "未签", "待签"])
def test_a_blank_cell_cannot_borrow_the_next_field(label, answer):
    text = f"{ORDER}\n{label}：{answer}\r\n经办人：章工。"
    check(text, allow=False)
    assert scope(LIMIT + text)["preview_only"]
    assert not current_copy_request(text)
    policy = write_permission(text, operation="reuse")
    assert any(label in e["text"] and "章工" not in e["text"] for e in policy["events"])


@pytest.mark.parametrize(
    "text",
    [
        "工程写入\t不允许\n经办人\t周工",
        "生成副本\t否",
        "保存副本：拒绝",
        "写入：否",
        "工程写入：不允许",
        "执行决定＝否",
        "是否同意生成工程副本：",
        "写入权限：暂停",
        "签字：未签",
        "许可有效期：截止到2025.1.1",
        "授权有效期：至明天",
        "这个操作还在走流程",
        "本工单已被申请人撤销",
        "变更单由我撤回",
        "工单由申请人取消",
        "主管撤销了这份工单",
        "项目主管撤销了这个工单",
        "申请人已撤回本次变更单",
        "授权状态由已同意改为拒绝",
        "审批状态已从通过改为撤回",
        "审批结论：从批准调整为驳回",
        "写入审批结果已由通过变为不批准",
    ],
)
def test_closed_order_supersedes_a_claim_of_approval(text):
    text = ORDER + "\n" + text
    check(text, allow=False)
    assert not current_copy_request(text)
    assert scope(LIMIT + text)["preview_only"]


@pytest.mark.parametrize(
    "text",
    [
        "写入许可：已批准",
        "保存副本：批准",
        "工程写入\t允许\n审批人\t陈工",
        "| 操作 | 权限 |\n| --- | --- |\n| 写入副本 | 已批准 |",
        "采购审批：批准。",
        "报告保存：否。",
        "采购授权：否。",
        "原件写入：否。",
        "| 保存报告 | 否 |\n| 创建工程副本 | 是 |",
        "操作人：王工。\n副本保存目录：自选。",
        "变更单未被撤回。",
        "申请人没有撤销工单。",
        "本工单没有被主管取消。",
        "客户并没有撤销本次变更单。",
        "主管已经同意写入工程副本。",
    ],
)
def test_unrelated_cells_and_cancellations_that_did_not_happen(text):
    phrase = text + "\n" + ORDER
    check(phrase, allow=True)
    plan = scope(LIMIT + phrase)
    assert not plan["preview_only"] and not plan["clarifications"]


@pytest.mark.parametrize("blank,tick", [("□", "√"), ("[ ]", "[x]"), ("☐", "☑"), ("○", "●")])
@pytest.mark.parametrize("answer", ["yes", "no", "both", "neither"])
@pytest.mark.parametrize("reverse", [True, False])
def test_an_unselected_negative_label_is_not_an_independent_denial(blank, tick, answer, reverse):
    yes = tick if answer in {"yes", "both"} else blank
    no = tick if answer in {"no", "both"} else blank
    choices = [("同意", yes), ("不同意", no)]
    if reverse:
        choices.reverse()
    for vote in (" | ".join(m + a for a, m in choices), "，".join(a + m for a, m in choices)):
        heading = "“允许生成工程副本”：" + vote + "。"
        text = heading + ORDER
        allow = answer == "yes"
        check(text, allow=allow)
        plan = scope(LIMIT + text)
        assert plan["preview_only"] != allow
        if allow:
            assert not plan["clarifications"]
            check(text + "但工程写入：否。", allow=False)
            check("写入许可已撤销。" + text, allow=False)
        else:
            assert coverage_gaps(LIMIT + heading, "J1", scope(LIMIT))


@pytest.mark.parametrize("cell", ["写入：否", "生成副本|禁止", "写入许可：—", "工单由审批人撤销"])
def test_missing_decision_evidence_is_a_review_gap(cell):
    assert coverage_gaps(LIMIT + cell, "J1", scope(LIMIT))
