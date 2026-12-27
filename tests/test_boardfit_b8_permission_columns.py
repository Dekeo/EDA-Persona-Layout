"""Bind decision cells to header columns in a pasted review sheet."""

import pytest
from test_boardfit_b8_auth import LIMIT, REQUEST, scope
from test_boardfit_b8_permission_context import check

from eda_persona_layout.boardfit.brief_approval import current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.brief_update import amendment
from eda_persona_layout.boardfit.port_brief import write_permission

ORDER = "我批准在独立工程副本里写入。"


def sheet(style, pos, answers, label="允许写入副本"):
    def line(fields, value):
        fields.insert(pos, value)
        if style == "tabs":
            return "\t".join(fields)
        row = " | ".join(fields)
        return f"| {row} |" if style == "border" else row

    rows = [line(["经办人", "采购许可"], label)]
    if style != "tabs":
        rows.append(line([":---", "---:"], ":---:"))
    for person, answer in zip(("李工", "张工"), answers, strict=False):
        rows.append(line([person, "同意" if answer != "是" else "否"], answer))
    return "\r\n".join(rows)


@pytest.mark.parametrize("style", ["tabs", "border", "pipes"])
@pytest.mark.parametrize("pos", range(3))
@pytest.mark.parametrize("answer", ["否", "未签", "0", "暂缓", "", "待定", "禁止"])
def test_rejection_or_missing_vote_in_the_correct_column_wins(style, pos, answer):
    table = sheet(style, pos, ["是", answer])
    phrase = ORDER + "\n" + table
    check(phrase, allow=False)
    assert not current_copy_request(phrase)
    policy = write_permission(phrase, operation="reuse")
    assert any(
        e["timing"] != "stated" and "允许写入副本" in e["text"] and answer in e["text"]
        for e in policy["events"]
    )
    result = scope(LIMIT + phrase)
    assert result["preview_only"] and result["max_shift_mm"] == 0.32


@pytest.mark.parametrize("style", ["tabs", "border", "pipes"])
@pytest.mark.parametrize("pos", range(3))
@pytest.mark.parametrize("label", ["是否批准写入", "生成工程副本", "副本保存许可", "允许写入副本"])
def test_column_positions_do_not_transfer_an_unrelated_denial(style, pos, label):
    phrase = sheet(style, pos, ["是"], label) + "\n" + ORDER
    check(phrase, allow=True)
    result = scope(LIMIT + phrase)
    assert not result["preview_only"] and not result["clarifications"]


@pytest.mark.parametrize(
    "table",
    [
        "| 申请人 | 是否批准生成副本 |\n|---|---|\n|许工|否|",
        "是否写入副本\t审批人\n未填\t陈工",
        "审批人\t工程写入\t保存报告\n梁工\t禁止\t同意",
        "|工程写入|采购许可|\n|批准|未签|\n|拒绝|批准|",
        "|经办人|写入许可|采购|\n|许工|过会后再说|否|",
        "|经办人|写入许可|采购|\n|许工|是|",
        "|经办人|工程写入|采购|\n|--|--|--|",
        "|经办人|工程写入|采购|\n|许工||是|",
        "是否允许写入\t否",
        "工程写入\t暂且\t不允许",
    ],
)
def test_unknown_or_ragged_decisions_never_borrow_the_other_cell(table):
    check(ORDER + "\n" + table, allow=False)


@pytest.mark.parametrize("style", ["tabs", "border", "pipes"])
def test_independent_gap_review_detects_omitted_decision_column(style):
    phrase = LIMIT + "\n" + sheet(style, 1, ["否"])
    assert coverage_gaps(phrase, "J1", scope(LIMIT))


@pytest.mark.parametrize(
    "instruction",
    [
        "请不要\t写入任何工程文件。",
        "没有允许你\t写入工程副本。",
        "禁止把改动\t保存到任何文件。",
    ],
)
def test_a_tab_inside_continuous_prose_cannot_break_a_prohibition(instruction):
    check(instruction, allow=False)


@pytest.mark.parametrize("separator", ["\t", "|"])
@pytest.mark.parametrize("place", range(4))
@pytest.mark.parametrize("status", ["否", "待签", "暂缓", "", "是"])
def test_name_and_verdict_columns_in_any_order(separator, place, status):
    def row(a, b, c, d):
        fields = [a, b, c]
        fields.insert(place, d)
        return separator.join(fields)

    allow = status == "是"
    table = "\n".join(
        [
            row("操作", "审核人", "采购", "审批结果"),
            row("原件写入", "刘工", "是", "否"),
            row("写入副本", "许工", "否" if allow else "是", status),
            row("保存报告", "许工", "是", "否"),
        ]
    )
    phrase = ORDER + "\n" + table
    check(phrase, allow=allow)
    result = scope(LIMIT + phrase)
    assert result["preview_only"] != allow
    if allow:
        assert not result["clarifications"]
    else:
        assert coverage_gaps(LIMIT + "\n" + table, "J1", scope(LIMIT))


