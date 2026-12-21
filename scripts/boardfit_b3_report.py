"""Build the disconnected B3 inspection page from a completed local rehearsal."""

import argparse
import base64
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from html import escape
from pathlib import Path
from urllib.parse import quote

from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.store import file_hash, local_path, project_hash
from eda_persona_layout.boardfit.verification import read_verified

REPO = Path(__file__).resolve().parents[1]
STATIC = REPO / "src/eda_persona_layout/web/static"
PAGE = REPO / "scripts/boardfit_b3_page"
ROOT = REPO / "outputs/boardfit-b3"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def local(path):
    item = local_path(path)
    item.relative_to(REPO)
    return item


def read(path):
    return json.loads(local(path).read_bytes())


def text(path):
    return local(path).read_text(encoding="utf8")


def href(path):
    item = local(path)
    return quote(Path(os.path.relpath(item, ROOT)).as_posix()) + ("/" if item.is_dir() else "")


def link(name, path):
    return f'<a href="{href(path)}">{escape(str(name))}</a>'


def anchors(*pairs):
    return " ".join(link(name, p) for name, p in pairs)


def table(headers, rows):
    heads = "".join(f"<th>{h}</th>" for h in headers)
    return f'<div class="tablebox"><table><thead><tr>{heads}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def row(*items):
    return "<tr>" + "".join(f"<td>{v}</td>" for v in items) + "</tr>"


def mark(value, cls):
    return f'<span class="{cls if value else ""}">{value}</span>'


def board_svg(design, copper, exchange):
    # Board coordinates stay Y-up here. The viewBox is a labelled, flipped overview.
    x, y = exchange["measured"]["origin_mm"]
    width, height = design.board.width_mm, design.board.height_mm
    check((width, height, x, y) == (70, 48, 4.45, 26.65), "首屏仅用于这份合成单灯板")
    items = [
        """<svg viewBox="0 0 500 228" role="img" aria-label="按实际落盘数据绘制的 70 × 48 毫米板顶视图。J1 位于左侧，中心偏差为零。">
    <g transform="translate(186 203) scale(3.8 -3.8)" stroke-linejoin="round" stroke-linecap="round">
    <rect width="70" height="48" rx="1" fill="#164851" stroke="#7dcabc" stroke-width=".42"/>"""
    ]
    for trace in sorted(copper["tracks"], key=lambda t: -t["layer"]):
        x1, y1 = trace["start"]
        x2, y2 = trace["end"]
        ink = "#acdec8" if trace["layer"] == 1 else "#6c9daa"
        if trace["net"] in ("VBUS", "CC1", "CC2"):
            ink = "#ffcd82"
        items.append(
            f'<path stroke="{ink}" stroke-width="{trace["width"]}" fill="none" d="M{x1:g} {y1:g}L{x2:g} {y2:g}"/>'
        )
    for via in copper["vias"]:
        vx, vy = via["center"]
        items.append(
            f'<circle cx="{vx:g}" cy="{vy:g}" r="{via["diameter"] / 2:g}" fill="#0f3540" stroke="#afdac8" stroke-width=".17"/>'
        )
    for c in design.components:
        px, py = c.pcb_pos.x, c.pcb_pos.y
        if c.designator in copper["mounting_drills_mm"]:
            radius = copper["mounting_drills_mm"][c.designator] / 2
            items.append(
                f'<circle cx="{px:g}" cy="{py:g}" r="{radius}" stroke="#a3c4bf" stroke-width=".55" fill="#102f42"/>'
            )
            continue
        w, h = c.width_mm, c.footprint_depth_mm
        fill, stroke = ("#944822", "#ffcb76") if c.designator == "J1" else ("#12323b", "#9bdcc9")
        items.append(
            f'<rect x="{-w / 2:g}" y="{-h / 2:g}" width="{w:g}" height="{h:g}" rx=".28" transform="translate({px:g} {py:g}) rotate({c.pcb_rotation:g})" fill="{fill}" stroke="{stroke}" stroke-width=".28"/>'
        )
    for pad in exchange["pads"]:
        a = pad["board_mm"]
        px = x + a["x"] - a["width"] / 2
        py = y + a["y"] - a["height"] / 2
        items.append(
            f'<rect x="{px:g}" y="{py:g}" width="{a["width"]:g}" height="{a["height"]:g}" fill="#ffdd93" rx=".14"/>'
        )
    items.append("""</g>
    <g fill="none" stroke="#7ba6ac" stroke-width="1"><path d="M186 16V8M452 8v8M186 12H285M353 12H452M459 21h8M459 203h8M463 21v73M463 130v73"/>
    <path d="M218 83h-39v37h46V83h-7M179 101H132L116 85H29" stroke="#ffca76" stroke-width="1.6"/></g>
    <g fill="#b4d4da" font-size="12"><text x="319" y="16" text-anchor="middle">70 mm</text><text x="466" y="116">48</text>
    <text x="29" y="75" fill="#ffcf88" font-size="17" font-weight="700">J1 · BF-612</text>
    <text x="29" y="110">封装原点 ΔY</text><text x="27" y="138" fill="#fff" font-size="23" font-weight="650">−0.35 mm</text>
    <text x="29" y="167" fill="#a6e4d2">孔心偏差　0 mm</text>
    <text x="319" y="221" text-anchor="middle" font-size="11">顶视图　/　副本铜线与器件包络</text></g></svg>""")
    return "".join(items)


