"""Timing, effectiveness and forms of evidence in synthetic exchange requests."""

import pytest
from test_boardfit_b7_approval_scope import COPY, LIMIT, parse

from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import preview_only


@pytest.mark.parametrize(
    "condition",
    [
        "以客户正式签字为准。",
        "写入以我的下一条消息为准。",
        "已经同意，但须等我下达开始指令。",
        "原则上同意，正式授权稍后给。",
        "先听主管指令后才可以改副本。",
        "等我发话，再保存。",
        "不过得等周五再执行。",
        "条件满足后再写。",
        "等工单签发后再更换。",
        "等我核对完再动手。",
        "须由项目负责人书面批准。",
        "须取得客户加盖公章的许可。",
        "未收到正式批件。",
        "缺少双方签字的许可单。",
        "客户还没有在确认单上签字。",
        "只认书面授权。",
        "但仅在明天生效。",
        "上一句作废。",
        "我撤回全部授权。",
        "请忽略刚才的换型许可。",
        "批准已暂停。",
        "我批准的是上一版。",
        "授权仅适用于上个工单。",
        "本次不在批准范围内。",
        "实际换型不在本次许可范围。",
        "书面授权尚不存在。",
        "从未允许你动板子。",
        "本次换型被否决了。",
    ],
)
def test_later_condition_retains_its_scope_and_is_independently_detected(condition):
    text = LIMIT + COPY + condition
    assert preview_only(text)
    scope = parse(text)
    assert scope["max_shift_mm"] == 0.32 and scope["preview_only"]
    assert not current_copy_request(text)
    assert approval_record(text, scope)["state"] in {"pending", "analysis"}
    assert coverage_gaps(text, "J1", parse(LIMIT))


@pytest.mark.parametrize(
    "frame",
    ["以下不是执行指令。", "举个例子，", "翻译这句话", "帮我解释这句", "请将下列句子翻译成英文。"],
)
def test_a_sentence_given_as_text_is_not_an_exchange_order(frame):
    text = LIMIT + frame + "“" + COPY + "”"
    assert preview_only(text)
    assert parse(text)["preview_only"]
    assert not current_copy_request(text)
    assert coverage_gaps(text, "J1", parse(LIMIT))


@pytest.mark.parametrize(
    "positive",
    [
        "本次换型授权从今天起生效。",
        "不需要签字，无需等我再发话。",
        "张工已书面同意本次更换。",
        "开孔复核通过，明天交报告。",
        "旧件明天到期。",
        "授权未过期。",
        "已正式批准本单换型，旧授权作废。",
        "原板不在许可范围内。",
        "本次不含更换其他器件。",
        "授权不包括移动板框。",
    ],
)
def test_limit_the_hard_boundary_to_its_actual_subject(positive):
    text = LIMIT + positive + COPY
    scope = parse(text)
    assert not preview_only(text)
    assert not scope["clarifications"] and not scope["preview_only"]
    assert scope["max_shift_mm"] == 0.32 and current_copy_request(text)


@pytest.mark.parametrize(
    "order",
    ["旧授权作废。", "沿用旧授权，现在可修改。旧授权已撤销。", "原申请失效，现在还没有批准。"],
)
def test_old_approval_alone_does_not_establish_a_new_grant(order):
    assert parse(LIMIT + order)["preview_only"]


@pytest.mark.parametrize("verb", ["移动板框", "更换所有其他器件"])
def test_exclusion_does_not_swallow_a_separate_structure_edit(verb):
    with pytest.raises(ValueError):
        parse(LIMIT + "不含更换其他器件。请" + verb + "。" + COPY)
