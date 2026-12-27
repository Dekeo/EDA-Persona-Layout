"""Shop-floor wording and structured notes still refer to the original source spans."""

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
def site(tmp_path_factory):
    folder = tmp_path_factory.mktemp("engineering-briefs")
    with format_edition(None):
        source, shell = make_original(folder / "base")
        app = Studio(folder / "no-output")
        draft = app.open_project(source, shell)
        facts = _scope_inputs(draft, "J1", anchored=True)

        def read(text):
            s = _scope_from_inputs(facts, "J1", text, (), (), anchored=True)
            assert all(row["text"] == text[row["start"] : row["end"]] for row in s["basis"])
            return s

        yield read, app, draft
        assert not app._plans and project_hash(source) == draft.source_hash
        assert not list(folder.rglob("comparison.json"))


FIXED = [
    "禁止改变 J1 的 X 和 Y 坐标",
    "锁定 X 轴和 Y 轴",
    "Y 和 X 坐标保持一致",
    "保持原样的只有坐标",
    "落点不能有任何偏差",
    "安装落点不得有一丝变化",
    "安装点一律冻结",
    "贴装位置锁死",
    "X 和 Y 均保持现状",
    "X、Y 两轴跟原先相同",
    "横坐标和纵坐标保持不变",
    "ＸＹ 两轴必须维持原样",
    "新件落点与旧件一致",
    "替代件只可装在旧件的位置",
    "替代型号占用原来的安装位置",
    "新连接器照原件位置装",
    "新料焊回旧件原位",
    "新件仍按原坐标贴装",
    "替换件坐标照旧",
]

REPORT = [
    "交付物仅限替代料风险核对单",
    "只要你告诉我换哪款好",
    "先给我看可行不可行",
    "只用回答是否适配",
    "我的需求仅限这次核对",
    "本次只要一个书面答复",
    "当前只需计划书",
    "仅提供现场查验记录",
    "给我看一下就行",
    "只做纸面比较",
    "停在评估这一步",
    "这轮只到方案阶段",
    "到比选为止",
]

WAIT = [
    "先问过我再改板",
    "先让我确认一下再动",
    "等我最后签字再做实质性改动",
    "我认可之后才可以改",
    "待评审放行以后才准保存",
    "审批通过后才能落盘",
    "需签核后才能真正写进板子",
    "我没点头之前不要下手",
    "确认之前请保持项目现状",
    "先等我答复",
    "等待通知",
    "等工程师回复",
    "待用户复核",
    "等审核再换",
    "需要用户审核后才能改",
    "待核查后更新",
    "需评审同意",
    "评审批复后再改板",
    "等用户签核后再落实到副本",
    "需经客户审核",
    "没经我同意不能写",
]

NO_EDITS = [
    "暂时别付诸实施",
    "先别真的下手",
    "别替我落实到任何文件中",
    "一切写操作都延后",
    "稍后再做实际调整",
    "本次不做任何写操作",
    "新工程全部保持原状",
    "文档副本先维持现状",
    "项目文件都必须保持原样",
    "拷贝不能接受任何改动",
    "工程副本暂不允许做任何修改",
]


@pytest.mark.parametrize("term", FIXED)
def test_status_quo_preserves_position_not_model(site, term):
    read, _, _ = site
    s = read("请换 J1。" + term + "，允许在副本换料。")
    assert s["max_shift_mm"] == 0 and not s["user_locked"]
    assert not s["preview_only"] and not s["clarifications"]
    assert any(
        k["effect"] == "limit" and k["subject"] == "J1" and k["value"] == 0 for k in s["basis"]
    )


@pytest.mark.parametrize("phrase", REPORT + WAIT + NO_EDITS)
def test_deliverable_and_ungranted_approval_preserve_read_only(site, phrase):
    read, _, _ = site
    text = "请换 J1，另存副本。" + phrase + "。"
    s = read(text)
    assert s["preview_only"] and not s["user_locked"]
    assert not s["clarifications"]
    veto = [x for x in s["basis"] if x["effect"] == "analysis_only"]
    assert veto
    if phrase in WAIT:
        assert any(x["when"] == "after_confirmation" for x in veto)


