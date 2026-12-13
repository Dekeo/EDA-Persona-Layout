"""Revision isolation, chart accessibility and the CSP of the eighth pane."""

import re
from pathlib import Path

from eda_persona_layout import web

STATIC = Path(web.__file__).parent / "static"
HTML, JS, CSS = ((STATIC / f).read_text("utf-8") for f in ("index.html", "app.js", "style.css"))


def test_simulation_tab_and_strict_csp():
    tabs = HTML[HTML.index('id="preview-pane"') : HTML.index('id="pane-body"')]
    assert re.findall(r'role="tab" data-pane="([^"]+)"', tabs) == [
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
    assert tabs.count('id="pane-tab-simulation">仿真</button>') == 1
    assert not re.search(
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|onclick=|chart\.js|echarts",
        HTML + JS,
        re.IGNORECASE,
    )
    assert not re.search(
        r"<script(?![^>]*\bsrc=)|\son\w+\s*=|(?:src|href)=['\"]https?://", HTML, re.IGNORECASE
    )
    assert not re.search(r"@import|url\(\s*['\"]?https?:", CSS)
    assert ".sim-chart" in CSS and "var(--accent)" in CSS[CSS.index(".sim-chart") :]


def test_native_plots_and_explicit_actions():
    assert 'if (paneTab === "simulation") return [simulationContent(rev)]' in JS
    block = JS[JS.index("function simulationContent(") : JS.index("/* v0.20 •")]
    for key in (
        'encodeURIComponent(session.id) + "/simulation"',
        '"?rev=" + rev.rev',
        '"/run", "POST"',
        '"/simulation/apply"',
        "candidate_index",
        "confirmed: true",
        "await confirmDialog(",
        "!root.isConnected",
        "job.rev !== rev.rev",
        "load_confirmed",
        "locked_refs",
        "capacitor_candidates",
        "nominal_pct",
        "tolerance_pct",
        "r_tol_pct",
        "c_tol_pct",
        "标称通过",
        "全容差",
        "取消",
        "nominal_pass",
        "tolerance_pass",
        "abs_error_hz",
        "rel_error_pct",
        "job.csv_links",
        "job.ac_curve",
        "job.tran_curve",
        "cutoff_hz",
        "tau_s",
        "63.2%",
        "下载 AC CSV",
        "下载瞬态 CSV",
        "document.createElementNS(SVGNS",
        "Math.log10",
        "stroke-dasharray",
        "pointermove",
        "keydown",
        'job.status !== "ok"',
        "out_of_range",
        "not_run",
        "timeout",
    ):
        assert key in block, key
    assert block.index('job.status !== "ok"') < block.index("job.ac_curve")
    assert "仅验证所选 RC 子电路" in JS and "整板稳定性或 EMC" in JS
    assert not re.search(r"\.on\w+\s*=|https?://", block)
