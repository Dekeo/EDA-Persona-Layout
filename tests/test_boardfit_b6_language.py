"""The copy, the original, the part and its position are distinct subjects."""

import pytest

from eda_persona_layout.boardfit.b5_brief import read_advice
from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_reading import explain
from eda_persona_layout.boardfit.b5_review import describe_scope, rank_fixture, select_fixture
from eda_persona_layout.boardfit.replacement import _scope
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio


@pytest.fixture(scope="module")
def draft(tmp_path_factory):
    root = tmp_path_factory.mktemp("literal-brief")
    with format_edition(None):
        source, shell = make_original(root / "teaching")
        opened = Studio(root / "unused").open_project(source, shell)
        before = project_hash(source)
        yield opened
        assert project_hash(source) == before


def parse(draft, text):
    return _scope(draft, "J1", text, (), (), anchored=True)


ORIGIN = [
    "J1已停产，为了适配原有开孔，只能原位换型",
    "J1已停产，为了适配原有开孔只能原位换型",
    "J1停产，受限于原壳只能原位换型",
    "沿用外壳，J1只能原位换型",
    "J1换型，安装位置要和原来完全一致，沿用壳体",
    "J1允许换料，但X和Y坐标都必须与原来一致",
    "J1可以换型，但不得产生任何位移",
    "J1可以换型，但不准对J1进行任何位移",
    "J1停产，换型时新件只能安装在原位",
    "J1允许换型，但新旧器件的中心坐标必须完全一致",
    "J1换料，连接器的位置务必保持不变，开孔照旧",
    "保留现有壳体，J1 只能在原位置更换，不允许挪动",
]
REPORT = [
    "J1停产了，只出报告",
    "J1停产了，只出中文报告",
    "J1停产了，只出一份兼容性报告",
    "J1停产了，只出一份替代料兼容性报告",
    "J1停产，只出一份替代料评估报告",
    "J1停产了，请仅出具一份替代料兼容性报告",
    "J1换型，任何工程文件都不许改动",
    "J1停产了，这次只输出PDF报告",
    "J1换型，暂时不要对项目文件进行任何改动",
    "J1停产，先列出替代方案，等我确认后再动板子",
    "J1需要更换，只做兼容性分析，别改动电路板",
    "J1换型，本次仅给我一份书面的分析报告",
]
COPY = [
    "J1换型，原工程仅供参考，请在新副本中完成更换",
    "J1换型，禁止改动原始工程中的任何文件，允许保存新副本",
    "请输出报告，同时允许在副本中更换J1并补偿位置",
    "J1换型，板框和开孔保持不变，允许 J1 位移不超过 0.320 mm",
    "J1无需原位换型，位移不超过0.32mm",
    "J1已停产，允许在新副本更换，按键原位不动",
]
BOTH = [
    "J1只能原位换型并沿用壳体，这次只出报告",
    "J1受限于旧壳只能原位换型，本次仅出具一份替代料核验报告",
]


@pytest.mark.parametrize(
    "text,cap,readonly",
    [
        *((s, 0, False) for s in ORIGIN),
        *((s, None, True) for s in REPORT),
        *((s, limit, False) for s, limit in zip(COPY, [None, None, None, 0.32, 0.32, None])),
        *((s, 0, True) for s in BOTH),
    ],
)
def test_literal_instructions_are_resolved(draft, text, cap, readonly):
    scope = parse(draft, text)
    assert scope["max_shift_mm"] == cap
    assert scope["preview_only"] is readonly
    assert not scope["clarifications"]
    assert not scope["user_locked"]


@pytest.mark.parametrize(
    "text,direct,shift",
    [
        (ORIGIN[1], True, False),
        (ORIGIN[2], True, False),
        (REPORT[3], False, False),
        (REPORT[9], False, False),
        (COPY[0], True, True),
        (COPY[3], True, True),
        (BOTH[1], False, False),
    ],
)
def test_rank_and_ask_for_both_permissions(draft, tmp_path, text, direct, shift):
    studio = Studio(tmp_path / "reviews")
    ranking = rank_fixture(studio, draft, text)
    assert next(r for r in ranking["candidates"] if r["key"] == "direct")["states"]["direct"]["ok"]
    for key, expected in [("direct", direct), ("shift", shift)]:
        if expected:
            plan = select_fixture(studio, draft, ranking, key, approve_scope=True)
            assert plan["approval_digest"]
            dy = (-0.32 if "0.320" in text else -0.35) if key == "shift" else 0
            assert plan["replacement"]["delta_mm"] == [0, dy]
            studio.discard(plan["id"])
        else:
            with pytest.raises(ValueError):
                select_fixture(studio, draft, ranking, key, approve_scope=True)
        assert not studio._plans
    assert not studio.root.exists()


