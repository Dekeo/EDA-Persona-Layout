"""Build a file:// B5 review using only a previously rehearsed synthetic case.

The optional evidence index can point to files *inside* the output tree. No
project is edited and no client is contacted. A second invocation cannot
replace an existing report, its payload, or any pre-existing file.
"""

import argparse
import csv
import io
import json
import re
from pathlib import Path
from uuid import uuid4

from eda_persona_layout.boardfit.b5_copy_sheet import fill_from_copy
from eda_persona_layout.boardfit.b5_examples import B5_TEXT
from eda_persona_layout.boardfit.b5_intake import (
    blank_sheet,
    example_sheet,
    inspect_sheet,
    load_sheet,
)
from eda_persona_layout.boardfit.b5_protection import collect_protection, protection_csv
from eda_persona_layout.boardfit.b5_reading import verify_explanation
from eda_persona_layout.boardfit.b5_review import CANDIDATES, fixture_pair, rank_fixture
from eda_persona_layout.boardfit.b5_shortlist import shortlist_csv
from eda_persona_layout.boardfit.b5_span import span_csv
from eda_persona_layout.boardfit.b5_sweep import KEYS, Sweep, verify_position
from eda_persona_layout.boardfit.port_audit import audit_handoff
from eda_persona_layout.boardfit.store import file_hash, local_path, output_path
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_meta import digest, sha256
from eda_persona_layout.web.b5_workspace import B5Workspace, review_view
from eda_persona_layout.web.server import B5_ASSETS, STATIC

ASSET_DIR = "验收资源"
ENTRY = "验收入口.html"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; "
    "form-action 'none'; worker-src 'none'"
)
DATA = "本次读数.js"
LINK_TYPES = {".json", ".csv", ".md", ".txt", ".png"}
PS_COMMAND = (
    "$env:EDA_PERSONA_OFFLINE_ONLY = '1'\n"
    "$env:PYTHONUTF8 = '1'\n"
    ".\\.venv\\Scripts\\eda-persona.exe ui --case B5 --port 0 --no-browser "
    "--output-root outputs/boardfit-b5/workbench"
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "报告数据含重复字段")
        return result

    p = local_path(path)
    require(p.is_file() and p.stat().st_size < 16 * 1024**2, "报告数据大小或类型不符")
    return json.loads(p.read_bytes(), object_pairs_hook=unique)


def script(payload):
    """JSON.parse keeps untrusted keys as data. Nothing is embedded in HTML."""
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    text = json.dumps(encoded, ensure_ascii=False)
    for symbol in "<>&\u2028\u2029":
        text = text.replace(symbol, f"\\u{ord(symbol):04x}")
    return '"use strict";\nwindow.BoardFitB5Report = JSON.parse(' + text + ");\n"


def attachment(out, link):
    require(isinstance(link, dict) and set(link) == {"title", "path", "description"}, "证据项不符")
    name = link["path"]
    require(
        all(isinstance(v, str) and v.strip() for v in link.values())
        and not re.search(r"[:\\?#%]|^/|(?:^|/)\.\.?(?:/|$)", name)
        and Path(name).suffix.lower() in LINK_TYPES,
        "仅允许报告内的本机相对资料链接",
    )
    p = local_path(out / name)
    require(p.is_relative_to(out) and p.is_file(), "未找到报告内证据")
    return {**link, "sha256": file_hash(p)}


