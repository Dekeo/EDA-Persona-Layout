"""Metric ceilings bind only to a known part, never to an ambiguous datum."""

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
def board(tmp_path_factory):
    root = tmp_path_factory.mktemp("limits")
    with format_edition(None):
        source, shell = make_original(root / "sample")
        studio = Studio(root / "unused")
        draft = studio.open_project(source, shell)
        facts = _scope_inputs(draft, "J1", anchored=True)

        def parse(text):
            return _scope_from_inputs(facts, "J1", text, (), (), anchored=True)

        yield parse, studio, draft
        assert project_hash(source) == draft.source_hash
        assert not studio._plans and not list(root.rglob("comparison.json"))


HEADINGS = [
    "板上最多允许让",
    "板上最多能让位",
    "板上给这个连接器至多让",
    "最多只能移动",
    "最大允许平移",
    "最多只可挪",
    "位移最多不超过",
    "移动距离的最大值为",
    "移动距离不能多于",
    "位移的上限为",
    "位移必须小于等于",
    "偏移量不得超出",
    "沿着板边的位移上限",
    "沿着板边方向的位移上限",
    "沿 PCB 板边的补偿限值为",
    "沿板边缘的位移上限",
    "沿板边允许最大位移",
    "最多可以沿着板边方向移动",
    "最多允许顺着板边让出",
    "最大允许沿边挪动",
    "至多沿板边补偿",
    "沿板边方向的补偿量上限",
    "让位最多不能超过",
]


@pytest.mark.parametrize("heading", HEADINGS)
@pytest.mark.parametrize(
    "number,expected", [("0毫米", 0.0), ("零点三二毫米", 0.32), ("０．０００００１㎜", 0.000001)]
)
def test_ceiling_keeps_units_and_raw_substring(board, heading, number, expected):
    parse, _, _ = board
    text = f"J1换型，{heading} {number}，保留外壳。"
    s = parse(text)
    assert s["max_shift_mm"] == expected
    assert not s["preview_only"] and not s["user_locked"] and not s["clarifications"]
    assert any(
        r["subject"] == "J1"
        and r["action"] == "shift"
        and r["effect"] == "limit"
        and r["value"] == expected
        and r["unit"] == "mm"
        and number in r["text"]
        and text[r["start"] : r["end"]] == r["text"]
        for r in s["basis"]
    )


@pytest.mark.parametrize("heading", HEADINGS)
def test_independent_signal_survives_erased_ceiling(board, heading):
    parse, _, _ = board
    scope = deepcopy(parse("J1换料"))
    text = f"J1换料，{heading}0.32mm。"
    gaps = coverage_gaps(text, "J1", scope)
    assert gaps and any(g["action"] == "shift" for g in gaps)


@pytest.mark.parametrize(
    "head", ["最多让", "最大允许让位", "让位最多不能超过", "位移不超过", "移动最多"]
)
@pytest.mark.parametrize(
    "invalid",
    [
        "0.3",
        "0.3cm",
        "0.3 米",
        "0.3′",
        "1mm^2",
        "0.31mm/s",
        "0.3每边",
        "0.3mm每边",
        "0.32mm 的一半",
        "0.32mm 的 75%",
        "0.32mm 的三分之二",
        "0.32毫米再减去0.1",
        "0.31mm 及以上",
        "0.31mm 每一个方向",
        "0.30毫米/侧",
        "0.3mm²",
        "0.3％",
        "5丝",
        "0.3--0.4",
        "0.31mm + 0.05",
        "0.30mm～0.34mm",
        "未知",
    ],
)
def test_unusable_limit_cannot_become_unlimited_permission(board, head, invalid):
    parse, _, _ = board
    try:
        s = parse("J1更换，" + head + invalid + "。")
    except ValueError as exc:
        assert "位移" in str(exc) or "尺寸" in str(exc)
    else:
        assert s["clarifications"]


@pytest.mark.parametrize("subject", ["板边", "壳体", "面板", "开孔", "按键", "S1"])
def test_unclear_object_needs_a_direction_or_an_explicit_recipient(board, subject):
    parse, _, _ = board
    s = parse(f"J1停产，{subject}位移上限 0.32 mm")
    assert s["clarifications"]
    assert s["max_shift_mm"] is None
    assert any(r["effect"] == "pending" and not r["explicit"] for r in s["basis"])


