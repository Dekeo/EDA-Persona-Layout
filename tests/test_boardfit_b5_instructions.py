"""Replacement, position and write permission are three distinct decisions."""

import pytest

from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import fixture_pair, rank_fixture, select_fixture
from eda_persona_layout.boardfit.replacement import _scope
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio


@pytest.fixture(scope="module")
def draft(tmp_path_factory):
    root = tmp_path_factory.mktemp("briefs")
    with format_edition(None):
        yield Studio(root / "reviews").open_project(*make_original(root / "source"))


def parse(draft, text):
    return _scope(draft, "J1", text, (), (), anchored=True)


@pytest.mark.parametrize(
    "text",
    [
        "J1已停产，只能原位换型，沿用壳体",
        "J1已停产，只能原位换型并沿用壳体",
        "J1已停产，只能原位换型且保持开孔不变",
        "沿用旧壳并且 J1 必须原位更换",
        "壳体照旧，同时Ｊ１ 只 允许 在 原位置 进行 换料！",
        "固定按键，J1的坐标必须保持不变并沿用原壳",
        "J1保持原位并更换为BF-1001，沿用旧壳",
        "换型时J1的安装坐标不得改变，机壳照旧",
        "J1只能原地换件\n并保留开孔，位移上限为0.32毫米",
        "J1停产，按键位置不变且仅允许原位替换",
        "位移上限为0.4mm，沿用壳体且J1只能原位换型，最多挪0.2mm",
        "J1停产，若要换就只能原位，不能动开孔",
        "J1位移上限是0毫米；同时保持灯窗位置不动",
        "J1 退市，旧壳和开孔都保留，原位换型",
        "J1仅原位换型，同时开孔尺寸保持不变",
        "J1只能原位换型并且开孔的位置不变",
        "J1 原位换料，禁止扩大开孔",
    ],
)
def test_position_limit_is_local_to_the_selected_component(draft, text):
    scope = parse(draft, text)
    assert scope["max_shift_mm"] == 0.0
    assert not scope["user_locked"] and not scope["preview_only"]
    assert not scope["clarifications"]


@pytest.mark.parametrize(
    "text",
    [
        "J1停产了，只出分析报告",
        "J1停产了，只出报告",
        "J1停产了，暂时不动板子",
        "J1停产了，先告诉我兼不兼容，暂时不做修改",
        "J1停产了，不要落地任何改动",
        "J1停产了，只读，先列下有哪些问题",
        "J1需要替代件，这次只给我一份报告",
        "J1，仅分析，不写入",
        "J1 先别改板",
        "J1换型，暂不执行任何修改",
        "只要一份兼容性评估报告，看看J1行不行",
        "先不要对 PCB 做任何改动，检查 J1",
        "J1停产，板子先别动",
        "J1 停产；请勿在工程里进行修改",
        "J1，只　提　供\n一 份 分 析 报 告",
        "J1能换吗？本轮仅需给出评估结论",
        "J1停产了，先不要改动任何文件",
        "J1换型，只出报告，同时立即保存改版副本",
        "立即保存副本，不过这次只允许分析 J1",
    ],
)
def test_global_nonwriting_intent(draft, text):
    assert parse(draft, text)["preview_only"] is True


@pytest.mark.parametrize(
    "text,cap",
    [
        ("开孔位置不变，允许 J1 在 0.32 mm 上限内补偿", 0.32),
        ("开孔位置不变且 J1 位移不超过 0.32 mm", 0.32),
        ("按键位置不变，J1可以换型", None),
        ("J1 的开孔坐标保持不变，允许 J1 换型", None),
        ("S1的坐标不变并允许J1更换", None),
        ("J1 无需原位换型，位移不超过 0.32 mm", 0.32),
        ("J1 不用在原地换型，最多移动0.32mm", 0.32),
        ("J1 不要求原位更换且沿用壳体，位移最多0.4毫米，最多移0.32mm", 0.32),
        ("J1 请生成报告，并允许在新副本中换型", None),
        ("不移动按键，只允许 J1 换型", None),
        ("板框暂时不做修改，J1停产了", None),
        ("J1 不要只给我报告，允许换型并另存副本", None),
        ("J1 并非只读，允许保存新副本", None),
        ("J1 停产，不写入原工程，只允许改副本", None),
        ("J1 换型，不要保存报告，允许修改副本", None),
        ("J1 换型，不改板框，禁止改动 VBUS", None),
    ],
)
def test_limits_do_not_leak_across_objects_or_negation(draft, text, cap):
    scope = parse(draft, text)
    assert scope["max_shift_mm"] == cap
    assert not scope["preview_only"] and not scope["user_locked"]
    assert not scope["clarifications"]


