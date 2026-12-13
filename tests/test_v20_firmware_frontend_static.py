"""Security and interaction contracts for the version-bound firmware tab."""

import re
from pathlib import Path

from eda_persona_layout import web

STATIC = Path(web.__file__).parent / "static"
HTML, JS, CSS = (
    (STATIC / name).read_text("utf-8") for name in ("index.html", "app.js", "style.css")
)
FW = JS[JS.index("function firmwareContent(") : JS.index("/* v0.19 • one confirmed scope")]


def test_firmware_tab_and_revision_requests():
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
    assert tabs.count('id="pane-tab-firmware">固件</button>') == 1
    assert 'if (paneTab === "firmware") return [firmwareContent(rev)]' in JS
    assert 'encodeURIComponent(session.id) + "/firmware"' in FW
    assert 'await api(url + "?rev=" + rev.rev)' in FW
    assert 'await api(url + "/generate", "POST", { rev: rev.rev, build })' in FW
    assert "!root.isConnected" in FW and "data.rev !== rev.rev" in FW
    assert 'generate.addEventListener("click", () => load(false))' in FW
    assert 'compile.addEventListener("click", () => load(true))' in FW
    assert "重新生成并构建" in FW and "build.stale_reasons" in FW
    assert "data.source_changes" in FW and "!pinmap.can_generate" in FW


def test_firmware_click_highlights_mcu_and_peers():
    for title in ("信号", "MCU 实体脚", "端口/复用", "对端端点", "手册依据", "状态"):
        assert title in FW
    for token in (
        'tr.addEventListener("click"',
        "selected = selected === m ? null : m",
        "selected.mcu_ref",
        "selected.peer_endpoints",
        'peer.split(".")[0]',
        "highlightRefs(svg,",
        "safeSvg(text,",
        "applyCssomStyles(svg)",
        "showPreview(key)",
        "sch_preview",
        "pcb_preview",
        "aria-pressed",
    ):
        assert token in FW
    # Endpoint selection comes from the report, not from a board-specific list of IDs.
    for ref in ("U2", "J3", "TP1"):
        assert f'"{ref}"' not in FW
    shared = JS[JS.index("function highlightRefs(") : JS.index("function syncDiffRows(")]
    assert "findRefNodes(svg, ref)" in shared and "addRing(node)" in shared
    assert "diff-svg-hit" in shared and "diff-svg-dim" in shared
    assert ".firmware-table tbody tr.selected" in CSS and ".firmware-svg" in CSS


def test_firmware_separate_status_and_csp():
    for token in (
        "映射与焊盘同步",
        "固件编译 (Arm GCC)",
        "台架通信与实板运行",
        "build.mapping_status",
        "pcb_sync_status",
        "build.compile_status",
        "build.bench_comm_status",
        "build.hardware_run_status",
        "未验证",
        "ARM_GCC_PATH",
        "build.compiler_version",
        "build.exit_code",
        "d.file",
        "d.line",
        "board_init.c",
        "board_pins.h",
        "data.build_log",
    ):
        assert token in FW
    assert not re.search(
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|onclick=",
        JS + HTML,
        re.IGNORECASE,
    )
    assert not re.search(
        r"<script(?![^>]*\bsrc=)|\son\w+\s*=|(?:src|href)=['\"]https?://", HTML, re.IGNORECASE
    )
    assert not re.search(r"@import|url\(\s*['\"]?https?:", CSS)
    assert not re.search(r"\.on\w+\s*=|https?://|navigator\.serial", FW)
    assert "var(--accent-soft)" in CSS[CSS.index("/* Firmware:") :]
    assert 'api(url + "/observation", "POST"' in FW
    assert "data.build.artifacts.elf.sha256" in FW
    assert "pinmap.unrouted_pairs" in FW
