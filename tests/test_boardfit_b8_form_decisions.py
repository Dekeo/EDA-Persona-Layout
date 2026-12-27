"""A selected answer governs its action, even if a field label looks like a request."""

import pytest
from test_boardfit_b8_auth import LIMIT, scope
from test_boardfit_b8_permission_context import REQUESTS, check

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.brief_approval import current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.brief_decisions import FORM_DECISION
from eda_persona_layout.boardfit.brief_evidence import Brief
from eda_persona_layout.boardfit.port_brief import write_permission


@pytest.mark.parametrize(
    "notice",
    [
        "制作副本这件事的授权本人已撤回。",
        "编辑权限由审批人正式取消。",
        "前面那项许可项目经理刚刚收回。",
        "文件的保存权已由主管收回。",
        "业务侧批准了检验，但写入审批却遭否决。",
        "换件申请反而被退回。",
        "保存申请最终还是被驳回。",
        "同意移动的授权现由我撤销。",
        "写入许可也一并取消。",
        "生成授权，我刚撤销了。",
        "修改权限，客户决定收回。",
        "撤回了之前给你的文件写入许可。",
        "编辑权许工刚宣布取消。",
        "文件的修改授权，项目主管刚宣布收回。",
        "操作许可我方决定撤消。",
        "这项批准现在到此为止。",
        "对方退回了这次修改申请。",
        "撤销我刚授予您的生成许可。",
        "保存权杨主任已正式撤回。",
    ],
)
@pytest.mark.parametrize("extra", ["", "请立即创建工程副本。"])
def test_action_can_follow_the_retracted_right_and_its_owner(notice, extra):
    check(notice + extra, allow=False)
    plan = scope(LIMIT + notice + extra)
    assert plan["preview_only"]
    assert not current_copy_request(notice + extra)


@pytest.mark.parametrize(
    "field",
    [
        "「同意另存工程副本」一栏选择了「否」。",
        "“允许在拷贝中改板”那个选项选的是“不同意”。",
        "是否批准生成工程副本？勾选：否。",
        "签核表上“准许编辑”栏填的是“不通过”。",
        "【是否允许保存副本】= 否。",
        "“可以写入文件”项打勾的是「不允许」。",
        "审核记录：允许生成副本 → 否。",
        "写入许可这一栏被勾为 NO。",
        "是否授权改动 | 否 | 审核人意见已归档。",
        "“允许写入副本”这一项没有勾选。",
        "审批单上「允许保存工程」未勾选。",
        "能否修改副本：未选择。",
        "“同意生成副本”选框仍是空白。",
        "准许生成副本：☐。",
        "批准编辑文件：☒ 否。",
        "是否允许写入: false\n备注：先检查。",
        "【批准生成副本】勾选结果为‘否’。",
        "“允许修改工程”已取消勾选。",
        "许可写入工程一栏被设为否。",
        "『允许保存副本』被设置为否。",
        "『批准另存副本』勾选的是：不同意。",
        "‘授权生成项目文件’选项设为：否。",
    ],
)
def test_negative_fields_are_not_live_orders_or_unanswered_questions(field):
    phrase = field + "请生成一份新工程副本。"
    assert FORM_DECISION.search(Brief(field).compact), field
    check(phrase, allow=False)
    assert scope(LIMIT + phrase)["preview_only"]
    assert not current_copy_request(phrase)
    assert inspect_request(REQUESTS["new"] + phrase)["problems"]


@pytest.mark.parametrize(
    "field",
    [
        "批准保存工程副本：是。",
        "“允许编辑”这一项已勾选。",
        "“可以写入文件”的选项勾的是“是”。",
        "是否允许修改副本：允许。",
        "是否保存测试报告：否。",
        "“是否发送报告”勾选否。",
        "交付申请的备注写着否决测试报告的提议。",
        "我刚撤回采购清单。",
        "客户并未收回授权。",
    ],
)
def test_unrelated_or_affirmative_form_does_not_block_an_independent_copy_request(field):
    phrase = field + "我现在同意在独立副本里替换接口。"
    p = write_permission(phrase, operation="replace", preliminary=True)
    assert p["allowed"], p
    plan = scope(LIMIT + phrase)
    assert not plan["preview_only"] and not plan["clarifications"], plan["clarifications"]