def auxiliary_proofs(root, studio, draft, evidence):
    """Reopen the sheet, the denied plans and the actual editable handoff."""
    source, shell = draft.source, draft.shell
    path = root / "teaching-measurement.json"
    expected = fill_from_copy(example_sheet(draft), source, shell)
    require(
        digest(read(root / "empty-measurement.json")) == digest(blank_sheet())
        and digest(read(path)) == digest(expected),
        "量测底稿或教学输入与冻结板壳不符",
    )
    inspected = inspect_sheet(load_sheet(path), project=source, shell=shell)
    checks = inspected["copy"]
    require(
        digest(inspected) == digest(read(root / "measurement-review.json"))
        and checks["binding_match"] is True
        and checks["before"] == checks["after"] == evidence["source_hash"]
        and checks["binding"]["shell_sha256"] == evidence["shell_hash"]
        and checks["shell_complete"]
        and len(checks["comparisons"]) == 30
        and all(v["match"] is True for v in checks["comparisons"])
        and not inspected["writable"]
        and inspected["status"] == "review",
        "量测回执与独立副本不一致",
    )
    expected_denials = set(CANDIDATES) - set(evidence["groups"])
    denied = evidence["denied"]
    require(
        set(denied) == expected_denials | {"stale_plan"}
        and denied["stale_plan"]["refused"] is True,
        "缺少拦截记录或过期计划复验",
    )
    for key in sorted(expected_denials):
        plan = studio.plan_replacement(
            draft, B5_TEXT, ref="J1", approve_scope=True, **fixture_pair(key)
        )
        require(
            plan["id"] is None
            and not studio._plans
            and digest(plan) == digest(read(root / (key + "-denied.json")))
            and plan["replacement"]["outcome"] == denied[key]["outcome"]
            and plan["replacement"]["issues"] == denied[key]["issues"],
            f"{key} 拦截记录与复算不一致",
        )
    shift = evidence["groups"]["shift"]
    rid = shift["id"]
    actual = audit_handoff(root / rid, shift["editable"])
    require(
        digest(actual) == digest(read(root / rid / "editable-readback.json")),
        "编辑副本与首次回读不一致",
    )
    return {
        "handoff": actual["handoff"],
        "measurement": {
            "binding": checks["binding"],
            "input_sha256": inspected["input_sha256"],
            "fields_checked": len(checks["comparisons"]),
            "writable": False,
        },
        "denied": sorted(expected_denials),
    }


def original_fixture(root):
    sources = list(local_path(root / "B5" / "fixture").glob("*/shell.json"))
    require(len(sources) == 1, "合成原板不唯一")
    source = local_path(sources[0])
    projects = list(source.parent.glob("*/*.eprj3"))
    require(len(projects) == 1, "未找到合成原板")
    # Never bind a dry comparison to the live post-rollback head.
    studio = Studio(root / ("read-only-" + uuid4().hex))
    return studio, studio.open_project(local_path(projects[0]).parent, source)


