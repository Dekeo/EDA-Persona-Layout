"""Same-origin loopback HTTP interface to the provider store and design workflow."""

import io
import json
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, quote, unquote, urlsplit
from uuid import uuid4

from pydantic import ValidationError

from ..agents.orchestrator import HardwareWorkflowOrchestrator
from ..agents.schemas import DesignBrief
from ..eda.cli_bridge import LcedaCliBridge
from ..eval.cases import discover_cases
from ..eval.model_matrix import ModelMatrixEvaluator
from ..llm.provider import BUILTIN_PROVIDERS, LLMError, ProviderConfig, UnifiedLLMClient
from ..llm.store import ProviderStoreManager
from ..persona.profile import get_builtin_profile, list_builtin_profiles

STATIC = Path(__file__).with_name("static")
MEDIA = {".svg": "image/svg+xml", ".json": "application/json", ".scad": "text/plain"}
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def create_server(
    host="127.0.0.1",
    port=8765,
    *,
    output_root=Path("outputs/ui"),
    cases_dir=Path("cases"),
    manager=None,
    client_factory=UnifiedLLMClient,
):
    if host not in {"localhost", "127.0.0.1"}:
        raise ValueError("Use a loopback host (127.0.0.1 or localhost)")
    manager = manager or ProviderStoreManager()
    root = Path(output_root).resolve()
    previews = set()
    projects = {}
    progress = {}
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Paths may contain private profile names or query parameters.
            pass

        def send_data(self, data, media="application/json", status=200, filename=None):
            if media == "application/json" and not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", media if filename else media + "; charset=utf-8")
            if filename:
                self.send_header(
                    "Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename)
                )
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            )
            self.end_headers()
            self.wfile.write(data)

        def dispatch(self):
            authority = self.headers.get("Host", "")
            allowed = {f"{h}:{self.server.server_port}" for h in ("localhost", "127.0.0.1")}
            if self.server.server_port == 80:
                allowed.update(("localhost", "127.0.0.1"))
            if (
                authority not in allowed
                or self.headers.get("Origin", f"http://{authority}") != f"http://{authority}"
            ):
                return self.send_data({"error": "仅允许本机同源请求"}, status=403)
            try:
                url = urlsplit(self.path)
                if self.command == "GET":
                    return self.get(url.path, parse_qs(url.query))
                body = {}
                if self.command == "POST":
                    size = int(self.headers.get("Content-Length", 0))
                    if not 0 <= size <= 256 * 1024:
                        return self.send_data({"error": "请求过大"}, status=413)
                    if size and self.headers.get_content_type() != "application/json":
                        return self.send_data({"error": "需要 JSON 请求"}, status=415)
                    body = json.loads(self.rfile.read(size) or b"{}")
                    if not isinstance(body, dict):
                        raise ValueError
                return self.mutate(url.path, body)
            except (ValidationError, ValueError, TypeError, KeyError):
                return self.send_data({"error": "请求无效，请检查配置、风格或案例选择"}, status=400)
            except OSError:
                return self.send_data({"error": "本机文件读写失败"}, status=500)

        do_GET = do_POST = do_DELETE = dispatch

        def get(self, path, query):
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
                return self.send_data(
                    {
                        "styles": list_builtin_profiles(),
                        "style_labels": {
                            name: get_builtin_profile(name).description
                            for name in list_builtin_profiles()
                        },
                        "cases": [
                            c.model_dump(include={"case_id", "title", "kind"}) for c in cases
                        ],
                    }
                )
            if path == "/api/progress":
                with lock:
                    traces = list(progress.get(query.get("id", [""])[0], []))
                return self.send_data({"traces": traces})
            if path == "/api/download-project":
                with lock:
                    published = projects.get(query.get("id", [""])[0])
                if not published:
                    return self.send_data({"error": "未知工程"}, status=404)
                project, files = published
                buffer = io.BytesIO()
                with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                    for file, relative in files:
                        if file.resolve() != file or not file.is_file():
                            return self.send_data({"error": "工程文件已变更"}, status=403)
                        archive.write(file, Path(project.name) / relative)
                return self.send_data(
                    buffer.getvalue(), "application/zip", filename=project.name + ".zip"
                )
            if path == "/api/artifact":
                # Only hand out exact files published by wishes in this server session.
                candidate = root / query.get("path", [""])[0]
                with lock:
                    allowed = candidate in previews
                if (
                    not allowed
                    or not candidate.resolve().is_relative_to(root)
                    or candidate.resolve() != candidate
                ):
                    return self.send_data({"error": "无权访问该文件"}, status=403)
                return self.send_data(candidate.read_bytes(), MEDIA[candidate.suffix])
            return self.send_data({"error": "未找到"}, status=404)

        def mutate(self, path, body):
            if self.command == "POST" and path == "/api/open-project":
                candidate = Path(body.get("project_dir", ""))
                with lock:
                    allowed = any(project == candidate for project, _ in projects.values())
                if not allowed:
                    return self.send_data({"error": "无权打开该工程"}, status=403)
                index = candidate / (candidate.name + ".eprj3")
                if index.resolve() != index or not index.is_file():
                    return self.send_data({"error": "工程索引已变更"}, status=403)
                bridge = LcedaCliBridge(dry_run=False)
                result = bridge.run_command(bridge.build_open_project_cmd(index))
                if not result.ok:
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
            if self.command == "POST" and path == "/api/wish":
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

        def wish(self, body):
            source = body.get("provider", "mock")
            if source not in {"active", "mock"}:
                raise ValueError
            cfg = manager.get_active() if source == "active" else BUILTIN_PROVIDERS["mock"]
            if cfg is None:
                raise ValueError
            style = body.get("style_preset", "modular_netlabel")
            if style not in list_builtin_profiles():
                raise ValueError
            wish_text = body.get("wish_text")
            if not isinstance(wish_text, str):
                raise TypeError
            brief = DesignBrief(wish_text=wish_text.strip(), style_preset=style)
            run_dir = root / uuid4().hex
            job = body.get("progress_id", run_dir.name)
            if not isinstance(job, str):
                raise TypeError
            with lock:
                if job in progress:
                    raise ValueError
                progress[job] = []

            def on_trace(step):
                with lock:
                    progress[job].append(step.model_dump())

            try:
                result = HardwareWorkflowOrchestrator(client_factory(cfg)).run_wish(
                    brief, run_dir, on_trace=on_trace
                )
            finally:
                with lock:
                    del progress[job]
            data = result.model_dump(
                mode="json",
                include={"ok", "exit_code", "traces", "critic_report", "artifacts", "output_dir"},
            )
            data["metrics"] = (
                result.placement_result.metrics.model_dump() if result.placement_result else {}
            )
            links = {}
            for name, filename in result.artifacts.items():
                file = Path(filename)
                if file.suffix in MEDIA and file.resolve().is_relative_to(run_dir):
                    with lock:
                        previews.add(file)
                    links[name] = "/api/artifact?path=" + quote(file.relative_to(root).as_posix())
            if result.ok and (filename := result.artifacts.get("eprj3")):
                index = Path(filename)
                project = index.parent
                if project.parent != run_dir or index.resolve() != index:
                    raise ValueError("Unexpected project location")
                files = [(f, f.relative_to(project)) for f in project.rglob("*") if f.is_file()]
                for name in ("enclosure_spec", "enclosure_shell"):
                    file = Path(result.artifacts[name])
                    if file.parent != run_dir:
                        raise ValueError("Unexpected enclosure location")
                    files.append((file, Path(file.name)))
                with lock:
                    projects[run_dir.name] = project, files
                data.update(project_dir=str(project), run_id=run_dir.name)
            data["previews"] = links
            return self.send_data(data)

    return ThreadingHTTPServer((host, port), Handler)