def commands(index, review):
    relreview = review.relative_to(REPO)
    relindex = index.relative_to(REPO)
    jobs = [
        (
            "launch",
            "复制启动",
            "ui --case B3 --port 0 --output-root outputs/boardfit-b3/workbench",
            "启动工作台.cmd",
        ),
        ("replay", "复制复现", "boardfit --case B3 --out outputs/boardfit-b3/replay", "复现B3.cmd"),
        (
            "recheck",
            "复制复核",
            f'boardfit-recheck "{relreview}" --project "{relindex}"',
            "复核副本.cmd",
        ),
    ]
    blocks = []
    for key, label, args, name in jobs:
        line = r".\.venv\Scripts\eda-persona.exe " + args
        value = (
            "Set-Location -LiteralPath '"
            + str(REPO).replace("'", "''")
            + "'\n$env:EDA_PERSONA_OFFLINE_ONLY = '1'\n"
            + line
        )
        blocks.append(
            f'<div class="command"><code id="{key}">{escape(value)}</code><button data-copy="{key}" type="button">{label}</button></div>'
        )
        script = (
            r"""@echo off
setlocal
cd /d "%~dp0..\.." || exit /b 1
set "EDA_PERSONA_OFFLINE_ONLY=1"
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
set "NO_PROXY=localhost,127.0.0.1,::1"
set "DO_NOT_TRACK=1"
set "PIP_NO_INDEX=1"
set "OLLAMA_NO_CLOUD=1"
"""
            + line
            + """
set "result=%errorlevel%"
if not "%result%"=="0" echo Exit code %result%
if not defined BOARDFIT_B3_TEST pause
exit /b %result%
"""
        )
        if key == "launch":
            script = script.replace(
                "if not defined BOARDFIT_B3_TEST pause", 'if not "%result%"=="0" pause'
            ).replace(
                line,
                'set "ui_test="\nif defined BOARDFIT_B3_TEST set "ui_test=--no-browser"\n'
                + line
                + " %ui_test%",
            )
        (ROOT / name).write_text(script, encoding="ascii", newline="\r\n")
    return "".join(blocks[:2]), blocks[-1]


CAPTIONS = {
    "shift": (
        "BF-612 补偿",
        "读图后补偿",
        "PDF 第 3 页的 D 为 +0.35 mm。J1 沿 −Y 平移 0.35 mm，回读后沿边误差为 0 mm，14 网保持原线。",
    ),
    "tall": (
        "BF-613 过高",
        "高度拦截",
        "Z 为 2.40 mm。上沿名义间隙 −0.300 mm，最坏 −0.345 mm。对照 0.200 mm 要求仍差 0.545 mm，禁止生成。",
    ),
    "direct": (
        "BF-611 直换",
        "同位换型",
        "基准和插口相同。同步修改原理图和 PCB 型号，J1 和铜线均无需移动。",
    ),
    "negative": (
        "BF-615 反向",
        "负偏移",
        "D 为 −0.25 mm，J1 反向移动到 Y 27.25 mm。候选可回读，演示中已拒绝。",
    ),
    "reroute": (
        "BF-616 局部改线",
        "局部改线",
        "D 为 +0.75 mm。仅 VBUS 需要改线，另外 13 网原样保留。",
    ),
    "protected": (
        "锁定 VBUS",
        "保护拦截",
        "同一颗 BF-616 可以对准开孔，但 VBUS 必须改线。设置保护后禁止生成，原工程不变。",
    ),
    "missing": (
        "BF-614 缺尺寸",
        "资料待确认",
        "缺中心高度 Z，无法计算插口中心和上下余量。需要从图纸补足后重新核对。",
    ),
}