@pytest.mark.parametrize(
    "tail",
    [
        "板上可让0.2cm",
        "沿边最多0.3",
        "0.1 cm以内",
        "只给接口0.31inch",
        "余量为1′",
        "板上仅留0.2 米",
        "给接口0.22unknown",
        "沿板边最多二十丝",
        "让位余量为0.3％",
        "沿边可调1/4in",
        "板上可让0.2英寸",
        "仅留0.2mm/s",
    ],
)
def test_second_quantity_is_not_hidden_by_an_earlier_cap(board, tail):
    parse, _, _ = board
    text = f"J1换件，位移最多0.32mm，{tail}。"
    baseline = parse("J1换件，位移最多0.32mm")
    assert any(r["effect"] == "limit" for r in baseline["basis"])
    gaps = coverage_gaps(text, "J1", baseline)
    assert any(g["action"] == "shift" and g["start"] >= text.index(tail) for g in gaps)
    try:
        s = parse(text)
    except ValueError as exc:
        assert "位移" in str(exc) or "尺寸" in str(exc)
    else:
        assert s["clarifications"]


@pytest.mark.parametrize(
    "label",
    [
        "第2页",
        "10个焊盘",
        "接口为 USB 2.0",
        "请保护CC1和CC2",
        "保持CC1和CC2",
        "型号 BF-1002",
        "属于A4原理图",
        "电源5V",
    ],
)
def test_numbers_on_a_drawing_or_a_pin_are_not_offsets(board, label):
    parse, _, _ = board
    s = parse("J1最大允许位移0.32mm，" + label + "。")
    assert s["max_shift_mm"] == 0.32 and not s["clarifications"] and not s["preview_only"]
    if "CC1" in label:
        assert {"CC1", "CC2"} <= set(s["protected"])
        assert not {"CC1", "CC2"} & set(s["allowed"])


@pytest.mark.parametrize(
    "ask",
    [
        "能不能用 BF-1002？",
        "可不可以换成 BF-1002？",
        "我能否采用 BF-1002？",
        "能不能使用 BF-1002，还需要补哪些证据？",
        "能不能选用 BF-1002，仅输出分析报告。",
    ],
)
def test_an_inquiry_is_not_a_model_exclusion(board, ask):
    parse, _, _ = board
    s = parse("J1换料，" + ask)
    assert s["preview_only"] and not s["excluded_models"] and not s["user_locked"]
    denied = parse("J1换料，不能用 BF-1002")
    assert denied["excluded_models"] == ["BF-1002"] and not denied["preview_only"]


QUESTION = "这个接口停产了，壳体开孔不改，板上最多允许让 0.32 mm。我能不能用这个替代料，还差什么才能下结论？"


@pytest.mark.parametrize(
    "text,cap,only,direct,shift",
    [
        (QUESTION, 0.32, True, False, False),
        ("J1更换，沿着板边的位移上限 0.320 mm", 0.32, False, True, True),
        ("J1更换，沿板边最多允许让 0.299 mm", 0.299, False, True, False),
        ("J1最多只能移动0.000001mm，允许在新副本补偿", 0.000001, False, True, False),
        ("J1最多允许让位0.35mm但只能原位替换", 0.0, False, True, False),
        ("J1 停产，位移最多 0.32mm，实际补偿量限值为 0.29mm", 0.29, False, True, False),
        ("J1 位移上限 0.32mm，我能不能用这个替代料，还缺哪些测量？", 0.32, True, False, False),
        ("J1换料，原件只读，请在副本最多让位 0.32毫米", 0.32, False, True, True),
    ],
)
def test_restrictions_reach_preview(board, text, cap, only, direct, shift):
    _, studio, draft = board
    ranking = rank_fixture(studio, draft, text)
    scope = ranking["scope"]
    assert scope["max_shift_mm"] == cap and scope["preview_only"] is only
    assert not scope["clarifications"]
    for key, ok in (("direct", direct), ("shift", shift)):
        if ok:
            p = select_fixture(studio, draft, ranking, key, approve_scope=True)
            assert p["approval_digest"]
            studio.discard(p["id"])
        else:
            with pytest.raises(ValueError):
                select_fixture(studio, draft, ranking, key, approve_scope=True)
        assert not studio._plans