def review_data(case, *, sweep=False, locks=False):
    root = local_path(case)
    result = read(root / "B5.json")["B5"]
    case_root = local_path(root / "B5")
    evidence = result["evidence"]
    groups = evidence["groups"]
    require(
        result["case"] == "B5"
        and result["outcome"] == "passed"
        and evidence["origin"] == "synthetic"
        and evidence["source_unchanged"] is True
        and evidence["real_exchange"] == "not_achieved"
        and set(groups) == {"direct", "negative", "shift"},
        "需要通过实际 B5 合成复演的输出目录",
    )
    ranking = read(case_root / "comparison-cards.json")
    require(
        ranking["synthetic"] is True
        and ranking["scope"]["text"] == B5_TEXT
        and [c["key"] for c in ranking["candidates"] if c["status"] == "eligible"] == list(groups)
        and set(CANDIDATES) == {c["key"] for c in ranking["candidates"]}
        and ranking["advice"] == evidence["advice"]
        and ranking["advice"]["can_approve"] is False,
        "合成比选范围不一致",
    )
    studio = Studio(case_root)
    reviews = {}
    for entry in ranking["candidates"]:
        key = entry["key"]
        if key not in groups:
            denial = evidence["denied"][key]
            require(
                denial["outcome"] == entry["status"]
                and not denial["copy_created"]
                and not denial["id_issued"]
                and denial["before"] == denial["after"] == evidence["source_hash"],
                "反例不是只读拦截",
            )
            continue
        record = groups[key]
        rid = record["id"]
        require(isinstance(rid, str) and re.fullmatch(r"[0-9a-f]{32}", rid), "合成评审编号不符")
        disk = review_view(studio, rid)
        audit = disk["audit"]
        require(
            digest(disk.get("reading", {}).get("advice")) == digest(ranking["advice"]),
            "合成副本的冻结需求回执与本次比选不一致",
        )
        require(
            not disk["warning"]
            and not disk["checkpoint_warning"]
            and (
                (key == "shift" and not disk["stale"] and disk["generation"] == 2)
                or (
                    key != "shift"
                    and disk["status"] == "rejected"
                    and disk["generation"] == 0
                    and disk["historical_only"]
                )
            )
            and audit["passed"] is True
            and audit["original_unchanged"] is True
            and disk["model"] == record["model"] == entry["model"]
            and disk["baseline_hash"] == disk["active_hash"] == evidence["source_hash"]
            and disk["shell_hash"] == evidence["shell_hash"]
            and audit["observed_hash"] == record["candidate_hash"]
            and audit["records_digest"] == entry["records_digest"]
            and disk["status"] == record["decision"]
            and digest(record["readback"])
            == digest(audit)
            == digest(read(case_root / rid / "readback.json")),
            "保存副本与重新审计结果不一致",
        )
        audit.pop("project")
        disk.pop("checks")
        reviews[key] = disk
    shift = groups["shift"]
    require(
        shift["editable_rechecked"]
        and shift["restored_hash"] == evidence["source_hash"]
        and shift["accepted_hash"] == shift["candidate_hash"]
        and shift["decision"] == "rolled_back"
        and digest(read(case_root / shift["id"] / "case.json")) == digest(result),
        "未核到回滚与审核记录",
    )
    # Repeat ranking from the original files, not from predicted metrics stored in a card.
    baseline_studio, draft = original_fixture(root)
    fresh = rank_fixture(baseline_studio, draft)
    verify_explanation(fresh["scope"], ranking["advice"])
    require(not baseline_studio.root.exists(), "核查过程产生意外文件")
    require(
        digest({k: v for k, v in fresh.items() if k != "advice"})
        == digest({k: v for k, v in ranking.items() if k != "advice"}),
        "比选资料或试算结果已改变，请重新生成合成实验",
    )
    reviews["shift"]["proofs"] = auxiliary_proofs(case_root, baseline_studio, draft, evidence)
    baseline_studio._guard(draft)
    require(not baseline_studio.root.exists(), "量测复核产生意外文件")
    scan = {}
    if sweep:
        for key in KEYS:
            item = Sweep.prepare(draft, ranking, key).collect()
            item["saved_hash"] = verify_position(item, reviews[key]["audit"])
            scan[key] = item
        baseline_studio._guard(draft)
        require(not baseline_studio.root.exists(), "只读扫描产生了意外文件")
    study = collect_protection(baseline_studio, draft, ranking, reviews) if locks else None
    return ranking, reviews, scan, study


def scan_csv(scan):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        [
            "合成型号",
            "位移轴",
            "位移 mm",
            "有磁盘对照",
            "状态",
            "开孔偏差 mm",
            "接口最坏余量 mm",
            "最紧约束",
            "移动器件",
            "改变网络",
            "旧线不能保留",
            "无关网络数",
            "保留数",
            "总网络数",
            "总线长 mm",
            "过孔",
            "未连通对",
            "薄弱接触（脚号 / 中心线内缩 mm）",
            "停止原因",
        ]
    )
    for group in scan.values():
        info = group["info"]
        for r in group["samples"]:

            def nets(names):
                return " / ".join(names) or "无"

            fields = [
                info["model"],
                info["axis"],
                r["delta_mm"],
                "是" if r["um"] == info["picked_um"] else "否",
                r["status"],
                r["along_error_mm"],
                r["remaining_mm"],
                r["label"],
            ]
            stats = (
                [
                    nets(r["moved"]),
                    nets(r["changed_nets"]),
                    nets(r["required_nets"]),
                    len(r["other_nets"]),
                    len(r["preserved_nets"]),
                    info["net_count"],
                    r["track_length_mm"],
                    r["via_count"],
                    r["unrouted_pairs"],
                    nets([f"{d['pad']} / {d['inset_mm']}" for d in r["contact_review"]]),
                ]
                if r["routed"]
                else [""] * 10
            )
            writer.writerow(fields + stats + [" / ".join(r["reasons"])])
    return stream.getvalue().encode("utf-8-sig")