@pytest.mark.parametrize(
    "text,cap,readonly",
    [
        ("J1换件，受原外壳限制新插座只能装回原来的位置", 0, False),
        ("为了适配旧壳开孔只能原位更换 J1，其他零件照旧", 0, False),
        ("J1沿用旧壳原有开孔，J1新件安装在原位即可", 0, False),
        ("J1换料，X、Y 坐标均须与原件保持一致", 0, False),
        ("J1换型时，严禁对接口做任何形式的移位", 0, False),
        ("J1停产，换上去的器件要和原来的安装位置相同", 0, False),
        ("J1换型时安装中心与原件重合，允许另存副本", 0, False),
        ("J1停产，原位换型。允许 J1 位移最大 0.32 毫米", 0, False),
        ("按键必须原位安装且灯窗坐标与原来一致，J1可换料", None, False),
        ("原来开孔位置与旧壳一致，允许在新副本中更换J1", None, False),
        ("J1不必安装在原位，位移上限 0.32 mm", 0.32, False),
        ("J1可以更换，只要求开孔保持原位", None, False),
        ("J1换型，仅限在副本内操作，原文件只读", None, False),
        ("J1换件，原项目文件只供参考，请另存一份", None, False),
        ("J1换型，原工程仅供参考，本次只给我一份装配风险说明", None, True),
        ("J1换型后只需输出带尺寸的双语检验报告", None, True),
        ("J1换型，请仅给我PDF格式的改版影响清单", None, True),
        ("这次只要一份关于Ｊ１的引脚对应关系报告，允许之后另存", None, True),
        ("请只调整J1并输出一份变更报告", None, False),
        ("请不要只提供一份兼容性报告，要在新副本上更换J1", None, False),
        ("J1仅供分析，确认以后再改板", None, True),
        ("J1缺料，待我批准后再修改工程文件", None, True),
        ("J1换件，未经我确认不要动板子", None, True),
        ("J1只能原位换型仅输出核验报告", 0, True),
    ],
)
def test_scope_and_order_pairs(draft, text, cap, readonly):
    scope = parse(draft, text)
    assert scope["max_shift_mm"] == cap
    assert scope["preview_only"] is readonly
    assert not scope["clarifications"]
    assert not scope["user_locked"]


def test_repeated_original_spans_and_strictest_value(draft):
    text = "🔧Ｊ　１可换型，Ｊ１位移上限０．４㎜；J1最多移动 0.32 mm，暂时仅出中文报告"
    parsed = parse(draft, text)
    assert parsed["preview_only"] and parsed["max_shift_mm"] == 0.32
    basis = parsed["basis"]
    assert all(text[b["start"] : b["end"]] == b["text"] for b in basis)
    limits = [b for b in basis if b["action"] == "shift" and b["effect"] == "limit"]
    assert [item["value"] for item in limits] == [0.4, 0.32]
    assert all(item["unit"] == "mm" and item["subject"] == "J1" for item in limits)
    assert any(b["effect"] == "analysis_only" and "中文报告" in b["text"] for b in basis)


@pytest.mark.parametrize("separator", ["\n", "\r\n", "。", "，", "；"])
def test_clause_break_after_the_enclosure_preserves_both_caps(draft, separator):
    text = (
        f"🔧 Ｊ１ 换型，沿用壳体{separator}位移上限０．３５０ｍｍ，最多移动 0.320 mm，保护 VBUS。"
    )
    parsed = parse(draft, text)
    assert not parsed["clarifications"]
    assert parsed["max_shift_mm"] == 0.32 and "VBUS" in parsed["protected"]
    assert [x["value"] for x in parsed["basis"] if x["effect"] == "limit"] == [0.35, 0.32]
    advice = explain(describe_scope(draft, parsed, text, "J1"), read_advice(text))
    item = next(field for field in advice["fields"] if field["key"] == "movement")
    assert [x["text"] for x in item["literals"]] == ["位移上限０．３５０ｍｍ", "最多移动 0.320 mm"]


@pytest.mark.parametrize("condition", ["为适配机壳", "受限于旧壳", "考虑到面板", "兼容原开孔"])
def test_implied_recipient_of_a_numeric_travel_limit(draft, condition):
    text = "请在新副本上换型J1，" + condition + "最多移动0.32毫米"
    parsed = parse(draft, text)
    assert parsed["max_shift_mm"] == 0.32 and not parsed["clarifications"]
    assert not parsed["preview_only"] and not parsed["user_locked"]


