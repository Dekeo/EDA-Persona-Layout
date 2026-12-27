"""Same-origin loopback HTTP interface to the provider store and design workflow."""

import errno
import io
import json
import os
import shutil
import socket
import time
import zipfile
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from typing import get_args
from urllib.parse import parse_qs, quote, unquote, urlsplit
from uuid import uuid4

from pydantic import ValidationError

from .. import __version__
from ..agents.architect import design_context
from ..agents.orchestrator import HardwareWorkflowOrchestrator
from ..agents.schemas import DesignBrief
from ..boardfit.store import CheckpointDelayed, ReviewStorageError, StalePlan, output_path
from ..core.models import CircuitDesign
from ..core.revision_meta import RevisionContext, RevisionError
from ..eda.cli_bridge import (
    LcedaCliBridge,
    client_edition,
    discover_lceda_editions,
    discover_lceda_executable,
)
from ..eda.eprj3 import Eprj3IO
from ..eval.cases import discover_cases, resolve_cases_dir
from ..eval.model_matrix import ModelMatrixEvaluator
from ..extensions import plugins, skills
from ..extensions.registry import ExtensionExists
from ..firmware.build import ObservationRequest
from ..firmware.workflow import firmware_check
from ..llm.provider import (
    BUILTIN_PROVIDERS,
    LLMError,
    LLMMessage,
    ProviderConfig,
    ReasoningEffort,
    UnifiedLLMClient,
    describe_reasoning_mapping,
)
from ..llm.settings import AppSettings, AppSettingsManager, ModelRef, resolve_model_config
from ..llm.store import ProviderStoreManager
from ..manufacturing.workflow import delivery_view, download_bytes, run_delivery
from ..persona.profile import available_profiles
from ..simulation.optimizer import SimulationRequest
from ..simulation.workflow import (
    artifact,
    curve_bytes,
    job_view,
    list_jobs,
    run_simulation,
    saved_result,
)
from .boardfit import PanelWorkspace
from .progress import live_summary, track_progress
from .review import ReviewError, ReviewSession, next_revision
from .simulation import apply_simulation
from .workspace import (
    RETIRED_INPUTS,
    SessionEdit,
    _restore_revision,
    cached_revision_diff,
    collaboration_summary,
    delivery_summary,
    diff_selection,
    output_directory,
    preview_links,
    project_download,
    published_file,
    recent_runs,
    revision_view,
    sort_key,
    turn_messages,
    write_json,
)

