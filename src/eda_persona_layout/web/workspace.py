"""Local output directories and reconstruction of published run previews."""

import json
import os
from pathlib import Path
from urllib.parse import quote

from ..agents.schemas import AgentStepTrace
from ..critic.critic import CriticReport

PREVIEW_NAMES = (
    "sch_preview.svg",
    "pcb_preview.svg",
    "enclosure_preview.svg",
    "style_profile.json",
    "workflow_trace.json",
    "critic_report.json",
    "enclosure_spec.json",
    "enclosure_shell.scad",
)


def output_directory(value: str | None, default: Path, *, require_writable=False) -> Path:
    if value is None or value == "":
        value = str(default)
    if not isinstance(value, str):
        raise TypeError("Invalid output directory")
    path = Path(value)
    if (
        (path.anchor and not path.is_absolute())
        or ".." in path.parts
        or value.replace("\\", "/").startswith("//")
        or "\x00" in value
    ):
        raise ValueError("Choose a local directory without parent traversal")
    path = path.absolute()
    if os.name == "nt" and any(
        part.rstrip(" .") != part or Path(part).is_reserved() or any(c in '<>:"|?*' for c in part)
        for part in path.parts[1:]
    ):
        raise ValueError("Invalid directory name")
    path = path.resolve()
    if path.as_posix().startswith("//"):
        raise ValueError("Choose a local directory")
    if require_writable:
        ancestor = next((p for p in (path, *path.parents) if p.exists()), None)
        if not ancestor or not ancestor.is_dir() or not os.access(ancestor, os.W_OK | os.X_OK):
            raise ValueError("Output directory is inaccessible")
    return path


def published_file(path):
    try:
        return path.resolve() == path and path.is_file()
    except (OSError, RuntimeError):
        return False


def preview_links(folder, filenames):
    links, files = {}, {}
    for filename in filenames:
        file = folder / filename
        if filename in PREVIEW_NAMES and published_file(file):
            key = f"{folder.name}/{filename}"
            files[key] = file
            links[file.stem] = "/api/artifact?path=" + quote(key)
    return links, files


def _read_json(file):
    return json.loads(file.read_bytes()) if published_file(file) else {}


def recent_runs(root):
    try:
        folders = list(root.iterdir())
    except OSError:
        return
    candidates = []
    for folder in folders:
        trace = folder / "workflow_trace.json"
        try:
            if published_file(trace):
                candidates.append((trace.stat().st_mtime, folder))
        except (OSError, RuntimeError):
            continue
    count = 0
    for timestamp, folder in sorted(candidates, reverse=True):
        try:
            trace = _read_json(folder / "workflow_trace.json")
            traces = [AgentStepTrace.model_validate(step).model_dump() for step in trace["traces"]]
            report = _read_json(folder / "critic_report.json")
            if report:
                report = CriticReport.model_validate(report).model_dump()
            info = trace.get("provider_info", {})
            summary = {
                "id": folder.name,
                "title": folder.name,
                "wish_text": "",
                "style_preset": "",
                "model": info.get("model"),
                "vendor": info.get("vendor"),
                "provider": info.get("vendor"),
                "ok": trace["ok"],
                "created_at": timestamp,
                "elapsed_ms": sum(t["duration_ms"] for t in traces),
                "score": None,
                "components": 0,
            }
            meta = _read_json(folder / "ui_summary.json")
            summary.update({k: meta[k] for k in summary if k in meta and k not in {"id", "ok"}})
            links, files = preview_links(folder, PREVIEW_NAMES)
            data = {
                "ok": trace["ok"],
                "exit_code": trace.get("exit_code"),
                "run_id": folder.name,
                "traces": traces,
                "delivery": trace.get("delivery", {}),
                "warnings": trace.get("warnings", []),
                "critic_report": report,
                "provider_info": info,
                "metrics": meta.get("metrics", {}),
                "role_models": info.get("role_models", {}),
                "saved_root": str(root),
                "output_dir": str(folder),
                "previews": links,
                "artifacts": {p.stem: str(p) for p in files.values()},
                "wish_text": summary["wish_text"],
                "style_preset": summary["style_preset"],
            }
            yield summary, data, files
        except (KeyError, ValueError, TypeError, AttributeError, OSError, RuntimeError):
            continue
        count += 1
        if count == 30:
            break
