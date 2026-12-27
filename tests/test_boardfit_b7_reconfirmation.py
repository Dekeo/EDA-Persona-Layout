"""In-place clarifications can narrow a request. Every preview still needs fresh consent."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.web.b5_workspace import B5Workspace

LIMIT = "J1 沿板边最多可挪 0.320 mm。"
NOW = "已确认，现在允许在新副本中换型。"
LATER = "需客户签字后，才允许在新副本中换型。"
AMBIGUOUS = "🔧 J1更换，板边位移上限 0.320 mm"


@pytest.fixture
def desk(tmp_path):
    with format_edition(None):
        app = B5Workspace(tmp_path / "work")
        start = app.handle("b5-open", {})
        draft = app.sessions[start["session"]].draft
        yield app, start
        assert project_hash(draft.source) == draft.source_hash
        assert not app.studio._plans and not app.studio._inflight
        assert not list(tmp_path.rglob("comparison.json"))


def handle(view):
    return {k: view[k] for k in ("session", "revision")}


def rank(app, view, text, kind=None, protected=()):
    extra = {}
    if kind:
        extra["amend"] = {"kind": kind, "review_digest": view["ranking"]["review_digest"]}
    return app.handle(
        "b5-rank",
        {**handle(view), "text": text, "protected": list(protected), "use_model": False, **extra},
    )


def choose(app, view, key="shift", consent=True):
    return app.handle(
        "b5-preview",
        {
            **handle(view),
            "key": key,
            "review_digest": view["ranking"]["review_digest"],
            "approve_scope": consent,
        },
    )


def discard(app, view, plan):
    assert app.handle("b5-discard", {**handle(view), "id": plan["id"]})["discarded"]


def test_clarification_restores_the_literal_limit_and_never_moves_the_board(desk):
    app, start = desk
    old = rank(app, start, AMBIGUOUS)
    scope = old["ranking"]["scope"]
    assert scope["approval"]["state"] == "clarify"
    assert scope["approval"]["edge"] == {"start": 7, "end": 9, "text": "板边"}
    for key in ("direct", "shift"):
        with pytest.raises(ValueError):
            choose(app, old, key)
    edited = app.handle("b5-edit", handle(old))
    old.update(handle(edited))
    clarified = AMBIGUOUS.replace("板边", "J1 沿板边")
    for bad in (AMBIGUOUS, clarified.replace("0.320", "0.4"), clarified.replace("J1 沿", "移动")):
        with pytest.raises((StalePlan, ValueError)):
            rank(app, old, bad, "connector")
    new = rank(app, old, clarified, "connector")
    assert new["ranking"]["amendment"]["before"]["text"] == AMBIGUOUS
    assert new["ranking"]["scope"]["max_shift_mm"] == 0.32
    with pytest.raises(ValueError):
        choose(app, new, consent=False)
    offer = choose(app, new)
    assert offer["delta_mm"] == [0, -0.32]
    discard(app, new, offer)


def test_pending_approval_needs_the_named_party_and_a_new_comparison(desk):
    app, start = desk
    old = rank(app, start, LIMIT + LATER)
    assert old["ranking"]["scope"]["approval"]["state"] == "pending"
    assert old["ranking"]["counts"]["eligible"] == 0
    for key in ("direct", "shift"):
        with pytest.raises(ValueError):
            choose(app, old, key)
    for updated in (
        LIMIT,
        LIMIT + NOW,
        LIMIT + "客户已批准图纸，现在允许在新副本中换型。",
        LIMIT + "客户已签字。",
        LIMIT + LATER + "客户已批准。" + NOW,
        LIMIT + "如果客户已批准，现在允许在副本换型。",
        LIMIT + "客户已签字。没有写入授权。" + NOW,
        LIMIT + "客户已同意了报价。" + NOW,
        LIMIT + "客户已签字确认尺寸。" + NOW,
        LIMIT + "据说客户已签字。" + NOW,
        LIMIT + "客户是否同意我不确定。" + NOW,
        LIMIT + "客户已批准另一份副本。" + NOW,
        LIMIT + "客户同意了吗？" + NOW,
        LIMIT + "客户已批准上次换型。" + NOW,
    ):
        with pytest.raises((StalePlan, ValueError)):
            rank(app, old, updated, "authority")
        assert not app.studio._plans
    granted = LIMIT + "客户已签字，现在允许在新副本中换型。"
    new = rank(app, old, granted, "authority")
    amendment = new["ranking"]["amendment"]
    assert amendment["before"]["text"] == LIMIT + LATER
    assert amendment["previous_digest"] == old["ranking"]["review_digest"]
    assert amendment["after"]["text"] == granted
    assert new["ranking"]["review_digest"] != amendment["previous_digest"]
    with pytest.raises(StalePlan):
        choose(app, old)
    offer = choose(app, new)
    assert offer["approval"]["state"] == "request"
    assert offer["delta_mm"] == [0, -0.32]
    frozen = app.studio._plans[offer["id"]][1]
    assert frozen["amendment"] == amendment
    app.handle("b5-refresh", handle(new))
    with pytest.raises(ValueError):
        app.studio.confirm(offer["id"], approval_digest=offer["approval_digest"])


def test_in_place_grant_cannot_drop_report_protection_cap_or_user_lock(desk):
    app, start = desk
    for constraint, proposed in [
        ("仅报告。", LIMIT + NOW),
        ("禁止改动 VBUS。", LIMIT + NOW),
        ("禁止更换 J1。", LIMIT + NOW),
        ("J1 保持原位。", LIMIT + NOW),
        ("", LIMIT.replace("0.320", "0.350") + NOW),
        ("", "更换 J1。" + NOW),
        ("", LIMIT + "无权改板。" + NOW),
    ]:
        start = rank(app, start, LIMIT + constraint + "确认后，可在新副本中换型。")
        with pytest.raises((StalePlan, ValueError)):
            rank(app, start, proposed, "authority")
        assert not app.studio._plans
        # Each next constraint is a separate order. End the rejected
        # amendment explicitly before starting it.
        assert app.handle("b5-decline", handle(start))["source_unchanged"]
        start = app.handle("b5-open", {})
    old = rank(app, start, LIMIT + "目前没有写入授权。请列出备选项。", protected=["VBUS"])
    with pytest.raises((StalePlan, ValueError)):
        rank(app, old, LIMIT + NOW, "authority")
    current = rank(app, old, LIMIT + NOW, "authority", protected=["VBUS"])
    assert "VBUS" in current["ranking"]["scope"]["protected_nets"]
    offer = choose(app, current, "direct")
    assert offer["delta_mm"] == [0, 0]
    discard(app, current, offer)


def test_stale_or_untrusted_update_fails_closed_and_consumes_prior_preview(desk):
    app, start = desk
    for extra in (
        {"kind": "authority", "review_digest": "f" * 64},
        {"kind": "authority", "review_digest": start["ranking"]["review_digest"], "approved": True},
        {"kind": "board", "review_digest": start["ranking"]["review_digest"]},
        True,
        None,
    ):
        offer = choose(app, start)
        with pytest.raises((ValueError, TypeError, StalePlan)):
            app.handle(
                "b5-rank",
                {
                    **handle(start),
                    "text": LIMIT + NOW,
                    "protected": [],
                    "use_model": False,
                    "amend": extra,
                },
            )
        assert not app.studio._plans
        with pytest.raises((StalePlan, ValueError)):
            app.studio.confirm(offer["id"], approval_digest=offer["approval_digest"])
        start = rank(app, start, LIMIT + NOW)


def test_comparison_must_remain_current_through_confirm(desk):
    app, start = desk
    offer = choose(app, start)
    key = app.sessions[start["session"]].draft.key
    approved = app.studio._comparisons[key]
    assert approved[1]
    app.studio._comparisons[key] = (approved[0], frozenset())
    with pytest.raises(StalePlan):
        app.studio.confirm(offer["id"], approval_digest=offer["approval_digest"])
    assert not (app.studio.root / offer["id"]).exists()


def test_approval_record_recomputed_even_if_ranking_refreshes(desk):
    app, start = desk
    old = rank(app, start, LIMIT + "确认后，可在副本中换型。")
    assert old["ranking"]["scope"]["approval"]["state"] == "pending"
    forged = deepcopy(old)
    forged["ranking"]["scope"]["approval"].update(state="request", events=[])
    with pytest.raises(ValueError):
        choose(app, forged)
    assert (
        app.handle("b5-refresh", handle(old))["ranking"]["scope"]["approval"]["state"] == "pending"
    )


def test_general_revision_analysis_cannot_issue_a_writable_id(tmp_path):
    with format_edition(None):
        studio = Studio(tmp_path / "general")
        draft = studio.open_template("single", reuse=True)
        first = studio.plan(draft, "仅允许移动 C3。", zones=[B_ZONE])
        assert first["id"]
        for instruction in (
            "确认后，可在新副本中改板。",
            "仅分析。不要写入。",
            "方案还没批下来，现在无权改板。",
            "目前没有写入授权。请列出备选项。",
        ):
            result = studio.plan(draft, "仅允许移动 C3。" + instruction, zones=[B_ZONE])
            assert not result.get("id") and not result.get("approval_digest")
            assert result["preview_only"] and result["zones"]
            assert not studio._plans
        with pytest.raises(ValueError):
            studio.confirm(first["id"])
        assert not list(tmp_path.rglob("comparison.json"))
        fresh = studio.plan(
            draft, "原板不改。仅允许移动 C3。已批准在新副本中改板。", zones=[B_ZONE]
        )
        assert fresh["id"] != first["id"] and fresh["id"]
        studio.discard(fresh["id"])


def test_connector_clarification_and_external_approval_are_independent(desk):
    app, start = desk
    raw = AMBIGUOUS + "。客户和主管签字后，可在副本换型。"
    old = rank(app, start, raw)
    explicit = AMBIGUOUS.replace("板边", "J1 沿板边")
    with pytest.raises(ValueError):
        rank(app, old, "J1 换型。客户和主管都已签字，现在允许在新副本中换型。", "authority")
    clarified = rank(app, old, raw.replace(AMBIGUOUS, explicit), "connector")
    assert clarified["ranking"]["scope"]["max_shift_mm"] == 0.32
    assert clarified["ranking"]["scope"]["approval"]["state"] == "pending"
    with pytest.raises(ValueError):
        choose(app, clarified)
    with pytest.raises(ValueError):
        rank(app, clarified, explicit + "。主管已签字，现在允许在新副本中换型。", "authority")
    with pytest.raises(ValueError, match="客户"):
        rank(
            app,
            clarified,
            explicit + "。客户已同意了报价，主管已签字，现在允许在新副本中换型。",
            "authority",
        )
    fresh = rank(
        app, clarified, explicit + "。客户和主管都已签字，现在允许在新副本中换型。", "authority"
    )
    offer = choose(app, fresh)
    assert offer["delta_mm"] == [0, -0.32]
    discard(app, fresh, offer)