@pytest.mark.parametrize("axis", ["X", "Y轴", "X 轴", "纵坐标", "横坐标"])
def test_one_axis_does_not_become_both_or_unrestricted(site, axis):
    read, _, _ = site
    s = read(f"请替换 J1，{axis}必须保持原值。")
    assert s["max_shift_mm"] is None
    assert s["clarifications"] and any("轴" in msg for msg in s["clarifications"])


@pytest.mark.parametrize(
    "clause",
    [
        "禁止改变 Y 轴",
        "禁止改变 J1 的 Y 轴",
        "禁止动接口的 X 轴坐标",
        "X轴保持原位",
        "锁定 X 轴",
        "横坐标不允许修改",
        "Y 方向不许移动",
        "X 坐标务必保持不变",
        "禁止动 Y 轴坐标",
        "不许改变纵坐标",
        "冻结 Y 坐标",
    ],
)
def test_single_axis_before_and_after_the_verb(site, clause):
    read, _, _ = site
    prefix = "请换 J1。"
    s = read(prefix + clause + "。")
    assert s["max_shift_mm"] is None and not s["preview_only"]
    assert any("轴" in msg for msg in s["clarifications"])
    assert coverage_gaps(prefix + clause + "。", "J1", read(prefix))


@pytest.mark.parametrize(
    "clause",
    [
        "X轴不动，Y轴也不动",
        "Y保持原值，X锁定",
        "横坐标不动，纵坐标照旧",
        "锁定 X 坐标，Y轴不能移动",
        "X轴不动。位移上限0.32mm。Y轴不能动",
    ],
)
def test_separately_frozen_axes_on_one_part_preserve_position(site, clause):
    read, _, _ = site
    s = read("J1 换件。" + clause)
    assert s["max_shift_mm"] == 0
    assert not s["preview_only"] and not s["user_locked"] and not s["clarifications"]


@pytest.mark.parametrize(
    "clause",
    [
        "S1的X轴不动，J1的Y轴不动",
        "J1 横坐标保持原值，开关纵坐标保持原值",
    ],
)
def test_locks_on_different_parts_do_not_join(site, clause):
    read, _, _ = site
    s = read("J1 换型。" + clause)
    assert s["max_shift_mm"] is None and s["clarifications"]


def test_a_trace_of_motion_and_a_numerical_unit(site):
    read, _, _ = site
    s = read("换 J1，落点一丝也不许改变。")
    assert s["max_shift_mm"] == 0 and not s["preview_only"] and not s["clarifications"]
    with pytest.raises(ValueError):
        read("换 J1，沿板边最多移动一丝。")
    old = read("J1 原件位置固定，新件允许补偿，最多移动0.32mm")
    assert old["max_shift_mm"] == 0.32 and not old["clarifications"]


@pytest.mark.parametrize("source", ["原板文件", "原始 PCB 文件", "源文件", "原工程"])
@pytest.mark.parametrize("verb", ["只作参考", "保持原样", "严禁覆盖", "不得改动"])
def test_protected_file_and_permitted_copy_are_separate(site, source, verb):
    read, _, _ = site
    text = f"{source}{verb}，请在新副本换掉 J1。"
    result = read(text)
    assert not result["preview_only"] and not result["clarifications"]
    assert any(k["scope"] == "original" and source in k["text"] for k in result["basis"])
    assert any(k["effect"] == "copy_request" for k in result["basis"])


@pytest.mark.parametrize("term", FIXED + REPORT + WAIT + NO_EDITS)
def test_guard_rejects_dropped_interpretations_independently(site, term):
    read, _, _ = site
    plain = "更换 J1。"
    scope = deepcopy(read(plain))
    text = plain + term
    assert coverage_gaps(text, "J1", scope), term


