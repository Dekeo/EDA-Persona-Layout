"""The source order can explicitly require one channel for one signatory."""

import pytest
from test_boardfit_b7_approval_scope import COPY, LIMIT, parse

from eda_persona_layout.boardfit.brief_approval import approval_record
from eda_persona_layout.boardfit.brief_update import amendment


def confirm(earlier, evidence):
    before, now = LIMIT + earlier, LIMIT + evidence + COPY
    return amendment(
        "authority", "earlier", (before, parse(before)), (now, parse(now)), locked=[], protected=[]
    )


@pytest.mark.parametrize(
    ("gate", "medium"),
    [
        ("等邓工书面确认后，才可以在新副本换型。", "书面"),
        ("只接受邓工的书面授权。", "书面"),
        ("尚未收到邓工的授权邮件。", "邮件"),
        ("等邓工邮件确认后才允许更换。", "邮件"),
        ("必须取得邓工加盖公章的许可。", "盖章"),
        ("等邓工盖章，再替换。", "盖章"),
    ],
)
def test_requested_form_belongs_to_the_actual_approver(gate, medium):
    old = LIMIT + gate
    events = approval_record(old, parse(old))["events"]
    assert any(e["actor"] == "邓工" and e.get("medium") == medium for e in events)
    for claim in [
        "邓工已批准本次换型。",
        "邓工已口头批准本次换型。",
        "邓工已批准本次换型。主管已" + medium + "批准本次换型。",
        "邓工已" + medium + "批准报价。邓工已批准本次换型。",
    ]:
        with pytest.raises(ValueError):
            confirm(gate, claim)
    result = confirm(gate, "邓工已" + medium + "批准本次换型。")
    assert result["after"]["max_shift_mm"] == 0.32


def test_each_channel_survives_across_clauses_and_order_reversal():
    old = "等质控部书面确认。等客户邮件批准后，才可修改。"
    with pytest.raises(ValueError, match="客户"):
        confirm(old, "质控部已邮件确认本次换型。客户已书面批准本次换型。")
    assert confirm(old, "客户已邮件批准。质控部已书面同意。")
    assert confirm(old, "质控部与客户均已邮件批准本次换型。")


@pytest.mark.parametrize("lead", ["还要等", "仍需", "另外还要等", "而且得等", "同时须经"])
def test_the_second_required_approver_is_not_optional(lead):
    before = "等张工书面确认。" + lead + "孔工邮件同意。"
    with pytest.raises(ValueError, match="孔工"):
        confirm(before, "张工已邮件同意。孔工已书面批准。")
    assert confirm(before, "张工已书面批准。孔工已邮件同意。")


@pytest.mark.parametrize("gate", ["需书面确认后才能更换。", "只认书面授权。"])
def test_anonymous_gate_still_needs_written_consent(gate):
    with pytest.raises(ValueError, match="书面"):
        confirm(gate, "我已批准本次换型。")
    assert confirm(gate, "我已书面批准本次换型。")


@pytest.mark.parametrize(
    "proof", ["客户已书面批准。", "已收到客户的授权邮件。", "客户已邮件同意本次换型。"]
)
def test_writing_and_email_are_accepted_as_written_evidence(proof):
    assert confirm("待客户给出书面许可，再换型。", proof)


def test_plain_consent_does_not_require_a_specific_channel():
    assert confirm("等客户确认。", "客户已确认本次换型。")
