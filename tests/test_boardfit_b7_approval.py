"""An instruction can restrict a comparison. It cannot approve a write by itself."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.brief_approval import approval_record
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import preview_only
from eda_persona_layout.boardfit.replacement import _scope_from_inputs

FACTS = {
    "refs": ["J1", "S1"],
    "groups": {"接口": ["J1"], "按键": ["S1"]},
    "nets": ["VBUS", "CC1", "CC2", "RAMP"],
    "direct": ["CC1", "CC2", "VBUS"],
    "fixed_nets": [],
    "file_locks": [],
    "panel_locks": [],
}
PREFIX = "J1 沿板边最多可挪 0.320 mm。"
PERMIT = "已确认，现在允许在新副本中换型。"


@pytest.mark.parametrize(
    "limit",
    [
        "禁止重布所有网络，只有 C3 允许移动",
        "只有电容 C3 允许挪动。",
        "只准移动 C3，过孔孔径不能改。",
        "允许调整 C3。GND 线宽不得改动。",
        "GND 过孔外径不能改，C3 可以动。",
    ],
)
def test_protected_geometry_does_not_defer_a_separate_allowed_edit(limit):
    assert not preview_only(limit)
    for veto in ["副本和线宽都不能改", "不能改板", "只有客户允许移动后才能修改", "要等工程师批准"]:
        assert preview_only(limit + "。" + veto)


def parse(text):
    result = _scope_from_inputs(FACTS, "J1", text, (), (), anchored=True)
    for item in result["basis"]:
        assert text[item["start"] : item["end"]] == item["text"]
    return result


@pytest.mark.parametrize(
    "separator", ["", "，", "。", "！", "：", "；", "——", "\n", "，按原要求，"]
)
@pytest.mark.parametrize(
    "gate", ["确认后", "获批后", "审批完成后", "我签字以后", "得到客户许可之后"]
)
def test_condition_does_not_need_an_adjacent_verb(gate, separator):
    text = PREFIX + gate + separator + "可在新副本中换型。"
    result = parse(text)
    assert result["preview_only"]
    assert result["max_shift_mm"] == 0.32
    assert any(
        item["effect"] == "analysis_only" and item["when"] == "after_confirmation"
        for item in result["basis"]
    )


@pytest.mark.parametrize(
    "phrase",
    [
        "方案还没批下来，现在无权改板。",
        "目前没有写入授权。请列出备选项。",
        "我没有给出书面授权。",
        "还没有得到负责人的许可。",
        "这次改板申请还在审批中。",
        "我未批准写入。可以看一下能否换型。",
        "仅批准了可行性评估。工程副本还未获批。",
        "我批准的是评估。",
        "只同意审核图纸。",
        "图纸已确认。未批准写入。",
        "如果我同意了，你才可以在副本里换型。",
        "需先通过我的审批，才允许生成改版文件。",
        "确认完成后再说。",
        "必须由客户签字。之后可以生成副本。",
        "目前并没有授权修改副本。",
        "还缺客户签字。",
        "请等待我的书面许可。",
        "只有收到我的答复，才可以保存。",
        "写入还需另行确认。",
        "待工程师审批后放行。",
        "未获许可之前，只看兼容性。",
        "在我点头以前，先给我看方案。",
        "只确认参数，未授权换型。",
        "先出报告，生成副本还要等我确认。",
        "没人批准写入。",
        "未取得更换 J1 的权限。",
        "本次授权不含写入。",
        "不具备写入权限。",
        "评估通过不代表批准写入。",
        "授权已撤销。",
        "撤回之前的改版许可。",
        "确认无误后，方可生成副本。",
        "获准后只能在副本里换型。",
        "写入还得由我确认。",
        "本次只同意生成分析报告。",
        "我没说可以写入。",
        "没有获得过我的同意。",
        "没有写副本的授权。",
        "没有给你这个权限。",
        "写入的批准暂时还没有。",
        "我否决了这次写入申请。",
        "暂无修改工程的权限。",
        "已通过的是分析结果，未通过的是写入申请。",
        "仅同意在新副本中做评估。",
        "本人下次说可以，再修改。",
        "客户确认（书面）后，方可改副本。",
        "需另行获得项目经理的许可。",
    ],
)
def test_current_veto_survives_a_general_permit(phrase):
    result = parse(PREFIX + phrase + "方案已批准。")
    assert result["preview_only"]
    assert result["max_shift_mm"] == 0.32


@pytest.mark.parametrize(
    "condition",
    [
        "确认后，可在新副本换型。",
        "客户签字后。新副本允许替换。",
        "方案还没批下来，现在无权改板。",
        "目前没有写入授权。",
        "等客户书面批复。",
        "若我同意，才能在副本改。",
        "只批准了评估。",
        "审批还在进行中。",
        "尚无修改许可。",
        "我撤回之前的批准。",
        "本次许可不包括改板。",
        "确认无误后，才可以写入。",
        "图纸已批准。",
    ],
)
def test_coverage_reads_literal_even_if_first_pass_lost_the_guard(condition):
    # Simulate a parser that returned the same limited but writable scope for both texts.
    omitted = deepcopy(parse(PREFIX))
    assert not omitted["preview_only"]
    gaps = coverage_gaps(PREFIX + condition, "J1", omitted)
    assert any(item["kind"] in ("wait", "write", "report") for item in gaps)


@pytest.mark.parametrize(
    "directive",
    [
        PERMIT,
        "已经确认，允许在新副本换型。",
        "我已批准在新副本中进行换型，原板不改。",
        "我已收到客户书面许可，现在可在新副本换型。",
        "审批已经通过。请在新副本换型。",
        "目前已获批，允许在副本里换型。",
        "不需要再等我确认。请在副本里换型。",
        "无需额外批准，允许在副本换型。",
        "原件保持只读，已确认原壳开孔，请在副本换型。",
        "图纸确认无误。现在可以在新副本换料。",
        "原板不允许写入，新副本明确允许换型。",
        "用户已确认，批准在新副本中换型。",
        "已同意本次改板，请另存副本。",
        "在副本中执行本次换型，审批已完成。",
        "客户同意了。现在可在新副本换型。",
        "原版没有任何修改权限，本次批准在新副本中换型。",
        "既有工程无权修改，可在新副本中换型。",
        "未授权修改原件，现允许在副本换型。",
        "只读原件，允许在副本修改。",
        "图纸已批准，现在请在新副本中换型。",
        "客户批准了图纸，另授权在副本换料。",
        "无需另行授权，已确认可以在新副本中执行。",
        "没有改动原版的授权，现允许在副本中换型。",
        "我先看看原位能不能换，已确认允许在副本中换型。",
    ],
)
def test_current_grant_and_original_only_protection(directive):
    scope = parse(PREFIX + directive)
    assert not (scope["preview_only"] or scope["clarifications"] or scope["user_locked"])
    assert scope["max_shift_mm"] == 0.32
    assert "RAMP" in scope["protected"]


@pytest.mark.parametrize(
    "limitation",
    ["仅出具评估报告", "禁止修改工程副本", "换型仅供讨论", "本次只做分析"],
)
def test_approval_does_not_cancel_independent_limits(limitation):
    assert parse(PREFIX + limitation + "。" + PERMIT)["preview_only"]
    assert parse(PREFIX + PERMIT + limitation)["preview_only"]


def test_locked_part_and_net_survive_literal_grant():
    scope = parse(PREFIX + "J1 必须原位替换。禁止改动 VBUS。" + PERMIT)
    assert scope["max_shift_mm"] == 0 and "VBUS" in scope["protected"]
    assert parse(PREFIX + "禁止更换 J1。" + PERMIT)["user_locked"]


@pytest.mark.parametrize("limit", ["仅允许原地更换", "不允许对J1进行任何移动"])
def test_mandatory_mechanical_restriction_is_not_a_required_approval(limit):
    scope = parse("J1 换型，开孔必须保持原样且" + limit)
    assert not scope["preview_only"] and scope["max_shift_mm"] == 0


@pytest.mark.parametrize(
    "statement",
    [
        "图纸已批准。",
        "客户批准了图纸。",
        "评估已通过。",
        "已经确认参数。",
        "我已批准可行性分析。",
        "客户批复了报价。",
    ],
)
def test_approved_document_is_not_a_write_directive(statement):
    text = PREFIX + statement
    scope = parse(text)
    assert scope["preview_only"]
    reading = approval_record(text, scope)
    assert reading["state"] == "analysis"
    assert any(event["object"] != "本次操作" for event in reading["events"])
    assert not parse(text + "现在请在新副本换型。")["preview_only"]


def test_explicit_exclusion_of_other_actions_survives_a_copy_request():
    assert parse(PREFIX + "只批准了图纸。" + PERMIT)["preview_only"]
    assert parse(PREFIX + "不具备写入权限。" + PERMIT)["preview_only"]
    assert parse(PREFIX + "原件与副本均无权修改。" + PERMIT)["preview_only"]


def test_conditional_approval_and_governed_copy_action_have_distinct_offsets():
    text = "🔧 " + PREFIX + "客户确认无误后，方可在新副本中换型。"
    record = approval_record(text, parse(text))
    assert record["state"] == "pending"
    assert all(r["timing"] != "stated" for r in record["events"])
    event = next(e for e in record["events"] if e["actor"] == "客户")
    assert event["destination"] == "copy"
    assert event["action"]["text"] == "换型"
    for span in (event, event["action"]):
        assert span["text"] == text[span["start"] : span["end"]]


def test_future_copy_clause_is_not_shown_as_a_current_grant():
    text = PREFIX + "甲方确认后，现在才允许在副本换型。"
    record = approval_record(text, parse(text))
    assert record["state"] == "pending"
    assert {r["timing"] for r in record["events"]} == {"pending"}


@pytest.mark.parametrize(
    "question",
    ["是否可以在新副本中换型？", "已批准换型了吗？", "允许在副本中换料吗？", "能不能写入副本？"],
)
def test_question_about_permission_is_not_a_grant(question):
    scope = parse(PREFIX + question)
    assert scope["preview_only"]
    assert coverage_gaps(PREFIX + question, "J1", parse(PREFIX))
    allowed = parse(PREFIX + question + PERMIT)
    assert not allowed["preview_only"] and not allowed["clarifications"]
    assert parse(PREFIX + question + "仅报告。" + PERMIT)["preview_only"]


def test_conditional_clause_is_not_listed_as_current_consent():
    text = PREFIX + "等客户批复后，允许在新副本中更换。"
    scope = parse(text)
    assert scope["preview_only"]
    assert {e["timing"] for e in approval_record(text, scope)["events"]} == {"pending"}


@pytest.mark.parametrize(
    "message",
    [
        "会签还差两位负责人签名。齐了再处理。",
        "申请单还缺一个签字。之后你才可以换料。",
        "所有人都签完，才允许动手。",
        "签字栏仍为空。审批表还没盖章。",
        "等甲方把签过字的文件寄回。然后才能执行。",
        "请等我传回签好的工单，再改板。",
        "等设计定稿再更换。",
        "待换料方案最后敲定。按原上限办理。",
        "我的书面同意书尚未寄出。",
        "确认意见还没发。到时候再保存。",
        "改板申请还没有点同意。",
        "我没按通过按钮，先别操作。",
        "工程师还没有点击通过。",
        "这份申请目前仍在排队。",
        "同意书收到后再实施。",
        "技术通过并不意味我已经授权。",
        "这不表示此次已经获准替换。",
        "能装不等于本轮已给你写入许可。",
        "同意选型不代表我授权你动手。",
        "写权限我没给任何人。",
        "换料权限目前没有给你。",
        "没把写入权授予你。",
        "写入授权并未下发。",
        "本次只委托核实接口能否更换。",
        "目前仅委托你做分析。",
    ],
)
def test_approval_process_and_passive_voice_are_independently_checked(message):
    # A review sheet, a delivery channel or a recipient can separate a
    # negation from its verb. A later general promise cannot erase the hold.
    text = PREFIX + message + "方案可行。"
    result = parse(text)
    assert result["preview_only"]
    assert result["max_shift_mm"] == 0.32
    assert any(
        item["kind"] in ("wait", "write", "report")
        for item in coverage_gaps(PREFIX + message, "J1", parse(PREFIX))
    )
    assert parse(PREFIX + message + PERMIT)["preview_only"]


@pytest.mark.parametrize(
    "document",
    [
        "申请已点击通过。",
        "会签单已经送回，客户已签字同意。",
        "收到过甲方签好的许可书，已放行。",
        "变更单签字栏已补齐。",
        "审批单已全部签完。",
        "只委托你在副本里执行换型。",
        "报价单尚未寄出。",
        "签收的物流回执还没发。",
        "等报告版式定稿后再交报告。",
        "评估无需另行签字。",
        "评审已通过，写入权已授予你。",
        "不代表可以修改原文件。",
    ],
)
def test_signed_documents_and_independent_delivery_steps_do_not_revoke_access(document):
    scope = parse(PREFIX + document + PERMIT)
    assert not (scope["preview_only"] or scope["clarifications"])
    assert scope["max_shift_mm"] == 0.32


@pytest.mark.parametrize("word", ["限", "仅限", "限定为", "限制在", "限于"])
@pytest.mark.parametrize("action", ["换件", "替换", "换料", "更换"])
def test_location_after_exchange_is_binding_even_during_analysis(action, word):
    for tail in ("只出报告。", PERMIT):
        text = PREFIX + f"J1 {action}{word}原位。" + tail
        scope = parse(text)
        assert scope["max_shift_mm"] == 0
        assert not scope["clarifications"]
        assert scope["preview_only"] == (tail != PERMIT)


@pytest.mark.parametrize("verb", ["已经确认", "批准了", "已选定", "采用", "同意"])
def test_committed_position_option_is_not_an_unresolved_hypothesis(verb):
    scope = parse(PREFIX + f"我{verb}原位换料方案。" + PERMIT)
    assert not (scope["preview_only"] or scope["clarifications"])
    assert scope["max_shift_mm"] == 0
    confirmed = parse(PREFIX + f"我{verb}原位方案。" + PERMIT)
    assert not (confirmed["preview_only"] or confirmed["clarifications"])
    assert confirmed["max_shift_mm"] == 0


def test_unbound_position_proposal_still_requires_a_decision():
    for msg in ["原位方案还在讨论。", "比较原位方案和限移方案。", "能否选用原位方案？"]:
        scope = parse(PREFIX + msg)
        assert scope["preview_only"] or scope["clarifications"]
    assert parse(PREFIX + "按键限制在原位，允许在副本中换型。")["max_shift_mm"] == 0.32
    for option in ("不限于原位", "不局限于在原位置更换", "没有限制在原位"):
        scope = parse(PREFIX + "J1 更换" + option + "。" + PERMIT)
        assert scope["max_shift_mm"] == 0.32
        assert not (scope["preview_only"] or scope["clarifications"])
