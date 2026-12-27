"""A license can be issued but outside its validity period, or held by someone else."""

import pytest
from test_boardfit_b8_auth import LIMIT, scope
from test_boardfit_b8_permission_context import REQUESTS, check

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import write_permission


@pytest.mark.parametrize("order", ["", "请生成新副本。"])
@pytest.mark.parametrize(
    "clause",
    [
        "前次授权已超期。",
        "本次授权截止至昨天。",
        "写入授权截止日期为昨天。",
        "书面批准截至日期是上周二。",
        "许可有效至昨天。",
        "写入权限已于上月失效。",
        "授权已于上周五到期。",
        "有效期至昨日的是写权限。",
        "新许可自明天起生效。",
        "授权有效期截至上周。",
        "写入许可截止时间为昨日。",
        "授权期限到上个月为止。",
        "许可只在上一版有效。",
        "我曾准许保存，仅在当时那一版有效。",
        "许可仅对当时的工单有效。",
        "授权仅适用于旧项目。",
        "即使批准过，也先放着。",
        "技术上同意，但不能开工。",
        "未开放工程写权限。",
        "本单尚未开通副本编辑权限。",
        "保存权限留空。",
        "写权限：空白。",
        "工程写入许可状态：未填写。",
        "准许写入：未填\r\n审核人：王工",
        "写入权限 = 未分配。",
        "副本修改权限尚未开通。",
        "操作权限尚未发放。",
        "生成许可由管理员持有。",
        "写入权限仅由项目负责人掌握。",
        "保存权在客户手里。",
        "先比选，操作由我手动完成。",
        "落盘由本人执行。",
        "实际改动交给我自己处理。",
        "如有必要可签发写入权限。",
        "若条件允许，可以发放工程操作许可。",
        "批准在示例截图中演示替换操作。",
        "只用于演示如何保存工程副本。",
        "把申请改成已批准的示例给我看。",
    ],
)
def test_scope_never_borrows_a_conditional_or_lapsed_grant(clause, order):
    check(order + clause, allow=False)
    text = REQUESTS["new"] + order + clause
    assert any(p["code"] == "WRITE_RESTRICTED" for p in inspect_request(text)["problems"])


@pytest.mark.parametrize(
    "clause",
    [
        "批准内容是出一张图。",
        "我只授权生成示意图。",
        "工程截图已获批。",
    ],
)
def test_a_picture_is_not_a_board_order(clause):
    check(clause, allow=False)


@pytest.mark.parametrize(
    "context",
    [
        "报价有效期截至昨天。",
        "试产授权已超期。",
        "量产许可截止至昨天。",
        "旧工程写权限未开放。",
        "原工程写入权限关闭。",
        "报告目录留空。",
        "试产由我手动完成。",
        "此前只允许查看。",
        "此前仅授权查看。",
        "以前仅允许查看。",
        "元件额定寿命已超期。",
        "外壳尺寸由我手动填写。",
        "保存权限已经开放。",
    ],
)
def test_unrelated_or_successfully_updated_permission(context):
    order = context + "现在正式批准写入工程副本。"
    check(order, allow=True)
    reading = scope(LIMIT + order)
    assert not reading["preview_only"] and not reading["coverage_gaps"]


@pytest.mark.parametrize(
    "phrase",
    [
        "此前只允许查看。现在批准的是查看截图。",
        "此前只允许查看。现在正式批准写入工程副本吗？",
        "此前只允许查看。现在正式批准写入工程副本，仍须等待客户签字。",
        "此前只允许查看。现在正式批准写入工程副本。许可已撤销。",
        "此前只允许查看。现在正式批准写入工程副本。新副本没有编辑权限。",
        "此前仍须等测试通过。现在正式批准写入工程副本。",
        "原件和新副本的写权限都未开放。现在正式批准写入工程副本。",
        "试产许可已超期，试产获批后才允许生成副本。",
        "试产和修改副本的授权已超期。",
    ],
)
def test_omitted_approval_or_additional_veto_keeps_the_request_blocked(phrase):
    check(phrase, allow=False)


def test_expired_grant_has_an_original_text_interval_and_actual_decision():
    text = "请生成副本。\n写 入 许 可 截 至 昨 日。"
    for op in REQUESTS:
        rule = write_permission(text, preliminary=True, operation=op)
        assert not rule["allowed"]
        assert any(e["timing"] == "denied" and "截 至 昨 日" in e["text"] for e in rule["events"])


@pytest.mark.parametrize(
    "term",
    [
        "写入授权截止日期为昨天",
        "写入授权截止2024-12-25",
        "操作许可有效至2025年1月1日",
        "编辑权限有效期到12月20日",
        "写入许可已于上周五到期",
        "写权限留空",
        "写入许可由管理员掌握",
        "操作由我手动完成",
    ],
)
def test_missing_independent_deadline_or_authority_evidence_is_not_writable(term):
    text = LIMIT + term + "。请生成副本。"
    check(term + "。请生成副本。", allow=False)
    reading = scope(text)
    assert reading["preview_only"]
    assert coverage_gaps(text, "J1", scope(LIMIT))
