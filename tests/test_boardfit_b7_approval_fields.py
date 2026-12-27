"""Pending and declined decisions pasted from forms remain visible across a request."""

import pytest

from eda_persona_layout.boardfit.brief_approval import approval_record
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import preview_only
from eda_persona_layout.boardfit.replacement import _scope_from_inputs

FACTS = {
    "refs": ["J1"],
    "groups": {"接口": ["J1"]},
    "nets": ["VBUS", "CC1", "CC2"],
    "direct": ["CC1", "CC2", "VBUS"],
    "fixed_nets": [],
    "file_locks": [],
    "panel_locks": [],
}
PREFIX = "J1 沿板边最多可挪 0.320 mm。"
COPY = "请在新副本换型。"


def scope(text):
    return _scope_from_inputs(FACTS, "J1", text, (), (), anchored=True)


@pytest.mark.parametrize(
    "field",
    [
        "审批状态：待审",
        "变更审核结果 = 待定",
        "写入授权｜退回修改",
        "副本换型审批（否决）",
        "客户最终意见　暂缓",
        "放行结论\n不予批准",
        "工程变更单状态 / 未通过",
        "客户批复：未签字",
        "签核：待补签",
        "批准栏：空白",
        "批准栏暂时空白",
        "审批结论是拒绝",
        "改板许可＝已作废",
        "审批状态：审批中",
        "审批状态：挂起",
        "审批状态：未生效",
        "审批状态：不予受理",
        "签批还在流程中",
        "本次变更暂不生效",
        "变更单已撤单",
        "目前尚在审批过程中",
        "改板的提议被否决了",
        "客户给的回复是不同意",
        "客户明确反对换型",
        "主管否决了这次更换",
        "副本修改审批单退回补充资料",
    ],
)
@pytest.mark.parametrize("tail", [True, False])
def test_decision_dominates_imperative_in_either_order(field, tail):
    text = PREFIX + (COPY + field if tail else field + "。\n" + COPY)
    s = scope(text)
    assert s["preview_only"] and preview_only(text)
    assert s["max_shift_mm"] == 0.32
    record = approval_record(text, s)
    assert record["state"] in ("analysis", "pending")
    events = [e for e in record["events"] if e["timing"] in ("pending", "denied")]
    assert events and any(e["text"] in field for e in events)
    assert all(e["text"] == text[e["start"] : e["end"]] for e in events)
    assert coverage_gaps(text, "J1", scope(PREFIX + COPY) if tail else scope(PREFIX))


@pytest.mark.parametrize(
    "clause",
    [
        "审批状态：已通过。",
        "变更审核结果 = 批准。",
        "客户最终意见  同意。",
        "改板许可｜已批准。",
        "对原件不予批准。",
        "原件审批未通过。",
        "上一版申请被驳回。本次修改已获批。",
        "旧的审批单已作废，新的申请已获批。",
        "其他项目审批状态待定，本项目已批准在新副本换型。",
        "上一次审批未通过，本次批准在新副本写入。",
        "已批准改板，测试结果待定。",
    ],
)
def test_current_copy_authorized_and_independent_of_other_decisions(clause):
    text = PREFIX + clause + COPY
    s = scope(text)
    assert approval_record(text, s)["state"] == "request"
    assert not preview_only(text)
    assert s["max_shift_mm"] == 0.32


@pytest.mark.parametrize(
    "clause",
    [
        "原件和副本审批均未通过。",
        "原件审批未通过，副本也未通过。",
        "上一版申请被驳回，本次沿用旧版申请。",
        "旧的审批单已作废，新的申请还在审批中。",
        "上一版申请被驳回。本次修改已获批，但授权状态为已冻结。",
        "本次审批未通过。上一次审批已通过。",
        "原件审批未通过。审批状态仍为待定。",
    ],
)
def test_narrow_original_or_old_status_cannot_swallow_a_current_veto(clause):
    text = PREFIX + clause + COPY
    assert preview_only(text)
    assert scope(text)["preview_only"]


@pytest.mark.parametrize("limit", ["至多", "最多", "不超过"])
def test_move_verb_with_a_ceiling_still_refers_to_the_port(limit):
    text = f"J1 沿板边可移{limit} 0.320 mm。{COPY}"
    s = scope(text)
    assert s["max_shift_mm"] == 0.32
    assert approval_record(text, s)["state"] == "request"


@pytest.mark.parametrize("phrase", ["沿板边移开孔", "沿板边移螺柱", "板边可移至多 0.32 mm"])
def test_abbreviated_move_does_not_permit_structural_changes(phrase):
    with pytest.raises(ValueError):
        scope(f"J1换型，{phrase}。{COPY}")