def payload(
    case,
    root,
    survey=None,
    *,
    index=None,
    cases=None,
    sweep=False,
    locks=False,
    readings=None,
    optics=None,
):
    ranking, reviews, scan, study = review_data(case, sweep=sweep, locks=locks)
    library = B5Workspace(root / ("unused-" + uuid4().hex), survey=survey)
    catalogue = library.handle("b5-catalogue", {})
    refs = {} if index is None else read(index)
    require(isinstance(refs, dict) and set(refs) <= {"links", "results"}, "索引仅接收链接和复测表")
    links = [attachment(root, item) for item in refs.get("links", [])]
    rows = refs.get("results", [])
    require(
        isinstance(rows, list)
        and all(
            isinstance(row, list) and len(row) == 3 and all(isinstance(s, str) and s for s in row)
            for row in rows
        ),
        "复测表需要三列文本",
    )
    artifacts = {}
    for key, rec in reviews.items():
        # Never hyperlink a .eprj3 or an original document to the browser.
        filename = ASSET_DIR + "/" + key + "-readback.json"
        artifacts[key] = {"audit": filename}
        links.append(
            {
                "path": filename,
                "title": rec["model"] + " · 合成回读",
                "description": "磁盘独立复核。省略本机工程路径。",
            }
        )
    command = PS_COMMAND
    if survey is not None:
        path = local_path(survey)
        repo = Path(__file__).resolve().parents[1]
        if path.is_relative_to(repo):
            relative = path.relative_to(repo).as_posix().replace("'", "''")
            command += " --b5-survey '" + relative + "'"
    result = {
        "version": "BoardFit-B5/view-1",
        "catalogue": catalogue,
        "ranking": ranking,
        "reviews": reviews,
        "artifacts": artifacts,
        "links": links,
        "results": rows,
        "command": command,
    }
    if catalogue["survey"].get("shortlist"):
        links.append(
            {
                "path": ASSET_DIR + "/shortlist.csv",
                "title": "按假定原件逐项排除 · 真实目录",
                "description": "每种基准、比较件、首次排除原因、单件冲突、缺证清单与双侧回执摘要。全部只读。",
            }
        )
    if catalogue["survey"].get("spans"):
        links.append(
            {
                "path": ASSET_DIR + "/spans.csv",
                "title": "焊盘跨距 · 精确重合的必要条件",
                "description": "逐对列出可比较的跨距数、实体编号与无法由平移和旋转消除的中心偏差下界。未计装配公差。",
            }
        )
    if optics:
        if __package__:
            from .boardfit_b5_optics import check
        else:
            from boardfit_b5_optics import check
        result["optics"] = check(optics)
        links.append(
            {
                "path": ASSET_DIR + "/optics.json",
                "title": "本机模型 · 两份真实图纸的整页与局部",
                "description": "32 个核对项，逐视图原始答复、错读与漏读。仅含尺寸摘录，无原图或授权。",
            }
        )
    if readings:
        if __package__:
            from .boardfit_b5_briefs import replay_fixture
        else:
            from boardfit_b5_briefs import replay_fixture
        observations = replay_fixture(readings, *original_fixture(local_path(case)))
        require(
            observations["source_sha256"] == ranking["scope"]["source_hash"], "需求复演原板不符"
        )
        result["readings"] = observations
        links.append(
            {
                "path": ASSET_DIR + "/readings.json",
                "title": "本机模型 · 合成指令对照",
                "description": "预置标签、逐句原始答复、规则区间、比选状态与只读拦截。无模型授权。",
            }
        )
    if study:
        result["protection"] = study
        links.extend(
            [
                {
                    "path": ASSET_DIR + "/locks.csv",
                    "title": "保护网络组合 · 合成",
                    "description": "逐组合、逐候选复验。控件与文字输入分别核对。",
                },
                {
                    "path": ASSET_DIR + "/locks.json",
                    "title": "冻结铜线 · 合成",
                    "description": "两种位置下的铜线读数、实际锁线与评审摘要。",
                },
            ]
        )
    if scan:
        result["sweep"] = scan
        links.extend(
            [
                {
                    "path": ASSET_DIR + "/positions.csv",
                    "title": "J1 位移逐点表 · 合成",
                    "description": "步长 0.001 mm。空白表示拦截后未试布。每款只有比选位置保存了工程。",
                },
                {
                    "path": ASSET_DIR + "/positions.json",
                    "title": "位移与焊盘接触 · 原始数值",
                    "description": "三款合成件逐点从原板重算，含线宽、线段、最大内缩坐标及回读摘要。",
                },
            ]
        )
    if cases is not None:
        if __package__:
            from .boardfit_b5_benchmark import compare
        else:
            from boardfit_b5_benchmark import compare

        # The comparison is regenerated from the sealed disk projects. The
        # optional link index is never a source of engineering metrics.
        observed = compare(cases=cases, b5=case)
        result["comparison"] = observed
        for key, review in reviews.items():
            row = observed["groups"]["B5-" + key]["modes"]["local"]
            require(
                row["project_sha256"] == review["audit"]["observed_hash"]
                and row["changed_nets"] == review["audit"]["changed_nets"],
                "同板对照与本次合成回读不符",
            )
    return result