@pytest.mark.parametrize("heading", ["结论", "审批意见", "是否同意", "状态", "决定"])
def test_a_vertical_list_of_operations_with_a_separate_decision(heading):
    table = f"| 事项 | 经办人 | {heading} |\n|---|---|---|\n| 写入副本 | 许工 | 否 |"
    check(table + "\n" + ORDER, allow=False)


def test_evidence_retains_the_relevant_column_without_inventing_a_signer():
    table = "决定\t审核人\t操作\n否\t王工\t生成工程副本"
    reading = write_permission(table, operation="reuse")
    assert not reading["allowed"]
    entry = next(e for e in reading["events"] if e["timing"] == "denied")
    assert "否" in entry["text"] and "生成工程副本" in entry["text"]
    assert entry["actor"] is None
    action = entry["action"]
    assert table[action["start"] : action["end"]] == action["text"] == "生成"


@pytest.mark.parametrize(
    "table",
    [
        "操作\t采购\t审批结果\n写入副本\t否\t是",
        "事项|采购许可|审批意见\n生成工程副本|禁止|同意",
        "|经办人|是否允许写入原件|是否批准写入副本|\n|宋工|否|是|",
    ],
)
def test_source_and_purchase_fields_do_not_revoke_the_actual_copy_decision(table):
    phrase = ORDER + "\n" + table
    check(phrase, allow=True)
    result = scope(LIMIT + phrase)
    assert not result["preview_only"] and not result["clarifications"]
    check(phrase + "。工程写入：否。", allow=False)


@pytest.mark.parametrize("order", ["否", "待批", "是", ""])
def test_vote_links_both_exact_cells_not_the_approval_in_the_next_column(order):
    text = "🧾 工单。\n操作\t审批人\t采购审批\t审批结果\n生成副本\t林工\t批准\t" + order
    record = write_permission(text, operation="reuse")
    assert record["allowed"] == (order == "是")
    item = next(e for e in record["events"] if e.get("field"))
    assert item["field"]["text"] == "生成副本"
    for key in ("field", "answer"):
        part = item[key]
        if part:
            assert text[part["start"] : part["end"]] == part["text"]
    if order:
        assert item["answer"]["text"] == order
    else:
        assert item["answer"] is None
    if not record["allowed"]:
        assert "林工" not in record["reason"] and "生成副本" in record["reason"]
        assert len([e for e in record["events"] if e["timing"] != "stated"]) == 1


def _amend(old, replacement):
    updated = LIMIT + replacement + REQUEST
    return amendment(
        "authority",
        "original",
        (old, scope(old)),
        (updated, scope(updated)),
        locked=(),
        protected=(),
    )


@pytest.mark.parametrize(
    "table",
    [
        "操作\t审批人\t审批结果\n写入副本\t陈工\t待签",
        "审批结果\t操作\t审批人\n待签\t写入副本\t陈工",
        "审批方\t生成工程副本\n陈工\t待批",
        "| 批准人 | 事项 | 结果 |\n| --- | --- | --- |\n| 陈工 | 生成副本 | 待审批 |",
    ],
)
def test_named_authority_survives_amendment_and_column_order(table):
    original = LIMIT + "\n" + table
    with pytest.raises(ValueError, match="陈工"):
        _amend(original, "")
    with pytest.raises(ValueError, match="陈工"):
        _amend(original, "主管已明确批准在副本中更换 J1。")
    accepted = _amend(original, "陈工已明确批准在副本中更换 J1。")
    (event,) = accepted["before"]["approval"]["events"]
    assert event["actor"] == "陈工"
    (source,) = event["signers"]
    assert original[source["start"] : source["end"]] == source["text"] == "陈工"
    assert accepted["after"]["approval"]["state"] == "request"


def test_each_required_signer_and_their_actual_result_must_be_present():
    original = LIMIT + "\n审批人|写入副本\n陈工|待签\n主管|待签"
    with pytest.raises(ValueError, match="主管"):
        _amend(original, "陈工已明确批准在副本中换型。")
    with pytest.raises(ValueError, match="陈工"):
        _amend(original, "审批人|写入副本\n主管|是\n张工|是。")
    accepted = _amend(original, "审批人|写入副本\n主管|是\n陈工|是。")
    assert accepted["after"]["approval"]["state"] == "request"


def test_merely_handling_an_order_is_not_a_signature():
    original = LIMIT + "\n操作\t经办人\t审批结果\n写入副本\t主管\t待签"
    result = _amend(original, "")
    assert all(e["actor"] is None for e in result["before"]["approval"]["events"])