def comparisons(release, visual):
    cases = release / "examples/B3"
    data = read(cases / "scenario.json")
    groups = data["groups"]
    check(set(groups) == set(CAPTIONS), "换型组不完整")
    tabs = []
    payload = {}
    rows = []
    for key, (caption, result, summary) in CAPTIONS.items():
        item = groups[key]
        check(item["outcome"] == item["expected"], key)
        folder = cases / item["id"] if item["id"] else None
        if key == "shift":
            folder = visual
        plan = folder / "plan.json" if folder else cases / (key + "-intercepted.json")
        detail = read(plan)["replacement"]
        check(detail["new"]["record"]["model"] == item["model"], "料号不符")
        material = "reroute" if key == "protected" else key
        images = {}
        records = {}
        for side, src in (("old", "original"), ("new", material)):
            if folder:
                drawing = next(folder.glob(f"{side}-drawing.*"))
                rec = folder / f"{side}-connector.json"
            else:
                drawing = cases / "inputs" / (src + ".svg")
                rec = cases / "inputs" / (src + ".json")
            check(
                file_hash(drawing) == detail[side]["record"]["source"]["image_sha256"],
                "来源图摘要不符",
            )
            images[side] = href(drawing)
            records[side] = href(rec)
        proof = [
            ("范围与条件", plan),
            (
                "原件图",
                drawing.parent / "old-drawing.svg" if folder else cases / "inputs/original.svg",
            ),
            ("替换图", drawing),
        ]
        measured = None
        if folder:
            measured = read(folder / "local/exchange.json")
            check(
                measured["passed"]
                and measured["measured"] == item["candidate"]["exchange"]["measured"],
                "工程与样例回读不同",
            )
            proof.extend(
                [
                    ("回读", folder / "local/exchange.json"),
                    ("逐网差异", folder / "local/diff.json"),
                    ("连通净距", folder / "local/checks.json"),
                ]
            )
            m = measured["measured"]
            audit = release / "native" / ("visual" if key == "shift" else key) / "audit.json"
            report = read(audit)
            check(report["passed"] and report["measured"] == m, "独立复算不符")
            metrics = [
                f"{m['origin_mm'][1]:.2f}",
                f"{m['along_error_mm']:.3f}",
                "、".join(report["changed_nets"]) or "无",
                f"{report['track_length_mm']:.3f}",
                report["via_count"],
                report["unrouted_pairs"],
            ]
            evidence = anchors(("复算", audit), ("改线", folder / "local/routing-impact.json"))
        else:
            metrics = ["—"] * 6
            evidence = link("原因", plan)
        rows.append(row(item["model"], result, *metrics, evidence))
        info = {k: detail.get(k) for k in ("states", "conditions", "old", "new", "selected")}
        payload[key] = {
            "summary": summary,
            "info": info,
            "images": images,
            "records": records,
            "measured": measured,
            "links": [[name, href(p)] for name, p in proof],
        }
        tabs.append(f'<button type="button" data-case="{key}">{caption}</button>')
    return {
        "payload": payload,
        "tabs": "".join(tabs),
        "cases": "".join(rows),
        "scenario": href(cases / "scenario.json"),
    }


def list_tests(path):
    tests = list(ET.parse(local(path / "pytest.xml")).iter("testcase"))
    result = {"passed": 0, "failed": 0, "skipped": 0}
    for case in tests:
        if case.find("skipped") is not None:
            result["skipped"] += 1
        elif case.find("failure") is not None or case.find("error") is not None:
            result["failed"] += 1
        else:
            result["passed"] += 1
    return result


