"""Persist revision-local jobs and expose only their own verified CSV samples."""

import csv
import json
import re
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from ..core.revision_inputs import read_revision_files
from ..core.revision_meta import META_FILE, RevisionCheck, RevisionError, read_revision_meta, sha256
from ..web.workspace import write_json
from .extract import extract_subcircuit, find_rc_branches
from .optimizer import SimulationRequest, choices, evaluate_candidates
from .runner import run_batch, save_json

JOB_ID = re.compile(r"[0-9]{19}-[0-9a-f]{32}")
CURVES = ("ac_curve.csv", "tran_curve.csv")


def _local(path):
    if path.resolve() != path:
        raise RevisionError("unsafe_path", "仿真文件不能指向其他位置。")
    return path


def artifact(folder, job_id, name):
    if not JOB_ID.fullmatch(job_id) or name not in (*CURVES, "result.json"):
        raise RevisionError("invalid_artifact", "无效仿真任务或下载文件。")
    path = _local(folder / "simulation" / job_id / name)
    if not path.is_file():
        raise RevisionError("missing_artifact", "没有该仿真结果。")
    return path


def saved_result(folder, job_id):
    data = json.loads(artifact(folder, job_id, "result.json").read_bytes())
    if data["job_id"] != job_id:
        raise RevisionError("job_mismatch", "任务目录与记录不匹配。")
    return data


def curve_bytes(folder, result, name):
    raw = artifact(folder, result["job_id"], name).read_bytes()
    if result["status"] != "ok" or sha256(raw) != result["csv_hashes"].get(name):
        raise RevisionError("invalid_data", "任务未完成或曲线文件已变化，请重新仿真。")
    return raw


def _check(result):
    status = result["status"]
    if status == "ok":
        score = result.get("assessment")
        if score:
            nominal, corners = score["nominal_pass"], score["tolerance_pass"]
            return RevisionCheck(
                status="passed" if nominal and corners else "conflict",
                reason=f"所选 RC 标称{'通过' if nominal else '未通过'}，全容差{'通过' if corners else '未通过'}。",
            )
        return RevisionCheck(
            status="passed", reason="所选 RC 子电路交流和瞬态测量完成，未指定目标。"
        )
    return RevisionCheck(
        status="not_run" if status == "not_run" else "failed", reason=result["error"]
    )


def run_simulation(folder: Path, req: SimulationRequest, *, rev=1, out: Path | None = None):
    folder = folder.resolve()
    files = read_revision_files(folder, rev, direct=True)
    inputs = files.load()
    job_id = f"{time.time_ns():019d}-{uuid4().hex}"
    root = out.resolve() if out else _local(folder / "simulation")
    job = root / job_id
    job.mkdir(parents=True)
    result = {
        "rev": inputs.rev,
        "input_hash": inputs.input_hash,
        "job_id": job_id,
        "request": req.model_dump(mode="json"),
        "candidates": [],
        "metrics": {},
        "engine_info": {"name": "ngspice", "version": None},
        "exit_code": None,
        "status": "failed",
    }
    try:
        if not inputs.design or inputs.integrity_warnings:
            raise RevisionError("invalid_design", "缺少版本设计或已发布文件发生变化。")
        spec = extract_subcircuit(inputs.design, **req.selection())
        result["spec"] = spec.model_dump(mode="json")
        options = list(choices(spec, req))
        result.update(run_batch(job, spec, req.sweep, request=result["request"]))
        if result["status"] == "ok" and req.target_hz is not None:
            batches = result["batches"] = []

            def measure(trial):
                sub = job / f"trial_{len(batches) + 1:03d}"
                sub.mkdir()
                batch = run_batch(sub, trial, req.sweep, version=result["engine_info"]["version"])
                save_json(sub / "result.json", batch)
                batches.append(
                    {
                        "dir": sub.name,
                        "r_ohm": trial.r_ohm,
                        "c_f": trial.c_f,
                        "status": batch["status"],
                        "exit_code": batch["exit_code"],
                    }
                )
                if batch["status"] != "ok":
                    result.update(status=batch["status"], failed_batch=sub.name)
                    raise RevisionError(batch["code"], f"{sub.name} · {batch['error']}")
                return batch["metrics"]

            result.update(
                evaluate_candidates(spec, req, result["metrics"], measure, options=options)
            )
    except RevisionError as exc:
        if result["status"] == "ok":
            result["status"] = "failed"
        result.update(code=exc.code, error=str(exc))
        if not (job / "params.json").exists():
            save_json(
                job / "params.json",
                {"request": result["request"], "engine_info": result["engine_info"]},
            )
    if result["status"] == "ok":
        result["csv_hashes"] = {name: sha256((job / name).read_bytes()) for name in CURVES}
    check = _check(result)
    result["check"] = check.model_dump()
    write_json(job / "result.json", result)
    if out is None and (meta := read_revision_meta(folder)):
        meta.checks["simulation"] = check
        write_json(folder / META_FILE, meta.model_dump())
    return result


def job_view(folder, result, run_id, current_hash):
    job_id, rev = result["job_id"], result["rev"]
    url = f"/api/runs/{quote(run_id, safe='')}/simulation?rev={rev}&job_id={job_id}&file="
    view = {
        **result,
        "ac_curve": [],
        "tran_curve": [],
        "csv_links": {},
        "result_url": url + "result.json",
    }
    if result["input_hash"] != current_hash:
        view.update(status="stale", error="版本文件已变化，请重新仿真。")
    if view["status"] == "ok":
        for name in CURVES:
            raw = curve_bytes(folder, result, name)
            key = Path(name).stem
            view[key] = [
                {k: float(v) for k, v in row.items()}
                for row in csv.DictReader(raw.decode("ascii").splitlines())
            ]
            view["csv_links"][key] = url + name
    return view


def list_jobs(folder, rev, run_id):
    inputs = read_revision_files(folder, rev, direct=True).load()
    branches = find_rc_branches(inputs.design) if inputs.design else []
    root = _local(folder / "simulation")
    jobs = []
    if root.is_dir():
        for child in sorted(root.iterdir(), reverse=True):
            if not JOB_ID.fullmatch(child.name):
                continue
            try:
                data = saved_result(folder, child.name)
                if data["rev"] != rev:
                    raise RevisionError("job_mismatch", "版本不匹配")
                jobs.append(job_view(folder, data, run_id, inputs.input_hash))
            except (OSError, ValueError, KeyError, TypeError):
                jobs.append(
                    {
                        "job_id": child.name,
                        "status": "failed",
                        "error": "任务数据缺失或已修改，请重新仿真。",
                        "ac_curve": [],
                        "tran_curve": [],
                        "csv_links": {},
                        "candidates": [],
                        "metrics": {},
                    }
                )
    return {"rev": rev, "subcircuits": branches, "jobs": jobs}
