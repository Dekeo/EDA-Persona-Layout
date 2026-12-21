"""Do not silently widen the scope of a B3 brief or reuse a revoked preview."""

import pytest

from eda_persona_layout.boardfit.b3_examples import B3_TEXT, _confirmed_fixture, make_original
from eda_persona_layout.boardfit.planner import extract
from eda_persona_layout.boardfit.workflow import Studio

REFS = {"J1", "J2", "U1", "D1", "D2", "S1", "H1", "H2", "H3", "H4"}
NETS = {"CC1", "CC2", "GND", "VBUS", "VIN"}


@pytest.mark.parametrize(
    "brief",
    [
        "不改走线",
        "不要改任何线",
        "走线保持不动",
        "布线禁止更改",
        "所有走线保持原样",
        "禁止改线",
        "请别动原有铜线",
        "只换件，不重布",
        "换型后不要改动任何一条走线",
    ],
)
def test_explicit_no_wiring_scope(brief):
    intent = extract(brief, REFS, nets=NETS)
    assert intent.protect_all


@pytest.mark.parametrize(
    "brief,targets",
    [
        ("锁定 VBUS", ["VBUS"]),
        ("锁定 VBUS、GND 网络", ["VBUS", "GND"]),
        ("锁定 VBUS 和 GND 两个网络", ["VBUS", "GND"]),
        ("固定 CC1、CC2", ["CC1", "CC2"]),
        ("VBUS 保持不动", ["VBUS"]),
        ("禁改 VBUS 走线", ["VBUS"]),
        ("保护 VBUS", ["VBUS"]),
        ("禁止修改 VBUS", ["VBUS"]),
        ("GND 走线保留原样", ["GND"]),
        ("锁定网络 CC2", ["CC2"]),
    ],
)
def test_named_network_not_mistaken_for_part(brief, targets):
    intent = extract(brief, REFS, nets=NETS)
    assert intent.protected_nets == targets and not intent.locks and not intent.protect_all


def test_preferences_and_permissions_are_not_locks():
    for brief in (
        "尽量不改走线",
        "尽可能不重布",
        "只允许调整 J1 和必要的相关走线",
        "只锁定 J1",
        "优先保留原布线",
    ):
        intent = extract(brief, REFS, nets=NETS)
        assert not intent.protect_all and not intent.protected_nets
    assert extract("只能修改 CC1 网络", REFS, nets=NETS).only_route == ["CC1"]
    assert extract("锁定 J1", REFS, nets=NETS).locks == ["J1"]
    with pytest.raises(ValueError, match="同时是位号和网络"):
        extract("锁定 CC1", REFS | {"CC1"}, nets=NETS)


@pytest.fixture(scope="module")
def board(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("b3-brief"))


@pytest.fixture
def evaluate(tmp_path, board):
    studio = Studio(tmp_path / "reviews")
    draft = studio.open_project(*board)

    def review(line, key="shift"):
        plan = studio.plan_replacement(
            draft,
            line,
            ref="J1",
            approve_scope=True,
            old=_confirmed_fixture("original"),
            new=_confirmed_fixture(key),
        )
        assert not studio.root.exists()
        return plan

    return review


@pytest.mark.parametrize(
    "brief",
    [
        "J2 停产，请评估替换型号",
        "请替换 J2",
        "J2 换型，保留 J1 走线",
        "更换 S1",
        "把 J2 换成 BF-612",
        "请把 j11 更换为 BF-612",
    ],
)
def test_wrong_target_is_actionable(evaluate, brief):
    with pytest.raises(ValueError, match="J1"):
        evaluate(brief)


@pytest.mark.parametrize(
    "brief",
    [
        "J1 换成 BF-613",
        "请使用新型号 BF-613",
        "将 J1 改为 BF-613",
        "J1 换 BF-613",
        "指定料号 ABC-456",
    ],
)
def test_explicit_model_must_match_selected_record(evaluate, brief):
    plan = evaluate(brief)
    assert plan["id"] is None
    assert any(
        item["field"] == "model" and "BF-612" in item["message"]
        for item in plan["replacement"]["issues"]
    )


@pytest.mark.parametrize(
    "brief",
    [
        "只评估，不要生成副本",
        "仅预览",
        "仅查看叠图",
        "先别改板",
        "暂不生成工程",
        "请勿写入副本",
        "请勿生成工程副本",
    ],
)
def test_review_only_shows_geometry_but_cannot_be_written(evaluate, brief):
    plan = evaluate(brief)
    result = plan["replacement"]
    assert not plan["id"] and "approval_digest" not in plan
    assert result["states"]["compensated"]["ok"]
    assert result["outcome"] == "review" and result["scope"]["preview_only"]


@pytest.mark.parametrize(
    "brief", ["不要更换 J1", "保持 J1 原位", "请勿替换接口", "J1 不换型", "严禁移动接插件"]
)
def test_explicit_no_replacement_overrides_checkboxes(evaluate, brief):
    result = evaluate(brief)
    assert result["id"] is None and result["replacement"]["scope"]["user_locked"]


@pytest.mark.parametrize("brief", ["锁定 VBUS", "禁改 VBUS 走线", "不改走线", "仅可修改 CC1 网络"])
def test_protective_wording_stops_necessary_copper_change(evaluate, brief):
    plan = evaluate(B3_TEXT + brief, "reroute")
    assert not plan["id"]
    assert "VBUS" in plan["replacement"]["scope"]["protected"]
    assert any("VBUS" in i["message"] for i in plan["replacement"]["issues"])


@pytest.mark.parametrize(
    "brief",
    [
        B3_TEXT,
        "只换 J1，不改板框和开孔。",
        "不改动接口开孔，仅更换 J1。",
        "请不要移动接口开孔。",
        "请锁定 J1 的开孔，只移动 J1。",
        "只允许更换 J1，不改动接插件开孔",
        "保留 J2，不更换 J2，只调整 J1",
        "不要换 J2，换 J1",
        "请将 J1 换成 BF-612，不改走线",
        "把原板上的 j1 替换为 BF-612",
        "旧件 BF-610 停产，按 BF-612 替换 J1",
        "只许调整 J1，确认后再生成副本",
        "先评估换型，确认后再写副本。禁止覆盖原工程",
    ],
)
def test_explicit_safe_scope_does_not_change_result(evaluate, brief):
    plan = evaluate(brief)
    assert plan["id"] and plan["replacement"]["selected"] == "compensated"
    assert plan["replacement"]["routing_preview"]["changed_nets"] == []