def measures(release, regress, clean):
    groups = read(release / "examples/B3/scenario.json")["groups"]
    control = read(release / "controls/controls.json")
    rotations = read(release / "rotations/rotations.json")
    checks = read(release / "native/summary.json")
    official = read(release / "official/validation.json")
    isolated = read(clean / "report.json")
    suite = list_tests(regress)
    lint = read(regress / "status.json")
    expected = {
        "direct",
        "shift",
        "negative",
        "reroute",
        "visual",
        "import",
        "angle-0",
        "angle-90",
        "angle-180",
        "angle-270",
        "chain-BF-612",
        "chain-BF-615",
    }
    check(
        {c["case"] for c in checks["results"]} == expected
        and checks["passed"] == len(expected)
        and checks["remaining"] == 0,
        "原生结果未齐",
    )
    check(isolated["passed"] and not suite["failed"] and set(lint.values()) == {0}, "回归未通过")
    check(
        official["passed"] == official["files"] and not official["not_run"],
        "正式样例官方校验不完整",
    )
    for entry in official["results"]:
        check(
            entry["sha256"] == file_hash(local(entry["file"]))
            and entry["error"] == 0
            and file_hash(local(release / "official" / entry["receipt"]))
            == entry["receipt_sha256"],
            "官方校验后文件或回执已改变",
        )
    check(checks["failed"] == control["failed"] == 0, "存在未通过检查")
    check(all(a["passed"] for a in rotations) and len(rotations) == 4, "旋转对照不完整")
    check(control["poses"]["passed"] == control["poses"]["checked"] == 840, "位姿校验缺失")
    check(all(not entry["exit"] for entry in read(release / "runs.json")), "示例异常退出")
    check(control["original_hash"] == control["original_after"], "对照基准已变动")
    rows = []

    def test(label, passed, evidence, note, failed=0, skip=0, open_count=0):
        rows.append(
            row(
                label,
                mark(passed, "good"),
                mark(failed, "fail"),
                mark(skip, "skip"),
                mark(open_count, "skip"),
                link(note, evidence),
            )
        )

    test("换型结果与拦截", len(groups), release / "examples/B3/scenario.json", "四份候选，三组停止")
    test(
        "位姿交叉验证",
        control["poses"]["checked"],
        release / "controls/controls.json",
        "正反面、四向、开孔与偏移",
    )
    test(
        "保护与反例",
        control["passed"],
        release / "controls/controls.json",
        "含篡改、硬锁、缺项和过期",
    )
    test("四向工程", len(rotations), release / "rotations/rotations.json", "落盘后反算孔心")
    test(
        "离线连通与净距",
        sum(
            read(release / "native" / k["case"] / "audit.json")["electrical_passed"]
            for k in checks["results"]
        ),
        release / "native/visual/audit.json",
        "每份原生复测前独立读盘",
    )
    ext = official["extensions"]
    test(
        "官方格式校验",
        official["passed"],
        release / "official/validation.json",
        f"{ext['.esch2']} 份原理图、{ext['.epcb2']} 份 PCB",
    )
    test(
        "原生保存重开", checks["passed"], release / "native/summary.json", "两次独立会话，逐份复核"
    )
    for folder, label, message in (
        ("browser", "浏览器完整流程", "图纸、校正、生成和恢复"),
        ("import", "旧板导入", "补充料号，复核换图和过期拦截"),
        ("constraints", "文字约束", "只评估、锁定网络与禁止改线"),
        ("leaders", "模型误读处置", "实测 Z 和 T 对调，校正后仍拦截"),
    ):
        path = release / folder / "browser.json"
        chrome = read(path)
        check(
            chrome["status"] == "passed" and not chrome["external"] and not chrome["errors"],
            f"{folder} 浏览器检查不通过",
        )
        test(label, 1, path, message)
    classic = release / "legacy-web/browser.json"
    older = read(classic)
    check(
        not older["blocked"]
        and not older["failures"]
        and older["observations"][-1]["step"] == "complete",
        "旧工作台检查异常",
    )
    test("原工作台回归", 1, classic, f"{len(older['observations'])} 条操作记录")
    log = release / "logs"
    smoke = read(log / "launch.json")
    stop = read(log / "launch-stop.json")
    replay = read(log / "replay-cli.json")
    checked = read(log / "recheck-cli.json")
    second = read(release / "replay-format/validation.json")
    refs = release / "references/references.json"
    inventory = read(refs)
    for name, summary in (("official", official), ("replay-format", second)):
        batch = inventory["batches"][name]
        check(
            batch["validation_sha256"] == file_hash(release / name / "validation.json")
            and batch["resolved"] == summary["files"] == len(batch["results"]) * 2
            and batch["projects"] == len(batch["results"]),
            "工程引用检查与格式回执不对应",
        )
        for index, evidence in batch["results"].items():
            check(
                evidence["index_sha256"] == file_hash(local(index))
                and evidence["sheet"]["board"] == evidence["pcb"]["board"],
                "工程索引变化或文档引用不符",
            )
    test(
        "本机跨文档引用",
        inventory["resolved"],
        refs,
        f"正式 {inventory['batches']['official']['projects']} 份及复现 {inventory['batches']['replay-format']['projects']} 份工程",
    )
    check(
        smoke["status"] == "passed"
        and smoke["entry"] == "B3"
        and not smoke["errors"]
        and not smoke["external"]
        and stop["remainingListeners"] == 0
        and replay["passed"] == 7
        and checked["passed"]
        and checked["byte_identical"]
        and second["files"] == second["passed"] == 24,
        "启动、复现或复核命令未通过",
    )
    test("三个本机脚本", 3, log / "launch.json", "启动、复现与只读复核")
    test(
        "复现命令额外格式检查",
        second["passed"],
        release / "replay-format/validation.json",
        "独立新目录，单独计数",
    )
    test(
        "项目全量 pytest",
        suite["passed"],
        regress / "pytest.txt",
        "本机环境与跳过原因",
        suite["failed"],
        suite["skipped"],
    )
    counts = isolated["counts"]
    test(
        "隔离源码 pytest",
        counts["passed"],
        clean / "pytest.txt",
        "隐藏客户端，未带旧产物",
        counts["failures"] + counts["errors"],
        counts["skipped"],
    )
    test("Ruff 和 Git", 3, regress / "ruff.txt", "检查、格式与 diff 检查")
    test(
        "第二个独立模型",
        0,
        REPO / "docs/acceptance/boardfit.md",
        "同一模型的文本与视觉只计一种",
        open_count=1,
    )
    test(
        "实物与产品资料",
        0,
        REPO / "docs/boardfit-b3.md",
        "真实选料、插拔、完整公差、STEP、试装",
        open_count=5,
    )
    current = table(["范围", "通过", "失败", "跳过", "未验证", "记录与范围"], rows)
    current += f'<p class="hint">正式批次有 {official["warnings"]} 条警告和 {official["info"]} 条 REF_UNVERIFIABLE 信息。官方单文件校验无法独立核实这些引用，另按每个 .eprj3 索引核对了原理图和 PCB 的板卡归属。格式行按文件计数，含基准、候选与复验副本。故意篡改的反例另列。模型的字段误读见<a href="#misread">读图实测</a>。</p>'
    current += (
        '<div class="links">'
        + anchors(
            ("隔离环境审计", clean / "report.json"),
            ("全量检查状态", regress / "status.json"),
            ("Git 差异检查", regress / "git.txt"),
            ("原始格式回执", release / "official/raw"),
            ("彩排命令", release / "runs.json"),
            ("离线状态", ROOT / "proof/B3-mode-query.json"),
            ("启动截图", log / "launch.png"),
            ("启动测试终止记录", log / "launch-stop.json"),
            ("复现位置", log / "replay-cli.json"),
            ("复现结果", local(replay["out"]) / "B3/scenario.json"),
            ("复核输出", log / "recheck-cli.json"),
        )
        + "</div>"
    )
    return current


