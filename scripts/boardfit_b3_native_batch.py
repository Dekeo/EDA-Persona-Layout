"""Run sequential save/reopen checks on isolated copies of the B3 rehearsal projects."""

import argparse
import json
import os
from datetime import datetime
from pathlib import Path

from boardfit_b3_native import inspect_copy

from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.store import local_path
from eda_persona_layout.boardfit.verification import save


def read(path):
    return json.loads(local_path(path).read_bytes())


def projects(folder):
    b3 = folder / "examples" / "B3"
    groups = read(b3 / "scenario.json")["groups"]
    for key in ("shift", "direct", "reroute", "negative"):
        group = groups[key]
        yield key, b3 / group["id"], group.get("editable", group["candidate"])["project"]
    browser = folder / "browser"
    report = read(browser / "browser.json")
    if report["status"] != "passed" or not (browser / "vision.json").is_file():
        raise ValueError("需要完整的本机视觉浏览器实测")
    editable = next(row for row in report["steps"] if row["action"] == "editable")
    yield "visual", browser / "projects" / "boardfit" / editable["review"], editable["project"]
    if (folder / "import").exists():
        receipt = read(folder / "import/browser.json")
        if receipt["status"] != "passed":
            raise ValueError("需要完成独立的旧板导入验证")
        row = next(r for r in receipt["steps"] if r["action"] == "unmarked-import")
        yield "import", folder / "import/projects/boardfit" / row["review"], row["project"]
    rotations = read(folder / "rotations" / "rotations.json")
    if sorted(row["angle"] for row in rotations) != [0, 90, 180, 270]:
        raise ValueError("方向工程不完整")
    for row in rotations:
        yield f"angle-{int(row['angle'])}", Path(row["review"]), row["project"]
    reviews = folder / "controls" / "valid" / "reviews"
    for receipt in sorted(reviews.glob("*/local/exchange.json")):
        model = read(receipt)["model"]
        if model not in ("BF-612", "BF-615"):
            raise ValueError("非预期型号")
        yield "chain-" + model, receipt.parents[1], next(receipt.parent.glob("*/*.eprj3"))


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def execute(folder, dest):
    tasks = list(projects(folder))
    expected = 12 if (folder / "import").exists() else 11
    if len(tasks) != expected or len({k for k, _, _ in tasks}) != expected:
        raise ValueError("工程清单不完整")
    report = {"started": stamp(), "results": []}
    for key, review, project in tasks:
        target = dest / key
        target.mkdir()
        review = local_path(review)
        project = local_path(project)
        review.relative_to(folder)
        project.relative_to(folder)
        print(stamp(), key, flush=True)
        audit = audit_replacement(review, project)
        save(target / "audit.json", audit)
        if not audit["passed"]:
            raise ValueError("磁盘回读未通过，停止原生操作")
        result = inspect_copy(project, target)
        sessions = result["sessions"]
        row = {
            "case": key,
            "model": result["model"],
            "project": str(project),
            "review": str(review),
            "hash": audit["observed_hash"],
            "report": str(target / "native.json"),
            "saved": sessions[0]["saved"],
            "reopened": sessions[1]["native"],
            "sessions_closed": all(s["closed"] for s in sessions),
            "passed": result["passed"]
            and result["source_hash"] == audit["observed_hash"]
            and all(s["closed"] for s in sessions),
        }
        report["results"].append(row)
        report["passed"] = sum(t["passed"] for t in report["results"])
        report["failed"] = len(report["results"]) - report["passed"]
        report["remaining"] = len(tasks) - len(report["results"])
        report["updated"] = stamp()
        save(dest / "summary.json", report)
        print(stamp(), key, row["model"], row["passed"], flush=True)
    return report["failed"] == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        parser.error("请先打开离线开关")
    raise SystemExit(0 if execute(local_path(args.folder), example_folder(args.out)) else 1)
