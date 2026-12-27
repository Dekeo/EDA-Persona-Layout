"""A sequence of signers can use different forms without a sentence break."""

import pytest
from test_boardfit_b7_approval_form import confirm
from test_boardfit_b7_approval_scope import COPY, LIMIT, parse

from eda_persona_layout.boardfit.brief_approval import approval_record, current_copy_request
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.port_brief import preview_only


def events(earlier):
    original = LIMIT + earlier
    assert preview_only(original)
    scope = parse(original)
    assert scope["preview_only"] and not scope["clarifications"]
    assert coverage_gaps(original, "J1", parse(LIMIT))
    info = approval_record(original, scope)
    assert info["state"] == "pending"
    for e in info["events"]:
        assert original[e["start"] : e["end"]] == e["text"]
    return [e for e in info["events"] if e["timing"] == "pending"]


@pytest.mark.parametrize(
    "lead",
    [
        "再等",
        "然后等",
        "再由",
        "还须经",
        "并需",
        "另需等",
        "还必须取得",
        "随后等",
        "才可由",
        "仍然要等",
        "接下来需经",
        "接着要等",
        "必须再经",
        "并由",
    ],
)
def test_a_signer_between_two_physical_checks_cannot_be_replaced(lead):
    original = "等样机试装合格后，" + lead + "张工书面同意。来料检验通过后才可换型。"
    checks = "样机试装已合格。来料检验已通过。"
    with pytest.raises(ValueError, match="张工"):
        confirm(original, checks + "李工已书面批准本次换型。")
    pending = events(original)
    assert any(e["actor"] == "张工" and e.get("medium") == "书面" for e in pending)
    assert confirm(original, checks + "张工已邮件批准本次换型。")


@pytest.mark.parametrize(
    "instruction",
    [
        "需叶工同意。",
        "等叶工批复。",
        "须取得叶工明确许可。",
        "并且需叶工批准。",
        "并由叶工书面批准。",
        "有待叶工书面同意。",
        "还要再等叶工同意。",
        "仍要叶工批准。",
        "必须拿到叶工的授权。",
        "先征得叶工许可。",
        "再由叶工批准。",
    ],
)
def test_an_explicit_subject_survives_a_required_approval(instruction):
    pending = events(instruction)
    assert any(e["actor"] == "叶工" for e in pending)
    with pytest.raises(ValueError, match="叶工"):
        confirm(instruction, "另一位工程师已邮件批准。")
    assert confirm(instruction, "叶工已邮件批准。")


@pytest.mark.parametrize(
    "connector",
    [
        "和",
        "以及",
        "与",
        "并由",
        "且需",
        "再等",
        "再由",
        "还得等",
        "同时等",
        "并等",
        "且等",
        "再请",
        "还须经",
        "然后要等",
        "之后再等",
    ],
)
def test_two_forms_belong_to_two_specific_people_even_in_one_clause(connector):
    original = "等孙工书面同意" + connector + "章工邮件批准。"
    pending = events(original)
    assert [(e["actor"], e["medium"]) for e in pending] == [("孙工", "书面"), ("章工", "邮件")]
    for claim in ("孙工已邮件批准。", "章工已邮件批准。", "孙工已邮件批准。章工已书面批准。"):
        with pytest.raises(ValueError):
            confirm(original, claim)
    assert confirm(original, "孙工已书面批准。章工已邮件批准。")


def test_three_ordered_parties_keep_own_positions_with_spaces():
    original = "🧰 需等 \n孙工 书面同意并由章工邮件批准和钱工盖章。"
    pending = events(original)
    assert [(e["actor"], e["medium"]) for e in pending] == [
        ("孙工", "书面"),
        ("章工", "邮件"),
        ("钱工", "盖章"),
    ]
    with pytest.raises(ValueError):
        confirm(original, "孙工已邮件批准。章工已邮件批准。")
    assert confirm(original, "钱工已盖章同意。章工已邮件批准。孙工已书面批准。")


@pytest.mark.parametrize(
    "message",
    [
        "无须取得叶工的许可。",
        "不需要孙工书面同意。",
        "无需再等客户确认。",
        "已经取得吴工的授权。",
        "无需经由叶工批准。",
        "不必再由孙工签字。",
        "张工已书面批准。李工已邮件确认本次换型。",
        "已征得产品组和开发部的许可。",
    ],
)
def test_completed_and_waived_requirements(message):
    text = LIMIT + message + COPY
    assert current_copy_request(text)
    assert not parse(text)["preview_only"]
    assert not parse(text)["clarifications"]


@pytest.mark.parametrize("title", ["测试负责人", "验收组", "检验员", "验证工程师", "来料检验部"])
def test_a_job_title_is_not_a_second_qualification_record(title):
    original = f"需等{title}签字后才能更换。"
    info = approval_record(LIMIT + original, parse(LIMIT + original))
    assert not info.get("prerequisites")
    with pytest.raises(ValueError):
        confirm(original, "其他人已签字。")
    assert confirm(original, f"{title}已明确批准本次换型。")


def test_physical_inspector_and_approving_officer_are_distinct():
    original = "等客户试装合格后，需张工书面同意。"
    with pytest.raises(ValueError):
        confirm(original, "客户试装已合格。客户已书面批准本次换型。")
    with pytest.raises(ValueError):
        confirm(original, "试装已合格。张工已书面批准本次换型。")
    assert confirm(original, "客户试装已合格。张工已书面批准本次换型。")
