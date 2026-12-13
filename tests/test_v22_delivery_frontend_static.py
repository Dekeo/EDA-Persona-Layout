"""The ninth pane is scoped to a revision and runs only on explicit user requests."""

import re
from pathlib import Path

from eda_persona_layout import web

STATIC = Path(web.__file__).parent / "static"
HTML, JS, CSS = (
    (STATIC / name).read_text("utf8") for name in ("index.html", "app.js", "style.css")
)
BLOCK = JS[JS.index("/* v0.22 •") : JS.index("/* v0.21 •")]


def test_delivery_tab_and_csp():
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
    assert tabs.count('id="pane-tab-delivery">交付与成本</button>') == 1
    assert 'if (paneTab === "delivery") return [deliveryContent(rev)]' in JS
    assert not re.search(
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|onclick=",
        JS + HTML,
        re.IGNORECASE,
    )
    assert not re.search(
        r"<script(?![^>]*\bsrc=)|\son\w+\s*=|(?:src|href)=['\"]https?://", HTML, re.IGNORECASE
    )
    assert not re.search(r"\.on\w+\s*=|https?://", BLOCK)
    assert not re.search(r"@import|url\(\s*['\"]?https?:", CSS)
    styles = CSS[CSS.index("/* v0.22 •") :]
    assert ".delivery-card" in styles and "var(--accent)" in styles and "@container pane" in styles


def test_delivery_request_scope_cost_and_geometry():
    for key in (
        'encodeURIComponent(session.id) + "/delivery-check"',
        '"?rev=" + rev.rev',
        '"/run", "POST"',
        "!root.isConnected",
        "data.rev !== rev.rev",
        "data.candidate",
        "assembly_report",
        "cutout_center_mm",
        "insertion_direction",
        "min_clearance_mm",
        "plug_clearance_verified",
        "intersection_volume_mm3",
        "position_mm",
        "not_applicable",
        "从该问题发起改板",
        "chatText.value = problem.instruction",
        "await previewPlan()",
        "board_count",
        "spare_ratio",
        "dnp_refs",
        "price_table",
        "purchase_qty",
        "unit_price",
        "missing_or_expired_parts",
        "cost.complete && cost.grand_total != null",
        "known_subtotal",
        "cost.json",
        "delivery_manifest.json",
        "scope_status",
        "required_for_scope",
        "sha256",
        "tampered_files",
        "version_mismatch",
        "pcb_only",
        "pcba",
        "full_assembly",
    ):
        assert key in BLOCK, key
    assert not re.search(r"submitChat\(|reviewAction\(|/accept|/order|parseFloat\(", BLOCK)
