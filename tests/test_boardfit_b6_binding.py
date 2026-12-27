"""Word order must not move a protection from the file to the port, or vice versa."""

import pytest

from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import rank_fixture, select_fixture
from eda_persona_layout.boardfit.replacement import _scope
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    root = tmp_path_factory.mktemp("permission-clauses")
    with format_edition(None):
        project, shell = make_original(root / "sample")
        studio = Studio(root / "no-saves")
        opened = studio.open_project(project, shell)
        before = project_hash(project)
        yield studio, opened
        assert before == project_hash(project)
        assert not studio._plans and not list(root.rglob("comparison.json"))


POSITION = [
    "外壳沿用，J1换料得在原地完成",
    "换料可以，但是别让这个连接器偏离原来的安装位置，目标 J1",
    "换型时不准让 J1 偏离旧的贴装位置",
    "更换Ｊ１时，请勿使该接口偏离原安装坐标。",
    "J1可以换料，不能让新件离开原来的位置",
    "请替换 J1，新的 X、Y 坐标都得一样",
    "J1 换料，安装点得与原来完全重合",
    "J1的换型必须在原位完成",
    "这个接口要换为新件，J1 的原位保留",
    "外壳维持原样，J1替代得在原位置进行",
    "可以替换 J1，禁止这只插座脱离原安装点",
    "J1换型时请勿使新连接器偏离原来的安装点",
    "允许更换 J1，但是新接口不得脱离旧坐标",
]

PAUSE = [
    "J1可以更换，项目文件暂时一律不许动",
    "J1要换料，这些工程文件目前都不能改。",
    "J1换型，副本现在均不许修改",
    "J1要换型号。改板工作暂停，给出模拟结果",
    "更换 J1，实际改板先搁置",
    "J1的选型重新核验，项目修改工作暂缓。",
    "J1要换，副本里的改动一律暂停",
    "J1换型，先不要把这次替换应用到工程里",
    "别将 J1 的更换写回项目文件，先看影响",
    "暂时不要把这个接口的换料落实到工程副本中，J1停供了",
    "请换型 J1，整板这回还是别碰",
    "J1换料，工程文件现在还不许编辑",
    "请看下 J1 换件，保存副本这一步先缓一缓",
    "允许在副本更换 J1，更新 PCB 先放一放",
    "J1停产，生成副本的工作先暂停",
    "J1 可以替换，写入计划暂缓执行",
    "J1更换，禁止把此次更换应用到工程中",
    "J1换型，禁止把 J1 换型应用到工程中",
    "J1换料，禁止把更换J1的方案写入项目文件",
    "J1换件，暂时别将新的方案落实到副本里",
    "J1换料，先不要将你的改动实施到PCB上",
    "J1换型，但不要把替换件应用到项目文件",
    "J1已停供，先等评审完成再实施",
    "J1已停供，得等我回复再调整",
    "J1停产，等客户回复后才能保存",
    "J1换料，批准之前只核查资料",
    "J1替换，只要J1在新副本中的报告",
    "J1停产，仅作更换 J1 在工程副本中的影响清单",
    "不要把 J1 的换型应用到 PCB 上",
    "J1停产，先不要应用更换方案到副本",
    "J1更换，暂时禁止将上述调整应用到任何项目中",
    "J1已停供，麻烦只给出替换风险和开孔偏差的列表",
    "更换J1，仅出一份开孔误差的对照表",
]

ALLOWED = [
    "J1可换，原项目文件暂时一律不许动，另存新副本即可",
    "不要把 J1 的更换应用到原工程里，允许在新副本中更换并移动",
    "J1换料，暂停报告编写，允许先在副本改板",
    "J1停产，暂停修改原工程，只在副本中换型即可",
    "面板和支柱都要原位保留，允许J1换型和自动补偿",
    "J1可换，安装孔须原地保留，沿板边调整接口",
    "更换 J1 时请保留按键的原位置，接口可以沿板边调整",
    "J1可以沿着板边调整位置，板框不改",
    "开孔不调整，替换 J1 并按照开孔重新对中",
    "J1换件后按原开孔对中",
    "无需让 J1 保持原位，保留外壳，在新副本上换料并对中",
    "不用让新件原位换型，J1允许调整位置",
    "不需要使接口保持原位置，J1可以沿板边补偿",
    "请输出开孔偏差的报告，同时在副本中换型 J1 并移动",
    "整板的按键都要原地保持不变，J1可换料并补偿",
    "面板原地不动，允许更换J1并自动对中",
    "不用 J1 在原位完成换型，允许在新副本更换和移动",
    "没有必要让这个连接器保持原位置，J1换件后按开孔对中",
    "不要把更改内容写回原工程，允许在新副本替换J1并移动",
    "不要把 J1 换型应用到原项目里，允许在新副本替换 J1 并移动",
    "禁止把更换 J1 的方案写入源项目，允许在独立副本里更换 J1",
    "只在新副本中替换 J1 并提供一份报告",
    "已经评审完成，允许在独立副本更换J1",
    "J1换料，无需等我回复后再保存",
]