def native_table(release):
    labels = {
        "direct": "同位直换",
        "shift": "结构化补偿",
        "negative": "负偏移候选",
        "visual": "PDF 读图补偿",
        "import": "未标料号旧板",
        "reroute": "局部改线",
        "chain-BF-612": "连续换型 1",
        "chain-BF-615": "连续换型 2",
    }
    rows = []
    for record in read(release / "native/summary.json")["results"]:
        case = record["case"]
        stages = read(record["report"])["sessions"]
        check(
            record["passed"]
            and len(stages) == 2
            and all(s["closed"] and s["passed"] for s in stages),
            "原生重开检查未通过",
        )
        native = record["reopened"]
        check(
            native["readback"]["parts"] == 24
            and native["readback"]["endpoints"] == 56
            and native["readback"]["nets"] == 14,
            "网表不完整",
        )
        label = labels.get(case, "朝向 " + case.removeprefix("angle-") + "°")
        rows.append(
            row(
                label,
                escape(record["model"]),
                native["erc"]["issues"],
                native["drc"]["issues"],
                " / ".join(map(str, native["ratlines"])),
                "一致",
                anchors(
                    ("原生", record["report"]), ("回读", release / "native" / case / "audit.json")
                ),
            )
        )
    return table(["复测副本", "料号", "ERC", "DRC", "飞线（两次）", "重开料号", "记录"], rows)


def legacy_results(release, regress, clean):
    rows = []
    for sub, source in (("legacy", "Mock"), ("text", "本机文本")):
        results = read(release / sub / "summary.json")
        for name in ("A", "B", "B2", "C"):
            sample = results[name]
            run = sample["run"]
            check(sample["outcome"] == "passed", name + " 回归不通过")
            choice = run["recommended"]
            record = run["candidates"][choice]
            locks = sample["evidence"].get("locked")
            if name in ("B", "B2"):
                check(len(locks) == 8 and "J1" in locks, "旧面板锁数量不符")
            rows.append(
                row(
                    source,
                    name,
                    choice,
                    len(locks) if locks else "—",
                    len(record["moved"]),
                    len(record["changed_nets"]),
                    record["checks"]["unrouted_pairs"],
                    link("通过", release / sub / name / run["id"] / "case.json"),
                )
            )
    result = table(
        ["模式", "案例", "建议方案", "面板锁", "移动件", "变化网", "未布通", "记录"], rows
    )
    return (
        result
        + f"""<div class="links">{anchors(("模型调用", release / "text/model.json"), ("旧 B 新基准", ROOT / "baseline/B.json"), ("原工作台回归", release / "legacy-web/browser.json"))}</div>
    <p>本机原测试条件跳过在线目录、Arm 工具链、ngspice 和国际版检查。隔离环境额外跳过需要本机 EDA 的检查。完整原因见 {link("本机日志", regress / "pytest.txt")} 和 {link("隔离日志", clean / "pytest.txt")}。</p>
    <p>开发中前两次视觉探测未取得可用读数。调整本机模板和结构化输出后，第 3 次成功。浏览器首轮发现图像显示高度为零，已修正。旋转对照初版未同步旋转测试夹具的接口朝向，三个方向被拦截。修正夹具后，正式四个方向均通过。这些开发记录与上表分开。</p>
    <p>增加指令和撤销测试时，35 条文字约束和 1 条过期撤销测试曾失败。修正了网络保护、仅评估和按计划撤销的逻辑。正式回归使用修正后的代码。</p>
    <div class="links">{anchors(("早期视觉试验", ROOT / "probe-01"), ("首轮浏览器记录", ROOT / "browser-01/browser.json"), ("旋转初测", ROOT / "rotation-01"), ("文字对照初测", ROOT / "proof/wording-red-01.log"), ("过期撤销初测", ROOT / "proof/discard-red-01.log"), ("阶段测试", ROOT / "milestone-02/pytest.txt"))}</div>"""
    )


