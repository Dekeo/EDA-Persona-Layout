"""Validate every .esch2 and .epcb2 in explicit local batches. Preserve the full CLI receipts."""

import argparse
import json
import os
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.store import file_hash, local_path
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.eda.cli_bridge import discover_lceda_executable


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _validate(path, exe, out, index):
    before = file_hash(path)
    receipt = out / "raw" / f"{index:05}.json"
    row = {
        "file": str(path),
        "sha256": before,
        "bytes": path.stat().st_size,
        "receipt": str(receipt.relative_to(out)),
        "status": "failed",
        "error": None,
    }
    try:
        result = subprocess.run(
            [str(exe), "format", "validate", str(path)],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=75,
            check=False,
        )
        raw = json.loads(result.stdout.decode("utf-8-sig"))
        receipt.write_bytes(result.stdout)
        value = raw.get("value") or {}
        summary = value.get("summary") or {}
        errors = summary.get("error")
        entry = value.get("input") or {}
        row.update(
            error=errors,
            warning=summary.get("warning"),
            info=summary.get("info"),
            duration_ms=raw.get("durationMs"),
            exit_code=result.returncode,
            receipt_sha256=file_hash(receipt),
            top_ok=raw.get("ok"),
            value_ok=value.get("ok"),
            stderr=result.stderr.decode("utf8", errors="replace")[:512],
        )
        exact = (
            entry.get("kind") == "file"
            and entry.get("bytes") == row["bytes"]
            and Path(entry.get("path", "")) == path
            and before == file_hash(path)
        )
        row["input_match"] = exact
        passed = (
            exact
            and result.returncode == 0
            and raw.get("ok") is True
            and value.get("ok") is True
            and type(errors) is int
            and errors == 0
        )
        row["status"] = "passed" if passed else "failed"
    except (ValueError, OSError, TypeError, subprocess.TimeoutExpired) as exc:
        row["reason"] = str(exc)
    return row


def validate(batches, out):
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        raise ValueError("请设置离线开关")
    start = stamp()
    files = []
    for batch in batches:
        folder = local_path(batch)
        rows = sorted(
            local_path(p)
            for p in folder.rglob("*")
            if p.suffix.lower() in {".esch2", ".epcb2"} and p.is_file()
        )
        if not rows or not all(p.is_relative_to(folder) for p in rows):
            raise ValueError(f"未找到有效的本机工程流 {folder}")
        files.extend(rows)
    if len(set(files)) != len(files):
        raise ValueError("输入目录重叠，请分别指定不重复的范围")
    (out / "raw").mkdir()
    exe = discover_lceda_executable("mainland")
    if exe:
        exe = local_path(exe)
        with ThreadPoolExecutor(max_workers=2) as pool:
            todo = [pool.submit(_validate, p, exe, out, i) for i, p in enumerate(files, 1)]
            records = [future.result() for future in todo]
    else:
        records = [
            {
                "file": str(p),
                "status": "not_run",
                "sha256": file_hash(p),
                "reason": "缺少本机嘉立创 CLI",
            }
            for p in files
        ]
    totals = Counter(row["status"] for row in records)
    result = {
        "started": start,
        "finished": stamp(),
        "executable": Path(exe).name if exe else None,
        "command": "format validate",
        "batches": [str(local_path(b)) for b in batches],
        "files": len(records),
        "extensions": dict(Counter(p.suffix.lower() for p in files)),
        "passed": totals["passed"],
        "failed": totals["failed"],
        "not_run": totals["not_run"],
        "warnings": sum(row.get("warning") or 0 for row in records),
        "info": sum(row.get("info") or 0 for row in records),
        "results": records,
    }
    save(out / "validation.json", result)
    print(
        json.dumps(
            {k: v for k, v in result.items() if k not in ("results", "batches")}, ensure_ascii=False
        ),
        flush=True,
    )
    return result


