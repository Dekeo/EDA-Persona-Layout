"""Run offline regressions in a clean source copy with installed EDA clients hidden."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.store import file_hash, local_path
from eda_persona_layout.boardfit.verification import save

REPO = Path(__file__).resolve().parents[1]
GUARD = r"""
import ipaddress
import json
import os
import socket
import sys
from pathlib import Path

from eda_persona_layout.eda import cli_bridge

original=cli_bridge.discover_lceda_executable
installed={Path(p).resolve() for k in ("mainland","international","auto") if (p:=original(k))}
stats={"installed_hidden":len(installed),"external_attempts":0,"desktop_attempts":0,"local_socket_events":0}
def hidden(edition="auto"):
    # Preserve synthetic test overrides, but hide every real installation.
    path=original(edition)
    return None if path and Path(path).resolve() in installed else path

cli_bridge.discover_lceda_executable=hidden

def loopback(name):
    if name in ("","localhost",b"localhost",None):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except (ValueError,TypeError):
        return False

def audit(event,args):
    if event=="subprocess.Popen" and args[0] and Path(os.fsdecode(args[0])).resolve() in installed:
        stats["desktop_attempts"]+=1
        raise PermissionError("Unavailable EDA desktop in this test")
    if event in ("socket.getaddrinfo","socket.gethostbyname","socket.gethostbyaddr"):
        host=args[0]
    elif event in ("socket.connect","socket.sendto") and args[0].family in (socket.AF_INET,socket.AF_INET6):
        host=args[1][0]
    else:
        return
    if not loopback(host):
        stats["external_attempts"]+=1
        raise PermissionError("Test restricted to loopback")
    stats["local_socket_events"]+=1

sys.addaudithook(audit)
def pytest_sessionstart(session):
    import eda_persona_layout
    project=Path.cwd().resolve()
    assert Path(eda_persona_layout.__file__).resolve().is_relative_to(project/"src")
    assert not any((project/k).exists() for k in ("outputs",".git",".venv"))
    assert not list(project.rglob("*.pdf"))
    assert all(hidden(k) is None for k in ("auto","mainland","international"))
    stats["copied_sources_used"]=True

def pytest_sessionfinish(session,exitstatus):
    stats["exit"]=int(exitstatus)
    Path(os.environ["LOCAL_TEST_RECORD"]).write_text(json.dumps(stats),encoding="utf8")
"""


def stage(project):
    raw = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=REPO
    )
    manifest = {}
    for item in raw.decode("utf8").split("\x00"):
        if not item:
            continue
        path = Path(item)
        if path.parts[0] not in {
            "src",
            "tests",
            "scripts",
            "cases",
            "docs",
            "skills",
            "benchmarks",
        } and item not in {"pyproject.toml", "AGENTS.md", "README.md", "LICENSE", "MANIFEST.in"}:
            continue
        if path.suffix.lower() in {".pdf", ".env", ".pyc"} or item.startswith("docs/BoardFit-AI-"):
            continue
        source = local_path(REPO / path)
        source.relative_to(REPO)
        target = project / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        manifest[item] = file_hash(target)
    return manifest


def run(dest):
    report = {"started": datetime.now().astimezone().isoformat(), "tools": {}}
    with TemporaryDirectory(dir=dest) as folder:
        temp = Path(folder).resolve()
        project = temp / "project"
        manifest = stage(project)
        save(dest / "manifest.json", manifest)
        report["copied"] = len(manifest)
        (temp / "offline_gate.py").write_text(GUARD, encoding="utf8")
        env = {
            k: v
            for k, v in os.environ.items()
            if not re.search(
                r"(?i)(api[_-]?key|token|secret|password|proxy|^EDA_PERSONA_|^PYTEST_|^NODE_|^PYTHONPATH$)",
                k,
            )
        }
        env.update(
            PYTHONNOUSERSITE="1",
            PYTHONPATH=os.pathsep.join([str(temp), str(project / "src")]),
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            PYTHONIOENCODING="utf-8",
            PYTHONUTF8="1",
            EDA_PERSONA_OFFLINE_ONLY="1",
            EDA_PERSONA_CONFIG_DIR=str(temp / "config"),
            LOCAL_TEST_RECORD=str(dest / "events.json"),
            NO_PROXY="*",
            NO_COLOR="1",
        )
        xml = dest / "pytest.xml"
        for name, args in [
            ("lint", ["ruff.exe", "check", "src", "tests"]),
            ("format", ["ruff.exe", "format", "--check", "src", "tests"]),
            (
                "pytest",
                [
                    "pytest.exe",
                    "-q",
                    "-rs",
                    "--tb=short",
                    "-p",
                    "offline_gate",
                    "--junitxml",
                    str(xml),
                ],
            ),
        ]:
            print(name, datetime.now().isoformat(), flush=True)
            start = time.perf_counter()
            result = subprocess.run(
                [Path(sys.prefix) / "Scripts" / args[0], *args[1:]],
                check=False,
                cwd=project,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            log = result.stdout.decode("utf8", "replace").replace(str(temp), "<temporary>")
            (dest / (name + ".txt")).write_text(log, encoding="utf8")
            report["tools"][name] = {
                "exit": result.returncode,
                "seconds": round(time.perf_counter() - start, 3),
            }
            print(result.returncode, log.splitlines()[-1:], flush=True)
        if xml.is_file():
            suites = list(ET.parse(xml).iter("testsuite"))
            totals = {
                key: sum(int(s.get(key, "0")) for s in suites)
                for key in ("tests", "errors", "failures", "skipped")
            }
            totals["passed"] = (
                totals["tests"] - totals["errors"] - totals["failures"] - totals["skipped"]
            )
            report["counts"] = totals
        if (dest / "events.json").exists():
            report["audit"] = json.loads((dest / "events.json").read_bytes())
        report["modified_copies"] = [
            k
            for k, v in manifest.items()
            if not (project / k).exists() or file_hash(project / k) != v
        ]
        report["changed_sources"] = [
            k
            for k, v in manifest.items()
            if k.startswith(("src/", "tests/")) and file_hash(REPO / k) != v
        ]
    report["finished"] = datetime.now().astimezone().isoformat()
    audit = report.get("audit", {})
    report["passed"] = (
        all(v["exit"] == 0 for v in report["tools"].values())
        and report.get("counts", {}).get("passed", 0) > 0
        and audit.get("copied_sources_used")
        and audit.get("desktop_attempts") == audit.get("external_attempts") == 0
        and not report["modified_copies"]
        and not report["changed_sources"]
    )
    save(dest / "report.json", report)
    print(json.dumps(report, ensure_ascii=False))
    return report["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if (
        os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1"
        or Path(sys.prefix).resolve() != (REPO / ".venv").resolve()
    ):
        raise SystemExit("请设置离线环境，使用项目虚拟环境")
    raise SystemExit(0 if run(example_folder(args.out).resolve()) else 1)
