"""Regression tests for the separate language and motion checks on a sealed plan."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_authorization import require_authorization
from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import fixture_pair
from eda_persona_layout.boardfit.replacement import exchange_for
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_meta import digest

ORIGIN = "J1已停产，为了适配原有开孔只能原位换型"
CAP = "保留旧壳，J1 的位移上限 0.32 mm，原工程仅供参考"
REPORT = "J1停产，本次只出一份替代料核验报告"


@pytest.fixture(scope="module")
def signed(tmp_path_factory):
    root = tmp_path_factory.mktemp("sealed")
    studio = Studio(root / "reviews")
    with format_edition(None):
        source, shell = make_original(root / "board")
        draft = studio.open_project(source, shell)
        before = project_hash(source)
        plans = {}
        for key, text in (("direct", ORIGIN), ("shift", CAP), ("free", "请换型 J1")):
            plan = studio.plan_replacement(
                draft,
                text,
                ref="J1",
                **fixture_pair("shift" if key == "free" else key),
                approve_scope=True,
            )
            assert plan["id"] and plan["approval_digest"]
            studio.discard(plan["id"])
            plans[key] = plan
        yield draft, plans
        assert project_hash(source) == before
        assert not studio.root.exists()


def update_digests(info):
    info["authorization"]["scope_digest"] = digest(info["scope"])
    info["authorization_digest"] = digest(info["authorization"])


@pytest.mark.parametrize("key", ["direct", "shift", "free"])
def test_signed_scope_contains_raw_basis_and_revisions(signed, key):
    draft, plans = signed
    info = plans[key]["replacement"]
    auth = require_authorization(info, original=draft.design, spec=draft.spec)
    scope = info["scope"]
    assert auth["version"] == 2
    assert auth["basis_digest"] == digest(scope["basis"])
    assert scope["basis"] and not scope["coverage_gaps"]
    assert auth["revision"]["generation"] == draft.generation
    for field in ("base_hash", "source_hash", "shell_hash", "shell_digest", "conditions_digest"):
        assert auth["revision"][field] == info[field]
    assert auth["operation"]["kind"] == "synthetic_copy"
    assert auth["operation"]["fixed_refs"] == plans[key]["locks"]
    assert auth["operation"]["writable_nets"] == scope["allowed"]
    assert auth["operation"]["protected_nets"] == plans[key]["protected_nets"]


@pytest.mark.parametrize(
    "field",
    [
        "source_hash",
        "base_hash",
        "shell_hash",
        "conditions",
        "threshold_mm",
        "slot",
        "bindings",
        "attachments",
    ],
)
def test_standalone_writer_checks_the_bound_revision(signed, field):
    _, plans = signed
    info = deepcopy(plans["shift"]["replacement"])
    if isinstance(info[field], dict):
        info[field]["extra"] = True
    else:
        info[field] = 0.09 if field == "threshold_mm" else "a" * 64
    with pytest.raises(ValueError, match="版本|范围|约束|依据|对中"):
        exchange_for(info)


@pytest.mark.parametrize(
    "text",
    [
        ORIGIN,
        REPORT,
        "J1 先等我确认后再改工程",
        CAP,
        "J1 请勿修改 PCB 文件",
        "J1 换料，但不许修改工程文件开孔已经固定",
        "不准对J1进行任何位移",
        "J1 禁止换型",
        "J1 不允许被替换",
        "J1只能原位更换，按键保持原位",
        "J1 位移不超过0.3mm",
        "J1 可以换型，但禁止改线",
        "J1 更换，保护 VBUS",
        "J1 换型，VBUS不能动",
        "J1 换型，严禁动CC1和CC2",
        "J1 换型，所有走线都不能改",
        "J1 换型，只改 CC1",
        "J1 换型，不准改铜皮",
        "J1 禁止换成 BF-1002",
        "J1换型，不得让这个接口偏离原有安装点",
        "更换 J1，但工程文件现阶段一律不许动",
        "J1 选型，改板工作先暂停",
        "暂时别将J1的替换应用到工程副本里",
        "J1换料。项目文件暂且不能碰",
        "J1停产，先不要应用替换方案到项目中",
        "J1需要新件，工程变更暂缓",
        "J1换型只能在原来的安装位置进行",
        "更新 PCB 先不要进行，J1换件",
        "J1换料，修改设计文件这一步暂缓",
        "J1选型，等我回复后再做",
        "J1换料，先不写入",
        "不能改原项目文件任何副本，J1可替换",
        "J1换料。不要将更改内容写回原件任意工程副本",
        "禁止对 J1 和按键进行更换",
        "J1换料，请勿写入原工程新项目副本",
        "旧板副本现在都不能动，替换J1",
        "J1换件。原件副本这回还是不能改",
    ],
)
def test_independent_signal_check_vetoes_even_a_broken_reparser(signed, monkeypatch, text):
    from eda_persona_layout.boardfit import replacement

    _, plans = signed
    info = deepcopy(plans["free"]["replacement"])
    auth = info["authorization"]
    auth["instruction"] = text
    # Model an omitted predicate at both ends. The simulated broken parser
    # returns a consistent, rehashed scope with no recognizable permission.
    start = text.index("J1")
    info["scope"]["basis"] = [
        dict(info["scope"]["basis"][0], start=start, end=start + 2, text="J1")
    ]
    if "basis_digest" in auth:
        auth["basis_digest"] = digest(info["scope"]["basis"])
    update_digests(info)
    monkeypatch.setattr(replacement, "_scope_from_inputs", lambda *a, **kw: info["scope"])
    with pytest.raises(StalePlan, match="原文|依据|待澄清"):
        exchange_for(info)


@pytest.mark.parametrize("damage", ["waiver", "missing_target", "wrong_noun", "mixed"])
def test_a_wrong_label_is_not_proof_of_the_original_restriction(signed, monkeypatch, damage):
    from eda_persona_layout.boardfit import replacement

    _, plans = signed
    info = deepcopy(plans["free"]["replacement"])
    auth = info["authorization"]
    scope = info["scope"]
    basis = scope["basis"]
    if damage == "missing_target":
        basis.clear()
    elif damage == "wrong_noun":
        basis[0]["subject"] = "S1"
    else:
        suffix = "只能原位换型" if damage == "waiver" else "只能原位换型，最多移动0.4毫米"
        text = auth["instruction"] + "，" + suffix
        auth["instruction"] = text
        basis.append(
            dict(
                basis[0],
                start=text.index(suffix),
                end=len(text),
                text=suffix,
                action="shift",
                effect="not_required" if damage == "waiver" else "limit",
            )
        )
        if damage == "mixed":
            basis[-1].update(value=0.4, unit="mm")
            scope["max_shift_mm"] = auth["max_shift_mm"] = 0.4
    auth["basis_digest"] = digest(basis)
    update_digests(info)
    monkeypatch.setattr(replacement, "_scope_from_inputs", lambda *a, **kw: scope)
    with pytest.raises(StalePlan, match="原文|依据|待澄清"):
        exchange_for(info)


@pytest.mark.parametrize(
    "change", ["missing", "false_zero", "span", "unknown", "rotation", "layer"]
)
def test_scope_proof_and_motion_are_checked_separately(signed, monkeypatch, change):
    from eda_persona_layout.boardfit import replacement

    _, plans = signed
    info = deepcopy(plans["shift"]["replacement"])
    auth = info["authorization"]
    scope = info["scope"]
    row = next(b for b in scope["basis"] if b["effect"] == "limit")
    if change == "missing":
        scope.pop("basis")
    elif change == "false_zero":
        row["value"] = scope["max_shift_mm"] = auth["max_shift_mm"] = 0.4
    elif change == "span":
        row["start"] += 1
    elif change == "unknown":
        scope["coverage_gaps"] = [{"reason": "待确定对象"}]
    elif change == "rotation":
        auth["destination"]["pcb_rotation"] = 90
    else:
        auth["destination"]["layer"] = "bottom"
    if "basis_digest" in auth:
        auth["basis_digest"] = digest(scope.get("basis"))
    update_digests(info)
    monkeypatch.setattr(replacement, "_scope_from_inputs", lambda *a, **kw: info["scope"])
    with pytest.raises(StalePlan, match="约束|依据|原文|位置|朝向|板面"):
        exchange_for(info)


def legacy_record(info):
    """Project a new synthetic example to the previous receipt shape, never save it."""
    item = deepcopy(info)
    item["scope"].pop("coverage_gaps")
    item["scope"].pop("basis")
    item["authorization"] = {
        k: item["authorization"][k]
        for k in (
            "instruction",
            "ref",
            "model",
            "records_digest",
            "locked",
            "protected",
            "board",
            "preview_only",
            "max_shift_mm",
            "scope_digest",
            "origin",
            "destination",
            "poses_digest",
        )
    }
    item["authorization"]["version"] = 1
    update_digests(item)
    return item


@pytest.mark.parametrize("key", ["direct", "shift", "free"])
def test_v1_can_only_be_verified_as_a_receipt(signed, key):
    draft, plans = signed
    info = legacy_record(plans[key]["replacement"])
    before = digest(info)
    auth = require_authorization(info, original=draft.design, spec=draft.spec, receipt=True)
    assert auth["version"] == 1
    with pytest.raises(StalePlan, match="旧|版本"):
        exchange_for(info)
    assert digest(info) == before


@pytest.mark.parametrize("wording", [ORIGIN, REPORT, "请不要更换J1", CAP])
def test_legacy_missing_restriction_does_not_gain_consent(signed, wording):
    _, plans = signed
    info = legacy_record(plans["free"]["replacement"])
    info["authorization"]["instruction"] = wording
    update_digests(info)
    with pytest.raises(StalePlan, match="原文|依据|约束"):
        require_authorization(info, receipt=True)
