"""Contracts for the v0.19 local workbench. No browser dependency in pytest."""

import re
from pathlib import Path

from eda_persona_layout import web

STATIC = Path(web.__file__).parent / "static"
HTML, JS, CSS = (
    (STATIC / name).read_text("utf-8") for name in ("index.html", "app.js", "style.css")
)


def block(start, end):
    return JS[JS.index(start) : JS.index(end, JS.index(start) + len(start))]


def test_19_preview_and_explicit_submission():
    ids = re.findall(r'\bid="([^"]+)"', HTML)
    assert len(ids) == len(set(ids))
    assert {
        "plan-preview",
        "plan-generate",
        "plan-edit",
        "plan-cancel",
        "plan-conflicts",
        "pane-accepted",
        "pane-rollback",
        "acceptance-history",
        "baseline-banner",
        "select-baseline",
    } <= set(ids)
    assert HTML.index('id="change-plan"') < HTML.index('id="chat-form"')
    assert 'value="notify_on_move" checked' in HTML and 'value="strict_lock"' in HTML
    preview = block("async function previewPlan(", "function baselineLabel(")
    assert "/change-plan/preview" in preview and "conflicts.length > 0" in preview
    assert 'addEventListener("click", () => submitChat(planPreview))' in preview
    submit = block("async function submitChat(", "async function openSession(")
    assert submit.index("return previewPlan()") < submit.index('"/chat"')
    for token in (
        "change_plan:",
        "base_rev:",
        "base_hash:",
        "require_acceptance: true",
        "setDiffPair(",
        '"diff"',
        "paneOpen = true",
    ):
        assert token in submit


def test_19_no_implicit_accept_and_recheck_guards():
    panel = block("function reviewPanel(", "/* bottom composer")
    assert "diffKpis(d), reviewPanel(d)" in JS
    for token in (
        "routing_disclosure",
        "report.evaluations",
        "rev.plan_checks",
        "report.can_accept !== true",
        "accept.disabled = blocked || report.needs_confirmation",
        "!confirmation.checked",
        "confirm_soft_warnings: confirmation?.checked === true",
        "按最新基准重新对照",
        "rebase: true",
        "/recheck",
        "/reject",
        "/accept",
    ):
        assert token in panel or token in block("function checkTable(", "function reviewPanel(")
    assert 'err.code === "stale_base"' in JS
    assert 'accept.addEventListener("click"' in panel and 'reject.addEventListener("click"' in panel
    assert '"/accept"' not in block("async function submitChat(", "async function openSession(")


def test_19_delivery_baseline_history_and_csp():
    for token in (
        "needs_baseline_selection",
        "accepted_revision",
        "/select-baseline",
        "&allow_candidate=1",
        "&official=1",
        "下载正式交付 .eprj3",
        "下载候选评审副本",
        "session.session_index?.history",
        "baseline_selected",
        "generation_failed",
        "plan_failed",
        "rejected",
        "rollback_from_rev",
        "target_rev: target",
    ):
        assert token in JS
    assert 'rev.rev === session.accepted_revision && rev.delivery?.mode === "native"' in JS
    for tone in ("ok", "bad", "warn", "accent"):
        assert ".review-badge." + tone in CSS and "var(--" + tone + "-soft)" in CSS
    assert not re.search(
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|onclick=",
        JS + HTML,
        re.IGNORECASE,
    )
    assert not re.search(
        r'<script(?![^>]*\bsrc=)|\son\w+\s*=|(?:src|href)="https?://', HTML, re.IGNORECASE
    )
    assert not re.search(r"""@import|url\(\s*["']?https?:""", CSS)