STATIC = Path(__file__).with_name("static")
MEDIA = {".svg": "image/svg+xml", ".json": "application/json", ".scad": "text/plain"}
APPROVAL_ASSETS = {
    "/approval_evidence.css": ("approval_evidence.css", "text/css"),
    "/approval_evidence.js": ("approval_evidence.js", "text/javascript"),
}
B5_ASSETS = {
    **APPROVAL_ASSETS,
    "/b5.css": ("b5.css", "text/css"),
    "/b5_limits.css": ("b5_limits.css", "text/css"),
    "/b5_limits.js": ("b5_limits.js", "text/javascript"),
    "/b5_intake.js": ("b5_intake.js", "text/javascript"),
    "/b5.js": ("b5.js", "text/javascript"),
    "/b5_draw.js": ("b5_draw.js", "text/javascript"),
    "/b5_lands.js": ("b5_lands.js", "text/javascript"),
    "/b5_editor.js": ("b5_editor.js", "text/javascript"),
    "/b5_registration.js": ("b5_registration.js", "text/javascript"),
    "/b5_shortlist.js": ("b5_shortlist.js", "text/javascript"),
    "/b5_real.js": ("b5_real.js", "text/javascript"),
    "/b5_trial.js": ("b5_trial.js", "text/javascript"),
    "/b5_reading.js": ("b5_reading.js", "text/javascript"),
    "/b5_travel.js": ("b5_travel.js", "text/javascript"),
    "/b5_mount.js": ("b5_mount.js", "text/javascript"),
    "/b5_protection.js": ("b5_protection.js", "text/javascript"),
    "/b5_compare.js": ("b5_compare.js", "text/javascript"),
    "/b5_optics.js": ("b5_optics.js", "text/javascript"),
}
LAMP_ASSETS = {
    **APPROVAL_ASSETS,
    "/lamp.js": ("lamp.js", "text/javascript"),
    "/lamp_drawing.js": ("lamp_drawing.js", "text/javascript"),
    "/lamp.css": ("lamp.css", "text/css"),
}
ASSETS = {
    **B5_ASSETS,
    **LAMP_ASSETS,
    "/": ("index.html", "text/html"),
    "/entry.js": ("entry.js", "text/javascript"),
    "/boardfit.js": ("boardfit.js", "text/javascript"),
    "/contrast.js": ("contrast.js", "text/javascript"),
    "/boardfit.css": ("boardfit.css", "text/css"),
    "/b3.js": ("b3.js", "text/javascript"),
    "/b3.css": ("b3.css", "text/css"),
    "/port_views.js": ("port_views.js", "text/javascript"),
    "/copper.js": ("copper.js", "text/javascript"),
    "/dimensions.js": ("dimensions.js", "text/javascript"),
    "/dimensions.css": ("dimensions.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def load_design(revision, *, preserve_source=False):
    if not revision:
        return None
    folder = Path(revision["output_dir"])
    snapshot = folder / "design_snapshot.json"
    design = None
    if published_file(snapshot):
        try:
            design = CircuitDesign.model_validate_json(snapshot.read_bytes())
        except (OSError, ValueError):
            pass
    if design is not None and not preserve_source:
        return design
    if project_dir := revision.get("project_dir"):
        project = Path(project_dir)
        if (
            project.parent == folder
            and published_file(project / (project.name + ".eprj3"))
            and all(p.resolve() == p for p in project.rglob("*"))
        ):
            try:
                exported = Eprj3IO.read(project)
                if design is None:
                    return exported
                design._eprj3_source = exported._eprj3_source
            except (OSError, ValueError):
                pass
    return design


def ask_design(client, design, revision, history, question, on_event):
    cfg = client.config
    label = HardwareWorkflowOrchestrator.model_label(client)
    roles = {"architect": label}
    context = {
        "design": design_context(design) if design else None,
        "metrics": revision.get("metrics", {}),
        "critic_report": revision.get("critic_report", {}),
    }
    prompt = [
        LLMMessage(
            role="system",
            content="根据当前工程数据和对话历史回答用户的问题。工程数据："
            + json.dumps(context, ensure_ascii=False),
        )
    ]
    prompt.extend(LLMMessage(role=m["role"], content=m["content"]) for m in history)
    prompt.append(LLMMessage(role="user", content=question))
    on_event(
        {
            "type": "llm_start",
            "agent": "Architect",
            "role_models": roles,
            "message": "正在回答工程问题…",
        }
    )
    try:
        if cfg.api_style == "mock" and not client.handler:
            answer = (
                (
                    f"{design.project_name} 的板框为 {design.board.width_mm:g} × {design.board.height_mm:g} mm，"
                    f"含 {len(design.components)} 个器件，电源轨包括 "
                    + "、".join(r.net_name for r in design.power_rails)
                    + "。"
                )
                if design
                else "当前会话没有可读取的设计快照。"
            )
        else:
            answer = cfg.redact(client.chat(prompt, on_event=on_event).content)
        ok = True
    except LLMError as exc:
        answer, ok = "模型问答失败：" + cfg.redact(str(exc)), False
    on_event({"type": "llm_done", "message": "问答已完成" if ok else answer})
    return answer + "\n" + collaboration_summary(roles), {
        "ok": ok,
        "role_models": roles,
        "metrics": context["metrics"],
    }


def extension_request(method, path, body):
    if method == "GET":
        if path == "/api/extensions/plugins":
            return plugins.list_plugins()
        if path == "/api/extensions/skills":
            _, architect, critic = skills.workflow_skills()
            return {
                "skills": skills.list_skills(),
                "hosts": skills.list_host_skill_targets(),
                "active_budget_chars": skills.BUDGET,
                "active_chars": {"architect": len(architect), "critic": len(critic)},
            }
        if path.startswith("/api/extensions/skills/"):
            return skills.get_skill(unquote(path.removeprefix("/api/extensions/skills/")))
    if method == "DELETE":
        if path.startswith("/api/extensions/plugins/"):
            return plugins.remove_plugin(unquote(path.removeprefix("/api/extensions/plugins/")))
        if path.startswith("/api/extensions/skills/"):
            return skills.remove_skill(unquote(path.removeprefix("/api/extensions/skills/")))
    if method == "POST":
        overwrite = body.get("overwrite", False)
        if type(overwrite) is not bool:
            raise ValueError("overwrite 必须为布尔值")
        if path in ("/api/extensions/plugins/install", "/api/extensions/skills/import"):
            source = body.get("path")
            if not isinstance(source, str) or not source.strip():
                raise ValueError("请填写本地路径")
            install = (
                plugins.install_plugin
                if path.endswith("/install")
                else skills.import_skill_from_dir
            )
            return install(Path(source.strip()), overwrite=overwrite)
        if path == "/api/extensions/plugins/toggle":
            return plugins.set_plugin_enabled(body["id"], body["enabled"])
        if path == "/api/extensions/skills/toggle":
            return skills.set_skill_enabled(body["id"], body["enabled"])
        if path == "/api/extensions/skills/create":
            return skills.create_custom_skill(
                body["id"],
                body["name"],
                body.get("description", ""),
                body.get("roles", ["architect"]),
                body["body"],
                overwrite=overwrite,
            )
        if path == "/api/extensions/skills/install-host":
            target = body["target"]
            dest = body.get("dest")
            if target == "custom" and (not isinstance(dest, str) or not dest.strip()):
                raise ValueError("请选择自定义宿主目录")
            destination = skills.install_bundled_skill(target, dest, body.get("force", True))
            return {"ok": True, "path": str(destination), "installed": True}
    raise ValueError("无效的扩展管理请求")


class _LocalHTTPServer(ThreadingHTTPServer):
    """Keep another workbench from taking requests for this workspace."""

    # On Windows SO_REUSEADDR also permits two live listeners, with
    # unpredictable request delivery. POSIX needs reuse for quick restarts.
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")
    allow_reuse_port = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            super().server_bind()
        except OSError as exc:
            if exc.errno in {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE)}:
                raise OSError(
                    exc.errno,
                    f"本机端口 {self.server_address[1]} 已占用，保留原服务。"
                    "可用 --port 0 自动选择另一端口，或关闭自己的旧工作台后重试。",
                ) from None
            raise


def create_server(
    host="127.0.0.1",
    port=8765,
    *,
    output_root=Path("outputs/ui"),
    cases_dir=Path("cases"),
    manager=None,
    settings_manager=None,
    pick_directory=None,
    client_factory=UnifiedLLMClient,
    boardfit_model=None,
    boardfit_survey=None,
    offline_models=False,
    b5_only=False,
    review_generation=None,
    review_wish=None,
):
    if host not in {"localhost", "127.0.0.1"}:
        raise ValueError("Use a loopback host (127.0.0.1 or localhost)")
    if review_generation is None and review_wish is not None:
        raise ValueError("只读核对原话需要同时指定 --review-generation。")
    manager = manager or ProviderStoreManager()
    settings_manager = settings_manager or AppSettingsManager(
        manager.config_path.with_name("settings.json")
    )
    root = output_path(output_root)
    viewing = review_generation is not None
    if viewing:
        from .lamp_workspace import GenerationViewer

        if b5_only or boardfit_survey is not None or boardfit_model is not None:
            raise ValueError("只读核对不能同时启动换型工作台或推理。")
        panel_workspace = GenerationViewer(review_generation, wish_text=review_wish)
    else:
        panel_workspace = PanelWorkspace(root / "boardfit", boardfit_model, survey=boardfit_survey)
    cases_dir = resolve_cases_dir(cases_dir)
    previews = {}
    projects = {}
    manufacturing = {}
    progress = {}
    runs = {}
    last_reasoning = None
    lock = Lock()
    dialog_lock = Lock()

    def restore(folder):
        with lock:
            for summary, payload, files in recent_runs(folder):
                rid = summary["id"]
                if rid not in runs:
                    for revision in payload["revisions"]:
                        if path := revision["project_dir"]:
                            project = Path(path)
                            projects[rid, revision["rev"]] = project_download(
                                project, project.parent
                            )
                    runs[rid] = {
                        "summary": summary,
                        "payload": payload,
                        "folder": folder / rid,
                        "lock": Lock(),
                    }
                    previews.update(files)

    def delivery(rid, rev=None, *, review=False, official=False):
        with lock:
            entry = runs.get(rid)
        if not entry:
            raise ReviewError("run_not_found", "未知工程", 404)
        with entry["lock"]:
            session = ReviewSession(entry["folder"], entry["payload"])
            number, candidate = session.delivery(rev, review=review, official=official)
            with lock:
                return projects.get((rid, number)), candidate

    if not viewing:
        restore(output_directory(settings_manager.load().output_root, root))

    def resolve_lceda(settings):
        if settings.lceda_path and Path(settings.lceda_path).is_file():
            return settings.lceda_path
        return discover_lceda_executable(settings.lceda_edition)

    def settings_payload(settings):
        store = manager.load()
        catalog = []
        for name, cfg in store.profiles.items():
            catalog.append(
                {
                    "profile": cfg.redact(name),
                    "vendor": cfg.redact(cfg.vendor),
                    "note": cfg.redact(cfg.note),
                    "is_active": name == store.active_profile,
                    "models": list(dict.fromkeys(cfg.redact(m) for m in (cfg.model, *cfg.models))),
                }
            )
        detected = discover_lceda_editions()
        resolved = resolve_lceda(settings)
        return {
            "settings": settings.model_dump(),
            "default_output_root": str(root),
            "effective_output_root": str(output_directory(settings.output_root, root)),
            "model_catalog": catalog,
            "detected_editions": {k: bool(v) for k, v in detected.items()},
            "active_lceda_edition": client_edition(resolved) if resolved else None,
        }

    def selected_model(body, mode, settings):
        if offline_models and mode != "mock":
            raise ReviewError(
                "offline_models",
                "离线工作台只允许 Mock。请在 BoardFit 面板中选择本次启动的离线模型。",
                403,
            )
        role_refs = settings.role_models if mode == "role_routing" else None
        ref = (role_refs and role_refs.architect) or settings.default_model
        if mode == "single" and (body.get("profile") is not None or body.get("model") is not None):
            ref = ModelRef(profile=body.get("profile"), model=body.get("model"))
        if mode == "mock":
            cfg = BUILTIN_PROVIDERS["mock"]
        elif mode == "active" or (mode in {"single", "role_routing"} and ref is None):
            cfg = manager.get_active()
        elif mode in {"single", "role_routing"}:
            cfg = resolve_model_config(ref, manager)
        else:
            raise ValueError("Unknown model mode")
        if cfg is None:
            raise ValueError("No active model")
        return cfg

    def workflow_for(body, mode, settings):
        cfg = selected_model(body, mode, settings)
        allowed = {
            "wish_text",
            "message",
            "run_id",
            "chat_mode",
            "include_enclosure",
            "provider",
            "model_mode",
            "profile",
            "model",
            "reasoning_effort",
            "style_preset",
            "progress_id",
            "output_root",
            "require_acceptance",
            "base_rev",
            "base_hash",
            "change_plan",
            "other_parts_policy",
        }
        if body.keys() - allowed:
            raise ReviewError("invalid_fields", "设计请求包含不支持的字段", 400)
        role_refs = settings.role_models if mode == "role_routing" else None
        effort = body.get("reasoning_effort", settings.reasoning_effort)

        secrets = frozenset(s for p in manager.load().profiles.values() for s in p.secrets())

        def configured(profile):
            local = profile.with_redactions(secrets)
            local.reasoning_effort = effort
            return client_factory(local)

        def client(ref):
            return configured(resolve_model_config(ref, manager))

        advisors = {}
        if role_refs:
            for role in ("schematic", "placement"):
                if advisor := getattr(role_refs, role):
                    advisors[role] = client(advisor)
        return HardwareWorkflowOrchestrator(
            configured(cfg),
            client(role_refs.critic) if role_refs and role_refs.critic else None,
            fallback_clients=[client(r) for r in settings.fallback_models]
            if mode != "mock"
            else [],
            role_clients=advisors,
            lceda_path=resolve_lceda(settings)
            if settings.lceda_path or settings.lceda_edition != "auto"
            else None,
        )

    def choose_folder(initial):
        with dialog_lock:
            if pick_directory:
                return pick_directory(initial)
            # ThreadingHTTPServer dispatches this request off the main thread.
            from tkinter import Tk, filedialog

            window = Tk()
            try:
                window.withdraw()
                return filedialog.askdirectory(parent=window, initialdir=initial)
            finally:
                window.destroy()

    def open_index(index, settings):
        if not published_file(index):
            return False
        bridge = LcedaCliBridge(executable=resolve_lceda(settings), dry_run=False)
        return bridge.run_command(bridge.build_open_project_cmd(index)).ok

    def collect_delivery(result, folder, settings):
        run_dir = result.output_dir
        data = result.model_dump(
            mode="json",
            include={
                "ok",
                "exit_code",
                "traces",
                "critic_report",
                "style_profile",
                "artifacts",
                "output_dir",
                "delivery",
                "warnings",
                "provider_info",
                "active_skills",
            },
        )
        data.update(
            metrics=result.placement_result.metrics.model_dump()
            if result.placement_result and result.placement_result.metrics
            else {},
            role_models=result.provider_info["role_models"],
            run_id=folder.name,
            saved_root=str(folder.parent),
        )
        data["previews"], files = preview_links(
            run_dir,
            (Path(f).name for f in result.artifacts.values() if Path(f).parent == run_dir),
            run_dir.relative_to(folder.parent).as_posix(),
        )
        download = None
        if result.ok and (filename := result.artifacts.get("eprj3")):
            index = Path(filename)
            project = index.parent
            if project.parent != run_dir or not published_file(index):
                raise ValueError("Unexpected project location")
            data["project_dir"] = str(project)
            download = project_download(project, run_dir, result.project_files)
            if settings.auto_open_in_eda:
                try:
                    opened = open_index(index, settings)
                except (OSError, ValueError):
                    opened = False
                if not opened:
                    data["open_warning"] = "工程已保存，嘉立创EDA未能自动打开。"
        return data, files, download

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Paths may contain private profile names or query parameters.
            pass

        def send_data(self, data, media="application/json", status=200, filename=None):
            if media == "application/json" and not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", media if filename else media + "; charset=utf-8")
            if filename and media == "application/json":
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            elif filename:
                self.send_header(
                    "Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename)
                )
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "sandbox; default-src 'none'; style-src 'unsafe-inline'"
                if media == "image/svg+xml"
                else "default-src 'self'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            )
            try:
                self.end_headers()
                self.wfile.write(data)
            except ConnectionError:
                # Navigation or shutdown can close a tab while a background job finishes.
                self.close_connection = True

        def reject_unread(self, status, message):
            # An early close with a body in flight can reset the TCP stream on
            # Windows before the browser sees the error. Reply first. Discard
            # only a bounded amount, never parse the refused body or wait for
            # a slow sender indefinitely. This connection will not be reused.
            self.close_connection = True
            self.send_data({"error": message}, status=status)
            try:
                remaining = min(int(self.headers.get("Content-Length", 0)), 3 * 1024**2)
                end = time.monotonic() + 0.75
                if remaining > 0:
                    self.connection.settimeout(0.2)
                while remaining > 0 and time.monotonic() < end:
                    if not (block := self.rfile.read1(min(65536, remaining))):
                        break
                    remaining -= len(block)
            except (OSError, ValueError):
                return

        def dispatch(self):
            authority = self.headers.get("Host", "")
            allowed = {f"{h}:{self.server.server_port}" for h in ("localhost", "127.0.0.1")}
            if self.server.server_port == 80:
                allowed.update(("localhost", "127.0.0.1"))
            if (
                authority not in allowed
                or self.headers.get("Origin", f"http://{authority}") != f"http://{authority}"
            ):
                return self.reject_unread(403, "仅允许本机同源请求")
            try:
                url = urlsplit(self.path)
                if viewing and not (
                    self.command == "GET"
                    and (
                        url.path
                        in {
                            "/",
                            "/favicon.ico",
                            "/boardfit.css",
                            "/dimensions.css",
                            "/b3.css",
                            "/copper.js",
                        }
                        or url.path in LAMP_ASSETS
                    )
                    or self.command == "POST"
                    and not url.query
                    and url.path in {"/api/boardfit/lamp-start", "/api/boardfit/lamp-read"}
                ):
                    return self.reject_unread(404, "此窗口只提供 555 工程的盘上核对。")
                if b5_only and not (
                    self.command == "GET"
                    and (url.path in {"/", "/favicon.ico"} or url.path in B5_ASSETS)
                    or self.command == "POST"
                    and url.path.startswith("/api/boardfit/b5-")
                ):
                    return self.reject_unread(404, "此本地进程只提供 B5 换型工作台")
                if self.command == "GET":
                    if url.path.startswith("/api/runs/") and url.path.endswith(
                        ("/firmware", "/simulation", "/delivery-check")
                    ):
                        return self.session_action(
                            url.path, {}, parse_qs(url.query, keep_blank_values=True)
                        )
                    if url.path.startswith("/api/runs/") and url.path.endswith("/diff"):
                        rid = unquote(url.path.removeprefix("/api/runs/").removesuffix("/diff"))
                        return self.run_diff(rid, parse_qs(url.query, keep_blank_values=True))
                    return self.get(url.path, parse_qs(url.query))
                body = {}
                if self.command in {"POST", "PATCH", "PUT"}:
                    size = int(self.headers.get("Content-Length", 0))
                    limit = {
                        "/api/boardfit/b3-file": 22 * 1024**2,
                        "/api/boardfit/b5-inspect": 2 * 1024**2,
                    }.get(url.path, 256 * 1024)
                    if not 0 <= size <= limit:
                        return self.reject_unread(413, "请求过大")
                    if size and self.headers.get_content_type() != "application/json":
                        return self.reject_unread(415, "需要 JSON 请求")
                    payload = self.rfile.read(size) or b"{}"
                    if url.path == "/api/boardfit/b5-inspect":
                        from ..boardfit.b5_intake import measurement_json

                        body = measurement_json(payload)
                    else:
                        body = json.loads(
                            payload,
                            parse_float=Decimal
                            if url.path.endswith("/delivery-check/run")
                            else float,
                        )
                    if not isinstance(body, dict):
                        raise ValueError
                if url.path.startswith("/api/runs/") and not RETIRED_INPUTS.isdisjoint(body):
                    raise ReviewError("invalid_fields", "设计请求包含不支持的字段", 400)
                return self.mutate(url.path, body, parse_qs(url.query, keep_blank_values=True))
            except ReviewError as exc:
                return self.send_data(
                    {"code": exc.code, "error": str(exc), **exc.details}, status=exc.status
                )
            except RevisionError as exc:
                return self.send_data({"code": exc.code, "error": str(exc)}, status=400)
            except (ValidationError, ValueError, TypeError, KeyError):
                return self.send_data(
                    {"error": "请求无效，请检查配置、排版模板或案例选择"}, status=400
                )
            except OSError:
                return self.send_data({"error": "本机文件读写失败"}, status=500)

        do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = dispatch

        def run_diff(self, rid, query):
            if not rid or rid in {".", ".."} or any(c in rid for c in "/\\:\x00"):
                return self.send_data(
                    {"code": "invalid_run_id", "error": "无效会话 ID"}, status=400
                )
            with lock:
                entry = runs.get(rid)
            if not entry:
                return self.send_data(
                    {"code": "run_not_found", "error": "未找到该会话"}, status=404
                )
            try:
                with entry["lock"]:
                    with lock:
                        if runs.get(rid) is not entry:
                            raise RevisionError("run_not_found", "会话已移除")
                    folder = entry["folder"]
                    if folder.name != rid or not published_file(folder / "workflow_trace.json"):
                        raise RevisionError("run_not_found", "会话目录已变更")
                    base, target = diff_selection(entry["payload"]["revisions"], query)
                    a, b = base["rev"], target["rev"]
                    report = cached_revision_diff(folder, a, b).model_dump(mode="json")
                    if query.get("download") == ["1"]:
                        return self.send_data(report, filename=f"revision_diff_v{a}_to_v{b}.json")

                    def images(revision):
                        return {
                            name: link
                            for name, link in revision["previews"].items()
                            if name in {"sch_preview", "pcb_preview", "enclosure_preview"}
                        }

                    return self.send_data(
                        {
                            "diff": report,
                            "base_previews": images(base),
                            "target_previews": images(target),
                            "download_url": f"/api/runs/{quote(rid)}/diff?base={a}&target={b}&download=1",
                        }
                    )
            except RevisionError as exc:
                status = 404 if exc.code in {"run_not_found", "revision_not_found"} else 400
                return self.send_data({"code": exc.code, "error": str(exc)}, status=status)
            except (OSError, RuntimeError, ValueError):
                return self.send_data(
                    {"code": "unreadable_revision", "error": "版本文件无法读取或校验"}, status=400
                )

        def get(self, path, query):
            if path == "/" and viewing:
                return self.send_data((STATIC / "lamp.html").read_bytes(), "text/html")
            if path == "/" and (
                b5_only or "classic" not in query and query.get("case", [""])[0].upper() == "B5"
            ):
                return self.send_data((STATIC / "b5.html").read_bytes(), "text/html")
            if path == "/" and "classic" not in query and query.get("case", [""])[0] == "555":
                return self.send_data((STATIC / "lamp.html").read_bytes(), "text/html")
            if path == "/api/extensions/plugins/template":
                return self.send_data(
                    plugins.example_archive(), "application/zip", filename="bench-demo.zip"
                )
            if path.startswith("/api/extensions/"):
                return self.extensions(path, {})
            if path == "/favicon.ico":
                return self.send_data(b"", "image/x-icon", status=204)
            if path in ASSETS:
                filename, media = ASSETS[path]
                return self.send_data((STATIC / filename).read_bytes(), media)
            if path == "/api/providers":
                store = manager.load()
                active = store.profiles.get(store.active_profile)
                return self.send_data(
                    {
                        "presets": [manager.describe(p) for p in BUILTIN_PROVIDERS.values()],
                        "profiles": [manager.describe(p) for p in store.profiles.values()],
                        "active_profile": active.redact(store.active_profile) if active else None,
                    }
                )
            if path == "/api/presets":
                cases = discover_cases(cases_dir) if any(cases_dir.glob("*/case.json")) else []
                styles = available_profiles()
                return self.send_data(
                    {
                        "styles": list(styles),
                        "style_labels": {name: p.description for name, p in styles.items()},
                        "price_tables": plugins.price_table_ids(),
                        "cases": [
                            c.model_dump(include={"case_id", "title", "kind"}) for c in cases
                        ],
                    }
                )
            if path == "/api/settings":
                return self.send_data(settings_payload(settings_manager.load()))
            if path == "/api/status":
                store = manager.load()
                active = store.profiles.get(store.active_profile)
                settings = settings_manager.load()
                roles = {}
                for name, ref in settings.role_models:
                    ref = ref if settings.execution_mode == "role_routing" else None
                    if name == "architect":
                        ref = ref or settings.default_model
                    cfg = store.profiles.get(ref.profile) if ref else active
                    if ref:
                        label = f"{ref.profile} / {ref.model}"
                        roles[name] = cfg.redact(label) if cfg else label
                    elif name == "architect" and active:
                        roles[name] = active.redact(f"{active.name} / {active.model}")
                    else:
                        roles[name] = "跟随激活供应商" if name == "architect" else "确定性算法"
                resolved_eda = resolve_lceda(settings)
                offline_only = os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1"
                run_mode = None
                if resolved_eda and not offline_only:
                    try:
                        run_mode = LcedaCliBridge(resolved_eda, dry_run=False).run_mode(timeout=2)
                    except (OSError, ValueError):
                        pass  # A disconnected client must not block the rest of the workbench.
                return self.send_data(
                    {
                        "version": __version__,
                        "lceda_offline_only": offline_only,
                        "offline_models": offline_models,
                        "lceda_run_mode": run_mode,
                        "lceda_available": resolved_eda is not None,
                        "lceda_edition": settings.lceda_edition,
                        "active_lceda_edition": client_edition(resolved_eda)
                        if resolved_eda
                        else None,
                        "detected_editions": {
                            k: bool(v) for k, v in discover_lceda_editions().items()
                        },
                        "effective_output_root": str(output_directory(settings.output_root, root)),
                        "execution_mode": settings.execution_mode,
                        "reasoning_effort": settings.reasoning_effort,
                        "last_reasoning": last_reasoning,
                        "desktop_mode": pick_directory is not None,
                        "role_models": roles,
                        "active_profile": active.redact(store.active_profile) if active else None,
                        "active_model": active.redact(active.model) if active else None,
                        "active_vendor": active.redact(active.vendor) if active else None,
                    }
                )
            if path == "/api/runs":
                with lock:
                    items = sorted(
                        (e["summary"] for e in runs.values()), key=sort_key, reverse=True
                    )
                return self.send_data({"runs": items})
            if path.startswith("/api/runs/"):
                run_id = unquote(path.removeprefix("/api/runs/"))
                with lock:
                    entry = runs.get(run_id)
                if not entry:
                    return self.send_data({"error": "未找到该设计记录"}, status=404)
                return self.send_data(entry["payload"])
            if path == "/api/progress":
                job_id = query.get("id", [""])[0]
                with lock:
                    state = progress.get(job_id)
                    if state is None:
                        traces = []
                        live = None
                    else:
                        traces = list(state["traces"])
                        live = dict(state["live"])
                        live["elapsed_ms"] = round(
                            (time.perf_counter() - state["started_perf"]) * 1000, 1
                        )
                        live["events"] = list(state["events"])
                return self.send_data({"traces": traces, "live": live})
            if path == "/api/download-project":
                run_id = query.get("id", [""])[0]
                if Path(run_id).name != run_id or run_id in {".", ".."}:
                    return self.send_data({"error": "无权访问该工程"}, status=403)
                if any(len(v) != 1 for v in query.values()):
                    raise ValueError
                published, candidate = delivery(
                    run_id,
                    int(query["rev"][0]) if "rev" in query else None,
                    review=query.get("allow_candidate") == ["1"],
                    official=query.get("official") == ["1"],
                )
                if not published:
                    return self.send_data({"error": "未知工程"}, status=404)
                project, files = published
                buffer = io.BytesIO()
                with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                    for file, relative in files:
                        if not published_file(file):
                            return self.send_data({"error": "工程文件已变更"}, status=403)
                        archive.write(file, Path(project.name) / relative)
                return self.send_data(
                    buffer.getvalue(),
                    "application/zip",
                    filename=project.name + ("-candidate.zip" if candidate else ".zip"),
                )
            if path == "/api/mfg-file":
                with lock:
                    file = manufacturing.get(query.get("id", [""])[0])
                if file is None or not published_file(file):
                    return self.send_data({"error": "未知制造文件"}, status=404)
                return self.send_data(
                    file.read_bytes(), "application/octet-stream", filename=file.name
                )
            if path == "/api/artifact":
                with lock:
                    candidate = previews.get(query.get("path", [""])[0])
                if candidate is None or not published_file(candidate):
                    return self.send_data({"error": "无权访问该文件"}, status=403)
                return self.send_data(candidate.read_bytes(), MEDIA[candidate.suffix])
            return self.send_data({"error": "未找到"}, status=404)

        def extensions(self, path, body):
            try:
                result = extension_request(self.command, path, body)
            except ExtensionExists as exc:
                return self.send_data({"code": "extension_exists", "error": str(exc)}, status=400)
            except (ValueError, OSError, TypeError, KeyError, RecursionError) as exc:
                return self.send_data({"error": str(exc)[:600]}, status=400)
            return self.send_data(result)

        def mutate(self, path, body, query):
            if offline_models and (
                path in {"/api/providers/models", "/api/providers/ping", "/api/eval-saved"}
                or (path.startswith("/api/providers/") and path.endswith("/test"))
            ):
                return self.send_data(
                    {"error": "离线工作台禁止访问供应商服务和在线评测", "code": "offline_models"},
                    status=403,
                )
            if path.startswith("/api/boardfit/") and self.command == "POST":
                try:
                    data = panel_workspace.handle(path.removeprefix("/api/boardfit/"), body)
                except StalePlan as exc:
                    return self.send_data({"error": str(exc), "code": "stale"}, status=409)
                except CheckpointDelayed as exc:
                    return self.send_data(
                        {"error": str(exc), "code": "review_committed"}, status=503
                    )
                except ReviewStorageError as exc:
                    return self.send_data({"error": str(exc), "code": "review_store"}, status=503)
                except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                    return self.send_data({"error": str(exc) or "请核对输入和约束"}, status=400)
                except OSError:
                    return self.send_data(
                        {"error": "无法读取或写入本机副本，请核对路径、权限和磁盘空间"}, status=409
                    )
                return self.send_data(data)
            if path.startswith("/api/extensions/"):
                return self.extensions(path, body)
            if self.command == "POST" and path == "/api/eda/switch-mode":
                target = body.get("target")
                if target not in ("half_offline", "offline"):
                    return self.send_data({"error": "请选择 half_offline 或 offline"}, status=400)
                if os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1":
                    return self.send_data({"error": "仅离线运行时无法切换客户端模式"}, status=503)
                exe = resolve_lceda(settings_manager.load())
                if not exe:
                    return self.send_data({"error": "未检测到所选 EDA 客户端"}, status=503)
                try:
                    mode = LcedaCliBridge(exe, dry_run=False).switch_run_mode(target)
                except (OSError, ValueError) as exc:
                    return self.send_data({"error": f"客户端模式切换失败：{exc}"}, status=502)
                return self.send_data({"ok": True, "mode": mode})
            if self.command == "POST" and path == "/api/chat":
                rid = body.get("run_id")
                if not isinstance(rid, str) or not rid or "/" in rid or "%" in rid:
                    raise ValueError("Invalid run_id")
                return self.session_action(
                    f"/api/runs/{rid}/chat", {**body, "chat_mode": "ask"}, query
                )
            if path.startswith("/api/runs/"):
                return self.session_action(path, body, query)
            if self.command == "POST" and path == "/api/export-mfg":
                from ..eda.native_builder import export_mfg

                rid, rev = body.get("run_id"), body.get("rev")
                if "project_dir" in body:
                    requested = Path(body["project_dir"]).absolute()
                    with lock:
                        rid, rev = next(
                            (key for key, item in projects.items() if item[0] == requested),
                            (None, None),
                        )
                for flag in ("official", "allow_candidate"):
                    if body.get(flag, False) not in (True, False):
                        raise ValueError
                review_copy = bool(body.get("allow_candidate")) and not body.get("official")
                published, candidate = delivery(
                    rid, rev, review=review_copy, official=not review_copy
                )
                if published is None:
                    return self.send_data({"error": "未知工程"}, status=404)
                project, files = published
                if not all(published_file(file) for file, _ in files):
                    return self.send_data({"error": "工程文件已变更"}, status=403)
                try:
                    folder = export_mfg(
                        project / f"{project.name}.eprj3", resolve_lceda(settings_manager.load())
                    )
                except ValueError as exc:
                    return self.send_data({"error": str(exc)}, status=422)
                manifest = json.loads((folder / "export.json").read_bytes())
                links = {}
                with lock:
                    for name in manifest["files"]:
                        key = uuid4().hex
                        manufacturing[key] = folder / name
                        links[name] = "/api/mfg-file?id=" + key
                return self.send_data(
                    {"directory": str(folder), **manifest, "links": links, "candidate": candidate}
                )
            if self.command == "POST" and path == "/api/reasoning":
                cfg = selected_model(body, body.get("model_mode", "mock"), settings_manager.load())
                return self.send_data(
                    {
                        "vendor": cfg.redact(cfg.vendor),
                        "model": cfg.redact(cfg.model),
                        "mapping": {
                            effort: describe_reasoning_mapping(
                                cfg.vendor, cfg.model, cfg.api_style, effort
                            )
                            for effort in get_args(ReasoningEffort)
                        },
                    }
                )
            if self.command == "PATCH" and path == "/api/settings":
                if set(body) != {"reasoning_effort"}:
                    raise ValueError("Only reasoning_effort can be patched")
                settings = settings_manager.save_effort(body["reasoning_effort"])
                return self.send_data({"reasoning_effort": settings.reasoning_effort})
            if self.command == "POST" and path == "/api/settings":
                settings = AppSettings.model_validate(body)
                folder = output_directory(settings.output_root, root, require_writable=True)
                if settings.output_root:
                    settings.output_root = str(folder)
                if settings.lceda_path:
                    exe = Path(settings.lceda_path)
                    if (
                        not exe.is_absolute()
                        or exe.name.lower()
                        not in {"lceda-pro", "easyeda-pro", "lceda-pro.exe", "easyeda-pro.exe"}
                        or not exe.is_file()
                    ):
                        raise ValueError("请选择嘉立创EDA可执行文件")
                old_root = settings_manager.load().output_root
                settings_manager.save(settings)
                if settings.output_root != old_root:
                    restore(folder)
                return self.send_data(settings_payload(settings))
            if self.command == "POST" and path == "/api/pick-directory":
                initial = body.get("initial_dir") or str(
                    output_directory(settings_manager.load().output_root, root)
                )
                try:
                    selected = choose_folder(initial)
                except Exception:  # noqa: BLE001 -- GUI backends raise platform-specific errors
                    return self.send_data(
                        {"error": "当前环境无法打开文件夹选择窗口，请直接输入本地目录。"},
                        status=501,
                    )
                return self.send_data(
                    {
                        "path": str(Path(selected).resolve()) if selected else None,
                        "cancelled": not selected,
                    }
                )
            if self.command == "POST" and path == "/api/open-project":
                candidate = Path(body.get("project_dir", ""))
                with lock:
                    allowed = any(project == candidate for project, _ in projects.values())
                if not allowed:
                    return self.send_data({"error": "无权打开该工程"}, status=403)
                index = candidate / (candidate.name + ".eprj3")
                if index.resolve() != index or not index.is_file():
                    return self.send_data({"error": "工程索引已变更"}, status=403)
                if not open_index(index, settings_manager.load()):
                    return self.send_data(
                        {"error": "嘉立创EDA 打开失败，请检查本机客户端。"}, status=502
                    )
                return self.send_data({"ok": True})
            if self.command == "POST" and path in {"/api/providers/models", "/api/providers/ping"}:
                saved = manager.load().profiles.get(body.get("name"))
                values = (
                    saved.model_dump()
                    if saved
                    else {"model": "default", "vendor": "custom", "api_style": "openai_compatible"}
                )
                changes = dict(body)
                explicit_model = bool(
                    (changes.get("model") and str(changes.get("model")).strip())
                    or (saved and saved.model)
                )
                if not changes.get("api_key"):
                    changes.pop("api_key", None)
                if path.endswith("/models") or not explicit_model:
                    for optional in ("model", "vendor"):
                        if not changes.get(optional):
                            changes.pop(optional, None)
                values.update(changes)
                cfg = ProviderConfig.model_validate(values)
                if (
                    saved
                    and saved.secrets()
                    and urlsplit(saved.base_url or "")[:2] != urlsplit(cfg.base_url or "")[:2]
                ) and (not changes.get("api_key") or saved.extra_headers):
                    return self.send_data(
                        {"error": "请求地址已更换站点，请为新站点单独配置凭据"}, status=400
                    )
                try:
                    client = client_factory(cfg)
                    if path.endswith("/models"):
                        models = [name for name in client.list_models() if cfg.redact(name) == name]
                        result = {"models": models}
                    elif not explicit_model and cfg.api_style != "mock":
                        start = time.perf_counter()
                        models = [name for name in client.list_models() if cfg.redact(name) == name]
                        result = {
                            "ok": True,
                            "vendor": cfg.redact(cfg.vendor),
                            "model": models[0] if models else "(models)",
                            "latency_ms": (time.perf_counter() - start) * 1000,
                            "status_code": 200,
                            "message": f"连通成功（已发现 {len(models)} 个模型）",
                            "models": models,
                        }
                    else:
                        result = client.ping().model_dump()
                        if (
                            not result["ok"]
                            and result.get("status_code") == 404
                            and cfg.api_style == "openai_responses"
                        ):
                            result["message"] = (
                                "HTTP 404（当前端点可能不支持 Responses，请在高级选项切换为 Chat Completions）"
                            )
                except LLMError as exc:
                    return self.send_data({"error": cfg.redact(str(exc))}, status=502)
                except Exception:  # noqa: BLE001 -- transport exceptions can contain credentials
                    return self.send_data({"error": "供应商请求失败"}, status=502)
                return self.send_data(result)
            if self.command == "POST" and path == "/api/providers":
                cfg = ProviderConfig.model_validate(body)
                manager.add_or_update(cfg, set_active=body.get("activate") is True)
                return self.send_data({"ok": True})
            if path.startswith("/api/providers/"):
                parts = path.removeprefix("/api/providers/").split("/")
                name = unquote(parts[0])
                if self.command == "DELETE" and len(parts) == 1 and manager.remove(name):
                    return self.send_data({"ok": True})
                if self.command == "POST" and len(parts) == 2:
                    cfg = manager.load().profiles.get(name)
                    if cfg and parts[1] == "activate":
                        manager.set_active(name)
                        return self.send_data({"ok": True})
                    if cfg and parts[1] == "test":
                        return self.send_data(client_factory(cfg).ping().model_dump())
            if self.command == "POST" and path in {"/api/wish", "/api/run"}:
                return self.wish(body)
            if self.command == "POST" and path == "/api/eval-saved":
                entries = manager.export_eval_entries()
                if "profiles" in body:
                    if not isinstance(body["profiles"], list):
                        raise ValueError
                    names = set(body["profiles"])
                    if names - {p.name for p in entries}:
                        raise ValueError
                    entries = [p for p in entries if p.name in names]
                if "selections" in body:
                    selected = {(s["profile"], s["model"]) for s in body["selections"]}
                    if not selected or selected - {(p.name, p.model) for p in entries}:
                        raise ValueError
                    entries = [p for p in entries if (p.name, p.model) in selected]
                cases = body.get("case_ids")
                if cases is not None and (not isinstance(cases, list) or not cases):
                    raise ValueError
                folder = root / "evaluations" / uuid4().hex
                report = ModelMatrixEvaluator(client_factory).run(
                    entries=entries,
                    out=folder,
                    cases_dir=cases_dir,
                    case_ids=cases,
                    markdown_out=folder / "report.md",
                )
                return self.send_data(report.model_dump(mode="json"))
            return self.send_data({"error": "未找到"}, status=404)

        def delivery_check(self, entry, body, query):
            review = ReviewSession(entry["folder"], entry["payload"])
            default = review.index.accepted_revision
            if self.command == "GET":
                if query.keys() - {"rev", "scope", "file"} or any(
                    len(v) != 1 for v in query.values()
                ):
                    raise RevisionError("invalid_query", "不支持的交付核查参数")
                if "rev" in query and not (query["rev"][0].isascii() and query["rev"][0].isdigit()):
                    raise RevisionError("invalid_revision", "请指定单一整数版本号。")
                rev = int(query["rev"][0]) if "rev" in query else default
                review.get(rev)
                folder = review.folder(rev)
                result = delivery_view(folder, rev, query.get("scope", [None])[0])
                if "file" in query:
                    name = query["file"][0]
                    return self.send_data(download_bytes(result, name), filename=name)
                return self.send_data(result)
            if query or body.keys() - {
                "rev",
                "scope",
                "board_count",
                "spare_ratio",
                "price_table",
                "price_table_id",
                "dnp_refs",
                "pcb_unit_cost",
                "setup_cost",
                "smt_point_cost",
            }:
                raise RevisionError("invalid_query", "仅接受本版交付范围及计价参数")
            rev = body.pop("rev", default)
            review.get(rev)
            try:
                result = run_delivery(
                    review.folder(rev), rev=rev, scope=body.pop("scope", None), **body
                )
            except ValidationError as exc:
                raise RevisionError(
                    "invalid_price", "请核对板数、备料率、人民币阶梯报价和有效期"
                ) from exc
            with lock:
                entry["payload"] = review.attach(entry["payload"])
            return self.send_data(result)

        def simulation(self, entry, action, body, query):
            review = ReviewSession(entry["folder"], entry["payload"])
            rid = review.root.name
            if action == "simulation":
                values = query.get("rev", [])
                if (
                    len(values) != 1
                    or not values[0].isascii()
                    or not values[0].isdigit()
                    or len(values[0]) > 10
                    or any(len(v) != 1 for v in query.values())
                ):
                    raise RevisionError("invalid_revision", "请指定单一整数版本号。")
                rev = int(values[0])
                review.get(rev)
                folder = review.folder(rev)
                if query.keys() == {"rev", "file", "job_id"}:
                    name = query["file"][0]
                    job_id = query["job_id"][0]
                    if name == "result.json":
                        return self.send_data(
                            artifact(folder, job_id, name).read_bytes(), filename=name
                        )
                    data = curve_bytes(folder, saved_result(folder, job_id), name)
                    return self.send_data(data, "text/csv", filename=name)
                if query.keys() != {"rev"}:
                    raise RevisionError("invalid_query", "不支持的仿真参数。")
                return self.send_data(list_jobs(folder, rev, rid))
            if query:
                raise RevisionError("invalid_query", "仿真操作只接收 JSON 参数。")
            if action == "apply":
                result = apply_simulation(review, body)
                if result.get("cancelled"):
                    return self.send_data(result)
                return self.review_action(entry, [rid, "simulation", "apply"], body, tuning=result)
            rev = body.pop("rev")
            review.get(rev)
            folder = review.folder(rev)
            try:
                request = SimulationRequest.model_validate(body)
            except ValidationError as exc:
                raise RevisionError(
                    "invalid_parameters", "请核对所选位号、候选值、容差及扫描范围。"
                ) from exc
            result = run_simulation(folder, request, rev=rev)
            with lock:
                entry["payload"] = review.attach(entry["payload"])
            return self.send_data(job_view(folder, result, rid, result["input_hash"]))

        def firmware(self, entry, action, body, query):
            generate = action == "generate"
            observation = None
            review = ReviewSession(entry["folder"], entry["payload"])
            rev = max(review.views)
            if action == "observation":
                if query:
                    raise RevisionError("invalid_query", "观测记录不接受 URL 参数")
                observation = ObservationRequest.model_validate(body)
                rev = observation.rev
            elif generate:
                if (
                    query
                    or body.keys() - {"rev", "build"}
                    or type(body.get("build", False)) is not bool
                ):
                    raise RevisionError("invalid_query", "仅支持版本号 rev 和布尔值 build")
                rev = body.get("rev", rev)
            elif query:
                values = query.get("rev", [])
                if (
                    query.keys() != {"rev"}
                    or len(values) != 1
                    or not values[0].isascii()
                    or not values[0].isdigit()
                    or len(values[0]) > 10
                ):
                    raise RevisionError("invalid_revision", "rev 必须是单个正整数版本号")
                rev = int(values[0])
            view = review.get(rev)
            result = firmware_check(
                entry["folder"],
                rev=rev,
                generate=generate,
                build=body.get("build", False),
                observation=observation,
                earlier=review.views,
                previews={
                    k: v for k, v in view["previews"].items() if k in ("sch_preview", "pcb_preview")
                },
            )
            if generate:
                with lock:
                    entry["payload"] = review.attach(entry["payload"])
            return self.send_data(result)

        def session_action(self, path, body, query):
            parts = unquote(path).removeprefix("/api/runs/").split("/")
            rid = parts[0]
            with lock:
                entry = runs.get(rid)
            if entry is None:
                return self.send_data({"error": "未找到该设计记录"}, status=404)
            with entry["lock"]:
                with lock:
                    if runs.get(rid) is not entry:
                        return self.send_data({"error": "未找到该设计记录"}, status=404)
                folder = entry["folder"]
                if (
                    folder.name != rid
                    or folder.parent == folder
                    or folder.resolve() != folder
                    or not published_file(folder / "workflow_trace.json")
                ):
                    return self.send_data({"error": "会话目录已变更"}, status=403)
                if (self.command == "GET" and parts[1:] == ["delivery-check"]) or (
                    self.command == "POST" and parts[1:] == ["delivery-check", "run"]
                ):
                    return self.delivery_check(entry, body, query)
                if (self.command == "GET" and parts[1:] == ["simulation"]) or (
                    self.command == "POST"
                    and parts[1:] in (["simulation", "run"], ["simulation", "apply"])
                ):
                    return self.simulation(entry, parts[-1], body, query)
                if (self.command == "GET" and parts[1:] == ["firmware"]) or (
                    self.command == "POST"
                    and parts[1:] in (["firmware", "generate"], ["firmware", "observation"])
                ):
                    return self.firmware(entry, parts[-1], body, query)
                if self.command == "POST" and parts[1:] == ["chat"]:
                    return self.wish(body, entry)
                if self.command == "POST" and parts[1:] == ["revise"]:
                    return self.wish({**body, "chat_mode": "revise"}, entry)
                if self.command == "POST" and parts[1:] == ["change-plan", "preview"]:
                    review = ReviewSession(folder, entry["payload"])
                    plan = review.preview(body)
                    return self.send_data(
                        {
                            "plan": plan.model_dump(),
                            "base_rev": plan.base_rev,
                            "base_hash": plan.base_hash,
                            "conflicts": plan.conflicts,
                        }
                    )
                if self.command == "POST" and (
                    (len(parts) == 2 and parts[1] in {"select-baseline", "rollback"})
                    or (
                        len(parts) == 4
                        and parts[1] == "revisions"
                        and parts[3] in {"accept", "reject", "recheck"}
                    )
                ):
                    return self.review_action(entry, parts, body)
                if (self.command == "PATCH" and len(parts) == 1) or (
                    self.command == "POST" and parts[1:] == ["meta"]
                ):
                    changes = SessionEdit.model_validate(body).model_dump(exclude_unset=True)
                    summary = entry["summary"] | changes | {"updated_at": time.time()}
                    write_json(
                        folder / "ui_summary.json",
                        {**summary, "metrics": entry["payload"]["metrics"]},
                    )
                    with lock:
                        entry.update(summary=summary, payload=entry["payload"] | summary)
                    return self.send_data({"ok": True, "run": summary})
                if self.command == "DELETE" and len(parts) == 1:
                    flag = query.get("delete_files", ["0"])
                    if flag not in (["0"], ["1"]):
                        raise ValueError("Invalid delete_files")
                    with lock:
                        if flag == ["1"]:
                            shutil.rmtree(folder)
                        else:
                            write_json(folder / ".hidden", True)
                        del runs[rid]
                        for key in [k for k in projects if k[0] == rid]:
                            del projects[key]
                        for key in [k for k in previews if k.startswith(rid + "/")]:
                            del previews[key]
                    return self.send_data({"ok": True, "deleted_files": flag == ["1"]})
            return self.send_data({"error": "未找到"}, status=404)

        def review_action(self, entry, parts, body, *, tuning=None):
            folder, prior = entry["folder"], entry["payload"]
            review = ReviewSession(folder, prior)
            action = parts[-1]
            payload = prior
            summary = entry["summary"].copy()
            files, download = {}, None
            if action == "rollback" or tuning:
                rev = tuning["rev"] if tuning else review.rollback(body)
                target = review.get(tuning["base_rev"] if tuning else body["target_rev"])
                restored, files = _restore_revision(folder, rev, target, summary)
                view = revision_view(restored, rev)
                project = Path(view["project_dir"])
                download = project_download(project, project.parent)
                summary.update(
                    latest_revision=rev,
                    ok=True,
                    score=target["metrics"].get("overall_score"),
                    elapsed_ms=view["elapsed_ms"],
                )
                payload = {
                    **prior,
                    **restored,
                    "revision": rev,
                    "revisions": [*prior["revisions"], view],
                }
            else:
                rev = body["rev"] if action == "select-baseline" else int(parts[2])
                try:
                    review.decide(rev, action, body)
                except ReviewError:
                    # A fresh on-disk check can itself produce new failure evidence.
                    with lock:
                        entry["payload"] = review.attach(prior)
                    raise
            summary["updated_at"] = time.time()
            payload = review.attach(payload | summary)
            write_json(folder / "ui_summary.json", {**summary, "metrics": payload["metrics"]})
            with lock:
                entry.update(summary=summary, payload=payload)
                if download:
                    projects[folder.name, rev] = download
                previews.update(files)
            if tuning:
                return self.send_data({**payload, **tuning})
            if action == "recheck":
                view = next(r for r in payload["revisions"] if r["rev"] == rev)
                return self.send_data(
                    {
                        **payload,
                        **{
                            k: view[k]
                            for k in ("plan_check", "plan_checks", "change_plan", "status")
                        },
                    }
                )
            return self.send_data(payload)

        def wish(self, body, entry=None):
            nonlocal last_reasoning
            include_enclosure = body.get("include_enclosure", True)
            if not isinstance(include_enclosure, bool):
                raise TypeError("include_enclosure must be boolean")
            settings = settings_manager.load()
            prior = entry["payload"] if entry else {}
            mode = body.get("chat_mode", "revise") if entry else "wish"
            if entry and mode not in ("ask", "revise"):
                raise ValueError("Unknown chat mode")
            default_source = entry["summary"]["provider"] if entry else "mock"
            if default_source not in ("mock", "active", "single", "role_routing"):
                default_source = (
                    settings.execution_mode
                    if (
                        settings.default_model
                        or settings.role_models.architect
                        or manager.get_active()
                    )
                    else "mock"
                )
            source = body.get("model_mode", body.get("provider", default_source))
            previous_model = prior.get("provider_info", {})
            if (
                source == default_source == "single"
                and not body.get("model_mode")
                and not body.get("profile")
                and not body.get("model")
                and previous_model.get("profile")
            ):
                body = {
                    **body,
                    "profile": previous_model["profile"],
                    "model": previous_model["model"],
                }
            style = body.get("style_preset", prior.get("style_preset") or "modular_netlabel")
            if style not in available_profiles():
                if not entry or "style_preset" in body:
                    raise ValueError("Unknown schematic template")
                style = "modular_netlabel"
            workflow = workflow_for(body, source, settings)
            cfg = workflow.primary_client.config
            message = body.get("message" if entry else "wish_text")
            if mode == "revise" and message is None and isinstance(body.get("change_plan"), dict):
                message = body["change_plan"].get("instruction")
            if not isinstance(message, str) or not message.strip():
                raise ValueError("Empty message")
            message = cfg.redact(message.strip())
            folder = (
                entry["folder"]
                if entry
                else output_directory(
                    body.get("output_root") or settings.output_root, root, require_writable=True
                )
                / uuid4().hex
            )
            job = body.get("progress_id", uuid4().hex if entry else folder.name)
            if not isinstance(job, str) or not job:
                raise ValueError("Invalid progress_id")
            messages = prior.get("messages", [])
            revisions = prior.get("revisions", [])
            rev = prior.get("revision", 1)
            review = ReviewSession(folder, prior if entry else None)
            if type(body.get("require_acceptance", False)) is not bool:
                raise TypeError
            explicit = (
                review.requires_review()
                or body.get("require_acceptance", False)
                or any(
                    k in body
                    for k in ("change_plan", "base_rev", "base_hash", "other_parts_policy")
                )
            )
            plan = None
            accepted = review.index.accepted_revision
            base = (
                review.get(accepted)
                if accepted
                else next((r for r in reversed(revisions) if r["ok"]), {})
            )
            if mode == "revise":
                if explicit:
                    include_enclosure = body.get(
                        "include_enclosure", base.get("include_enclosure") is not False
                    )
                if accepted or explicit:
                    plan = review.preview(
                        {**body, "instruction": message, "include_enclosure": include_enclosure},
                        execute=True,
                        legacy=not explicit,
                    )
            current = load_design(base, preserve_source=mode == "revise")
            started = time.time()
            files, download = {}, None
            with track_progress(progress, lock, job, workflow, ask=mode == "ask") as (
                on_trace,
                on_event,
                state,
            ):
                if mode == "ask":
                    answer, turn = ask_design(
                        workflow.primary_client, current, base, messages, message, on_event
                    )
                    rev = base.get("rev", rev)
                    data = prior.copy()
                    details = entry["summary"].copy()
                else:
                    run_dir = folder
                    if entry:
                        rev = next_revision(folder, rev)
                        run_dir = folder / f"rev_{rev}"
                    revision = RevisionContext(
                        run_id=folder.name,
                        rev=rev,
                        parent_rev=base.get("rev") or (prior.get("revision") if entry else None),
                        generation_mode=mode,
                    )
                    brief = DesignBrief(
                        wish_text=message,
                        change_plan=plan,
                        include_enclosure=include_enclosure,
                        style_preset=style,
                        max_repair_rounds=settings.max_repair_rounds,
                    )
                    if current is not None:
                        result = workflow.run_revision(
                            current,
                            message,
                            brief,
                            run_dir,
                            history=messages,
                            revision=revision,
                            on_trace=on_trace,
                            on_event=on_event,
                        )
                    else:
                        if entry:
                            brief.wish_text = "\n".join(
                                [f"{m['role']}: {m['content']}" for m in messages] + [message]
                            )
                        result = workflow.run_wish(
                            brief, run_dir, on_trace=on_trace, on_event=on_event, revision=revision
                        )
                    data, files, download = collect_delivery(result, folder, settings)
                    review.publish(rev, result, plan, legacy=not explicit)
                    title = result.design.project_name if result.design else message[:28]
                    count = len(result.design.components) if result.design else 0
                    details = (
                        entry["summary"].copy()
                        if entry
                        else {
                            "id": folder.name,
                            "title": title,
                            "wish_text": message,
                            "created_at": started,
                            "pinned": False,
                            "note": "",
                            "tags": [],
                        }
                    )
                    details.update(
                        style_preset=style,
                        model=result.provider_info["model"],
                        vendor=result.provider_info["vendor"],
                        provider=source,
                        ok=result.ok,
                        score=data["metrics"].get("overall_score"),
                        components=count,
                    )
                    answer = delivery_summary(data, title, count, rev)
                    turn = data
                info = (
                    workflow.primary_client.reasoning_info()
                    if mode == "ask"
                    else result.provider_info
                )
                last_reasoning = turn["reasoning"] = {
                    "model": info.get("model", cfg.redact(cfg.model)),
                    "vendor": info.get("vendor", cfg.redact(cfg.vendor)),
                    **{
                        key: value
                        for key, value in info.items()
                        if key.startswith("reasoning_") or key == "http_400_adaptations"
                    },
                }
                data["reasoning"] = turn["reasoning"]
                turn["live_summary"] = live_summary(state, turn["ok"])
                turn["elapsed_ms"] = turn["live_summary"]["elapsed_ms"]
            if mode != "ask":
                revisions = [*revisions, revision_view(data, rev)]
                details.update(latest_revision=rev, elapsed_ms=data["elapsed_ms"])
            ended = time.time()
            messages = [
                *messages,
                *turn_messages(mode, message, answer, rev, started, ended, turn, len(messages)),
            ]
            details.update(updated_at=ended, turn_count=len(messages) // 2)
            data.update(
                details,
                revision=details["latest_revision"],
                revisions=revisions,
                messages=messages,
                assistant_summary=answer,
            )
            data = review.attach(data)
            write_json(folder / "chat_history.json", {"messages": messages})
            write_json(folder / "ui_summary.json", {**details, "metrics": data["metrics"]})
            with lock:
                if entry is None:
                    entry = runs[folder.name] = {"folder": folder, "lock": Lock()}
                entry.update(summary=details, payload=data)
                previews.update(files)
                if download:
                    projects[folder.name, rev] = download
            return self.send_data(data)

    return _LocalHTTPServer((host, port), Handler)