def _encoded(value):
    if isinstance(value, dict):
        value = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if isinstance(value, str):
        value = value.encode("utf8")
    return value


def entry_html():
    html = (STATIC / "b5.html").read_text("utf8")
    html = html.replace(
        "<!-- B5_CSP -->", f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
    )
    html = html.replace("<!-- B5_DATA -->", f'<script defer src="{ASSET_DIR}/{DATA}"></script>')
    for name, _ in B5_ASSETS.values():
        require(html.count(f'"{name}"') == 1, "页面与配套脚本清单不一致")
        html = html.replace(f'"{name}"', f'"{ASSET_DIR}/{name}"')
    return html


def resources(report):
    yield DATA, script(report)
    if report.get("catalogue", {}).get("survey", {}).get("shortlist"):
        yield "shortlist.csv", shortlist_csv(report["catalogue"]["survey"])
    if report.get("catalogue", {}).get("survey", {}).get("spans"):
        yield "spans.csv", span_csv(report["catalogue"]["survey"])
    if images := report.get("optics"):
        yield "optics.json", images
    if observations := report.get("readings"):
        yield "readings.json", observations
    if study := report.get("protection"):
        yield "locks.json", study
        yield "locks.csv", protection_csv(study)
    if scan := report.get("sweep"):
        yield "positions.json", scan
        yield "positions.csv", scan_csv(scan)
    for name, _ in B5_ASSETS.values():
        yield name, (STATIC / name).read_bytes()
    for key, values in report["artifacts"].items():
        yield Path(values["audit"]).name, report["reviews"][key]["audit"]


def file_set(report):
    """Reconstruct from source. Never follow paths or run JS from a saved manifest."""
    files = {ASSET_DIR + "/" + k: _encoded(v) for k, v in resources(report)}
    files[ENTRY] = _encoded(entry_html())
    hashes = {name: sha256(content) for name, content in files.items()}
    seen = set()
    for link in report["links"]:
        name = link["path"]
        require(name.casefold() not in seen, "证据目录中有重复链接")
        seen.add(name.casefold())
        if "sha256" in link:
            require(
                name not in files and not name.casefold().startswith(ASSET_DIR.casefold() + "/"),
                "补充证据不能替换内置资源",
            )
            hashes[name] = link["sha256"]
        require(name in hashes, "证据链接没有核对依据")
    return files, hashes


def check_files(root, expected, *, check_manifest=True):
    for name, value in expected.items():
        path = local_path(root / name)
        require(
            path.is_relative_to(root) and file_hash(path) == value,
            f"验收文件或链接证据已改变 · {name}",
        )
    if not check_manifest:
        return None
    ledger = local_path(root / ASSET_DIR / "文件清单.json")
    require(read(ledger) == expected, "文件清单与重新计算的摘要不一致")
    return file_hash(ledger)