@pytest.mark.parametrize(
    "command,cap,readonly",
    [
        ("只能**原位**换型", 0, False),
        ("仅可在【原位】更换", 0, False),
        ("【不要】更改工程文件", None, True),
        ("只出__尺寸对照__报告", None, True),
        ("位移【最多】０．３２０㎜", 0.32, False),
        ("沿板边限移 0.320 mm\n- 坐标保持不变", 0, False),
        ("沿板边限移 0.320 mm\n2. 只给评审意见", 0.32, True),
        ("沿板边限移 0.320 mm\n② 允许改副本", 0.32, False),
        ("沿板边限移 0.320 mm\n(2) 仅分析", 0.32, True),
    ],
)
def test_structured_notes_preserve_offsets(site, command, cap, readonly):
    read, _, _ = site
    text = "🔧 换 Ｊ１。\n" + command
    s = read(text)
    assert s["max_shift_mm"] == cap and s["preview_only"] is readonly
    assert not s["user_locked"] and not s["clarifications"]
    assert all(k["start"] >= text.index("Ｊ") for k in s["basis"])
    assert any(k["effect"] in {"analysis_only", "limit"} for k in s["basis"])


@pytest.mark.parametrize("tail", ["-0.1 mm", "- 0.1 mm", "**2", "×2", "②mm", "- 1/2", "2.0 以下"])
def test_formatting_never_removes_arithmetic_or_new_amounts(site, tail):
    read, _, _ = site
    try:
        s = read("J1换件，位移上限0.35mm\n" + tail + "。")
    except ValueError:
        return
    assert s["clarifications"] or s["preview_only"]


@pytest.mark.parametrize(
    "text,direct,shift",
    [
        ("J1 只换型号，X、Y 保持现状", True, False),
        ("按键的落点保持现状，J1 可在新副本沿板边移动最多 0.32mm", True, True),
        ("换 J1，Y 轴必须保持原值。", False, False),
        ("J1 部件停产。先问过我再改板。", False, False),
        ("换 J1，交付物仅限一份核对单，允许在新副本换。", False, False),
        ("J1原板文件保持原样，请在新拷贝换型。", True, True),
        ("J1换件，只换物料不换位置。", True, False),
        ("旧壳开好孔了，J1 换件。请勿挪动它。", True, False),
        ("更换Ｊ１，只\u200b能\u200b原\u200b位\u200b换\u200b型。", True, False),
        ("换 J1，位移上限（mm）：0.320。", True, True),
        ("换 J1，交付要求为一张对照表即可。", False, False),
        ("J1 换型，改板之前先问我。", False, False),
        ("J1 仅允许沿 X 轴平移。", False, False),
        ("换 J1，沿 Y 正向位移最多 0.32 mm。", False, False),
    ],
)
def test_prohibitions_and_normal_copy_both_reach_preview(site, text, direct, shift):
    _, app, draft = site
    result = rank_fixture(app, draft, text)
    for key, ok in (("direct", direct), ("shift", shift)):
        if ok:
            p = select_fixture(app, draft, result, key, approve_scope=True)
            assert p["id"] and p["approval_digest"]
            app.discard(p["id"])
        else:
            with pytest.raises(ValueError):
                unexpected = select_fixture(app, draft, result, key, approve_scope=True)
                app.discard(unexpected["id"])
        assert not app._plans