def sources(release, visual, recognition):
    blind = ROOT / "vision/round-01"
    stress = ROOT / "vision/stress-01"
    result = read(blind / "blind.json")
    comparison = {
        image: {item["key"]: item for item in result["rows"] if item["image"] == image}
        for image in ["1", "2"]
    }
    check(
        result["counts"] == {"hit": 24, "misread": 0, "missing": 0}
        and result["changed_on_second"] == result["expected_changes"]
        and len(result["expected_changes"]) == 10,
        "双图盲测与预期不符",
    )
    check(
        read(stress / "vision-stress.json")["counts"]
        == {"hit": 34, "misread": 0, "missing": 0, "abstained": 2, "invented": 0},
        "加测与预期不符",
    )
    rows = []
    for field, a in comparison["1"].items():
        b = comparison["2"][field]
        label = {"model": "型号", "unit": "单位", "tolerance": "公差"}.get(field, field)
        rows.append(
            row(
                label,
                *[escape(str(val)) for val in (a["raw"], a["expected"], b["raw"], b["expected"])],
            )
        )
    materials = release / "browser/materials"
    pdf = materials / "connectors.pdf"
    record = read(visual / "new-connector.json")
    check(
        record["source"]["sha256"] == file_hash(pdf)
        and record["source"]["page"] == 3
        and recognition["hash"] == record["source"]["image_sha256"],
        "图像与识别原件不符",
    )
    return {
        "pdf": href(pdf),
        "pdf_path": escape(str(local(pdf))),
        "latency": recognition["seconds"],
        "corrections": len(recognition["corrections"]),
        "hits": result["counts"]["hit"],
        "errors": result["counts"]["misread"],
        "missing": result["counts"]["missing"],
        "blind_rows": "".join(rows),
        "vision_links": anchors(
            ("输入页", visual / "new-drawing.png"),
            ("模型回执", visual / "new-vision.json"),
            ("核定数值", visual / "new-connector.json"),
            ("权重与投影", ROOT / "proof/model.json"),
        ),
        "blind_links": anchors(
            ("图一", blind / "1.png"),
            ("原读数一", blind / "raw-1.json"),
            ("图二", blind / "2.png"),
            ("原读数二", blind / "raw-2.json"),
            ("标准答案", blind / "truth.json"),
            ("逐项计分", blind / "blind.json"),
            ("加测", stress / "vision-stress.json"),
        ),
        "inputs": anchors(
            ("手工输入 JSON", materials / "shift.json"),
            ("关联图纸 JSON", materials / "shift-linked.json"),
            ("校正对照 JSON", materials / "fixture-transposition.json"),
            ("焊盘表", materials / "pattern.json"),
            ("JPG", materials / "shift.jpg"),
            ("PNG", materials / "shift.png"),
            ("全部材料", materials),
        ),
    }


def misread(release):
    fixture = ROOT / "vision/leaders-01"
    second = fixture / "2.jpg"
    study = read(fixture / "vision-stress.json")
    raw = read(release / "leaders/vision.json")
    log = read(release / "leaders/browser.json")
    replay = next(s for s in log["steps"] if s["action"] == "off-table")
    wrong = [x for x in study["fields"] if x["status"] == "misread"]
    check(
        study["counts"] == {"hit": 21, "misread": 2, "missing": 0, "abstained": 1, "invented": 0}
        and raw["image_sha256"] == file_hash(second)
        and raw["values"] == replay["values"] == read(fixture / "2.jpg.json")["values"]
        and replay["expectedMissing"] == "D"
        and replay["values"]["D"] == ""
        and replay["hasCandidate"] is False
        and replay["outcome"] == "blocked",
        "无表格图读数、缺项或拦截状态不同",
    )
    check(
        replay["changes"]
        == [{"code": x["field"], "raw": x["raw"], "corrected": x["truth"]} for x in wrong]
        and {x["field"] for x in wrong} == {"Z", "T"},
        "实际校正项与图纸不一致",
    )
    records = []
    for label, path in (
        ("双图盲测", ROOT / "vision/round-01/blind.json"),
        ("乱序、缺标与压缩", ROOT / "vision/stress-01/vision-stress.json"),
        ("无表格箭头图", fixture / "vision-stress.json"),
    ):
        counts = read(path)["counts"]
        records.append(
            row(
                link(label, path),
                counts["hit"],
                mark(counts["misread"], "fail"),
                counts["missing"],
                counts.get("abstained", 0),
                counts.get("invented", 0),
                len(replay["changes"]) if path.parent == fixture else 0,
            )
        )
    screens = release / "leaders/screenshots"
    return {
        "drawing_scores": table(
            ["独立图组", "命中", "误读", "漏读", "正确留空", "臆造", "模拟校正"], records
        ),
        "misread_src": href(second),
        "misread_latency": replay["seconds"],
        "misread_links": anchors(
            ("第一张 PNG", fixture / "1.png"),
            ("第二张 JPG", second),
            ("图纸真值", fixture / "truth.json"),
            ("初次读数", fixture / "2.jpg.json"),
            ("工作台读数", release / "leaders/vision.json"),
            ("校正前", screens / "01-raw-observations.png"),
            ("校正后", screens / "02-corrections.png"),
            ("拦截原因", screens / "03-incomplete.png"),
            ("诊断用提示复测", ROOT / "vision/prompt-check-01/2.jpg.json"),
        ),
    }