@pytest.mark.parametrize(
    "text,cap,report",
    [
        *((s, 0, False) for s in POSITION),
        *((s, None, True) for s in PAUSE),
        *((s, None, False) for s in ALLOWED),
        ("J1 允许换型，不要求让它保持原位，但位移上限0.30mm", 0.3, False),
        ("J1换料无需原位更换，但不要让该接口离开原位", 0, False),
        ("J1换料在原地完成。改板工作先暂停。", 0, True),
        ("项目文件暂时一律别改，J1换型位移最多0.320mm", 0.32, True),
    ],
)
def test_clauses_have_a_subject_and_a_scope(sample, text, cap, report):
    _, draft = sample
    scope = _scope(draft, "J1", text, (), (), anchored=True)
    assert scope["preview_only"] is report
    assert scope["max_shift_mm"] == cap
    assert not scope["user_locked"] and not scope["clarifications"]
    basis = scope["basis"]
    assert all(text[r["start"] : r["end"]] == r["text"] for r in basis)
    if report:
        assert any(r["effect"] == "analysis_only" and r["scope"] == "all" for r in basis)
    if cap is not None:
        assert any(
            r["effect"] == "limit" and r["value"] == cap and r["subject"] == "J1" for r in basis
        )


@pytest.mark.parametrize(
    "text",
    [
        "J1换型，沿板边调整开孔",
        "沿板边调整按键，让 J1 装进去",
        "J1沿板边调整板框的尺寸",
        "换掉J1，按照开孔移动安装孔",
        "请保留按钮，同时更换J1并把板边调整一下",
        "更换J1，按开孔重新对中并另外开孔",
        "J1 只做分析，但请扩大开孔",
    ],
)
def test_reference_to_boundary_does_not_authorize_modifying_it(sample, text):
    with pytest.raises(ValueError):
        _scope(sample[1], "J1", text, (), (), anchored=True)


@pytest.mark.parametrize(
    "text",
    [
        "请分析 J1，不许将 J1 换为其它料号",
        "禁止把 J1 换成别的型号",
        "禁止将接口更换成其他型号，位号 J1",
        "J1不要换成其他的型号",
        "禁止对 J1 和按键进行更换",
        "禁止把 J1 换型应用到原工程，但也不允许更换 J1",
    ],
)
def test_ban_on_any_other_model_protects_part(sample, text):
    scope = _scope(sample[1], "J1", text, (), (), anchored=True)
    assert not scope["preview_only"] and scope["user_locked"]
    assert not scope["clarifications"] and not scope["excluded_models"]
    assert any(row["effect"] == "part_lock" for row in scope["basis"])


def test_a_single_exclusion_does_not_lock_the_part(sample):
    scope = _scope(sample[1], "J1", "禁止把 J1 换成 BF-1002", (), (), anchored=True)
    assert scope["excluded_models"] == ["BF-1002"]
    assert not scope["user_locked"] and not scope["preview_only"] and not scope["clarifications"]


@pytest.mark.parametrize(
    "text,direct,shift",
    [
        (POSITION[1], True, False),
        (POSITION[5], True, False),
        (PAUSE[0], False, False),
        (PAUSE[3], False, False),
        (PAUSE[7], False, False),
        (PAUSE[-2], False, False),
        (ALLOWED[1], True, True),
        (ALLOWED[4], True, True),
        (ALLOWED[6], True, True),
        (ALLOWED[8], True, True),
        (ALLOWED[10], True, True),
        ("J1换型，请等评审通过再落盘", False, False),
        ("J1换型后只要一份它在副本中的评审意见", False, False),
        ("J1换件。整板现在还别动", False, False),
        ("J1换料，生成副本先缓一缓", False, False),
        ("不许将 J1 换型写入原工程，允许在副本换料", True, True),
        ("不许将 J1 换型写入任何工程，允许在副本换料", False, False),
    ],
)
def test_replacing_one_clause_changes_actual_preview_rights(sample, text, direct, shift):
    studio, draft = sample
    ranking = rank_fixture(studio, draft, text)
    assert any(
        row["key"] == "direct" and row["states"]["direct"]["ok"] for row in ranking["candidates"]
    )
    for key, permitted in (("direct", direct), ("shift", shift)):
        if permitted:
            plan = select_fixture(studio, draft, ranking, key, approve_scope=True)
            assert plan["approval_digest"]
            studio.discard(plan["id"])
        else:
            with pytest.raises(ValueError):
                select_fixture(studio, draft, ranking, key, approve_scope=True)
        assert not studio._plans