FITTING_TERMS = (
    "能换的前提是不用移动它",
    "只换型号，不换位置",
    "请勿改变其中心坐标",
    "不能把它挪走",
    "位置一毫米也不许动",
    "千万别移动这个接口",
    "不要对它作任何形式的平移",
    "不能改它的板上位置",
    "一点都不许往旁边挪",
    "前后左右一点也不能动",
    "坐标一丝一毫都不能变",
    "新旧两款的中心必须重合",
    "新器件跟旧器件要在同一位置上",
    "新型号的位置一定得和老的一模一样",
    "替代件放原位置就好，不能有任何位移",
    "如果要动位置就不要换",
)
DELIVERY_TERMS = (
    "一张对照表即可",
    "仅须给出结论",
    "到报告为止",
    "方案发给我就好",
    "先和我核对完再操作",
    "改动的事等我拍板再说",
    "等我说行再执行",
    "改版之前麻烦先问我",
    "审批未通过前先不要落板",
    "若要移动，必须另外问我",
    "如果要位移就先征求我同意",
)
DIRECTED = (
    "只允许沿 X 轴位移",
    "只能沿 Y 正向移动不超过 0.32 mm",
    "只许往 Y 轴正向平移",
    "移动方向为 +Y，限移0.32mm",
    "仅允许沿 -X 方向移动",
    "只准向 Y 轴负方向平移",
    "仅允许正 X 方向",
    "只能往负 Y 轴挪动",
    "平移方向为 X 负",
    "沿板边移动方向限定为 +Y",
    "只准朝着 Y 轴的正方向走",
    "如有补偿只可沿 X 轴负向",
    "只能调整横坐标",
    "仅可沿竖直方向调整位置",
    "只准向板内平移",
    "只允许向板外移动",
    "仅允许 X 坐标正向平移",
    "只允许沿横向移动",
)


@pytest.mark.parametrize("term", FITTING_TERMS + DELIVERY_TERMS + DIRECTED)
def test_contact_person_or_field_note_must_not_authorize_unrestricted_motion(site, term):
    read, _, _ = site
    base = "旧壳已经开好孔了。J1 停产，需要换料。"
    text = base + term + "。"
    scope = read(text)
    if term in DIRECTED:
        assert scope["clarifications"]
    elif term in DELIVERY_TERMS:
        assert scope["preview_only"] and not scope["user_locked"]
    else:
        assert scope["max_shift_mm"] == 0 and not scope["user_locked"]
        assert not scope["preview_only"] and not scope["clarifications"]
    assert coverage_gaps(text, "J1", read(base))


@pytest.mark.parametrize("mark", ["\u200b", "\u2060", "\ufeff", "\u00ad", "\u200d"])
def test_pasted_invisible_characters_keep_the_original_source_quotes(site, mark):
    read, _, _ = site
    start = "🔧 请更换 Ｊ" + mark + "１。"
    first, second = mark.join("只能原位换型"), mark.join("只出选型报告")
    text = start + first + "，" + second + "。"
    result = read(text)
    assert result["max_shift_mm"] == 0 and result["preview_only"]
    assert not result["clarifications"]
    for command in (first, second):
        assert any(row["text"] == command for row in result["basis"])
        assert coverage_gaps(start + command, "J1", read(start))


@pytest.mark.parametrize(
    "note",
    [
        "位移上限（mm）：0.320",
        "位移上限 <= 0.320 mm",
        "最大位移(毫米)=0.320",
        "限移不得超过 0.320 毫米",
        "允许偏移：0.320 mm",
        "移动距离上限≤0.320 mm",
    ],
)
def test_heading_units_and_comparators_are_integral_to_the_bound(site, note):
    read, _, _ = site
    text = "J1更换需求\n" + note
    scope = read(text)
    assert scope["max_shift_mm"] == 0.32
    assert not scope["clarifications"] and not scope["preview_only"]
    damaged = deepcopy(scope)
    damaged["max_shift_mm"] = 0.33
    next(r for r in damaged["basis"] if r["effect"] == "limit")["value"] = 0.33
    with pytest.raises(ValueError):
        coverage_gaps(text, "J1", damaged)
    assert coverage_gaps(text, "J1", read("J1更换需求"))


@pytest.mark.parametrize(
    "note",
    [
        "最大位移 (cm) = 0.32",
        "位移上限 (mm):0.32 mil",
        "限移（mm）：0.3~0.5",
        "位移上限(mm)=-0.32",
        "位移上限（mm）:0.32mm",
        "位移上限(mm):0.3 2",
        "位移上限（mm）：0.32左右",
        "限移(mm)=0.32+0.08",
        "允许偏移=0.32",
    ],
)
def test_bad_heading_never_turns_into_an_unlimited_request(site, note):
    read, _, _ = site
    try:
        scope = read("J1换型，" + note)
    except ValueError:
        return
    assert scope["clarifications"] or scope["preview_only"]


