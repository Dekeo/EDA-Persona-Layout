"""Resolve one subject at a time. Completion of a different task is irrelevant."""

import pytest
from test_boardfit_b8_auth import LIMIT, scope
from test_boardfit_b8_permission_context import REQUESTS, check

from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_update import amendment
from eda_persona_layout.boardfit.port_brief import write_permission

COPY = "本人批准在工程副本中更换接口。"
AGREEMENT = "改板需电气与工艺两组会签，"
ALL = "二组均已签完。"
CHANGE = "我同意在新副本里换 J1。"


@pytest.mark.parametrize(
    "term,context",
    [
        ("样件采购单还要另行审批。", "procurement"),
        ("下采购单要等主管另外签字。", "procurement"),
        ("采购合同等本人另外确认。", "procurement"),
        ("采购订单待项目负责人单独批准。", "procurement"),
        ("清单的文件名过会再定。", "report"),
        ("报告的版式等一会再确认。", "report"),
        ("分析报告目录稍后决定。", "report"),
        ("原文件仍需保持只读。", "original"),
        ("源项目继续只读。", "original"),
        ("试产要等另行审批。", "manufacture"),
        ("工艺评审通过之后才能投产。", "manufacture"),
        ("复核通过后才准打样。", "manufacture"),
        ("审查通过之后才可以送厂生产。", "manufacture"),
        ("文件审核通过后才允许批量生产。", "manufacture"),
    ],
)
@pytest.mark.parametrize("grant", [COPY, CHANGE])
def test_separate_object_does_not_cancel_a_current_design_copy(term, context, grant):
    phrase = term + grant
    text = LIMIT + phrase
    result = write_permission(text, preliminary=True, operation="replace")
    assert result["allowed"], result
    matches = [q for q in result["context"] if q["scope"] == context]
    assert matches and all(text[q["start"] : q["end"]] == q["text"] for q in matches)
    assert current_copy_request(phrase)
    comparison = scope(text)
    assert not comparison["preview_only"] and not comparison["clarifications"], comparison


@pytest.mark.parametrize(
    "phrase",
    [
        "请你现在创建一份改版副本用于核对，原文件依旧只读。",
        "我授权您立即生成改版的工程副本，清单的版式稍后再定。",
        "正式生产须单独确认。我允许你直接生成一份送审的修改副本。",
        "我同意现在制作一份待复核的工程副本，送厂打样要另行批准。",
        "请生成待审的改版工程副本，投产仍需另外批准。",
        "清单的格式稍后再定。现在准许生成待评审的副本供检查。",
        "我现在授权你创建独立的新副本，投产需要等待后续批准。",
    ],
)
def test_review_can_describe_the_copy_to_create_now(phrase):
    text = REQUESTS["reuse"] + phrase
    result = write_permission(text, operation="reuse")
    # 请 asks the workbench to prepare a draft, it doesn't assert sign-off.
    assert result["allowed"], result
    assert result["status"] == ("implicit" if phrase.startswith("请") else "declared")


@pytest.mark.parametrize(
    "phrase",
    [
        "我同意在新副本上换 J3。",
        "只批准在副本里换连接器。",
        "许可在工程副本中换接口。",
    ],
)
def test_exchange_with_an_object_does_not_name_a_new_design(phrase):
    for op, intro in REQUESTS.items():
        result = write_permission(intro + phrase, preliminary=op != "reuse", operation=op)
        assert result["allowed"] == (op == "replace"), result


@pytest.mark.parametrize(
    "stop",
    [
        "评审通过后才准保存和打样。",
        "量产和生成工程副本要等后续审批。",
        "量产审批通过后才允许在副本上改动。",
        "副本写入和采购单要等主管另外签字。",
        "复核通过后才允许生成送厂打样的副本。",
        "采购合同通过审批后才准许换型。",
        "必须等下单后才能改板。",
        "提交采购单之后才能修改副本。",
        "审批要等负责人签字。",
        "原件及独立副本均须保持只读。",
        "工程副本和清单的格式都需等我确认。",
        "请生成副本，待评审。",
        "待评审的改版副本通过后才同意写入。",
        "允许生成待审核的报告，改板仍需等书面签字。",
        "待审后生成副本。",
        "我授权你现在生成一份待复核的工程副本，但写入许可已被撤销。",
    ],
)
def test_distinct_destination_never_swallows_a_board_prerequisite(stop):
    check(COPY + stop, allow=False)
    assert scope(LIMIT + COPY + stop)["preview_only"]


@pytest.mark.parametrize(
    "prior,answer",
    [
        (AGREEMENT, ALL),
        ("换型必须由设计和质检2组会签，", "两组已经全部会签完毕。"),
        ("本次换型需电气、工艺、测试三个部门会签。", "三个部门都已完成会签。"),
        ("改版须结构与工业设计双方签字，", "双方现已签字。"),
        ("这次更换需研发和工艺两方会签，", "两方都已签齐。"),
        ("本轮修改需要方案与工艺两个部门会签，", "两个部门目前均已签完。"),
    ],
)
def test_complete_all_named_parties_and_confirm_this_copy(prior, answer):
    text = LIMIT + prior + answer + CHANGE
    policy = write_permission(text, operation="replace", preliminary=True)
    assert policy["allowed"], policy
    [evidence] = [item for item in policy["context"] if item["scope"] == "signoff"]
    assert evidence["text"] == (prior + answer)[:-1]
    assert len(evidence["actors"]) in (2, 3)
    decision = scope(text)
    assert not decision["preview_only"] and not decision["clarifications"]
    assert current_copy_request(text)


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "电气签完了。",
        "只有一组已签齐。",
        "三组都已签完。",
        "二人已经签字。",
        "两组都没签全。",
        "尚不确认是否已经签齐。",
        "双方都签了采购合同。",
        "二组均已签完报价。",
        "二组均已签完吗？",
        "据说两组都会签完。",
        "两组将于明天签完。",
        "等二组均已签完后再说。",
        "二组均已签完，还差主管的许可。",
        "二组均已签完。但电气撤回了授权。",
        "二组均已签完，写入许可已经失效。",
        "材料清单需要两组会签，二组均已签完。",
    ],
)
def test_a_mismatch_or_new_hold_does_not_complete_prior_joint_gate(answer):
    text = LIMIT + AGREEMENT + answer + CHANGE
    assert not write_permission(text, operation="replace", preliminary=True)["allowed"]
    assert scope(text)["preview_only"]


def test_pending_group_cannot_be_removed_by_single_actor_amendment():
    old = LIMIT + AGREEMENT + "工艺已经签完。" + CHANGE
    pending = scope(old)
    events = approval_record(old, pending)["events"]
    assert any(e.get("actors") == ["电气", "工艺"] for e in events)
    for finish in (CHANGE, "电气已签字。" + CHANGE, "工艺已签字。" + CHANGE):
        new = LIMIT + finish
        with pytest.raises(ValueError, match="许可|审批"):
            amendment(
                "authority",
                "old",
                (old, pending),
                (new, scope(new)),
                locked=[],
                protected=[],
            )
    new = LIMIT + AGREEMENT + ALL + CHANGE
    updated = amendment(
        "authority", "old", (old, pending), (new, scope(new)), locked=[], protected=[]
    )
    assert updated["after"]["approval"]["state"] == "request"
