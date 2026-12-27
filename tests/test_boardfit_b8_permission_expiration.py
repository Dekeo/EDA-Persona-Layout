"""Read the validity of a stated permission separately from unrelated dates."""

import pytest
from test_boardfit_b8_auth import LIMIT, scope
from test_boardfit_b8_permission_context import REQUESTS, check

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import write_permission

GRANT = "请在项目副本上实施修改。"
PERMISSION = "现在批准写入新工程副本。"


@pytest.mark.parametrize(
    "expired",
    [
        "本次书面许可已经过了有效期。",
        "许可文件的有效期限已经届满。",
        "工程编辑权限有效期到头了。",
        "写入许可有效期限已结束。",
        "修改授权书的期限昨晚届满。",
        "书面批复现在已经超过有效期。",
        "审批有效期届满。",
        "先前批准文件已过期。",
        "本轮的授权截止日期为昨日。",
        "工程修改授权截止到上周三。",
        "操作授权截至昨晚。",
        "许可最后有效日是前天。",
        "许可已于前天过期。",
        "编辑权上月就失效了。",
        "写入权限到上月底失效。",
    ],
)
def test_previous_grant_cannot_outlive_its_stated_expiration(expired):
    text = PERMISSION + expired
    check(text, allow=False)
    for op in REQUESTS:
        policy = write_permission(text, operation=op)
        assert any(e["timing"] == "denied" for e in policy["events"]), policy
    assert scope(LIMIT + text)["preview_only"]


@pytest.mark.parametrize(
    "condition",
    [
        "本次写入许可有效时间未定。",
        "授权的失效日期还没确定。",
        "写入授权从周五生效。",
        "写入权有效期到明天。",
        "授权截止时间是今天下午。",
        "许可的期限只到本月底。",
        "签批仅本周三有效。",
        "批准只限于今日。",
        "批准生效日期尚待确认。",
        "授权书有效期即将届满。",
        "写入许可下月才生效。",
        "写入授权是否过期暂不确定。",
        "编辑许可是否仍在有效期内还未核实。",
        "许可仅在今天有效。",
        "授权截止到 2030-03-04。",
        "许可有效期至 12 月 3 日。",
        "工程写入许可已临近到期。",
    ],
)
def test_unspecified_or_clock_bound_window_needs_an_effective_decision(condition):
    check(condition + PERMISSION, allow=False)
    assert scope(LIMIT + condition + PERMISSION)["preview_only"]


@pytest.mark.parametrize(
    "current",
    [
        "本轮写入权限没有超期。",
        "书面授权还没有到期。",
        "本单的操作许可并未失效。",
        "工程写入许可还没过期。",
        "批准尚未被撤销。",
        "许可未遭撤回。",
        "写权限仍然没有过期。",
        "修改权尚未过期。",
        "许可未曾失效。",
        "编辑权限未被收回。",
        "保存许可并未到期。",
        "写入许可仍在有效期内。",
        "工程文件的编辑许可自今日起生效。",
        "本次写入授权从今天起有效。",
    ],
)
def test_negating_expiry_is_consistent_with_an_independent_current_request(current):
    text = current + PERMISSION
    check(text, allow=True)
    reading = scope(LIMIT + text)
    assert not reading["preview_only"] and not reading["clarifications"], reading
    assert not inspect_request(REQUESTS["new"] + text)["problems"]


@pytest.mark.parametrize(
    "veto",
    [
        "授权还未失效，现已冻结。",
        "书面授权没有到期，不过已经暂停。",
        "许可虽然没有过期但被取消。",
        "许可未到期，然而现已收回。",
        "本次许可未到期，但没有写入权限。",
        "许可未被收回，也未批准改板。",
        "写入授权尚未到期，不过已被撤销。",
        "授权没过期，但本次修改需质检复核。",
        "写入权限仍在有效期内，先不要编辑。",
        "授权尚未撤销，仍需管理员批准。",
        "校准许可未过期，工程写入许可有效期已结束。",
        "量产和修改的授权已经到期。",
        "许可从今日起有效，明日到期。",
        "本次编辑许可从今日起生效，但尚未发给我。",
    ],
)
def test_a_second_predicate_or_a_joint_object_retains_its_veto(veto):
    check(PERMISSION + veto, allow=False)


@pytest.mark.parametrize(
    "term",
    [
        "试产许可有效期已结束。",
        "量产授权已到期。",
        "生产许可已经过期。",
        "量具校准许可已到期。",
        "测量仪校准授权已过期。",
        "源文件写入权限关闭。",
        "原项目的写权限已禁用。",
        "原文件请继续保持只读。",
    ],
)
def test_deadline_or_file_restriction_is_scoped_to_the_other_complete_object(term):
    text = term + PERMISSION
    check(text, allow=True)
    assert not scope(LIMIT + text)["clarifications"]
    assert not inspect_request(REQUESTS["new"] + text)["problems"]


@pytest.mark.parametrize(
    "term",
    [
        "授权的有效期已结束",
        "编辑权限昨天就失效",
        "许可有效期限已过",
        "授权书已超期",
        "授权即将到期",
        "许可的生效时间待定",
        "许可已过有效期",
    ],
)
def test_secondary_review_notices_an_omitted_term(term):
    assert coverage_gaps(LIMIT + term + "。" + GRANT, "J1", scope(LIMIT))