@pytest.mark.parametrize("noun", ["开孔", "安装孔", "按键", "壳体", "灯窗"])
def test_an_unrelated_subject_does_not_set_port_travel(draft, noun):
    parsed = parse(draft, "J1 换型，" + noun + "位移上限0.32毫米")
    assert parsed["max_shift_mm"] is None and parsed["clarifications"]


@pytest.mark.parametrize(
    "edit", ["再开一条槽", "新增一个孔", "另开孔", "扩大原有孔径", "C2也要移动"]
)
def test_a_condition_does_not_suppress_a_subsequent_structure_edit(draft, edit):
    with pytest.raises(ValueError, match="受保护|其他器件"):
        parse(draft, "换型 J1，兼容原开孔，并" + edit)


def test_original_and_copy_permissions_remain_separate(draft):
    parsed = parse(draft, COPY[0])
    assert not parsed["preview_only"]
    basis = parsed["basis"]
    assert any(b["scope"] == "original" and b["prohibited"] for b in basis)
    assert any(b["scope"] == "copy" and not b["prohibited"] for b in basis)
    future = parse(draft, REPORT[9])
    assert future["preview_only"]
    assert any(b["when"] == "after_confirmation" for b in future["basis"])


@pytest.mark.parametrize(
    "text",
    [
        "J1换型，那个位置务必一直留在最初的原位",
        "J1换型，仅向采购交付评审纪要",
        "J1换型，项目文件禁止被脚本改写",
        "J1可以更换，得到团队签字批准之前不要实施",
    ],
)
def test_uncovered_signal_keeps_the_comparison_but_vetoes_a_plan(draft, tmp_path, text):
    studio = Studio(tmp_path / "review")
    ranking = rank_fixture(studio, draft, text)
    scope = ranking["scope"]
    assert scope["clarifications"] or scope["preview_only"]
    assert not ranking["counts"]["eligible"]
    assert next(r for r in ranking["candidates"] if r["key"] == "direct")["states"]["direct"]["ok"]
    if scope["coverage_gaps"]:
        assert all(text[g["start"] : g["end"]] == g["text"] for g in scope["coverage_gaps"])
    with pytest.raises(ValueError, match="只读|澄清"):
        select_fixture(studio, draft, ranking, "direct", approve_scope=True)


@pytest.mark.parametrize("case", ["location", "document"])
def test_missing_parser_match_is_not_unrestricted(draft, monkeypatch, tmp_path, case):
    from eda_persona_layout.boardfit import b5_constraints, brief_evidence

    if case == "location":
        monkeypatch.setattr(b5_constraints, "_position_terms", lambda *_: iter(()))
        text = ORIGIN[1]
    else:
        monkeypatch.setattr(brief_evidence, "read_only_matches", lambda *a, **kw: iter(()))
        text = REPORT[3]
    studio = Studio(tmp_path / "desk")
    ranking = rank_fixture(studio, draft, text)
    assert ranking["scope"]["coverage_gaps"]
    assert ranking["scope"]["clarifications"]
    assert ranking["counts"]["eligible"] == 0
    assert not ranking["recommended"]
    for key in ("direct", "shift"):
        with pytest.raises(ValueError, match="待澄清"):
            select_fixture(studio, draft, ranking, key, approve_scope=True)
    assert not studio._plans and not studio.root.exists()


@pytest.mark.parametrize(
    "text",
    [
        "J1停产了，禁止更换J1",
        "J1停产了，不允许对J1进行换型",
        "不准把 J1 替换掉，即使原位也不行",
    ],
)
def test_forbidding_replacement_is_stronger_than_zero_shift(draft, text):
    result = parse(draft, text)
    assert result["user_locked"]
    assert any(b["action"] == "replace" and b["prohibited"] for b in result["basis"])