def build(
    case,
    out,
    *,
    survey=None,
    index=None,
    cases=None,
    sweep=False,
    locks=False,
    readings=None,
    optics=None,
):
    root = output_path(out)
    trial = local_path(case)
    require(not root.is_relative_to(trial / "B5"), "不能在评审目录内生成报告")
    if survey:
        require(not root.is_relative_to(local_path(survey)), "不能写入筛查目录")
    if cases:
        require(not root.is_relative_to(local_path(cases)), "不能写入同板比较目录")
    if readings:
        require(not root.is_relative_to(local_path(readings)), "不能写入本机需求目录")
    if optics:
        require(not root.is_relative_to(local_path(optics)), "不能写入本机读图目录")
    entry = root / ENTRY
    assets = root / ASSET_DIR
    require(not entry.exists() and not assets.exists(), "验收入口或资源已存在，请使用新目录")
    report = payload(
        trial,
        root,
        survey,
        index=index,
        cases=cases,
        sweep=sweep,
        locks=locks,
        readings=readings,
        optics=optics,
    )
    files, hashes = file_set(report)
    assets.mkdir(parents=True, exist_ok=False)
    # The visible entry is the last file to be created.
    files[ASSET_DIR + "/文件清单.json"] = _encoded(hashes)
    for name, raw in files.items():
        if name != ENTRY:
            with (root / name).open("xb") as f:
                f.write(raw)
    check_files(root, {k: v for k, v in hashes.items() if k != ENTRY}, check_manifest=False)
    with entry.open("xb") as page:
        page.write(files[ENTRY])
    check_files(root, hashes)
    return entry


def verify(
    case,
    out,
    *,
    survey=None,
    index=None,
    cases=None,
    sweep=False,
    locks=False,
    readings=None,
    optics=None,
):
    """Read-only. Recompute even the report payload and the generated CSV files."""
    root = local_path(out)
    data = payload(
        local_path(case),
        root,
        survey,
        index=index,
        cases=cases,
        sweep=sweep,
        locks=locks,
        readings=readings,
        optics=optics,
    )
    files, hashes = file_set(data)
    stamp = check_files(root, hashes)
    return {
        "entry_sha256": hashes[ENTRY],
        "manifest_sha256": stamp,
        "files_checked": len(hashes),
        "generated": len(files),
        "links": len(data["links"]),
        "real_write_count": sum(
            item["write_allowed"] for item in data["catalogue"]["survey"]["items"]
        ),
        "fixture_reviews": len(data["reviews"]),
        "measurement_fields": data["reviews"]["shift"]["proofs"]["measurement"]["fields_checked"],
        "scope": "从原板重新比选，核验合成回读、拦截、移交与本机页面。未执行页面脚本或原生校验。",
    }


def main():
    parser = argparse.ArgumentParser(description="生成本机 B5 双击验收页，拒绝覆盖已有文件")
    parser.add_argument(
        "--case-root", type=Path, required=True, help="含 B5.json 和 B5/ 的案例目录"
    )
    parser.add_argument("--out", type=Path, required=True, help="生成用新目录，复验用既有目录")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="按相同生成参数复算，只读核对既有入口、读数、清单、证据",
    )
    parser.add_argument("--survey", type=Path, help="本机已核验的筛查目录，省略则只显示尺寸摘录")
    parser.add_argument("--index", type=Path, help="本轮证据链接与复测表 JSON")
    parser.add_argument("--cases-root", type=Path, help="另附同板实测，指定本轮 --case all 输出")
    parser.add_argument("--readings", type=Path, help="可选，按本机 --group fixture 观测逐条复验")
    parser.add_argument("--optics", type=Path, help="可选，附两份本机图纸的整页与局部对照")
    parser.add_argument(
        "--locks", action="store_true", help="另附直连网的全部保护组合，复算控件与文字结果"
    )
    parser.add_argument(
        "--sweep",
        action="store_true",
        help="沿开孔逐 0.001 mm 从合成原板重新试布，仅计算，另附位置表和焊盘读数",
    )
    args = parser.parse_args()
    try:
        action = verify if args.verify else build
        result = action(
            args.case_root,
            args.out,
            survey=args.survey,
            index=args.index,
            cases=args.cases_root,
            readings=args.readings,
            optics=args.optics,
            sweep=args.sweep,
            locks=args.locks,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.verify else result)
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
