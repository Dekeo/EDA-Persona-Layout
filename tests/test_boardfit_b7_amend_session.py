"""Editing a named requirement is bound to the last comparison across reloads."""

import pytest
from test_boardfit_b7_reconfirmation import (
    AMBIGUOUS,
    LATER,
    LIMIT,
    NOW,
    choose,
    desk,
    discard,
    handle,
    rank,
)

from eda_persona_layout.boardfit.store import StalePlan

__all__ = ["desk"]


def start_change(app, old, kind=None):
    body = handle(old)
    if kind:
        body["amend"] = {"kind": kind, "review_digest": old["ranking"]["review_digest"]}
    response = app.handle("b5-edit", body)
    return {**old, **response}


@pytest.mark.parametrize(
    "term, acceptable",
    [
        (LATER, "客户已签字。"),
        ("要等张工书面同意。", "张工已书面批准本次换型。"),
        ("要等样机试装合格。", "样机试装已合格。"),
        ("需先取得书面授权。", "我已书面批准本次换型。"),
    ],
)
def test_an_ordinary_edit_cannot_drop_required_evidence_after_reload(desk, term, acceptable):
    app, initial = desk
    prior = rank(app, initial, LIMIT + term)
    edit = start_change(app, prior)
    restored = app.handle("b5-refresh", handle(edit))
    assert restored["requires_rank"] and restored["amending"] == "authority"
    with pytest.raises(ValueError):
        rank(app, restored, LIMIT + NOW)
    with pytest.raises(ValueError):
        rank(app, restored, LIMIT + NOW, "authority")
    with pytest.raises(ValueError):
        rank(app, restored, LIMIT + acceptable + NOW, "connector")
    with pytest.raises(StalePlan):
        choose(app, restored)
    with pytest.raises(StalePlan):
        choose(app, prior)
    assert not app.studio._plans
    retry = rank(app, restored, LIMIT + acceptable + NOW, "authority")
    assert retry["ranking"]["amendment"]["before"]["text"] == LIMIT + term
    offer = choose(app, retry)
    assert offer["delta_mm"] == [0, -0.32]
    discard(app, retry, offer)


@pytest.mark.parametrize(
    "original, kind",
    [(LIMIT + "确认后才可更换。", "authority"), (AMBIGUOUS, "connector")],
)
def test_only_an_explicit_withdrawal_restores_prior_text_and_protections(desk, original, kind):
    app, initial = desk
    prior = rank(app, initial, original, protected=["VBUS"])
    pending = start_change(app, prior, kind)
    assert pending["amending"] == kind and pending["requires_rank"]
    with pytest.raises(ValueError):
        rank(app, pending, LIMIT + NOW)
    refreshed = app.handle("b5-refresh", handle(pending))
    assert refreshed["amending"] == kind
    with pytest.raises(ValueError):
        start_change(app, refreshed, "connector" if kind == "authority" else "authority")
    with pytest.raises(StalePlan):
        app.handle(
            "b5-edit",
            {**handle(refreshed), "amend": {"kind": "restore", "review_digest": "0" * 64}},
        )
    with pytest.raises(ValueError):
        app.handle(
            "b5-edit",
            {
                **handle(refreshed),
                "text": LIMIT + NOW,
                "amend": {"kind": "restore", "review_digest": prior["ranking"]["review_digest"]},
            },
        )
    restored = app.handle(
        "b5-edit",
        {
            **handle(refreshed),
            "amend": {"kind": "restore", "review_digest": prior["ranking"]["review_digest"]},
        },
    )
    assert restored["ranking"]["scope"]["text"] == original
    assert restored["ranking"]["protected"] == ["VBUS"]
    assert restored["ranking"]["review_digest"] != prior["ranking"]["review_digest"]
    assert not restored.get("amending") and not restored["requires_rank"]
    assert not restored.get("id") and not restored.get("approval_digest")
    with pytest.raises(StalePlan):
        choose(app, refreshed)
    with pytest.raises(ValueError):
        choose(app, restored)
    with pytest.raises(ValueError):
        start_change(app, restored, "restore")
    assert not app.studio._plans


def test_no_amendment_can_promote_a_live_candidate_or_reuse_a_preview(desk):
    app, start = desk
    order = rank(app, start, LIMIT + NOW)
    offer = choose(app, order)
    with pytest.raises(ValueError):
        start_change(app, order, "authority")
    with pytest.raises(StalePlan):
        app.handle(
            "b5-save",
            {**handle(order), "id": offer["id"], "approval_digest": offer["approval_digest"]},
        )
    assert not app.studio._plans


@pytest.mark.parametrize(
    "original, kind, corrected",
    [
        (LIMIT + LATER, "authority", LIMIT + "客户已签字。" + NOW),
        (LIMIT + "待批准后再换型。", "authority", LIMIT + NOW),
        (AMBIGUOUS, "connector", AMBIGUOUS.replace("板边", "J1 沿板边")),
    ],
)
def test_failed_direct_amendment_cannot_be_retried_as_an_unbound_edit(
    desk, original, kind, corrected
):
    app, first = desk
    current = rank(app, first, original)
    wider = LIMIT.replace("0.320", "0.450") + NOW
    with pytest.raises(ValueError):
        rank(app, current, wider, kind)
    with pytest.raises(ValueError):
        rank(app, current, wider)
    reload = app.handle("b5-refresh", handle(current))
    assert reload["amending"] == kind and reload["requires_rank"]
    with pytest.raises(ValueError):
        rank(app, reload, LIMIT + NOW)
    with pytest.raises(ValueError):
        rank(app, reload, LIMIT + NOW, "restore")
    result = rank(app, reload, corrected, kind)
    assert result["ranking"]["amendment"]["before"]["text"] == original
    offer = choose(app, result)
    assert offer["delta_mm"] == [0, -0.32]
    discard(app, result, offer)