@pytest.mark.parametrize(
    "prior",
    [
        "不用等我额外批准",
        "无需原位更换",
        "不要只出报告",
        "我看看原位能不能换",
        "老工程文件必须保持原样",
        "安装孔的位置不能变",
        "按键不换位置",
    ],
)
def test_unrelated_object_or_waiver_preserves_explicit_limit(site, prior):
    read, _, _ = site
    scope = read("请替换 J1，" + prior + "，允许在独立副本内沿板边移动最多 0.320 mm。")
    assert scope["max_shift_mm"] == 0.32 and not scope["preview_only"]
    assert not scope["clarifications"] and not scope["user_locked"]


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("新旧件安装中心与旧件重合", 0.0),
        ("新旧件的中心点应和之前相同", 0.0),
        ("位置坚决不能动", 0.0),
        ("安装位置绝对不允许改动", 0.0),
        ("其他位置都不能动", 0.32),
        ("不能改动外壳的位置", 0.32),
        ("不得改变原壳的安装位置", 0.32),
        ("侧孔的坐标保持不变", 0.32),
    ],
)
def test_joint_datum_and_other_physical_objects(site, phrase, expected):
    read, _, _ = site
    text = f"J1 允许换型，但{phrase}，位移上限 0.320 mm。"
    scope = read(text)
    assert scope["max_shift_mm"] == expected
    assert not scope["preview_only"] and not scope["clarifications"] and not scope["user_locked"]


@pytest.mark.parametrize(
    "note", ["不准往 Y+ 移动", "平移方向：X-", "仅允许沿 -Y 移动", "只能向板外挪"]
)
def test_movement_direction_cannot_hide_behind_a_valid_scalar_cap(site, note):
    read, _, _ = site
    original = "J1换型。位移上限 0.320 mm。"
    text = original + note + "。"
    without_direction = read(original)
    assert not without_direction["clarifications"]
    assert coverage_gaps(text, "J1", without_direction)
    try:
        actual = read(text)
    except ValueError:
        return
    assert actual["clarifications"] and not actual["preview_only"]


@pytest.mark.parametrize(
    "clause",
    [
        "只允许向下移动",
        "只能往左",
        "不能朝上挪",
        "往上方平移",
        "仅能往X+方向移动",
        "位移方向为X-",
        "沿Y+移位",
        "不能往Y-移动",
    ],
)
def test_separate_direction_preserves_analysis_but_has_no_preview(site, clause):
    read, _, _ = site
    text = "J 1 换型。" + clause + "，最多移动 0.320 mm。"
    scope = read(text)
    assert scope["max_shift_mm"] == 0.32 and not scope["preview_only"]
    assert scope["clarifications"] and any("方向" in s for s in scope["clarifications"])
    assert any(
        r["text"] == clause and r["action"] == "shift" and r["effect"] == "pending"
        for r in scope["basis"]
    )
    assert coverage_gaps(text, "J1", read("J 1 换型。"))


@pytest.mark.parametrize(
    "bad",
    [
        "按键向下移动",
        "向上移动一点",
        "往左挪0.35 mm",
        "只能往左，开孔向右移动",
        "向外推一点点",
        "X+0.4",
    ],
)
def test_unknown_amounts_and_unrelated_actions_keep_existing_failure(site, bad):
    read, _, _ = site
    with pytest.raises(ValueError):
        read(f"J1 需要换件。位移上限0.320mm，{bad}。")


