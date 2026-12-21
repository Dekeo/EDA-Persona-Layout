"""Offline validation and traceable evidence for the local BoardFit acceptance page."""

import argparse
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from boardfit_evidence import stream_files
from boardfit_report import REPO, footprint

from eda_persona_layout.boardfit.store import file_hash, local_path
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable

BIN = REPO / ".venv" / ("Scripts" if os.name == "nt" else "bin")


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def scrub(raw):
    for path, token in ((REPO, "<workspace>"), (Path.home(), "<home>")):
        for spelling in (str(path), path.as_posix(), str(path).replace("\\", "\\\\")):
            raw = re.sub(re.escape(spelling), token, raw, flags=re.IGNORECASE)
    return re.sub(
        r"(?i)(\b(?:api[_-]?key|access[_-]?token|authorization|password)\s*[:=]\s*)([^\r\n,]{1,300})",
        r"\1[redacted]",
        raw,
    )


def run(argv, file, *, temp, node_path=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if not re.search(
            r"(?i)(api[_-]?key|token|secret|password|proxy|^EDA_PERSONA_|^PYTEST_|^NODE_|^PYTHONPATH$)",
            k,
        )
    }
    env.update(
        EDA_PERSONA_OFFLINE_ONLY="1",
        EDA_PERSONA_CONFIG_DIR=str(temp / "config"),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        NO_PROXY="*",
        NO_COLOR="1",
    )
    if node_path:
        env["NODE_PATH"] = str(node_path)
    started = perf_counter()
    result = subprocess.run(
        list(map(str, argv)),
        cwd=REPO,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    seconds = round(perf_counter() - started, 3)
    output = scrub(result.stdout.decode("utf-8", errors="replace"))
    with file.open("a", encoding="utf8") as log:
        log.write(scrub(subprocess.list2cmdline(list(map(str, argv)))) + "\n")
        log.write(output + f"\nexit {result.returncode}, {seconds:g} s\n")
    print(file.name, result.returncode, seconds, output.splitlines()[-1:] or "", flush=True)
    return result.returncode, seconds


def regression(root, dest, temp):
    xml = temp / "cases.xml"
    test_log = dest / "pytest.txt"
    rc, elapsed = run(
        [BIN / "pytest", "-q", "-rs", "--tb=short", "--junitxml", xml], test_log, temp=temp
    )
    cases = []
    if xml.is_file():
        for case in ET.parse(xml).iter("testcase"):
            title = case.get("classname", "") + "::" + case.get("name", "")
            details = next((e for e in case if e.tag in ("failure", "error", "skipped")), None)
            outcome = (
                "passed" if details is None else "skipped" if details.tag == "skipped" else "failed"
            )
            row = {"name": scrub(title), "status": outcome, "seconds": float(case.get("time", 0))}
            if details is not None:
                row["reason"] = scrub(details.get("message", ""))
            cases.append(row)
    counts = {k: sum(c["status"] == k for c in cases) for k in ("passed", "failed", "skipped")}
    if not cases or (rc and not counts["failed"]):
        raise RuntimeError(f"pytest collection or execution incomplete, see {test_log.name}")
    path = dest / "pytest.json"
    save(path, {"counts": counts, "return_code": rc, "seconds": elapsed, "tests": cases})
    print(counts, flush=True)
    return {
        **counts,
        "seconds": elapsed,
        "return_code": rc,
        "skips": [r["name"] + " — " + r["reason"] for r in cases if r["status"] == "skipped"],
        "failures": [r["name"] + " — " + r["reason"] for r in cases if r["status"] == "failed"],
        "file": path.relative_to(root).as_posix(),
        "log": test_log.relative_to(root).as_posix(),
    }


def lint(root, dest, temp):
    path = dest / "ruff.txt"
    checks = []
    for subcommand in (["check"], ["format", "--check"]):
        rc, elapsed = run([BIN / "ruff", *subcommand, "src", "tests"], path, temp=temp)
        checks.append(
            {"cmd": "ruff " + " ".join(subcommand) + " src tests", "rc": rc, "seconds": elapsed}
        )
    return {
        "passed": all(r["rc"] == 0 for r in checks),
        "file": path.relative_to(root).as_posix(),
        "checks": checks,
    }


def formats(root, dest, historical=None):
    cli = discover_lceda_executable()
    bridge = LcedaCliBridge(str(local_path(cli)), dry_run=False) if cli else None
    rows = []
    folders = [(root, "delivery")]
    if historical and historical.is_dir():
        folders.append((local_path(historical), "development"))
    for folder, label in folders:
        for p in sorted(stream_files(folder)):
            local_path(p)
            row = {
                "file": p.relative_to(folder).as_posix(),
                "scope": label,
                "sha256": file_hash(p),
                "status": "not_run",
                "error": None,
            }
            if bridge:
                try:
                    outcome = bridge.validate_file_official(p)
                    errors = outcome.format_summary.get("error")
                    ok = outcome.ok and not outcome.dry_run and type(errors) is int and errors == 0
                    row.update(
                        status="passed" if ok else "failed",
                        error=errors,
                        return_code=outcome.returncode,
                        warnings=outcome.format_summary.get("warning"),
                    )
                    if not ok:
                        row["reason"] = scrub(str(outcome.format_problems or outcome.stderr)[:1000])
                except (OSError, subprocess.SubprocessError, ValueError) as exc:
                    row.update(status="failed", reason=scrub(str(exc)))
            if file_hash(p) != row["sha256"]:
                row.update(status="failed", reason="检查期间文件已变更")
            rows.append(row)
    verified = sum(r["status"] == "passed" for r in rows)
    failed = sum(r["status"] == "failed" for r in rows)
    status = "passed" if rows and verified == len(rows) else "failed" if failed else "not_run"
    result = {
        "at": stamp(),
        "cli": Path(cli).name if cli else None,
        "command": "format validate",
        "status": status,
        "count": len(rows),
        "verified": verified,
        "failed": failed,
        "delivery": sum(r["scope"] == "delivery" for r in rows),
        "development": sum(r["scope"] == "development" for r in rows),
        "reason": "" if bridge else "LCEDA_PRO_PATH 和本机自动探测均未找到可运行的客户端",
    }
    print(result, flush=True)
    file = dest / "official.json"
    save(file, {**result, "files": rows})
    return {**result, "file": file.relative_to(root).as_posix()}


def validate(root, tag, *, only_formats=False, final=False):
    if Path(sys.prefix).resolve() != (REPO / ".venv").resolve():
        raise RuntimeError("请使用项目 .venv")
    if not re.fullmatch("[a-zA-Z0-9_-]+", tag):
        raise ValueError("仅支持名称形式的日志标签")
    root = local_path(root)
    dest = root / "logs" / tag
    local_path(dest, must_exist=False).mkdir(parents=True, exist_ok=False)
    state = {"started": stamp(), "footprint": footprint(), "tag": tag}
    if not only_formats:
        with TemporaryDirectory(dir=dest) as folder:
            state["lint"] = lint(root, dest, Path(folder))
            state["pytest"] = regression(root, dest, Path(folder))
    archived = REPO / "outputs/boardfit-local" if root == REPO / "outputs/boardfit" else None
    state["official"] = formats(root, dest, archived)
    files = [state["official"]["file"]]
    if not only_formats:
        files.extend([state["pytest"]["file"], state["pytest"]["log"], state["lint"]["file"]])
    state["files"] = {name: file_hash(local_path(root / name)) for name in files}
    state.update(finished=stamp(), source_unchanged=state["footprint"] == footprint())
    save(dest / "checks.json", state)
    if only_formats:
        return int(state["official"]["status"] == "failed")
    if not state["source_unchanged"]:
        print("运行期间源文件或测试有改动，本轮仅作为开发记录。", flush=True)
        return 2
    if final:
        save(root / "checks.json", state)
    return int(
        bool(state["pytest"]["return_code"])
        or not state["lint"]["passed"]
        or state["official"]["status"] == "failed"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("outputs/boardfit"))
    parser.add_argument("--tag", required=True)
    parser.add_argument("--formats-only", action="store_true")
    parser.add_argument("--final", action="store_true")
    opts = parser.parse_args()
    raise SystemExit(
        validate(opts.root, opts.tag, only_formats=opts.formats_only, final=opts.final)
    )
