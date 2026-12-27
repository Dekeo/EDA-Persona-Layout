"""A work order may include board references, deferred action and a movement budget."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_authorization import require_authorization
from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import rank_fixture, select_fixture
from eda_persona_layout.boardfit.brief_coverage import coverage_gaps
from eda_persona_layout.boardfit.replacement import _scope
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_meta import digest


@pytest.fixture(scope="module")
def draft(tmp_path_factory):
    root = tmp_path_factory.mktemp("work-orders")
    with format_edition(None):
        project, shell = make_original(root / "base")
        app = Studio(root / "no-writes")
        d = app.open_project(project, shell)
        yield app, d
        assert project_hash(project) == d.source_hash
        assert not app._plans and not list(root.rglob("comparison.json"))


def read(draft, text):
    scope = _scope(draft[1], "J1", text, (), (), anchored=True)
    for row in scope["basis"]:
        assert row["text"] == text[row["start"] : row["end"]]
    return scope


@pytest.mark.parametrize(
    "site",
    [
        "必须在老位置完成换型",
        "新件要装回旧件所在的位置",
        "替代件焊回老器件的安装位置",
        "把新件贴装在原器件所在的落点",
        "只许在老坐标换料",
        "务必按旧件所在位置安装",
        "替代型号必须装在旧件所处的安装位置",
        "按老的位置装配",
        "不允许对位号 J1 作位移",
        "不得对位号 J1 进行任何移动",
        "新件装在旧件原先所在的位置",
        "新料中心要和旧料中心重合",
        "替代件的中心必须与原器件的中心一致",
        "新型号安装中心要跟旧型号安装中心相同",
        "必须沿用原来的装配位置",
        "不许改 J1 在板子上的位置",
        "不允许更改 J1 在电路板上的贴装位置",
        "任何情况下都不允许 J1 偏移",
        "不准位号 J1 移位",
    ],
)
def test_return_to_prior_site(draft, site):
    text = f"更换 J1，原板和安装孔均不得修改。{site}。请在新副本中操作。"
    s = read(draft, text)
    assert s["max_shift_mm"] == 0
    assert not (s["clarifications"] or s["preview_only"] or s["user_locked"])
    missing = deepcopy(s)
    missing["max_shift_mm"] = None
    missing["basis"] = [r for r in s["basis"] if r["action"] != "shift"]
    assert coverage_gaps(text, "J1", missing)


@pytest.mark.parametrize(
    "condition",
    [
        "新副本和项目文件暂时都不能改动",
        "项目文件及另存的拷贝一律不得更改",
        "等结论确认了再处理项目文件",
        "等方案确认好以后再操作",
        "只有在我同意以后才能真的改板",
        "确认后可在新副本换型",
        "待图纸确认后再改工程",
        "结论确认前不要操作",
        "新副本和安装孔均不得修改",
        "原文件仅供讨论，不得覆盖新副本",
        "原工程仅供参考，禁止保存",
        "原件和新副本仅供讨论",
        "新副本和原文件仅供讨论",
        "评审拷贝与原工程只读",
        "新副本和原文件仅供参考，不得覆盖",
        "新副本和原工程保持只读",
    ],
)
def test_pending_permission_keeps_analysis(draft, condition):
    s = read(draft, f"J1 停产。{condition}。可继续试算。")
    assert s["preview_only"] and any(r["effect"] == "analysis_only" for r in s["basis"])


@pytest.mark.parametrize(
    "boundary",
    [
        "做到兼容性分析就停",
        "做到风险核对这一步",
        "分析完成就停下",
        "先不做落板操作",
        "暂不进行实际落板",
        "这次仅供讨论",
        "本次只作技术讨论",
        "目前只问可行性",
        "等我下一条消息明确授权再改",
        "等待用户下次书面许可再写入",
    ],
)
def test_hand_off_boundary_is_read_only_even_after_replacement_request(draft, boundary):
    text = f"请在新副本中换掉 J1。原壳不改。{boundary}。"
    s = read(draft, text)
    assert s["preview_only"]
    assert any(r["effect"] == "analysis_only" and r["text"] in boundary for r in s["basis"])
    missing = deepcopy(s)
    missing["preview_only"] = False
    missing["basis"] = [r for r in s["basis"] if r["effect"] != "analysis_only"]
    assert coverage_gaps(text, "J1", missing)


@pytest.mark.parametrize(
    "fact",
    [
        "原板上的按键和安装孔均不得修改",
        "指示灯、按键和支柱一律不能改",
        "原工程不改",
        "已确认方案，现在可在新副本换型",
        "按键必须保留在老位置",
        "开孔要保持老位置",
        "内部讨论已结束，现在明确同意在新副本中换型",
        "不只问可行性，授权在新副本中换型",
        "原文件仅供讨论，不得覆盖",
        "原工程仅供参考，请不要覆盖",
        "原件只用于核对，禁止写回",
        "板上按键的装配位置不能改",
    ],
)
def test_separate_protections_do_not_transfer_to_connector(draft, fact):
    text = f"J1 换料。{fact}。J1 沿板边位移上限 0.320 mm。"
    s = read(draft, text)
    assert s["max_shift_mm"] == 0.32
    assert not (s["clarifications"] or s["preview_only"] or s["user_locked"])


@pytest.mark.parametrize("article", ["只读", "仅供参考", "仅供讨论"])
def test_original_named_last_does_not_erase_an_explicit_copy_lock(draft, article):
    text = f"请换 J1。新副本和原工程{article}。"
    s = read(draft, text)
    assert s["preview_only"]
    missing = deepcopy(s)
    missing["preview_only"] = False
    missing["basis"] = [r for r in s["basis"] if r["effect"] != "analysis_only"]
    assert coverage_gaps(text, "J1", missing)


@pytest.mark.parametrize(
    "instruction,direct,shift",
    [
        ("J1 停产，必须在老位置完成换型", True, False),
        ("J1 要换型。新件要装回旧件所在的位置", True, False),
        ("新副本和安装孔均不得修改，允许分析 J1。", False, False),
        ("J1 换料，等结论确认后再实施。", False, False),
        ("已确认方案，允许在新副本中更换 J1。J1 最多移动0.320 mm。", True, True),
        ("请在新副本中换掉 J1，新料中心要和旧料中心重合。", True, False),
        ("J1 需选替代件。先不做落板操作。", False, False),
        ("J1 需选替代件。做到兼容性分析就停。", False, False),
        ("J1 需选替代件。这次仅供讨论。", False, False),
    ],
)
def test_work_order_previews(draft, instruction, direct, shift):
    app, original = draft
    rank = rank_fixture(app, original, instruction)
    for candidate, expected in (("direct", direct), ("shift", shift)):
        if expected:
            preview = select_fixture(app, original, rank, candidate, approve_scope=True)
            assert preview["approval_digest"]
            app.discard(preview["id"])
        else:
            with pytest.raises(ValueError):
                preview = select_fixture(app, original, rank, candidate, approve_scope=True)
                app.discard(preview["id"])
        assert not app._plans


@pytest.mark.parametrize(
    "action,hold",
    [
        ("新副本和安装孔均不得修改", True),
        ("项目文件和支柱一律不能改", True),
        ("原板上的按键和安装孔均不得修改", False),
        ("指示灯、按键和支柱一律不能改", False),
    ],
)
def test_reference_led_numbered_line_ends_previous_instruction(draft, action, hold):
    text = f"🔧 复核旧壳\n1. {action}\n2. J1 沿板边最多可挪 0.320 mm。"
    s = read(draft, text)
    assert s["max_shift_mm"] == 0.32 and s["preview_only"] is hold
    assert not s["clarifications"]


@pytest.mark.parametrize(
    "statement",
    [
        "原壳元件限高为 6 mm，开孔宽度 11.2 mm，侧孔高度 3.6 mm",
        "旧壳限高为6 mm，开孔宽度11.2 mm，开孔中心与旧图一致",
        "🔎 复核资料。\n1. 原壳限高：６．０ ㎜\n2. J1 的侧孔宽度为 11.200 毫米",
        "开孔高度为3.600000mm，原壳侧孔宽为11.2mm",
    ],
)
def test_declared_enclosure_matches_frozen_dimensions_only(draft, statement):
    text = f"J1 停产。{statement}。J1 沿板边最多移动 0.320 mm。"
    s = read(draft, text)
    assert s["max_shift_mm"] == 0.32 and not s["preview_only"] and not s["clarifications"]
    claims = [x for x in s["basis"] if x["action"] == "measure"]
    assert len(claims) >= 2 and all(x["unit"] == "mm" and x["scope"] == "structure" for x in claims)
    assert not coverage_gaps(text, "J1", s)
    missing = deepcopy(s)
    missing["basis"] = [r for r in s["basis"] if r["action"] != "measure"]
    assert coverage_gaps(text, "J1", missing)
    claims[0]["value"] += 0.000001
    with pytest.raises(ValueError, match="原壳"):
        coverage_gaps(text, "J1", s)


@pytest.mark.parametrize(
    "facts,hold",
    [
        ("旧壳限高为6 mm，开孔宽度11.2 mm", False),
        ("旧壳限高为6 mm，开孔宽度11.200001 mm", True),
        ("原壳元件限高为 5.999999 mm", True),
        ("开孔宽度11.1 mm，开孔宽度11.2 mm", True),
        ("开孔高度是3.61 mm", True),
    ],
)
def test_reference_dimensions_require_exact_physical_match_before_preview(draft, facts, hold):
    app, original = draft
    text = f"更换J1，{facts}。J1沿板边位移上限 0.320 mm。"
    report = rank_fixture(app, original, text)
    s = report["scope"]
    assert s["max_shift_mm"] == 0.32 and bool(s["clarifications"]) is hold
    if hold:
        assert "冻结原壳" in " ".join(s["clarifications"])
        for key in ("direct", "shift"):
            with pytest.raises(ValueError):
                p = select_fixture(app, original, report, key, approve_scope=True)
                app.discard(p["id"])
            assert not app._plans
    else:
        p = select_fixture(app, original, report, "shift", approve_scope=True)
        app.discard(p["id"])
        assert p["replacement"]["delta_mm"] == [0, -0.32]


@pytest.mark.parametrize(
    "unsupported",
    [
        "限高 6 mm",
        "把限高改为 6 mm",
        "开孔宽度加到11.2 mm",
        "开孔宽度11.2 mil",
        "开孔宽度11.2 mm以上",
        "原壳限高为6.0mm±0.1mm",
        "开孔宽度11.2mm，公差减半",
        "开孔宽度11.2mm，J1可以平移 0.32mm",
        "新开孔宽度11.2 mm",
        "开孔宽度为11.2000001mm",
    ],
)
def test_claim_cannot_eat_a_change_order_or_unbounded_quantity(draft, unsupported):
    with pytest.raises(ValueError):
        read(draft, f"更换 J1。{unsupported}。")


def test_board_readings_checked_even_with_recomputed_summary_and_missing_reader(draft, monkeypatch):
    from eda_persona_layout.boardfit import replacement

    app, original = draft
    text = "J1 换型，旧壳限高为 6 mm，开孔宽度 11.2 mm，J1 最多移动 0.320 mm。"
    report = rank_fixture(app, original, text)
    p = select_fixture(app, original, report, "shift", approve_scope=True)
    app.discard(p["id"])
    base = p["replacement"]
    auth = require_authorization(base, original=original.design, spec=original.spec)
    assert auth["board"]["shell_dimensions_v1"] == {"原壳侧孔宽度": 11.2, "原壳元件限高": 6.0}

    for damage in ("remove", "mismatch", "swapped", "no_fields"):
        info = deepcopy(base)
        claim = info["authorization"]
        scope = info["scope"]
        readings = claim["board"]["shell_dimensions_v1"]
        if damage == "remove":
            del readings["原壳侧孔宽度"]
        elif damage == "mismatch":
            readings["原壳侧孔宽度"] = 11.200001
        elif damage == "swapped":
            entry = next(r for r in scope["basis"] if r["action"] == "measure")
            entry["subject"] = "原壳侧孔高度"
        else:
            del claim["board"]["shell_dimensions_v1"]
            scope["basis"] = [r for r in scope["basis"] if r["action"] != "measure"]
        claim["basis_digest"] = digest(scope["basis"])
        claim["scope_digest"] = digest(scope)
        info["authorization_digest"] = digest(claim)
        monkeypatch.setattr(replacement, "_scope_from_inputs", lambda *a, result=scope, **k: result)
        with pytest.raises(ValueError, match="原壳|原文|依据"):
            require_authorization(info)


def test_missing_measurement_context_never_confers_permission(draft):
    from eda_persona_layout.boardfit.replacement import _scope_from_inputs, _scope_inputs

    facts = _scope_inputs(draft[1], "J1", anchored=True)
    s = _scope_from_inputs(facts, "J1", "开孔宽度 11.2 mm，更换J1。", (), (), anchored=True)
    assert s["clarifications"] and "冻结原壳" in s["clarifications"][0]