@pytest.mark.parametrize(
    "text",
    [
        "J1只能原位换型，但又必须移动J1",
        "J1停产，禁止原位更换",
        "换料前请确认，禁止 J1 原位换型",
        "J1和按键都要核对，更换时不能移动它",
        "J1停产，那个位置不变，允许换件",
        "J1和按键都要复核，它的位置必须不变",
        "J1必须原位换型且必须移动0.15毫米",
        "J1仅在原位置换件，但又要求改变位置",
        "J1停产，先不要换掉它",
        "只能原位换型并沿用壳体",
    ],
)
def test_conflicts_keep_evidence_but_no_write_authority(draft, tmp_path, text):
    studio = Studio(tmp_path / "review")
    ranking = rank_fixture(studio, draft, text)
    assert ranking["scope"]["clarifications"]
    assert not ranking["counts"]["eligible"] and ranking["recommended"] is None
    direct = next(c for c in ranking["candidates"] if c["key"] == "direct")
    assert direct["states"]["direct"]["ok"] and direct["issues"]
    plan = studio.plan_replacement(
        draft, text, ref="J1", **fixture_pair("direct"), approve_scope=True
    )
    assert not plan["id"] and "approval_digest" not in plan
    assert not studio._plans and not studio.root.exists()


def test_zero_and_read_only_together_preserve_compatibility_findings(draft, tmp_path):
    studio = Studio(tmp_path / "review")
    data = rank_fixture(studio, draft, "J1只能原位换型并沿用壳体，这次只出报告")
    assert data["scope"]["max_shift_mm"] == 0 and data["scope"]["preview_only"] is True
    cards = {c["key"]: c for c in data["candidates"]}
    assert cards["direct"]["states"]["direct"]["ok"]
    assert cards["direct"]["status"] == "review"
    assert cards["direct"]["label"] == "只读分析"
    assert cards["direct"]["metrics"]["displacement_mm"] == 0
    assert cards["shift"]["status"] == "blocked"
    assert any(
        "位移上限" in i["message"] and "开孔" in i["message"] for i in cards["shift"]["issues"]
    )
    assert not data["recommended"] and not data["counts"]["eligible"]
    for key in cards:
        with pytest.raises(ValueError, match="只读"):
            select_fixture(studio, draft, data, key, approve_scope=True)
    assert not studio._plans and not studio.root.exists()


