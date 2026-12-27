"""Wording may only narrow the hard limits of the isolated ten-land exchange."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_examples import B5_TEXT, make_original
from eda_persona_layout.boardfit.b5_review import fixture_pair, rank_fixture
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.replacement import _scope, verify_exchange
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.eprj3 import Eprj3IO


@pytest.fixture(scope="module")
def draft(tmp_path_factory):
    space = tmp_path_factory.mktemp("caps")
    source, shell = make_original(space / "source")
    return Studio(space / "never-write").open_project(source, shell)


def parse(draft, text):
    return _scope(draft, "J1", text, (), (), anchored=True)


@pytest.mark.parametrize(
    "phrase",
    [
        "按键往右移",
        "先把按键向右移动",
        "按钮往左挪0.1毫米",
        "旧壳开孔加大0.3mm",
        "安装孔位置可以变",
        "前面板需开大一点",
        "开个新槽",
        "请把S1稍微挪开",
        "同时把LED往右挪一下",
        "原孔要锉宽些",
        "板子重新布局",
        "整板重新布局和走线",
        "其他器件可以一起移动",
        "顺便让 D1 往上移一毫米",
        "R1 可重排",
        "重新打孔",
        "重开一个孔",
        "加个定位孔",
        "安装孔一并调整",
        "移动灯位",
        "别动其他器件，但把 S1 向上移",
        "板边开槽",
        "别改外壳，但需要整板重排",
        "挪一下开关",
        "旋转 J1 90 度",
    ],
)
def test_protected_geometry_is_explicitly_rejected(draft, phrase):
    with pytest.raises(ValueError):
        parse(draft, "J1 停产，请重新选型，" + phrase)


@pytest.mark.parametrize(
    "phrase",
    [
        "暂时别换，只要看看方案",
        "暂时只判断，先不改",
        "不要保存任何东西",
        "仅供评审",
        "评估后别导出",
        "先对比一下，别写入磁盘",
        "只对比，不准生成方案",
        "仅核算，不出文件",
        "只想知道可否替换",
        "暂不落盘",
        "dry run only",
        "暂时不做改版",
        "不要动任何文件",
        "暂不另存",
        "只想看看候选",
        "只做评估，原件停产了",
        "先不要创建新副本",
        "不要写任何文件",
        "只分析，稍后再处理",
        "严禁写盘",
        "只列出候选，不出图",
        "仅对比",
        "先看一下",
        "先核一下",
    ],
)
def test_read_only_intent_precedes_any_approval(draft, phrase):
    assert parse(draft, "J1 " + phrase)["preview_only"]


@pytest.mark.parametrize(
    "text",
    [
        B5_TEXT,
        "Ｊ１停产，保留外壳与安装孔，仅调整Ｊ１和必要的走线。",
        "J1 停产，不许修改板上其他任何器件",
        "换 J1，USB-C 外形必须保留，不许扩孔。",
        "J1停产，禁止修改其他元件位置和安装孔，保留旧壳。",
        "J1停产，灯位和按键都别动，不能再打孔。",
        "保留 J1 开孔并更换 J1，不动安装孔，也不做整板重排。",
        "把 J1 换掉，不改原工程，只另存副本",
        "J1 换件，旧壳不动，不要移动其他器件。",
        "J1 停产，不允许开新槽，不要调整开关位置。",
    ],
)
def test_supported_requirements_stay_supported(draft, text):
    scope = parse(draft, text)
    assert scope["allowed"] == ["CC1", "CC2", "GND", "SHIELD", "VBUS"]
    assert not scope["preview_only"] and not scope["user_locked"]


@pytest.mark.parametrize(
    "phrase,protected",
    [
        ("CC1/CC2 必须保护", {"CC1", "CC2"}),
        ("VBUS/CC1/CC2不能动", {"VBUS", "CC1", "CC2"}),
        ("VBUS+GND 两个网络不能改", {"VBUS", "GND"}),
        ("CC1 CC2 两条线不要动", {"CC1", "CC2"}),
        ("CC1 与 CC2 一律保持原样", {"CC1", "CC2"}),
        ("CC1和CC2坚决不能改", {"CC1", "CC2"}),
        ("保护 vbus 和 cc1/cc2", {"CC1", "CC2", "VBUS"}),
        ("CC1、CC2 不可以动，VBUS 可以", {"CC1", "CC2"}),
        ("换成 BF-1003，VBUS 不准动", {"VBUS"}),
        ("CC1 和 CC2 保留，SHIELD 不准改", {"CC1", "CC2", "SHIELD"}),
        ("锁定 GND 走线", {"GND"}),
    ],
)
def test_project_net_lists_are_not_truncated(draft, phrase, protected):
    scope = parse(draft, "J1 换型，" + phrase)
    assert set(scope["direct"]) - set(scope["allowed"]) == protected


@pytest.mark.parametrize(
    "phrase,allowed",
    [
        ("除了 VBUS 外不改任何走线", {"VBUS"}),
        ("只许改 VBUS，保留其他所有走线", {"VBUS"}),
        ("只重布 CC1/CC2", {"CC1", "CC2"}),
        ("全部走线照旧", set()),
        ("走线一律保持不变", set()),
        ("一根线都不能改", set()),
        ("任何网络都不允许重布", set()),
    ],
)
def test_route_allowlist_uses_complete_project_names(draft, phrase, allowed):
    assert set(parse(draft, "J1 换型，" + phrase)["allowed"]) == allowed


@pytest.mark.parametrize(
    "phrase",
    [
        "电源线路保持不动",
        "锁定 USB_DP 和 USB_DM",
        "保护 CC1/INVALID",
        "只许重布 VBUS 和 USB_DP",
        "不动所有信号线",
        "保护 CC1，必须重画 CC1",
        "位移不超过 0.3",
        "最大位移 1 mil",
        "向上移动一点",
        "可移动不超过 -0.1 mm",
    ],
)
def test_ambiguous_or_conflicting_constraints_need_clarification(draft, phrase):
    with pytest.raises(ValueError):
        parse(draft, "J1 需要换料，" + phrase)


@pytest.mark.parametrize(
    "text,target",
    [
        ("换 J1，型号必须 BF-1002", "BF-1002"),
        ("J1 请改用 C2688790", "C2688790"),
        ("选BF-1003 替掉 J1", "BF-1003"),
        ("J1 只接受 BF-1001", "BF-1001"),
        ("J1 停产，换件限定 C2688790，不能动其余器件", "C2688790"),
        ("J1 换成 BF-1003，VBUS 不准动", "BF-1003"),
    ],
)
def test_target_is_independent_of_its_neighbouring_network(draft, text, target):
    assert parse(draft, text)["requested_models"] == [target]


def test_excluding_a_discontinued_part_does_not_select_it(draft, tmp_path):
    studio = Studio(tmp_path / "trial")
    data = rank_fixture(studio, draft, "J1 停产，不要换成 BF-1001，保留原壳。")
    assert not data["scope"]["requested_models"]
    assert data["scope"]["excluded_models"] == ["BF-1001"]
    cards = {c["key"]: c for c in data["candidates"]}
    assert cards["direct"]["status"] == "blocked"
    assert cards["negative"]["status"] == "eligible"
    assert not studio.root.exists() and not studio._plans


@pytest.mark.parametrize(
    "phrase,cap",
    [
        ("只能原位换型", 0),
        ("仅在原位置更换", 0),
        ("坐标保持不变", 0),
        ("位移最多 0.3 mm", 0.3),
        ("可以移动，但不能超过0.2毫米", 0.2),
        ("最大位移0.32mm", 0.32),
        ("最多平移 0.250 mm", 0.25),
    ],
)
def test_explicit_shift_budgets(draft, phrase, cap):
    assert parse(draft, "J1换型，" + phrase)["max_shift_mm"] == cap


def test_origin_only_is_distinct_from_do_not_change_the_part(draft, tmp_path):
    studio = Studio(tmp_path / "trial")
    data = rank_fixture(studio, draft, "J1 已停产，只能原位换型，不改任何走线。")
    assert data["scope"]["max_shift_mm"] == 0
    assert data["recommended"] == "direct" and data["counts"]["eligible"] == 1
    assert not next(c for c in data["candidates"] if c["key"] == "direct")["metrics"][
        "changed_nets"
    ]
    assert not studio._plans
    locked = rank_fixture(studio, draft, "J1 禁止更换。")
    assert not locked["counts"]["eligible"] and not locked["recommended"]


def test_stricter_cap_is_checked_against_disk_without_loosening_the_opening(draft, tmp_path):
    studio = Studio(tmp_path / "trial")
    before = project_hash(draft.source)

    def plan(cap):
        return studio.plan_replacement(
            draft,
            f"J1 需要换料，位移不超过 {cap} mm。",
            ref="J1",
            **fixture_pair("shift"),
            approve_scope=True,
        )

    small = plan(0.299)
    assert not small["id"] and not studio.root.exists()
    assert any("位移" in x["message"] for x in small["replacement"]["issues"])
    assert small["tolerance_mm"] == 0.1
    bounded = plan(0.32)
    assert bounded["replacement"]["delta_mm"] == [0, -0.32] and bounded["tolerance_mm"] == 0.1
    with format_edition(None):
        run = studio.confirm(bounded["id"], approval_digest=bounded["approval_digest"])
    report = audit_replacement(studio.root / run["id"])
    assert report["passed"] and report["displacement_mm"] == 0.32
    assert report["measured"]["along_error_mm"] == 0.03
    assert report["worst_remaining_mm"] == pytest.approx(0.02)
    edited = deepcopy(bounded["replacement"])
    edited["scope"]["max_shift_mm"] = 0.319
    actual = Eprj3IO.read(run["candidates"]["local"]["project"])
    with pytest.raises(ValueError, match="位移"):
        verify_exchange(draft.design, actual, draft.spec, edited)
    assert project_hash(draft.source) == before


@pytest.mark.parametrize(
    "phrase",
    [
        "只许预演",
        "只出分析",
        "仅作测算",
        "目前只做验证",
        "先给方案",
        "不产出工程",
        "不要真的改",
        "暂时别替我改",
        "不许用户保存文件",
        "禁止动实际文件",
        "结果给我看就好",
        "只在本机看",
        "请暂缓落库",
        "先不要出副本",
        "先不出工程",
        "暂时不要出新板",
        "先不提交",
        "暂不实施改动",
        "不需要软件写文件",
        "更换前必须先征得我同意",
        "等我批准再写入",
        "仅供参考",
        "预览即可",
        "不碰原始文件，只看结果",
        "只　做　验　证，先 别 改",
        "不要修改任何工程文件",
    ],
)
def test_pending_or_nonwriting_request_cannot_enable_preview_approval(draft, phrase):
    assert parse(draft, "J1 停产，" + phrase)["preview_only"]


@pytest.mark.parametrize(
    "phrase",
    [
        "J1 丝毫不能挪",
        "J1别碰",
        "别碰 J1",
        "接口不许偏",
        "J1 绝不能移位",
        "不能碰接口",
        "J1 必须锁住",
        "切忌改动 J1",
        "严禁调 J1",
        "切勿动连接器",
    ],
)
def test_nonstandard_verb_still_locks_selected_instance(draft, phrase):
    assert parse(draft, "J1 停产，" + phrase)["user_locked"]


@pytest.mark.parametrize(
    "phrase,cap",
    [
        ("只能在原位", 0),
        ("必须原地更换", 0),
        ("原位换，别改线", 0),
        ("不离开现有位置", 0),
        ("不能离开原位置", 0),
        ("至多可动0.3毫米", 0.3),
        ("不得偏移超过0.2mm", 0.2),
        ("别挪超过 0.30 mm", 0.3),
        ("Ｊ１　位移≤０．３５ｍｍ，位移最多0.24毫米", 0.24),
        ("移动距离不得大于 0.3 mm", 0.3),
        ("平移限于0.35 mm以内", 0.35),
        ("至多允许平移 0.05 mm", 0.05),
        ("最多挪 0.20mm，但位移上限为 0.1mm", 0.1),
        ("位移不得超过 0.300001mm", 0.300001),
    ],
)
def test_budget_aliases_are_caps_not_permissions(draft, phrase, cap):
    assert parse(draft, "J1 停产，" + phrase)["max_shift_mm"] == cap


@pytest.mark.parametrize(
    "phrase",
    [
        "位移<0.30 mm",
        "位移必须小于 0.35 mm",
        "移动不得少于 0.15 毫米",
        "移动最多 0,3 mm",
        "位移最多 0.3 5 mm",
        "位移最多 0.1mm 或 0.5 mm",
        "位移 ≤ 0.3 mm 到 0.5 mm",
        "位移上限为 0.3 mm 左右",
        "X=0.1mm",
        "移0.2mm",
        "限位0.30",
        "+-0.35",
        "平移不超过0.30 mm，向外推一点点",
        "单向微移",
        "只能往左",
        "向外偏0.1",
        "往下挪一点点",
        "绝不能超过300微米",
        "不能偏离0.2mm",
        "挪一点点就行",
        "不得超过 0.5 毫米",
        "位移最多1e-1mm",
        "位移最多1.1234567mm",
        "位移最多-0.3mm",
        "位移不超过0.3mm，公差加倍",
        "板框宽度加两毫米",
        "限高0.8mm",
        "过孔不能变",
        "焊盘不准变",
        "锁住电源线",
        "修改地线就好",
        "千万别动电源",
        "CC1 不要剪断",
        "VBUS保持连通且不要移动任何支线",
        "不能移动和重布走线",
        "不得动VBUS及其他网",
        "只能改除 VBUS 之外的网络",
        "不要动CC1和不存在的网络",
        "保护 NONEXISTENT 和 VBUS",
        "只许重布CC1 和 未命名",
        "不许改 GND 及 DATA_X",
    ],
)
def test_unresolved_numeric_direction_and_routing_instructions_require_clarification(draft, phrase):
    with pytest.raises(ValueError):
        parse(draft, "J1 需要换料，" + phrase)


@pytest.mark.parametrize(
    "phrase,allowed",
    [
        ("所有走线别碰", []),
        ("别碰铜线", []),
        ("禁止动线", []),
        ("绝不能动线", []),
        ("不许重拉任何走线", []),
        ("全部线路原封不动", []),
        ("禁止修改除 VBUS 之外的网络", ["VBUS"]),
        ("不得修改除 CC1、VBUS 之外的走线", ["CC1", "VBUS"]),
        ("别碰CC1", ["CC2", "GND", "SHIELD", "VBUS"]),
        ("CC1/VBUS保护", ["CC2", "GND", "SHIELD"]),
        ("CC1 和 VBUS 都别碰", ["CC2", "GND", "SHIELD"]),
        ("保留 SHIELD", ["CC1", "CC2", "GND", "VBUS"]),
        ("保留 CC1 和 CC2", ["GND", "SHIELD", "VBUS"]),
        ("不要动CC1或CC2", ["GND", "SHIELD", "VBUS"]),
    ],
)
def test_colloquial_wire_protection_is_never_silent(draft, phrase, allowed):
    assert parse(draft, "J1 换型，" + phrase)["allowed"] == allowed


@pytest.mark.parametrize(
    "phrase",
    [
        "不动 CC1 及 DATA_X",
        "保证CC1/VBUS不发生改变",
        "CC1 不要去改",
        "CC1走线不允许有任何改动",
        "不允许对 CC1 进行重新布线",
        "只准动VBUS，CC1也可以",
        "不动 CC1 和 CC2 还有外部网络",
        "CC1 和 GND 不许更换拓扑",
        "别动未定义网",
        "不允许移动任何别的器件和线",
        "电源不要动",
        "绝不能动线或挪J1",
        "线长不允许变",
        "J1要微调一点点",
        "不要原位替换，只考虑偏移",
        "必须要移动J1",
        "只许改 CC1 或 VBUS",
    ],
)
def test_unresolved_protection_must_stop_before_a_writable_plan(draft, phrase):
    with pytest.raises(ValueError):
        parse(draft, "J1 停产，" + phrase)


@pytest.mark.parametrize(
    "phrase",
    ["暂时别替换", "更换前先别移动", "PCB 别动", "等我确定后再改"],
)
def test_implied_subject_can_still_express_a_read_only_request(draft, phrase):
    assert parse(draft, "J1 停产，" + phrase)["preview_only"]


@pytest.mark.parametrize("phrase", ["保持铜线不动", "走线不要变", "不许对走线做任何改动"])
def test_unspecified_wires_lock_all_but_not_the_new_part_itself(draft, phrase):
    scope = parse(draft, "J1 换型，" + phrase)
    assert not scope["allowed"] and not scope["preview_only"] and not scope["user_locked"]


@pytest.mark.parametrize(
    "phrase",
    [
        "J1 换型，CC1 不能改",
        "J1 换型，CC1 和 CC2 只许保留，VBUS 可以改。保护 CC1 和 CC2。",
        "J1 停产，CC1 / CC2 不得改动",
        "J1 不能改板框，保留外壳，保护 CC1。",
    ],
)
def test_a_wire_lock_should_not_be_mistaken_for_a_write_ban(draft, phrase):
    scope = parse(draft, phrase)
    assert "CC1" not in scope["allowed"]
    assert not scope["user_locked"]
    assert not scope["preview_only"]


@pytest.mark.parametrize(
    "phrase,locks",
    [
        ("只能动 J1，按键和灯窗都不能动", {"S1", "D1", "D2"}),
        ("只允许调整 J1，S1 也别动", {"S1"}),
        ("只能移动 J1，安装孔必须不变", {"H1", "H2", "H3", "H4"}),
        ("允许移动的只有 J1，所有走线别碰", set()),
        ("移动范围仅限 J1", set()),
    ],
)
def test_locks_after_a_comma_do_not_join_the_movement_allowlist(draft, phrase, locks):
    scope = parse(draft, "J1 停产，" + phrase)
    assert not scope["user_locked"]
    assert scope["intent"]["only_move"] == ["J1"]
    assert set(scope["intent"]["locks"]) == locks


@pytest.mark.parametrize(
    "phrase",
    ["只动 J1，S1", "只动 J1 和 S1", "允许移动的只有 S1", "移动范围仅限 J1 和 J2"],
)
def test_boundaries_do_not_discard_a_second_requested_part(draft, phrase):
    with pytest.raises(ValueError):
        parse(draft, "J1 停产，" + phrase)
