"""Local output directories and reconstruction of published run previews."""

import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ..agents.schemas import WORKFLOW_STAGES, AgentStepTrace
from ..core.revision_diff import GEOMETRY_VERSION, RevisionDiffReport, compare_revisions
from ..core.revision_inputs import read_revision_files
from ..core.revision_meta import META_FILE, RevisionError, read_revision_meta
from ..critic.critic import CriticReport
from ..persona.profile import available_profiles

PREVIEW_NAMES = (
    "sch_preview.svg",
    "pcb_preview.svg",
    "enclosure_preview.svg",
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


def preview_links(folder, filenames, prefix=None):
    links, files = {}, {}
    for filename in filenames:
        file = folder / filename
        if filename in PREVIEW_NAMES and published_file(file):
            key = f"{prefix or folder.name}/{filename}"
            files[key] = file
            links[file.stem] = "/api/artifact?path=" + quote(key)
    return links, files


def _read_json(file):
    return json.loads(file.read_bytes()) if published_file(file) else {}


class SessionEdit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="", min_length=1, max_length=120)
    pinned: bool = False
    tags: list[Annotated[str, StringConstraints(min_length=1, max_length=20)]] = Field(
        default_factory=list, max_length=8
    )
    note: str = Field(default="", max_length=200)


def write_json(path, data):
    tmp = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
            tmp = Path(out.name)
            json.dump(data, out, ensure_ascii=False, allow_nan=False)
        tmp.replace(path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def sort_key(summary):
    return summary["pinned"], summary["updated_at"], summary["created_at"]


def diff_selection(revisions, query):
    """Only published versions of this session are eligible, even if other folders exist."""
    if query.keys() - {"base", "target", "download"} or query.get("download", ["0"]) not in (
        ["0"],
        ["1"],
    ):
        raise RevisionError("invalid_query", "仅支持当前会话的 base、target 和 download=0/1")
    published = {r["rev"]: r for r in revisions}

    def number(key, default):
        if key not in query:
            return default
        values = query[key]
        if len(values) != 1 or not re.fullmatch(r"[1-9][0-9]{0,9}", values[0]):
            raise RevisionError("invalid_revision", f"{key} 必须是正整数版本号")
        value = int(values[0])
        if value not in published:
            raise RevisionError("revision_not_found", f"当前会话没有 {key} 版本 v{value}")
        return value

    target = number("target", max(published))
    earlier = [v for v in published if v < target]
    previous = max((v for v in earlier if published[v]["ok"]), default=max(earlier, default=None))
    base = number("base", previous)
    if base is None:
        raise RevisionError("revision_not_found", f"v{target} 之前没有可比较版本")
    return published[base], published[target]


def cached_revision_diff(session: Path, base: int, target: int) -> RevisionDiffReport:
    """Caller holds the session lock for the two reads and atomic cache replacement."""
    left = read_revision_files(session, base)
    right = read_revision_files(session, target)
    cache = session / "diffs" / f"diff_v{base}_to_v{target}.json"
    if cache.resolve() != cache:
        raise RevisionError("unsafe_path", "对照缓存不能指向其他目录")
    warnings = []
    if cache.is_file():
        try:
            previous = RevisionDiffReport.model_validate_json(cache.read_bytes())
        except ValueError:
            warnings.append("cached_diff_invalidated: invalid report")
        else:
            if (previous.base_rev, previous.target_rev) != (base, target):
                warnings.append("cached_diff_invalidated: revision mismatch")
            if previous.base_hash != left.input_hash:
                warnings.append("cached_diff_invalidated: base_rev input hash changed")
            if previous.target_hash != right.input_hash:
                warnings.append("cached_diff_invalidated: target_rev input hash changed")
            if previous.routing.get("geometry_version") != GEOMETRY_VERSION:
                warnings.append("cached_diff_invalidated: missing copper geometry")
            if not warnings:
                return previous
    report = compare_revisions(left.load(), right.load())
    report.integrity_warnings = sorted(set(report.integrity_warnings + warnings))
    try:
        cache.parent.mkdir(exist_ok=True)
        write_json(cache, report.model_dump(mode="json"))
    except OSError:
        # Read-only archives are still comparable.
        report.integrity_warnings.append("diff_cache_unwritable")
    return report


def revision_view(data, rev):
    meta = (
        read_revision_meta(Path(data["output_dir"]), run_id=data.get("run_id"), rev=rev)
        if data.get("output_dir")
        else None
    )
    return {
        "rev": rev,
        "parent_rev": meta.parent_rev if meta else None,
        "status": meta.status if meta else None,
        "exit_code": meta.exit_code if meta else data.get("exit_code"),
        "created_at": meta.created_at if meta else None,
        "generation_mode": meta.generation_mode if meta else None,
        "snapshot_hash": meta.raw_hashes.get("design_snapshot.json") if meta else None,
        "include_enclosure": meta.include_enclosure
        if meta
        else data.get("delivery", {}).get("include_enclosure"),
        "checks": meta.model_dump()["checks"] if meta else {},
        "delivery": {
            key: value
            for key, value in data.get("delivery", {}).items()
            if key
            in {
                "mode",
                "fallback_reason",
                "include_enclosure",
                "mcu_pinout",
                "ratline_count",
                "unrouted_pairs",
            }
        },
        **{
            key: data.get(key)
            for key in (
                "ok",
                "project_dir",
                "previews",
                "metrics",
                "critic_report",
                "artifacts",
                "role_models",
                "elapsed_ms",
                "output_dir",
            )
        },
    }


def collaboration_summary(roles):
    names = {stage.lower(): stage for stage in WORKFLOW_STAGES}
    return " → ".join(f"{name}({roles[role]})" for role, name in names.items() if role in roles)


def delivery_summary(data, title, count, revision):
    if data["ok"]:
        score = data["metrics"].get("overall_score")
        findings = sum(
            len(items) for items in data["critic_report"].get("findings_by_designator", {}).values()
        )
        content = f"已完成 {title}（v{revision}），共 {count} 个器件"
        if score is not None:
            content += f"，布局评分 {score:g}"
        content += f"，Critic 审查发现 {findings} 项。"
        delivery = data.get("delivery", {})
        for chip in delivery.get("mcu_pinout", []):
            content += (
                f"{chip['designator']} 已联网 {chip['connected']}/{chip['declared']} 脚，"
                f"连接器引出 {chip['external_gpio']} 路 GPIO。"
            )
        if delivery.get("unrouted_pairs") or delivery.get("ratline_count"):
            content += "PCB 尚有未连通的焊盘。"
    else:
        content = f"{title}（v{revision}）未完成，请查看审查报告。"
    return content + collaboration_summary(data["role_models"])


def turn_messages(mode, message, answer, rev, started, ended, data, offset):
    return [
        {
            "id": f"msg-{offset + 1}",
            "role": "user",
            "mode": mode,
            "content": message,
            "created_at": started,
            "revision": rev,
        },
        dict(
            id=f"msg-{offset + 2}",
            role="assistant",
            mode=mode,
            content=answer,
            created_at=ended,
            revision=rev,
            reasoning=data.get("reasoning"),
            **{
                k: data.get(k)
                for k in ("ok", "elapsed_ms", "role_models", "live_summary", "metrics")
            },
        ),
    ]


def project_index(folder):
    return next(
        (
            p
            for p in sorted(folder.glob("*/*.eprj3"))
            if published_file(p) and p.stem == p.parent.name
        ),
        None,
    )


def project_download(project, folder, files=None):
    contents = project.rglob("*") if files is None else files
    entries = [(p, p.relative_to(project)) for p in contents if published_file(p)]
    for name in ("enclosure_spec.json", "enclosure_shell.scad", "mcu_pinout.csv"):
        if published_file(folder / name):
            entries.append((folder / name, Path(name)))
    return project, entries


RETIRED_INPUTS = frozenset({"personal_style", "use_personal_style", "reference_projects", "once"})


def _restore_metadata(record):
    """Drop retired application data without interpreting paths or changing user text."""
    changed = False
    for key in RETIRED_INPUTS:
        if key in record:
            del record[key]
            changed = True
    for field in ("role_models", "reasoning_roles"):
        bindings = record.get(field)
        if isinstance(bindings, dict) and "style_profiler" in bindings:
            former = bindings.pop("style_profiler")
            changed = True
            if field == "role_models" and record.get("role") == "assistant":
                # The old client appended all model labels to the assistant answer.
                suffix = collaboration_summary(bindings)
                old = f"Style Profiler({former})" + (" → " + suffix if suffix else "")
                content = record.get("content", "")
                if content.endswith(old):
                    record["content"] = content.removesuffix(old) + suffix
    for field in ("reasoning", "provider_info", "live_summary"):
        if isinstance(child := record.get(field), dict):
            changed |= _restore_metadata(child)
    if isinstance(live := record.get("live_summary"), dict):
        if live.get("total_stages") == 5:
            live["total_stages"] = len(WORKFLOW_STAGES)
            live["stage_index"] = max(1, live.get("stage_index", 1) - 1)
            changed = True
        if live.get("active_agent") == "Style Profiler":
            record.pop("live_summary")
            changed = True
    for key in ("traces", "events"):
        if isinstance(items := record.get(key), list):
            retained = [item for item in items if item.get("agent") != "Style Profiler"]
            if len(retained) != len(items):
                record[key] = retained
                changed = True
                if key == "traces":
                    for index, item in enumerate(retained, 1):
                        item["step_index"] = index
    return changed


def migrate_copy_metadata(files):
    """Project copies retain their geometry. Migrate only obsolete sidecar data."""
    files.pop(Path("style_profile.json"), None)
    for name in ("workflow_trace.json", "design_snapshot.json"):
        path = Path(name)
        if path not in files:
            continue
        data = json.loads(files[path])
        changed = _restore_metadata(data)
        if isinstance(metadata := data.get("metadata"), dict):
            changed |= _restore_metadata(metadata)
            template = metadata.get("style_profile")
            if isinstance(template, dict) and template.get("profile_name") in {
                "personal",
                "extracted",
            }:
                # Preserve the appearance of the frozen drawing, not a reusable preset.
                metadata["style_profile"] = {
                    "profile_name": "archived",
                    **{
                        k: template[k]
                        for k in (
                            "wiring_style",
                            "use_module_boxes",
                            "show_designator",
                            "show_value",
                        )
                        if k in template
                    },
                }
                metadata.pop("bom_recommendations", None)
                changed = True
        if changed:
            files[path] = json.dumps(data, ensure_ascii=False).encode()


def _restore_revision(session, rev, assistant, meta):
    folder = session if rev == 1 else session / f"rev_{rev}"
    trace = _read_json(folder / "workflow_trace.json")
    legacy = _restore_metadata(trace)
    traces = [AgentStepTrace.model_validate(step).model_dump() for step in trace["traces"]]
    report = _read_json(folder / "critic_report.json")
    if report:
        report = CriticReport.model_validate(report).model_dump()
    info = trace.get("provider_info", {})
    # A raw historical trace may still contain removed routing data. Leave it on disk.
    names = [name for name in PREVIEW_NAMES if not legacy or name != "workflow_trace.json"]
    links, files = preview_links(folder, names, folder.relative_to(session.parent).as_posix())
    artifacts = {p.stem: str(p) for p in files.values()}
    if published_file(folder / "design_snapshot.json"):
        artifacts["design_snapshot"] = str(folder / "design_snapshot.json")
    if published_file(folder / "mcu_pinout.csv"):
        artifacts["mcu_pinout"] = str(folder / "mcu_pinout.csv")
    index = project_index(folder) if trace["ok"] else None
    if index:
        artifacts["eprj3"] = str(index)
    data = {
        "ok": trace["ok"],
        "exit_code": trace.get("exit_code"),
        "run_id": session.name,
        "traces": traces,
        "delivery": trace.get("delivery", {}),
        "warnings": trace.get("warnings", []),
        "critic_report": report,
        "provider_info": info,
        "role_models": info.get("role_models", {}),
        "saved_root": str(session.parent),
        "output_dir": str(folder),
        "previews": links,
        "artifacts": artifacts,
        "wish_text": trace.get("wish_text", ""),
        "metrics": assistant.get("metrics", meta.get("metrics", {})),
        "elapsed_ms": assistant.get(
            "elapsed_ms", meta.get("elapsed_ms", sum(t["duration_ms"] for t in traces))
        ),
        "live_summary": assistant.get("live_summary"),
    }
    if index:
        data["project_dir"] = str(index.parent)
    return data, files


def _title(folder, data, wish):
    if project := data.get("project_dir"):
        return Path(project).name
    project = next(
        (p for p in sorted(folder.glob("*.eprj3")) if p.is_dir() and p.resolve() == p), None
    )
    if project:
        return project.stem
    return next(
        (
            s["summary"].strip()
            for s in data["traces"]
            if s["agent"].lower() == "architect"
            and s["summary"].strip()
            and s["summary"].strip().casefold() != "workflow stopped"
        ),
        wish[:28] or folder.name,
    )


def recent_runs(root):
    from .review import ReviewSession

    try:
        folders = list(root.iterdir())
    except OSError:
        return
    candidates = []
    for folder in folders:
        trace = folder / "workflow_trace.json"
        try:
            if (folder / ".hidden").exists() or not published_file(trace):
                continue
            timestamp = trace.stat().st_mtime
            meta = _read_json(folder / "ui_summary.json")
            defaults = {"pinned": False, "updated_at": timestamp, "created_at": timestamp}
            candidates.append((sort_key(defaults | meta), folder, meta, timestamp))
        except (OSError, ValueError, TypeError, RuntimeError):
            continue
    count = 0
    for _, folder, meta, timestamp in sorted(candidates, reverse=True):
        try:
            latest = meta.get("latest_revision", 1)
            turns = meta.get("turn_count", 1)
            messages = _read_json(folder / "chat_history.json").get("messages", [])[: 2 * turns]
            for message in messages:
                _restore_metadata(message)
            assistants = {
                m["revision"]: m
                for m in messages
                if m["role"] == "assistant" and m["mode"] != "ask"
            }
            # A complete directory may have landed just before a crash updating UI history.
            # Unreferenced directories without a publication marker are never adopted.
            marked = {
                int(p.name[4:])
                for p in folder.glob("rev_*")
                if re.fullmatch(r"rev_[1-9][0-9]*", p.name) and published_file(p / META_FILE)
            }
            revisions, files = [], {}
            for rev in sorted({1, latest, *assistants, *marked}):
                if rev != 1 and not published_file(folder / f"rev_{rev}" / "workflow_trace.json"):
                    continue
                try:
                    restored, version_files = _restore_revision(
                        folder, rev, assistants.get(rev, {}), meta
                    )
                    view = revision_view(restored, rev)
                except (KeyError, ValueError, TypeError, AttributeError, OSError, RuntimeError):
                    if rev == 1:
                        raise
                    # A damaged or foreign candidate cannot hide the earlier good versions.
                    continue
                data = restored
                revisions.append(view)
                files.update(version_files)
            latest = revisions[-1]["rev"]
            wish = meta.get(
                "wish_text", data["wish_text"] or (messages[0]["content"] if messages else "")
            )
            title = (meta.get("title") or "").strip() or _title(folder, data, wish.strip())
            summary = {
                "title": title,
                "wish_text": wish,
                "style_preset": "",
                "provider": data["provider_info"].get("vendor"),
                "model": data["provider_info"].get("model"),
                "vendor": data["provider_info"].get("vendor"),
                "created_at": timestamp,
                "updated_at": timestamp,
                "elapsed_ms": data["elapsed_ms"],
                "components": 0,
                "score": None,
                "pinned": False,
                "tags": [],
                "note": "",
                "latest_revision": latest,
                "turn_count": turns,
            }
            summary.update(
                {k: meta[k] for k in summary if k in meta and k not in {"title", "wish_text"}}
            )
            if summary["style_preset"] not in available_profiles():
                summary["style_preset"] = "modular_netlabel"
            summary.update(id=folder.name, ok=data["ok"], latest_revision=latest)
            if not messages:
                answer = delivery_summary(data, title, summary["components"], 1)
                messages = turn_messages(
                    "wish", wish or title, answer, 1, summary["created_at"], timestamp, data, 0
                )
            data.update(
                summary,
                revisions=revisions,
                revision=latest,
                messages=messages,
                assistant_summary=messages[-1]["content"],
            )
            yield summary, ReviewSession(folder, data).attach(data), files
        except (KeyError, ValueError, TypeError, AttributeError, OSError, RuntimeError):
            continue
        count += 1
        if count == 30:
            break