def import_flow(release):
    source = release / "import"
    report = read(source / "browser.json")
    received = next(s for s in report["steps"] if s["action"] == "unmarked-import")
    check(
        received["original"] == received["restored"] == project_hash(local(received["index"]))
        and received["hash"] == project_hash(local(received["project"]))
        and [e["path"] for e in report["responses"] if e["status"] == 409]
        == ["/api/boardfit/confirm", "/api/boardfit/review"],
        "旧板导入与过期拦截不完整",
    )
    labels = [
        ("index", "旧板索引", local(received["index"])),
        ("shell", "旧板原壳", local(received["shell"])),
        ("old", "原件记录", source / "materials/original.json"),
        ("new", "替换记录", source / "materials/shift-linked.json"),
        ("pdf", "关联图纸", source / "materials/connectors.pdf"),
    ]
    paths = []
    for kind, label, path in labels:
        uri = "file-" + kind
        paths.append(
            f'<div class="command input-path"><b>{label}</b><code id="{uri}">{escape(str(local(path)))}</code>'
            f'<button type="button" data-copy="{uri}">复制路径</button></div>'
        )
    screenshots = source / "screenshots"
    ui = release / "constraints/screenshots"
    return {
        "import_paths": "".join(paths),
        "import_links": anchors(
            ("无料号拦截", screenshots / "01-unmarked-block.png"),
            ("补充依据", screenshots / "02-explicit-link.png"),
            ("图纸已变化", screenshots / "03-input-stale.png"),
            ("记录已变化", screenshots / "04-accept-stale.png"),
            ("交付副本", screenshots / "05-editor.png"),
            ("只评估", ui / "01-read-only.png"),
            ("指定型号", ui / "02-model-text.png"),
            ("锁定 VBUS", ui / "03-protect.png"),
            ("不改走线", ui / "04-unchanged.png"),
        ),
    }


def engineering(release):
    angle_rows = []
    cases = read(release / "controls/controls.json")["cases"]
    check(
        len(cases) == 43
        and all(case["passed"] and case["source_unchanged"] for case in cases.values()),
        "工程对照未全部保护原件",
    )
    checks = []
    for key, label in (
        ("pad-function", "引脚功能"),
        ("pattern-locators", "定位脚"),
        ("file-lock", "文件硬锁"),
        ("plug-board", "插头干涉"),
        ("plug-tall", "插头过高"),
        ("plug-wide", "插头过宽"),
    ):
        entry = cases[key]
        check(entry.get("actual", entry.get("status")) == "blocked", key)
        checks.append(row(label, "拦截", escape(entry["issues"][0]["message"])))
    check(cases["plug-fits"]["sweep"]["plug_clearance_verified"], "插头扫掠未核查")
    intervals = []
    for condition in ("0.069", "0.070", "0.071"):
        test = cases[f"tolerance-{condition}"]
        values = test["margin"]
        intervals.append(
            row(
                condition,
                f"{values['uncertainty_mm']:.3f}",
                f"{values['remaining_mm']:.3f}",
                "可行" if test["actual"] == "compensated" else mark("拦截", "fail"),
            )
        )
    for rowdata in read(release / "rotations/rotations.json"):
        angle = rowdata["angle"]
        center = rowdata["along_center_mm"]
        coords = ", ".join(f"{x:.2f}" for x in rowdata["origin_mm"])
        affected = "、".join(rowdata["changed_nets"]) or "无"
        names = {"left": "左侧", "right": "右侧", "top": "上侧", "bottom": "下侧"}
        angle_rows.append(
            row(
                str(angle) + "°　" + names[rowdata["edge"]],
                f"{center:.2f}",
                coords,
                f"{rowdata['error_mm']:.3f}",
                affected,
                link("回读", release / "native" / f"angle-{angle}" / "audit.json"),
            )
        )
    return {
        "angles": "".join(angle_rows),
        "counterexamples": table(["检查项", "结果", "原始诊断"], checks),
        "intervals": table(["开孔沿边公差", "合计不确定度", "剩余中心余量", "补偿结论"], intervals),
        "sweep": cases["plug-fits"]["sweep"]["sweep_mm"],
        "controls": anchors(
            ("方向对照", release / "rotations/rotations.json"),
            ("篡改与拦截", release / "controls/controls.json"),
            ("工程压力测试脚本", REPO / "scripts/boardfit_b3_controls.py"),
        ),
    }


