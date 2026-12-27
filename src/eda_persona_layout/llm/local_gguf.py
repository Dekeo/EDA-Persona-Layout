"""Opt-in, process-owned GGUF inference. No service URL or provider credentials."""

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx

from ..boardfit.store import local_path
from .provider import LLMResponse


def _disk(path):
    return local_path(path)


def _weights(name, *, layer="model"):
    if name == "qwen3-vl:4b":
        models = _disk(os.environ.get("OLLAMA_MODELS", Path.home() / ".ollama" / "models"))
        manifest = _disk(models / "manifests/registry.ollama.ai/library/qwen3-vl/4b")
        data = json.loads(manifest.read_bytes())
        blob = next(
            (
                r["digest"]
                for r in data["layers"]
                if r["mediaType"] == "application/vnd.ollama.image." + layer
            ),
            "",
        )
        if not re.fullmatch("sha256:[0-9a-f]{64}", blob):
            raise ValueError(f"未找到本机 Qwen3-VL 权重 {layer}")
        weights = _disk(models / "blobs" / blob.replace(":", "-"))
    else:
        weights = _disk(name)
        blob = None
    with weights.open("rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError("需要 GGUF 文件")
        f.seek(0)
        checksum = hashlib.file_digest(f, "sha256").hexdigest()
    if blob and blob != "sha256:" + checksum:
        raise ValueError("本机模型摘要与清单不匹配")
    return weights, checksum


def _server_path():
    exe = os.getenv("BOARDFIT_LLAMA_SERVER") or shutil.which("llama-server")
    if not exe and (ollama := shutil.which("ollama")):
        exe = (
            Path(ollama).parent
            / "lib"
            / "ollama"
            / ("llama-server.exe" if os.name == "nt" else "llama-server")
        )
    if not exe:
        raise ValueError("未找到 llama-server，请设置 BOARDFIT_LLAMA_SERVER")
    return _disk(exe)


class LocalGGUF:
    def __init__(self, model, checksum, client, process, alias):
        self.config = SimpleNamespace(model=model)
        self.checksum = checksum
        self._client = client
        self._process = process
        self._alias = alias
        self.measurements = []

    def _verify(self):
        if self._process.poll() is not None:
            raise ValueError("本次启动的离线模型已退出")
        response = self._client.get("/v1/models", timeout=2)
        response.raise_for_status()
        if self._alias not in {m["id"] for m in response.json()["data"]}:
            raise ValueError("本机模型身份不符，拒绝发送设计要求")

    def chat_structured(self, messages, schema):
        return self.chat(messages, expect_json=True, schema=schema)

    def chat(self, messages, expect_json=True, *, schema=None):
        started = time.perf_counter()
        try:
            self._verify()
            # The local Qwen-VL template otherwise consumes the output budget
            # before producing the JSON object. Constrain the first token too.
            prompt = (
                "".join(
                    f"<|im_start|>{m.role}\n{m.content.replace('<|', '＜|')}<|im_end|>\n"
                    for m in messages
                )
                + "<|im_start|>assistant\n"
            )
            res = self._client.post(
                "/completion",
                json={
                    "prompt": prompt,
                    "temperature": 0,
                    "seed": 42,
                    "n_predict": 768,
                    "json_schema": schema if schema is not None else {"type": "object"},
                    "stream": False,
                },
            )
            res.raise_for_status()
            data = res.json()
            text = data["content"]
            elapsed = round(time.perf_counter() - started, 3)
            self.measurements.append(
                {
                    "model": self.config.model,
                    "sha256": self.checksum,
                    "seconds": elapsed,
                    "tokens": data.get("tokens_predicted"),
                    "mode": "llama-server --offline",
                }
            )
            return LLMResponse(
                vendor="llama.cpp",
                model=self.config.model,
                content=text,
                parsed_json=json.loads(text) if expect_json else None,
                latency_ms=elapsed * 1000,
            )
        except (httpx.HTTPError, KeyError, IndexError, json.JSONDecodeError) as exc:
            raise ValueError("离线模型未返回可审核的 JSON，未变更工程") from exc


@contextmanager
def offline_model(name=None, *, vision=False, context_size=None, threads=4):
    """Start a private authenticated process, with no inherited network configuration."""
    if vision and name != "qwen3-vl:4b":
        raise ValueError("读图需要本机 qwen3-vl:4b 和同清单视觉投影")
    if context_size is None:
        context_size = 8192 if vision else 4096
    if type(context_size) is not int or not 4096 <= context_size <= 32768:
        raise ValueError("本机上下文窗口须在 4096 到 32768 之间")
    if type(threads) is not int or not 1 <= threads <= 32:
        raise ValueError("本机推理线程数须在 1 到 32 之间")
    if not name or name == "mock":
        yield None
        return
    exe = _server_path()
    weights, checksum = _weights(name)
    projector_sha = None
    modality = ["--no-mmproj"]
    if vision:
        projector, projector_sha = _weights(name, layer="projector")
        modality = [
            "--mmproj",
            str(projector),
            "--no-mmproj-offload",
            "--image-max-tokens",
            "2048",
            "--chat-template",
            "chatml",
            "--reasoning-budget",
            "0",
        ]
    with TemporaryDirectory(prefix="boardfit-gguf-") as tmp:
        env = {
            k: os.environ[k]
            for k in ("SystemRoot", "WINDIR", "SYSTEMROOT", "SystemDrive")
            if k in os.environ
        }
        env.update(
            HOME=tmp,
            USERPROFILE=tmp,
            TMP=tmp,
            TEMP=tmp,
            LLAMA_ARG_OFFLINE="1",
            HF_HUB_OFFLINE="1",
            HF_HUB_DISABLE_TELEMETRY="1",
            PATH=str(exe.parent),
        )
        kwargs = {
            "cwd": tmp,
            "env": env,
            "stdin": subprocess.DEVNULL,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        }
        help_text = subprocess.run(
            [str(exe), "--help"], capture_output=True, timeout=10, check=False, **kwargs
        )
        options = help_text.stdout + help_text.stderr
        if b"--offline" not in options:
            raise ValueError("该 llama-server 不支持强制离线，未启动")
        if vision and (b"--mmproj FILE" not in options or b"--image-max-tokens" not in options):
            raise ValueError("当前离线程序缺少本地图片输入支持")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        alias = secrets.token_hex(16)
        token = secrets.token_urlsafe(32)
        key = Path(tmp) / "local.key"
        key.write_text(token + "\n", encoding="ascii")
        args = [
            str(exe),
            "--offline",
            "--model",
            str(weights),
            "--alias",
            alias,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--api-key-file",
            str(key),
            "--no-webui",
            "--no-ui-mcp-proxy",
            "--no-slots",
            *modality,
            "--no-warmup",
            "--parallel",
            "1",
            "--reasoning",
            "off",
            "--ctx-size",
            str(context_size),
            "--threads",
            str(threads),
            "--gpu-layers",
            "0",
            "--log-disable",
        ]
        with subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs
        ) as process:
            try:
                with httpx.Client(
                    base_url=f"http://127.0.0.1:{port}",
                    trust_env=False,
                    follow_redirects=False,
                    headers={"Authorization": "Bearer " + token},
                    timeout=150,
                ) as client:
                    model = LocalGGUF(
                        name if name == "qwen3-vl:4b" else weights.name,
                        checksum,
                        client,
                        process,
                        alias,
                    )
                    model.projector_sha = projector_sha
                    end = time.monotonic() + 90
                    while time.monotonic() < end:
                        if process.poll() is not None:
                            raise ValueError("离线模型加载失败，请检查 llama-server 版本和权重")
                        try:
                            if client.get("/health", timeout=1).status_code == 200:
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(0.2)
                    else:
                        raise ValueError("离线模型启动超时")
                    model._verify()
                    yield model
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
