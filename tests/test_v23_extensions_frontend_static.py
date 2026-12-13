"""Settings, cross-session scheduling, and the complete v0.22 DOM contract."""

import re
from pathlib import Path

from eda_persona_layout import web

STATIC = Path(web.__file__).parent / "static"
HTML, JS, CSS = (
    (STATIC / file).read_text("utf-8") for file in ("index.html", "app.js", "style.css")
)
LEGACY_IDS = """
i-sidebar i-chip i-plus i-plug i-chart i-search i-gear i-folder i-bolt i-up i-x i-expand
i-chevron i-download i-copy i-open i-file i-sliders i-pin i-tag i-dots i-trash i-pane i-edit
i-spark i-undo i-check app sidebar toggle-sidebar new-design search-toggle tag-filter-btn
run-search run-filter-chip ws-new run-list side-provider side-model side-eda-btn side-eda-dot
side-eda switch-half-offline scrim canvas main-col expand-sidebar topbar-title topbar-rev
topbar-tags topbar-new close-wish-result pane-toggle pane-toggle-label scroll status wish
welcome wish-form template-pick save-root-chip save-root-label model-pill template-btn
template-menu model-choice model-hint send eda-float eda-float-dot eda-float-text wish-result
persona ps-reset ps-tab-habits ps-tab-restyle ps-tab-learn ps-habits ps-hist-input
ps-hist-pick ps-hist-add ps-hist-list ps-extract-preview ps-extract-save ps-pref-summary
ps-preview-banner ps-pref-list ps-reset-bottom ps-restyle ps-src ps-out ps-use-personal
ps-preset-wrap ps-preset ps-preserve ps-restyle-progress ps-restyle-msg ps-restyle-timer
ps-restyle-run ps-restyle-result ps-learn ps-gen ps-edit ps-learn-run ps-cand-card
ps-cand-count ps-cand-warn ps-cand-list ps-learn-apply ps-learn-undo ps-history providers add
cards presets eval eval-form choices cases ranking settings settings-search settings-nav
set-group-models exec-mode val-default_model fallback-list role-mode-hint
val-role-style_profiler val-role-architect val-role-schematic val-role-placement
val-role-critic set-group-project output-root-hint set-output-root pick-output-root
reset-output-root set-group-desktop lceda-edition edition-detect set-lceda-path set-max-repair
set-auto-open settings-empty settings-savebar savebar-text settings-discard settings-save
change-plan plan-title plan-base plan-cancel plan-rules plan-conflicts plan-edit plan-generate
chat-form chat-mode chat-next-rev chat-model-choice plan-preview chat-model-hint chat-send
pane-resizer preview-pane pane-rev pane-compare-prev pane-close baseline-banner baseline-rev
select-baseline pane-warning pane-open pane-download pane-copy pane-rollback rev-status
candidate-note pane-accepted acceptance-history acceptance-records pane-status pane-tabs
pane-tab-sch pane-tab-pcb pane-tab-enclosure pane-tab-metrics pane-tab-files pane-tab-diff
pane-tab-firmware pane-tab-simulation pane-tab-delivery pane-body pane-foot toast editor
provider-form form-title close key-field show-key endpoint test-draft ping-status
protocol-hint vendors fetch-models add-model models-status model-picker model-query model-list
custom-prefix form-error cancel model-selector ms-title ms-sub ms-close ms-query ms-list
session-menu tag-filter-menu rename-dialog rename-form rename-title rename-input rename-error
tags-dialog tags-form tags-title quick-tags custom-tags tag-input note-input tags-error
delete-dialog delete-form delete-title delete-text delete-files delete-error confirm-dialog
confirm-form confirm-title confirm-text confirm-ok lightbox lightbox-title lightbox-zoom
zoom-in zoom-out zoom-reset lightbox-original lightbox-close lightbox-img
"""


def test_settings_extensions_and_csp():
    ids = re.findall(r'\bid="([^"]+)"', HTML)
    assert len(set(ids)) == len(ids) and set(LEGACY_IDS.split()) <= set(ids)
    for group, title in (("plugins", "插件管理"), ("skills", "Skill 管理")):
        assert f'data-target="set-group-{group}">{title}</button>' in HTML
        assert "set-group-" + group in ids
    for name in ("extension-preview", "skill-dialog"):
        assert f'<dialog id="{name}"' in HTML
    assert 'href="/api/extensions/plugins/template"' in HTML and "plugin.json" in HTML
    for base, verbs in (
        ("plugins", ["", "/", "/install", "/toggle"]),
        ("skills", ["", "/", "/import", "/toggle", "/create", "/install-host"]),
    ):
        for verb in verbs:
            assert f'"/api/extensions/{base}{verb}"' in JS
    for token in (
        "price_table_id",
        "active_budget_chars",
        "effective_enabled",
        "plugin_disabled",
        "所属插件已停用",
        "data-pick-into",
        "Claude Code",
        "Antigravity",
        "Codex",
        "查看 SKILL.md",
        "查看清单",
        "confirmDialog",
    ):
        assert token in JS + HTML
    assert "extension-status" in CSS and 'el("label", undefined, "switch")' in JS
    assert re.findall(r'role="tab" data-pane="([^"]+)"', HTML) == [
        "sch",
        "pcb",
        "enclosure",
        "metrics",
        "files",
        "diff",
        "firmware",
        "simulation",
        "delivery",
    ]
    assert not re.search(
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|onclick\s*=|\beval\(|new Function",
        JS + HTML,
        re.IGNORECASE,
    )
    assert not re.search(
        r'<script(?![^>]*\bsrc=)|\son\w+\s*=|(?:src|href)=["\x27]https?://', HTML, re.IGNORECASE
    )
    assert not re.search(r"@import|url\(\s*['\"]?https?:", CSS)


def test_job_identity_polling_and_background_focus():
    assert "const runningJobs = new Map()" in JS
    assert "let pending = null" not in JS and "__pending__" not in JS and "setSending(" not in JS
    wish = JS[JS.index("async function submitWish(") : JS.index("/* v0.22 •")]
    assert 'tempId = "pending-" + jobId' in wish
    assert "runningJobs.set(tempId, job)" in wish and "viewingJob(tempId)" in wish
    assert wish.index('wishFields.wish_text.value = ""') < wish.index("await runTracked")
    assert not re.search(r'runningJobs\.size|\$\("send"\).*?(?:loading|disabled)', JS)
    assert "runningJobs.set(sid, job)" in JS and "viewingJob(sid)" in JS
    assert "runningJobs.has(sessionId)" in JS and '$("chat-send").disabled = running' in JS
    assert "for (const [id, job] of runningJobs)" in JS and "showPendingNew(job)" in JS
    assert "runningJobs.get(key) === job" in JS and "clearInterval(job.ticker)" in JS
    assert "clearTimeout(job.pollTimer)" in JS and "runningJobs.delete(key)" in JS
    assert "inChat() && sessionId === id" in JS and "completedInBackground" in JS
    for block in (
        JS[JS.index("async function loadRuns()") : JS.index("function sessionItem(")],
        JS[JS.index("function refreshCompletedRun(") : JS.index("function choicePayload(")],
    ):
        assert not re.search(r"setWishMode\(|syncChrome\(|showView\(|\.focus\(|renderChat\(", block)
