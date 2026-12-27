"""A future physical check is independent of present permission to write."""

import pytest
from test_boardfit_b7_approval_scope import COPY, LIMIT, parse

from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.brief_update import amendment
from eda_persona_layout.boardfit.port_brief import preview_only


@pytest.mark.parametrize(
    "phrase",
    [
        "样机试装合格后，才可以换型。",
        "等来料检验通过再更换。",
        "前提是测试通过。",
        "仅在焊盘尺寸复测无误后才可另存。",
        "试装结果还没出来。",
        "要等实测报告归档。",
        "待资料齐全。",
        "通过验收以前，请保留原状。",
        "要先拿到合格证。",
        "只有首件检验合格，才能改板。",
        "必须先完成试装。",
        "检验未通过。",
        "电气验证还没做完。",
        "但要等样件到货。",
        "但要等老壳试装结束。",
        "须等供应商交付样件。",
        "需等试装和验收均通过。",
        "量测报告补齐后再说。",
        "待首件验收、实物试装通过后再联系。",
        "尚未实测。",
        "如果试装合格的话。",
        "待样机试装，确认无误后再操作。",
    ],
)
def test_early_consent_does_not_satisfy_a_physical_requirement(phrase):
    text = LIMIT + COPY + phrase
    assert preview_only(text) and not current_copy_request(text)
    scope = parse(text)
    assert scope["preview_only"] and scope["max_shift_mm"] == 0.32
    info = approval_record(text, scope)
    assert info["state"] in ("pending", "analysis")
    assert coverage_gaps(text, "J1", parse(LIMIT))
    assert info["prerequisites"]
    for item in info["prerequisites"]:
        assert text[item["start"] : item["end"]] == item["text"]


@pytest.mark.parametrize(
    "statement",
    [
        "样机试装已经合格。",
        "已完成来料检验。",
        "试装已通过。",
        "实物已到货。",
        "无需试装通过后再换型。",
        "不用等样件到货。",
        "不必等待实测报告。",
        "已验收。",
        "旧件的资料已齐全。",
        "换好后再进行电气验证。",
        "试装和检验放在交付后。",
        "准备好后我已同意本次换型。",
        "后续试装结果请记录。",
    ],
)
def test_completed_waived_or_followup_check_does_not_mask_a_live_order(statement):
    text = LIMIT + statement + COPY
    scope = parse(text)
    assert current_copy_request(text) and not preview_only(text)
    assert not scope["preview_only"] and not scope["clarifications"]
    assert not approval_record(text, scope).get("prerequisites")


def revise(old, evidence):
    updated = LIMIT + evidence + "现已批准，" + COPY
    return amendment(
        "authority", "prior", (old, parse(old)), (updated, parse(updated)), locked=[], protected=[]
    )


@pytest.mark.parametrize(
    "insufficient",
    [
        "",
        "已批准换型。",
        "试装通过。",
        "样机试装已完成。",
        "另一个样机试装已合格。",
        "来料检验已合格。",
        "请记录“样机试装已合格”。",
        "样机试装已合格的说法不属实。",
        "无法确认样机试装已经合格。",
        "样机试装是否已经合格？",
        "假定样机试装已合格。",
    ],
)
def test_original_condition_must_be_addressed_in_its_own_right(insufficient):
    with pytest.raises(ValueError):
        revise(LIMIT + "样机试装合格后，才可更换。", insufficient)


@pytest.mark.parametrize(
    "evidence", ["样机试装已经合格。", "样机已试装合格。", "样机试装现已合格。"]
)
def test_explicit_evidence_preserves_the_original_subject_and_limit(evidence):
    original = LIMIT + "🧰 样 机 试装合格后，才可更换。"
    result = revise(original, evidence)
    required = result["before"]["approval"]["prerequisites"]
    assert required[0]["requirement"] == "样机试装合格"
    assert result["after"]["max_shift_mm"] == 0.32
    assert result["after"]["approval"]["state"] == "request"


def test_two_conditions_and_a_separate_signatory_remain_independent():
    old = LIMIT + "需先完成实物试装。来料检验合格后，须客户书面同意。"
    done = "已完成实物试装。来料检验已合格。"
    sign = "客户已书面批准在副本换型。"
    for missing in (done, sign, "已完成实物试装。" + sign, "来料检验已合格。" + sign):
        with pytest.raises(ValueError):
            revise(old, missing)
    assert revise(old, done + sign)["after"]["approval"]["state"] == "request"