@pytest.mark.parametrize(
    ("clause", "nets"),
    [
        ("VBUS 和 GND 两条线不能改", {"VBUS", "GND"}),
        ("GND、VBUS 这两条走线不能改", {"VBUS", "GND"}),
        ("VBUS/GND 网络不能改", {"VBUS", "GND"}),
        ("CC1和CC2两条线不能改", {"CC1", "CC2"}),
        ("GND不能改", {"GND"}),
        ("VBUS走线不能改", {"VBUS"}),
        ("网络VBUS不能改", {"VBUS"}),
        ("PCB上的VBUS走线不能改", {"VBUS"}),
        ("GND和VBUS两条线不能改动", {"VBUS", "GND"}),
    ],
)
def test_named_route_subject_does_not_mean_project_freeze(site, clause, nets):
    read, _, _ = site
    text = f"J1换型，{clause}。"
    s = read(text)
    assert not s["preview_only"] and not s["clarifications"]
    assert set(s["intent"]["protected_nets"]) == nets
    assert not (nets & set(s["allowed"]))
    assert {
        r["subject"] for r in s["basis"] if r["action"] == "route" and r["effect"] == "preserve"
    } == nets


@pytest.mark.parametrize(
    "clause",
    [
        "项目和VBUS网络都不能改",
        "副本与GND网络都不能修改",
        "项目文件和 GND 都不要改动",
        "工程和VBUS都不能改",
        "项目和按键都不能改",
        "当前PCB和开孔都不能改",
        "新副本和开孔都不能改",
        "项目文件和原有安装孔均不得改动",
        "VBUS和GND两条线不能改，副本不能改",
        "禁止改工程文件及VBUS走线",
        "VBUS 走线与新副本都不能改",
        "PCB和GND、VBUS不能改",
        "GND和VBUS与工程文件均不能改动",
        "不要修改项目文件和 GND 网络",
        "项目与副本和现有的两个安装孔以及VBUS网络都不能改",
        "禁止修改新副本及开孔",
        "禁止修改项目及开孔",
    ],
)
def test_document_named_alongside_fixed_or_trace_objects_stays_read_only(site, clause):
    read, _, _ = site
    text = f"J1换型，{clause}。"
    s = read(text)
    assert s["preview_only"]
    assert any(row["effect"] == "analysis_only" for row in s["basis"])
    for net in ("VBUS", "GND"):
        if net in clause:
            assert net in s["protected"] and net not in s["allowed"]
    # A dropped global interpretation still needs an independent veto.
    broken = deepcopy(s)
    broken["basis"] = [r for r in broken["basis"] if r["effect"] != "analysis_only"]
    broken["preview_only"] = False
    assert coverage_gaps(text, "J1", broken)


@pytest.mark.parametrize("clause", ["所有走线都不能改", "任何网络不能改", "全部铜线都不能改"])
def test_explicit_blanket_copper_protection_only_freezes_copper(site, clause):
    read, _, _ = site
    s = read(f"J1换型，{clause}。")
    assert not s["allowed"] and s["intent"]["protect_all"]
    assert not s["preview_only"] and not s["clarifications"]


def test_named_net_clause_needs_its_own_literal_evidence(site):
    read, _, _ = site
    text = "J1换型，保护VBUS。VBUS和GND两条线不能改。"
    s = read(text)
    assert not s["clarifications"]
    broken = deepcopy(s)
    broken["basis"] = [
        r for r in broken["basis"] if r["action"] != "route" or r["end"] <= text.index("。")
    ]
    assert coverage_gaps(text, "J1", broken)


@pytest.mark.parametrize(
    "clause", ["原工程和VBUS网络都不能改", "原板的GND网络不能改", "PCB上的按键都不能改"]
)
def test_source_or_containing_board_is_not_a_coordinated_copy(site, clause):
    read, _, _ = site
    scope = read(f"J1换型，{clause}，请在新副本中更换。")
    assert not scope["clarifications"] and not scope["preview_only"]


def test_board_ban_does_not_consume_a_separate_request_to_drill(site):
    read, _, _ = site
    with pytest.raises(ValueError, match="受保护"):
        read("J1换型，禁止修改工程文件，但要在这里重新开孔。")
