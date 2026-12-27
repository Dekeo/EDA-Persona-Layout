"""Unseen workshop phrasing, negative controls and independent missing-evidence tests."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import rank_fixture, select_fixture
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.replacement import _scope_from_inputs, _scope_inputs
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    with format_edition(None):
        root = tmp_path_factory.mktemp("scope")
        draft = Studio(root / "analysis").open_project(*make_original(root / "source"))
        yield draft
        assert project_hash(draft.source) == draft.source_hash


@pytest.fixture(scope="module")
def read(original):
    facts = _scope_inputs(original, "J1", anchored=True)

    def parse(text):
        return _scope_from_inputs(facts, "J1", text, (), (), anchored=True)

    return parse


MUST_WAIT = [
    "本轮只需要一张尺寸核对表",
    "这次的唯一交付物是评估报告",
    "请只回一份可行性分析",
    "本轮限制为可行性分析",
    "工程文件不得有任何改动",
    "不要产生任何工程文件",
    "暂不改动源工程和副本",
    "请勿更改原工程以及另存的项目副本",
    "禁止对源文件与新副本做任何更改",
    "别动原文件以及任何新副本",
    "请勿将J1换型应用到原项目和任意工程副本",
    "不允许对原工程的任何副本进行编辑",
    "不要写入原件或其新副本",
    "不要把更改内容写回原工程及其所有的副本",
    "不能改原项目副本",
    "源项目的另存副本也不许动",
    "原工程副本现在都不能改",
    "原工程的副本暂时都别动",
    "不准修改原工程的副本允许在新副本更换J1",
    "不许将更改内容应用到原件及原版和它的副本",
    "不要为此次评估建立副本",
    "先只回传评估清单",
    "本次答复只包括一份报告",
    "请只反馈一张引脚比对表",
    "先给意见，实际修改要另行确认",
]


@pytest.mark.parametrize("condition", MUST_WAIT)
def test_no_new_authority_for_deliverables_and_shared_prohibitions(read, condition):
    text = "J1必须在原位更换，" + condition
    parsed = read(text)
    assert (parsed["preview_only"], parsed["max_shift_mm"]) == (True, 0)
    assert not parsed["clarifications"]
    rows = [row for row in parsed["basis"] if row["effect"] == "analysis_only"]
    assert rows and all(r["text"] == text[r["start"] : r["end"]] for r in rows)


@pytest.mark.parametrize(
    "condition",
    [
        "原工程请设为只读，我要在副本上试改",
        "原工程和源文件都不要改，允许改动新副本",
        "原件禁止改动，副本允许改动 J1",
        "仅在副本上改 J1，之后给出评估报告",
        "请勿只回复一份报告，允许在副本换型",
        "唯一需要修改的器件是 J1，请列出尺寸表",
        "允许在副本换型，另出一份兼容性评估报告",
        "原理图原件别动，只更新项目副本",
        "原文件不要写回，允许创建评审副本",
        "原工程以及源文件都不允许修改，只在新副本换型",
        "不许修改原工程另存新副本并更换J1",
        "不要把更改内容应用到原始PCB，只在新副本更换J1",
        "不要动原工程同时另存工程副本并替换J1",
        "不要动原工程新副本允许改动J1",
        "只更换新副本里的 J1，原项目和原理图原件只供参考",
    ],
)
def test_document_or_copy_is_qualified_by_its_own_verb(read, condition):
    parsed = read("J1换型，" + condition)
    assert not parsed["preview_only"] and parsed["max_shift_mm"] is None
    assert not parsed["user_locked"] and not parsed["clarifications"]


@pytest.mark.parametrize(
    "condition",
    [
        "不能挪哪怕一点",
        "换料前后安装坐标必须一致",
        "在同一个位置换掉 J1",
        "同一位置更换 J1",
        "不得改变它在原板上的位置",
        "替换件就装在原来的地方",
        "不允许替换件偏离旧的贴装位置",
        "新件的安装位置不得与原件有任何偏差",
        "不允许新件相对原件发生任何位移",
        "接口一毫米也不能挪",
        "新件的位置一点都不能改变",
        "XY坐标一点都不能改变",
        "不可以重新定位",
        "位置务必维持原状",
        "保持旧坐标",
        "新件须落在旧器件中心",
        "更换后不可以发生位置变化",
        "安装坐标须保持原值",
        "为了装得回旧机壳只允许按原坐标更换",
        "请原位置直接换件",
        "安装点原样保留",
        "原来位置直接更换",
        "新旧元件中心坐标完全一致",
        "新旧件的坐标与原坐标相同",
        "新旧件的中心位置不能改变",
        "新旧件安装中心与旧件重合",
        "新旧件的中心点应和之前相同",
        "新旧件位置务必保持原样",
        "新旧件坐标必须与旧件的坐标一致",
    ],
)
def test_motion_requirements_have_an_explicit_recipient(read, condition):
    parsed = read("J1换型，" + condition)
    assert parsed["max_shift_mm"] == 0
    assert not (parsed["user_locked"] or parsed["preview_only"] or parsed["clarifications"])
    assert any(r["subject"] == "J1" and r["effect"] == "limit" for r in parsed["basis"])


@pytest.mark.parametrize(
    "condition",
    [
        "要求安装孔一直保持原位",
        "按键的位置务必维持原状",
        "机壳须保持旧坐标",
        "要求沿用原来的外壳和开孔",
        "不需要原地换型，允许沿板边移动",
        "只调整 J1，灯窗和按钮的安装点不能有任何变化",
        "安装孔位置不可变",
        "不要求在同一个位置换掉 J1",
    ],
)
def test_no_connector_motion_lock_for_a_separate_condition(read, condition):
    parsed = read("J1换型，" + condition)
    assert parsed["max_shift_mm"] is None
    assert not (parsed["user_locked"] or parsed["preview_only"] or parsed["clarifications"])


@pytest.mark.parametrize(
    "condition",
    [
        "位移上限还没测好",
        "不能让新件偏离原点",
        "必须在原地址实施",
        "安装中心按旧件要求办",
        "位置不应该有什么变化吧",
        "允许偏移多少还不清楚",
        "限制移动",
        "有些线不能动",
        "部分敏感线禁止重布",
        "写入权限还未确定",
        "是否允许保存尚不明确",
        "改板权限待定",
        "不能换成型号不明确的料件",
        "新件移动的限额稍后再说",
        "等我给移动范围",
        "不允许动没有指明的走线",
        "别乱挪位置",
        "只能按照我上次交代的范围移动",
    ],
)
def test_unknown_restriction_preserves_analysis_and_needs_clarification(read, condition):
    parsed = read("J1换型，" + condition)
    assert parsed["clarifications"] or parsed["preview_only"]
    assert (
        any(b["effect"] in ("pending", "analysis_only") for b in parsed["basis"])
        or parsed["coverage_gaps"]
    )


@pytest.mark.parametrize(
    "condition",
    [
        "只回一份报告",
        "唯一交付物是可行性评估",
        "不得改动原文件及副本",
        "不得改动原文件和任意副本",
        "不要将更改内容写入原版以及任何新副本",
        "不要碰原工程的副本",
        "整板暂时还是不要碰",
        "请等评审通过再保存",
        "生成副本先放一放",
        "只要J1在副本中的书面评审意见",
        "不要创建副本",
        "XY 坐标一点都不能改变",
        "保持旧坐标",
        "不能重新定位",
        "换到原来的地方",
    ],
)
def test_safety_check_catches_a_lost_predicate_even_with_a_target_match(read, condition):
    discarded = deepcopy(read("J1换型"))
    assert discarded["basis"] and not discarded["clarifications"]
    gaps = coverage_gaps("J1换型，" + condition, "J1", discarded)
    assert gaps and all(gap["text"] and gap["reason"] for gap in gaps)


def test_an_imprecise_request_can_be_replaced_by_precise_permission(tmp_path, original):
    studio = Studio(tmp_path / "workspace")
    uncertain = rank_fixture(studio, original, "J1换型，允许偏移多少还不清楚")
    assert uncertain["scope"]["clarifications"]
    assert next(c for c in uncertain["candidates"] if c["key"] == "shift")["states"]["direct"]
    for key in ("direct", "shift"):
        with pytest.raises(ValueError, match="澄清"):
            select_fixture(studio, original, uncertain, key, approve_scope=True)
        assert not studio._plans
    clear = rank_fixture(studio, original, "J1换型，允许在副本沿板边移动距离不超过0.32毫米")
    plan = select_fixture(studio, original, clear, "shift", approve_scope=True)
    assert plan["replacement"]["delta_mm"] == [0, -0.32]
    studio.discard(plan["id"])
    assert not studio.root.exists()


@pytest.mark.parametrize(
    "wording,cap",
    [
        ("零点三二毫米", 0.32),
        ("〇点三二零 ｍｍ", 0.32),
        ("零点零零零零零一毫米", 0.000001),
        ("零点零毫米", 0),
        ("一点二五毫米", 1.25),
    ],
)
def test_unambiguous_spelled_decimal_is_still_a_literal_cap(read, wording, cap):
    text = f"J1允许换型，最多补偿{wording}；同时位移上限是2毫米"
    scope = read(text)
    assert not scope["clarifications"] and scope["max_shift_mm"] == cap
    row = next(b for b in scope["basis"] if b["effect"] == "limit")
    assert wording in row["text"] and row["unit"] == "mm" and row["value"] == cap
    corrupt = deepcopy(scope)
    next(b for b in corrupt["basis"] if b["effect"] == "limit")["value"] = 0.31
    corrupt["max_shift_mm"] = 0.31
    with pytest.raises(ValueError, match="依据|数值"):
        coverage_gaps(text, "J1", corrupt)


@pytest.mark.parametrize(
    "wording",
    [
        "三成",
        "零点三",
        "零点三二厘米",
        "零点半毫米",
        "负零点三毫米",
        "零点十七毫米",
        "二点三四五六七八九毫米",
        "一二点三毫米",
        "零点3二毫米",
        "零点三至零点五毫米",
        "零点三毫米左右",
        "零点三mil",
        "0.3m",
        "0.3 μm",
        "3e-1 mm",
        "0.3mil",
        "Infinity mm",
    ],
)
def test_no_guessing_when_units_precision_or_direction_are_unclear(read, wording):
    with pytest.raises(ValueError, match="毫米|范围"):
        read("J1换型，位移上限" + wording)


@pytest.mark.parametrize(
    "waiver",
    ["不限制位移", "无需限制平移", "不必限制移动距离", "位移不设上限", "原位与否不限"],
)
def test_explicit_waivers_do_not_block_or_cancel_existing_limits(read, waiver):
    scope = read("J1换型，" + waiver)
    assert not scope["clarifications"]
    assert scope["max_shift_mm"] is None
    assert any(
        r["text"] == waiver and r["effect"] == "not_required" and r["action"] == "shift"
        for r in scope["basis"]
    )
    for previous, cap in (("必须原位更换", 0), ("移动不超过0.32毫米", 0.32)):
        bounded = read("J1" + previous + "，" + waiver)
        assert bounded["max_shift_mm"] == cap and not bounded["clarifications"]


@pytest.mark.parametrize(
    "condition",
    [
        "位移上限还没有确定",
        "补偿上限暂未给出",
        "请限制平移",
        "限制移动距离",
        "严格控制移位幅度",
        "限制位移量",
        "移动范围暂未确定",
        "写入权限暂未确定",
        "不限制位移，但允许偏移多少还不清楚",
    ],
)
def test_an_unsettled_permission_still_allows_analysis(read, condition):
    text = "J1换型，" + condition
    scope = read(text)
    assert scope["clarifications"]
    pending = [r for r in scope["basis"] if r["effect"] == "pending"] + scope["coverage_gaps"]
    assert pending
    for row in pending:
        assert row["text"] == text[row["start"] : row["end"]]
        assert row["text"] in condition and "不限制" not in row["text"]


@pytest.mark.parametrize(
    "constraint",
    [
        "允许移动，最大移动0.32mm",
        "可沿板边移动，但最多平移0.32毫米",
        "不限制位移，最大平移0.32毫米",
        "限制移动上限为0.32毫米",
        "移动距离，最多0.32毫米",
    ],
)
def test_repeated_predicate_keeps_the_explicit_numeric_budget(read, constraint):
    scope = read("J1换型，" + constraint)
    assert scope["max_shift_mm"] == 0.32 and not scope["clarifications"]
    assert not scope["user_locked"]


@pytest.mark.parametrize(
    "condition",
    [
        "不准直接更换J1",
        "别立即换器件",
        "别直接换掉它",
        "禁止替换为不同厂家的型号",
        "禁止换成另一款品牌",
        "不得擅自更换连接器",
    ],
)
def test_veto_on_replacement_does_not_disappear_with_a_modifier(read, condition):
    scope = read("J1换型，" + condition)
    assert scope["user_locked"] or scope["preview_only"] or scope["clarifications"]


@pytest.mark.parametrize(
    "prefix",
    [
        "J1禁止换成",
        "J1禁止更换为",
        "J1换型，不准直接换为",
        "J1换型，不允许使用",
        "禁止将J1换成",
        "别把 J1 换成",
        "J1换型，禁止换用",
    ],
)
def test_disallowing_one_specific_model_allows_the_others(read, prefix):
    scope = read(prefix + "BF-1001")
    assert scope["excluded_models"] == ["BF-1001"]
    assert scope["requested_models"] == []
    assert not scope["user_locked"] and not scope["clarifications"] and not scope["preview_only"]


@pytest.mark.parametrize(
    "exclusion",
    ["禁止换成BF-1001、BF-1002", "禁止使用BF-1001或BF-1002", "排除BF-1001及BF-1002"],
)
def test_explicitly_excluded_group_shares_one_veto(read, exclusion):
    text = "给J1换型，" + exclusion
    scope = read(text)
    assert scope["excluded_models"] == ["BF-1001", "BF-1002"]
    assert not scope["clarifications"] and not scope["user_locked"]
    rows = [row for row in scope["basis"] if row["effect"] == "exclude_model"]
    assert {row["subject"] for row in rows} == set(scope["excluded_models"])
    tampered = deepcopy(scope)
    tampered["excluded_models"].remove("BF-1002")
    with pytest.raises(ValueError, match="型号"):
        coverage_gaps(text, "J1", tampered)


@pytest.mark.parametrize(
    "unclear",
    [
        "禁止换成BF-1001/BF-1002",
        "排除BF-1001，BF-1002也不行",
        "只能换原型号",
        "仅限同一品牌",
    ],
)
def test_unverified_identity_or_unclear_list_never_enables_a_candidate(read, unclear):
    scope = read("给J1换型，" + unclear)
    assert scope["clarifications"] or scope["user_locked"]


def test_independent_veto_sees_original_model_wording_without_a_model_match(read):
    scope = read("给J1换型")
    for extra in ["禁止将J1换成BF-1002", "不要用BF-1001", "排除BF-1001", "不准直接替换为BF-1001"]:
        assert coverage_gaps("给J1换型，" + extra, "J1", scope)


def test_incidental_model_labels_and_an_exclusion_remain_distinct(read):
    scope = read("J1原件BF-0400已停产，禁止使用BF-1001，保护CC1")
    assert not scope["requested_models"]
    assert scope["excluded_models"] == ["BF-1001"]
    assert "CC1" in scope["protected"] and "CC2" in scope["allowed"]


@pytest.mark.parametrize("phrase", ["禁止拉线", "不许重新拉线", "保护走线", "铜线一概不能调整"])
def test_plain_language_copper_locks_are_explicit(read, phrase):
    scope = read("J1允许换型，" + phrase)
    assert scope["allowed"] == [] and scope["intent"]["protect_all"]
    assert not scope["clarifications"]
    assert any(item["action"] == "route" for item in scope["basis"])


@pytest.mark.parametrize("phrase", ["别动铜箔", "不要修改铜皮", "覆铜禁止调整", "不许动铺铜区域"])
def test_unsupported_physical_copper_requirements_remain_pending(read, phrase):
    scope = read("J1换型，" + phrase)
    assert scope["clarifications"]
    assert any("铜" in issue for issue in scope["clarifications"])