def test_form_polarity_is_kept_as_source_evidence_even_across_markup():
    original = "先分析。\n“允许修改文件” 一栏选了「否」。\n请新建工程副本。"
    rule = write_permission(original, operation="reuse")
    assert not rule["allowed"]
    [veto] = [event for event in rule["events"] if "否" in event["text"]]
    assert veto["timing"] == "denied" and veto["negated"]
    assert original[veto["start"] : veto["end"]] == veto["text"]
    assert veto["text"].endswith("「否」")
    assert veto["action"]["text"] == "修改"


def test_a_named_withdrawal_is_a_subject_for_later_review():
    rule = write_permission("项目文件写入许可陈工已经撤回。", operation="reuse")
    assert not rule["allowed"]
    assert any(e["actor"] == "陈工" and e["timing"] == "denied" for e in rule["events"])


@pytest.mark.parametrize(
    "empty,ticked", [("☐", "☑"), ("□", "√"), ("[ ]", "[x]"), ("▢", "✔"), ("□", "☒")]
)
@pytest.mark.parametrize("separator", [" ", "，", " | "])
def test_the_mark_belongs_to_its_answer_not_the_field_heading(empty, ticked, separator):
    for yes, no, allow in (
        (empty, ticked, False),
        (empty, empty, False),
        (ticked, ticked, False),
        (ticked, empty, True),
    ):
        for first, second in (
            (yes + " 是", no + " 否"),
            (no + " 否", yes + " 是"),
            ("是 " + yes, "否 " + no),
            ("否 " + no, "是 " + yes),
        ):
            field = "“同意写入工程副本”：" + first + separator + second + "。"
            text = field + "我批准创建独立副本。"
            check(text, allow=allow)
            comparison = scope(LIMIT + text)
            assert comparison["preview_only"] == (not allow), text
            if allow:
                assert not comparison["clarifications"], (text, comparison["clarifications"])


@pytest.mark.parametrize(
    "blank",
    [
        "清单列出“同意修改工程”的选项，尚未填写。",
        "审批表印有「允许写入副本」这一栏，勾选结果待定。",
        "审批单上印的“允许保存副本”，没打勾。",
        "“批准写入”选项目前还是空的。",
        "“批准创建新工程”这一项还空着。",
        "审批表中“允许修改”一栏没填。",
        "“同意保存副本”显示为未选。",
        "‘允许生成副本’这栏选了☐。",
    ],
)
def test_an_unanswered_field_keeps_the_order_pending(blank):
    text = blank + "请在新副本里换型。"
    assert not current_copy_request(text)
    assert scope(LIMIT + text)["preview_only"]
    assert not write_permission(blank, operation="reuse")["allowed"]


@pytest.mark.parametrize(
    "reported",
    [
        "请检查这句“允许创建工程副本”是否正确。",
        "请看看“批准在新副本里更换接口”这句话对不对。",
        "‘授权写入工程’只是一栏标题。",
        "“同意创建副本”是表单里的字段名。",
        "申请模板上印着‘许可生成工程文件’。",
        "“允许生成副本”这几个字是选项名。",
        "评审表中列出了“批准修改文件”这个选项。",
        "工单模板里：允许生成项目文件。请列出冲突。",
        "“批准生成副本”这一项的实际决定待定。",
    ],
)
def test_neither_a_field_name_nor_proofreading_is_a_current_instruction(reported):
    check(reported, allow=False)
    assert not current_copy_request(reported)
    assert scope(LIMIT + reported)["preview_only"]


@pytest.mark.parametrize(
    "marks",
    [
        "☐是，☑否",
        "☒否 ☐是",
        "是 □ | 否 √",
        "否[ x ] 是[ ]",
        "是☑，否☑",
        "□否 □是",
        "☑否；☑是",
    ],
)
def test_independent_reader_detects_missing_refusal_evidence(marks):
    actual = LIMIT + "审核表“允许创建副本”一栏：" + marks + "。"
    gaps = coverage_gaps(actual, "J1", scope(LIMIT))
    assert len(gaps) > 0 and any("否" in gap["text"] for gap in gaps), gaps
