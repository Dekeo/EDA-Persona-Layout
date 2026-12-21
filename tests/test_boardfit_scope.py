"""Literal routing exceptions, reference locks and soft preferences."""

from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.planner import extract
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.copper_diff import compare_copper

REFS = {"C3", "R5", "S1"}
NETS = {"GND", "RAMP", "CC1", "CC2", "LEDK"}


@pytest.mark.parametrize(
    "prompt,allowed",
    [
        ("除 GND 外其他网络全部不动。", ["GND"]),
        ("除了 GND，其他走线都不要动。", ["GND"]),
        ("GND 以外所有网络都不许重布。", ["GND"]),
        ("除 GND 外的网络保持原样。", ["GND"]),
        ("只改 GND。", ["GND"]),
        ("只可改动 CC1 和 CC2 的走线。", ["CC1", "CC2"]),
        ("除了 GND 和 RAMP 两个网络，所有其他网络都不得修改。", ["GND", "RAMP"]),
        ("只能修改 GND 和 RAMP 的走线。", ["GND", "RAMP"]),
        ("只允许 RAMP 和 GND 的铜线发生变化。", ["RAMP", "GND"]),
        ("RAMP 和 GND 之外不允许改动任何布线。", ["RAMP", "GND"]),
    ],
)
def test_exception_never_reopens_an_excluded_direct_net(prompt, allowed):
    intent = extract(prompt, REFS, nets=NETS)
    assert intent.only_route == allowed
    assert not intent.locks and not intent.only_move
    assert not intent.protect_all and not intent.protect_others and not intent.protected_nets


@pytest.mark.parametrize(
    "prompt,parts,copper",
    [
        ("保持 C3 不动，禁止改动 RAMP。", ["C3"], ["RAMP"]),
        ("不要改变 C3 和 R5 的位置。RAMP 的走线必须保持原样。", ["C3", "R5"], ["RAMP"]),
        ("请保留网络 RAMP。别动 C3。", ["C3"], ["RAMP"]),
        ("C3 必须保持原来的位置，CC1 的过孔必须保留。", ["C3"], ["CC1"]),
        ("C3 坐标不要改。网络 RAMP 不能改动。", ["C3"], ["RAMP"]),
        ("保持 C3 原样。锁定网络 CC1。", ["C3"], ["CC1"]),
        ("别动 RAMP 的铜线。", [], ["RAMP"]),
        ("RAMP 不许动。", [], ["RAMP"]),
        ("GND 全部原有走线不动。", [], ["GND"]),
        ("保持网络 GND 的连接关系不变，允许重布 GND。", [], []),
    ],
)
def test_reference_and_net_names_are_resolved_separately(prompt, parts, copper):
    intent = extract(prompt, REFS, nets=NETS)
    assert intent.locks == parts and intent.protected_nets == copper
    assert not intent.protect_all


def test_only_scope_ends_before_a_separate_prohibition():
    intent = extract("只改 CC1，RAMP 不得动。除了 C3，其他器件都不动。", REFS, nets=NETS)
    assert intent.only_route == ["CC1"] and intent.only_move == ["C3"]
    assert intent.protected_nets == ["RAMP"] and not intent.locks
    assert extract("C3 可动，其余所有器件别动。", REFS, nets=NETS).only_move == ["C3"]
    assert extract("所有网络的走线都不能动。", REFS, nets=NETS).protect_all
    assert extract("所有不相关的网络均不要动。", REFS, nets=NETS).protect_others
    assert extract("保持原壳，尽量不动无关网络。", REFS, nets=NETS).prefer_others


def test_ambiguous_identifier_and_unpaired_motion_do_not_enter_the_solver():
    with pytest.raises(ValueError, match="同时是位号和网络"):
        extract("只改 CC1", REFS | {"CC1"}, nets=NETS)
    explicit = extract("禁止改变 CC1 的位置。禁止重布 CC1。", REFS | {"CC1"}, nets=NETS)
    assert explicit.locks == explicit.protected_nets == ["CC1"]
    with pytest.raises(ValueError, match="逐项填写"):
        extract("C3 和 R5 分别移动到 (20,24) 和 (23,24)", REFS, nets=NETS)


def test_incomplete_or_overzealous_model_cannot_change_the_scope():
    missing = SimpleNamespace(chat=lambda *a, **kw: SimpleNamespace(parsed_json={}))
    prompt = "除 GND 外其他网络全部不动。"
    assert extract(prompt, REFS, missing, nets=NETS).only_route == ["GND"]
    p = extract("尽量保留 RAMP 原线。禁止重布 CC1。", REFS, missing, nets=NETS)
    assert p.preferred_nets == ["RAMP"] and p.protected_nets == ["CC1"]
    wrong = SimpleNamespace(
        chat=lambda *a, **kw: SimpleNamespace(parsed_json={"protected_nets": ["RAMP"]})
    )
    with pytest.raises(ValueError, match="尽量保留"):
        extract("RAMP 的原走线尽量保留。", REFS, wrong, nets=NETS)


@pytest.mark.parametrize("hard", [False, True])
def test_actual_saved_copper_distinguishes_preference_and_lock(tmp_path, monkeypatch, hard):
    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    app = Studio(tmp_path)
    d = app.open_template("single", reuse=True)
    p = app.plan(
        d, "除 GND 外其他网络全部不动。" if hard else "尽量保留 RAMP 的原走线。", zones=[B_ZONE]
    )
    r = app.confirm(p["id"])
    candidate = r["candidates"][r["recommended"]]
    before, old = read_verified(r["baseline"]["project"])
    _, new = read_verified(candidate["project"])
    assert compare_copper(old, new)["changed_nets"] == ["GND"]
    assert candidate["moved"] == ["C3"] and not candidate["checks"]["unrouted_pairs"]
    if hard:
        assert p["protected_nets"] == sorted(n.net_name for n in before.nets if n.net_name != "GND")
        assert not p["preferred_nets"]
        assert all(v["changed_nets"] == ["GND"] for v in r["candidates"].values())
    else:
        assert p["preferred_nets"] == ["RAMP"] and not p["protected_nets"]
        alternate = r["candidates"]["local"]
        assert alternate["changed_nets"] == ["GND", "RAMP"]
        assert alternate["track_length_mm"] < candidate["track_length_mm"]
        locked = app.plan(d, "尽量不改 RAMP，禁止重布 RAMP。", zones=[B_ZONE])
        assert locked["protected_nets"] == ["RAMP"] and not locked["preferred_nets"]