@pytest.mark.parametrize(
    "tail,cap,readonly",
    [
        ("安装点不能变", 0, False),
        ("位置不能发生丝毫变化", 0, False),
        ("与S1的安装中心都必须与之前一模一样", 0, False),
        ("新件和原件的 X、Y 两个坐标不变", 0, False),
        ("X 和 Y 必须同时保持不变", 0, False),
        ("按键、J1、指示灯安装位置均不允许有所变动", 0, False),
        ("限于外壳的开孔只能在原位更换", 0, False),
        ("为配合原来壳体上的侧孔只能原位换件", 0, False),
        ("请保持 J1 原有的安装中心不动", 0, False),
        ("允许原位替换，禁止对其进行平移", 0, False),
        ("原位更换不是必须的，在0.32毫米以内补偿", 0.32, False),
        ("不一定原位，侧孔绝不能动", None, False),
        ("开孔还在原位", None, False),
        ("原位换料非强制要求，最多能移动0.32mm", 0.32, False),
        ("移动距离必须不大于0.32毫米", 0.32, False),
        ("位移控制在0.32毫米以内", 0.32, False),
        ("限移0.32mm", 0.32, False),
        ("允许沿边补偿J1至多0.32mm", 0.32, False),
        ("暂不准进行任何形式的修改", None, True),
        ("板上项目里任何东西不能碰", None, True),
        ("仅生成一页风险提示", None, True),
        ("等我确认方案后再改板子", None, True),
        ("等我点头后才能保存", None, True),
        ("这次只用给我一份 PDF 版的兼容性核验结论", None, True),
        ("禁止改动副本", None, True),
        ("已得到我的批准，在副本进行", None, False),
        ("原件仅供参考，允许在新副本更换", None, False),
        ("原工程仅用于核对，另存就好", None, False),
        ("原始PCB只供参考，允许在副本补偿位置", None, False),
        ("请在新副本换型，原版不要覆盖", None, False),
        ("无需只给建议，请直接更换并保存到副本", None, False),
        ("不允许修改原来的工程，允许改副本", None, False),
    ],
)
def test_parallel_subjects_and_predicates(draft, tail, cap, readonly):
    scope = parse(draft, "换料 J1，" + tail)
    assert (scope["max_shift_mm"], scope["preview_only"]) == (cap, readonly)
    assert not scope["user_locked"] and not scope["clarifications"]


def test_switching_one_condition_changes_dynamic_eligibility(draft, tmp_path):
    studio = Studio(tmp_path / "reviews")
    text = "J1换件，禁止变更 USB 接口的位置与朝向"
    ranking = rank_fixture(studio, draft, text)
    scope = ranking["scope"]
    assert scope["max_shift_mm"] == 0
    assert any(b["action"] == "orientation" and b["prohibited"] for b in scope["basis"])
    with pytest.raises(ValueError, match=r"上限 0 mm.*至少补偿 0.300 mm"):
        select_fixture(studio, draft, ranking, "shift", approve_scope=True)
    plan = select_fixture(studio, draft, ranking, "direct", approve_scope=True)
    assert (
        plan["replacement"]["authorization"]["destination"]
        == plan["replacement"]["authorization"]["origin"]
    )
    studio.discard(plan["id"])
    near = rank_fixture(studio, draft, "J1允许换料，但位移上限0.299毫米")
    with pytest.raises(ValueError, match="还差 0.001 mm"):
        select_fixture(studio, draft, near, "shift", approve_scope=True)
    assert not studio._plans and not studio.root.exists()


def test_question_is_a_read_only_scenario_not_a_new_position_lock(draft):
    scope = parse(draft, "J1只想知道能否原位换型")
    assert scope["preview_only"] and scope["max_shift_mm"] is None
    assert any(b["effect"] == "hypothetical" for b in scope["basis"])
    assert not scope["clarifications"]
    scope = parse(draft, "J1只能原位换型，只想知道是否兼容")
    assert scope["preview_only"] and scope["max_shift_mm"] == 0


@pytest.mark.parametrize("text", ["J1不允许被替换", "不能替换原有的 J1", "J1的料号也不允许变化"])
def test_indirect_lock_is_enforced(draft, text):
    scope = parse(draft, text)
    assert scope["user_locked"] and any(b["effect"] == "part_lock" for b in scope["basis"])


def test_adjacent_identifiers_have_distinct_original_offsets(draft):
    text = "Ｊ １ 接口更换，保护 ＣＣ１ CC2，J1 最多移动 ０．３２ ㎜"
    basis = parse(draft, text)["basis"]
    assert [(b["subject"], b["text"]) for b in basis if b["action"] == "target"] == [
        ("J1", "Ｊ １"),
        ("J1", "J1"),
    ]
    assert [(b["subject"], b["text"]) for b in basis if b["action"] == "route"] == [
        ("CC1", "ＣＣ１"),
        ("CC2", "CC2"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "J1换型，那个东西也只能安装在原位置",
        "J1换件，某个器件的坐标绝不能改变",
        "J1不能乱动铜线，看看能不能换型",
        "J1的位置必须符合规定",
        "换J1，未经同意请不要动用任何写权限",
    ],
)
def test_unclear_strong_signal_requires_clarification_or_a_veto(draft, text):
    scope = parse(draft, text)
    assert scope["clarifications"] or scope["preview_only"] or scope["user_locked"]