@pytest.mark.parametrize(
    "text,cap,read_only",
    [
        ("沿用面板；Ｊ１仅能在原地替换，同时固定灯窗", 0, False),
        ("J1 这颗料必须换，但请保持它原来的坐标", 0, False),
        ("换掉 J1、外壳位置不变、J1位移上限：０．３２ｍｍ", 0.32, False),
        ("按钮不能挪，J1最多可移动 0.320 mm", 0.32, False),
        ("J1 需要备选，固定开孔，不能更改安装孔和按键的位置", None, False),
        ("不要动原始工程，J1 在测试副本中可换料", None, False),
        ("按键和灯窗原位不动，J1 照常替换", None, False),
        ("J1 断供，先给份报告就够了", None, True),
        ("J1可更换吗？本次仅做可行性评审", None, True),
        ("J1停产了，现阶段仅需输出一个分析报告", None, True),
        ("J1，请先别让软件写盘", None, True),
        ("J1 停产，先不对电路板作出任何修改", None, True),
        ("旧壳别动，J1只能按原坐标替换，只要检测报告就行", 0, True),
        ("J1换型，沿用外壳\n只能原地换件", 0, False),
        ("只许更换J1型号，不允许移动J1", 0, False),
        ("J1允许换料，但不许移动", 0, False),
        ("J1和按键的位置都不变，沿用壳体", 0, False),
        ("J1 调整型号，位置绝对不能动", 0, False),
        ("J1可以更换，不得修改PCB板框", None, False),
        ("J1换型，不要改电路板的安装孔", None, False),
        ("J1 需要新件，不要保存到原始工程，允许另存", None, False),
        ("J1先不要把任何修改写入工程", None, True),
        ("J1 只想拿到一份兼容性评估报告", None, True),
        ("J1 暂时不允许进行任何修改", None, True),
        ("J1最多可以挪动0.320毫米，仅用作预览", 0.32, True),
        ("固定安装孔、J1的安装位置不能动", 0, False),
        ("按键位置不变且J1坐标应保持不变", 0, False),
        ("J1原位换型不是必须的，位移至多0.32毫米", 0.32, False),
        ("J1只能原位换型不需要改变外壳", 0, False),
        ("J1无须原位换型，位移不得超过0.32mm", 0.32, False),
        ("J1不一定要原地换件，位移至多0.32mm", 0.32, False),
        ("J1不局限于原位换件，平移距离上限为 0.32 mm", 0.32, False),
        ("Ｊ　１要替换／无论如何必须在原来的位置上完成更换", 0, False),
        ("侧孔固定，J1允许替换但不得平移", 0, False),
        ("J1这款快断供了，现在只想收到一份检查清单", None, True),
        ("J1换件，这回只给我一个结论，其他等我确认", None, True),
        ("J1换型，原工程只读，在新副本里更换", None, False),
        ("J1更换，不要动板子上的按键", None, False),
        ("J1 换型，报告仅供参考，可生成改版副本", None, False),
        ("J1请勿仅给报告，允许保存工程", None, False),
        ("J1先做评估，不要动任何东西", None, True),
        ("J1禁止对当前工程进行变更", None, True),
        ("J1要替换，位移上限为零，保持开孔", 0, False),
        ("保持开孔，J1位移上限=0", 0, False),
        ("J1停产，同位置更换，继续用原来的外壳", 0, False),
        ("新插座必须装在J1原来的位置上，保持旧壳", 0, False),
        ("J1要换型，别让接口移位", 0, False),
        ("换掉 J1，不能有任何的位移", 0, False),
        ("把J1换为BF-1001，并且不能移动它", 0, False),
        ("不限定J1原位更换，只需位移不超过0.32毫米", 0.32, False),
        ("不要求 J1 在原地替换，最大位移0.32mm", 0.32, False),
        ("只保护J1的开孔位置，其他按正常换型", None, False),
        ("只需要一份关于J1的分析报告", None, True),
        ("J1先别改动PCB文件", None, True),
        ("只出一份J1的兼容性报告", None, True),
        ("请只针对J1做评估", None, True),
        ("J1暂不进行任何设计变更", None, True),
        ("J1要换，先不对原理图和PCB做任何修改", None, True),
        ("J1停产，禁止改动电路板上的安装孔", None, False),
        ("原板只读，允许在副本更换J1", None, False),
        ("不需要只出报告，允许保存新副本并更换J1", None, False),
        ("对 J1 不要仅做评估，允许保存副本，面板保持原样", None, False),
        ("J1换型，面板先别动，允许另存副本", None, False),
        ("面板和灯窗保持不变，J1原位换料", 0, False),
        ("面板保持原样。J1这次只给结论", None, True),
        ("J1可以换吗？电路板保持原样", None, True),
    ],
)
def test_independent_wording_variations(draft, text, cap, read_only):
    scope = parse(draft, text)
    assert scope["max_shift_mm"] == cap
    assert scope["preview_only"] is read_only
    assert not scope["user_locked"] and not scope["clarifications"]


def test_protected_list_is_neither_global_veto_nor_permission_to_redraw(draft):
    scope = parse(draft, "原壳保留，J1换型，禁止修改板框、布线和开孔")
    assert scope["allowed"] == [] and scope["intent"]["protect_all"]
    assert not scope["preview_only"] and not scope["user_locked"]


@pytest.mark.parametrize("text", ["J1禁止更换", "请勿替换 J1", "只允许原位换型，但不能更换J1"])
def test_part_prohibition_survives_motion_extraction(draft, text):
    scope = parse(draft, text)
    assert scope["user_locked"] and not scope["preview_only"]


@pytest.mark.parametrize("text", ["只给我一份报告", "先别改板", "暂时不做修改"])
def test_no_target_veto_does_not_need_an_inferred_write_target(draft, tmp_path, text):
    studio = Studio(tmp_path / "trial")
    ranking = rank_fixture(studio, draft, text)
    assert ranking["scope"]["preview_only"] and ranking["scope"]["clarifications"]
    assert not ranking["counts"]["eligible"]
    assert any(c["metrics"] for c in ranking["candidates"])
    with pytest.raises(ValueError, match="只读"):
        select_fixture(studio, draft, ranking, "direct", approve_scope=True)
    assert not studio._plans and not studio.root.exists()


@pytest.mark.parametrize(
    "text",
    [
        "J1只能原位换型并且开孔的宽度必须扩大",
        "保留外壳同时需要开孔，J1换型",
        "移动J1开孔，其他位置不变",
        "J1换件，允许移动面板",
        "为J1更换面板，沿用原壳",
    ],
)
def test_aperture_noun_handling_never_allows_a_new_cutout(draft, text):
    with pytest.raises(ValueError, match="受保护"):
        parse(draft, text)
