"""v0.18 comparison stays CSP-safe and keeps legacy hooks through v0.19 reviews."""

import re
from pathlib import Path

from eda_persona_layout import web

STATIC = Path(web.__file__).parent / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
CSS = (STATIC / "style.css").read_text(encoding="utf-8")


def test_diff_entry_points_and_legacy_ids():
    for dom_id in (
        "preview-pane",
        "pane-rev",
        "pane-open",
        "pane-download",
        "pane-copy",
        "pane-body",
        "pane-foot",
        "lightbox",
        "close-wish-result",
        "model-picker",
        "ping-status",
        "pane-compare-prev",
        "pane-tab-diff",
    ):
        assert HTML.count(f'id="{dom_id}"') == 1, dom_id
    assert "许愿式硬件工作台" in HTML and "showModal()" in JS
    assert re.search(r'<button[^>]*role="tab"[^>]*data-pane="diff"[^>]*>改版对照</button>', HTML)
    assert HTML.count('role="tab" data-pane=') == 7


def test_diff_view_is_csp_safe():
    banned = r"innerHTML|outerHTML|insertAdjacentHTML|\beval\(|new Function|document\.write"
    assert not re.search(banned, HTML + JS)
    assert not re.search(r"<script(?![^>]*\bsrc=)|\son\w+\s*=", HTML, re.IGNORECASE)
    assert not re.search(r'(?:src|href)="https?://|@import|url\(\s*["\']?https?:', HTML + CSS)
    assert 'parseFromString(text, "image/svg+xml")' in JS
    assert "document.importNode(root, true)" in JS
    for tag in ("script", "foreignobject"):
        assert f'"{tag}"' in JS
    assert 'name.startsWith("on")' in JS


def test_diff_view_matches_backend_contract():
    assert '"/api/runs/" +' in JS and '"/diff?base="' in JS and '"&target="' in JS
    for field in (
        "base_previews",
        "target_previews",
        "download_url",
        "added_details",
        "removed_details",
        "possible_renames",
        "endpoints_added",
        "endpoints_removed",
        "net_rename_hints",
        "moved_count",
        "edge_changes",
        "layer_flips",
        "recommended_rechecks",
        "integrity_warnings",
        "missing_inputs",
        "summary_counts",
    ):
        assert field in JS, field
    for attr in ("data-designator", "data-cutout", "data-window", "data-boss"):
        assert f'"{attr}"' in JS
    assert "diffSeq" in JS and "selectedDiffRef" in JS and "resetDiffState" in JS
    assert ".diff-svg-hit" in CSS and ".diff-svg-dim" in CSS
    # Reading/comparing never mutates the session. Only explicit user decisions do.
    diff_load = JS[JS.index("async function loadDiff()") : JS.index("function retryDiff()")]
    assert not re.search(r'"(?:POST|PATCH|PUT|DELETE)"|reviewAction\(', diff_load)
    assert re.search(
        r'accept\.addEventListener\("click".*?reviewAction\(prefix \+ "/accept"', JS, re.DOTALL
    )
    rollback = JS[JS.index('$("pane-rollback").addEventListener') : JS.index("function checkTable")]
    assert rollback.index("await confirmDialog(") < rollback.index('reviewAction("/rollback"')
    assert "if (!ok" in rollback