def index_reference(profile, problem):
    """Resolve a single-file diagnostic via the parent index of a B3 single-board project."""
    table, key, parent = {
        ("PCB", "board"): ("pcbs", "board", "boards"),
        ("SCH_PAGE", "schematic"): ("sheets", "schematic_uuid", "schematics"),
    }[problem["docType"], problem["field"]]
    source, ref = problem["docUuid"], problem["value"]
    child = profile[table][source]
    dest = profile[parent][ref]
    board = ref if parent == "boards" else dest["board"]
    if not (
        problem["code"] == "REF_UNVERIFIABLE"
        and problem["severity"] == "info"
        and problem["type"] == "META"
        and child["uuid"] == source
        and child[key] == ref == dest["uuid"]
        and board == profile["boards"][board]["uuid"]
    ):
        raise ValueError(f"工程索引中的引用不一致 · {source} / {ref}")
    return {"document": source, "field": problem["field"], "value": ref, "board": board}


def link_receipts(batches, out):
    """Check the archived raw receipts against the actual streams and their project index."""
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        raise ValueError("请设置离线开关")
    checked = {}
    total = 0
    for folder in map(local_path, batches):
        result = json.loads(local_path(folder / "validation.json").read_bytes())
        if not result["files"] or result["passed"] != len(result["results"]) or result["failed"]:
            raise ValueError("需要完整的逐文件校验回执")
        boards = {}
        for item in result["results"]:
            stream = local_path(item["file"])
            raw = local_path(folder / item["receipt"])
            raw.relative_to(folder)
            receipt = json.loads(raw.read_bytes())
            info = receipt["value"]
            if not (
                receipt["ok"]
                and info["ok"]
                and item["status"] == "passed"
                and info["summary"]["error"] == 0
                and info["input"]["bytes"] == stream.stat().st_size
                and local_path(info["input"]["path"]) == stream
                and item["sha256"] == file_hash(stream)
                and item["receipt_sha256"] == file_hash(raw)
            ):
                raise ValueError(f"文件与回执不符 · {stream}")
            pcb = stream.suffix.lower() == ".epcb2"
            project = stream.parents[1 if pcb else 2]
            index = local_path(project / (project.name + ".eprj3"))
            entry = boards.setdefault(str(index), {"index_sha256": file_hash(index)})
            issues = info["problems"]
            if len(issues) != 1 or issues[0]["docType"] != ("PCB" if pcb else "SCH_PAGE"):
                raise ValueError("预期每份合成工程流各有一个引用提示")
            key = "pcb" if pcb else "sheet"
            if key in entry or file_hash(index) != entry["index_sha256"]:
                raise ValueError("出现多份文档或工程索引发生变化")
            value = index_reference(json.loads(index.read_bytes())["profile"], issues[0])
            entry[key] = {**value, "stream": str(stream), "receipt": str(raw)}
        for entry in boards.values():
            if entry["pcb"]["board"] != entry["sheet"]["board"]:
                raise ValueError("原理图和 PCB 的工程板引用不一致")
        if len(boards) * 2 != result["files"] or folder.name in checked:
            raise ValueError("批次或工程文档数量不完整")
        checked[folder.name] = {
            "projects": len(boards),
            "resolved": len(boards) * 2,
            "validation_sha256": file_hash(folder / "validation.json"),
            "results": boards,
        }
        total += len(boards)
    record = {
        "checked": stamp(),
        "projects": total,
        "resolved": total * 2,
        "batches": checked,
        "scope": "本地核对单板示例的 META 引用、索引和回执摘要。保留全部官方单文件信息提示。",
    }
    save(out / "references.json", record)
    print(stamp(), "projects", total, "references", total * 2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batches", nargs="+", type=Path)
    parser.add_argument(
        "--link-receipts", action="store_true", help="检查已校验的单板样例跨文档引用"
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.link_receipts:
        link_receipts(args.batches, example_folder(args.out))
        raise SystemExit(0)
    result = validate(args.batches, example_folder(args.out))
    raise SystemExit(0 if result["files"] == result["passed"] else 1)