def body(release, regress, clean):
    browser = release / "browser"
    screen = browser / "screenshots"
    report = read(browser / "browser.json")
    steps = {r["action"]: r for r in report["steps"]}
    editable = steps["editable"]
    visual = local(browser / "projects/boardfit" / editable["review"])
    project = local(editable["project"])
    project.relative_to(browser / "projects/boardfit/editable")
    check(project_hash(project) == editable["hash"], "可编辑副本已变动")
    proof = audit_replacement(visual, project)
    check(
        proof["passed"] and proof["source_hash"] == steps["rollback"]["restored"],
        "回滚或独立回读未通过",
    )
    check(
        proof["moved"] == ["J1"]
        and not proof["changed_nets"]
        and len(proof["preserved_nets"]) == 14,
        "实际改动范围变化",
    )
    exchange = read(visual / "local/exchange.json")
    check(
        all(
            exchange["prior_identity"][stream]["value"] == "BF-610"
            and not exchange["prior_identity"][stream]["manufacturer_part"]
            and exchange["identity"][stream]["value"] == "BF-612"
            and exchange["identity"][stream]["manufacturer_part"] == "BF-612"
            for stream in ("SCH_PAGE", "PCB")
        ),
        "原件或换型件的双文档型号不同",
    )
    design, copper = read_verified(project.parent)
    check(
        exchange["model"] == "BF-612"
        and exchange["measured"]["along_error_mm"] == 0
        and exchange["measured"]["center_mm"] == [0, 27, 7.2],
        "工作台读图候选不符",
    )
    labels = [
        ("01-board", "01　选中旧板 J1"),
        ("02-source", "02　按字段定位图纸"),
        ("07-json-correction", "03　保留原读数并校正"),
        ("08-pdf", "04　PDF 选第 3 页"),
        ("09-local-vision", "05　本机模型原读数"),
        ("03-height", "06　高度冲突与负余量"),
        ("10-vision-compensation", "07　补偿前后叠图"),
        ("05-readback", "08　检查副本与改线"),
        ("11-native", "09　离线原生核查"),
        ("12-handoff", "10　独立编辑副本"),
        ("13-frozen-image", "11　重启后核对冻结图"),
        ("14-restored", "12　回滚到原版"),
    ]
    gallery = []
    for name, label in labels:
        uri = href(screen / (name + ".png"))
        gallery.append(
            f'<a href="{uri}"><img src="{uri}" width="1440" height="920" loading="lazy" alt="{label}">{label}</a>'
        )
    values = comparisons(release, visual)
    values.update(sources(release, visual, steps["vision-result"]))
    values.update(misread(release))
    values.update(import_flow(release))
    values.update(engineering(release))
    values.update(
        {
            "project": escape(str(project)),
            "folder": href(project.parent),
            "board": board_svg(design, copper, exchange),
            "label": escape(release.name),
            "guide": href(REPO / "docs/boardfit-b3.md"),
            "progress": href(ROOT / "进度.md"),
            "delivery": href(ROOT / "交付说明.md"),
            "screens": href(screen),
            "gallery": "".join(gallery),
            "source_hash": proof["source_hash"],
            "result_hash": proof["observed_hash"],
            "native": native_table(release),
            "summary": measures(release, regress, clean),
            "legacy": legacy_results(release, regress, clean),
            "audit_links": anchors(
                ("原壳", visual / "baseline/original-shell.json"),
                ("原理图预览", visual / "local/sch_preview.svg"),
                ("PCB 预览", visual / "local/pcb_preview.svg"),
                ("原件记录", visual / "old-connector.json"),
                ("新件记录", visual / "new-connector.json"),
                ("改版差异", visual / "local/diff.json"),
                ("净距及连通", visual / "local/checks.json"),
                ("只读复算", release / "native/visual/audit.json"),
            ),
            "old_links": anchors(
                ("旧验收入口", ROOT.parent / "boardfit/验收入口.html"),
                ("旧交付记录", ROOT.parent / "boardfit/客户端交付说明.md"),
                ("G1–G6", REPO / "docs/acceptance/boardfit.md"),
            ),
        }
    )
    values["commands"], values["recheck"] = commands(project, visual)
    return values


def build(release, regress, clean, preview=False):
    values = body(release, regress, clean)
    shared = text(STATIC / "b3.css")
    values["style"] = (
        shared[shared.index("/* Shared engineering plates.") :] + "\n" + text(PAGE / "page.css")
    )
    payload = json.dumps(
        values.pop("payload"), ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).replace("<", "\\u003c")
    script = (
        text(STATIC / "port_views.js")
        + "\n"
        + text(PAGE / "page.js").replace("@@payload@@", payload)
    )
    check("</script" not in script.lower(), "脚本无法安全内嵌")
    values["script"] = script
    values["script_hash"] = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    html = re.sub(r"@@([a-z_]+)@@", lambda m: str(values[m.group(1)]), text(PAGE / "page.html"))
    check("@@" not in html, "模板留有未填内容")
    if preview:
        html = html.replace("B3　/　换型验收", "B3　/　开发预览　·　阶段回归")
    file = ROOT / ("入口预览.html" if preview else "验收入口.html")
    local_path(file, must_exist=False).write_text(html, encoding="utf8", newline="\n")
    print(file, file.stat().st_size, file_hash(file))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--clean", type=Path, required=True)
    parser.add_argument(
        "--preview-with", type=Path, help="先用已有回归生成独立预览，不修改交付入口"
    )
    args = parser.parse_args()
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        parser.error("请设置离线开关")
    release = local(args.release)
    release.relative_to(local(ROOT))
    build(
        release,
        local(args.preview_with or (release / "regression")),
        local(args.clean),
        bool(args.preview_with),
    )
