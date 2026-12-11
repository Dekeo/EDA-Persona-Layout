"""Synchronous, SDK-free model providers. Credentials only travel in request headers."""

import json
import os
import re
import time
from collections.abc import Callable
from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import ConfigDict, Field, PrivateAttr, field_validator

from ..core.models import Model


class LLMError(ValueError):
    """Safe to surface in a workflow trace."""


class LLMResponseFormatError(LLMError):
    pass


class LLMTransientError(LLMError):
    """A transport or upstream availability failure after request retries."""


def _http_error(status: int) -> LLMError:
    error = LLMTransientError if status == 429 or status >= 500 else LLMError
    return error(f"Provider returned HTTP {status}")


def mask_secret(secret: str | None) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "****"
    return ("sk-" if secret.startswith("sk-") else "") + "****" + secret[-4:]


class ProviderPingResult(Model):
    ok: bool
    vendor: str
    model: str
    latency_ms: float
    status_code: int | None = None
    message: str


class ProviderConfig(Model):
    _redaction_secrets: frozenset[str] = PrivateAttr(default_factory=frozenset)

    def with_redactions(self, secrets: frozenset[str]):
        config = self.model_copy(deep=True)
        config._redaction_secrets = secrets
        return config

    model_config = ConfigDict(hide_input_in_errors=True)
    name: str | None = None
    note: str = ""
    homepage: str = ""
    full_url: bool = False
    auth_header: str | None = None
    auth_prefix: str | None = None
    api_key: str | None = Field(default=None, repr=False)
    extra_headers: dict[str, str] = Field(default_factory=dict, repr=False)
    enabled_for_eval: bool = True
    vendor: str = Field(min_length=1)
    model: str = Field(min_length=1)
    models: list[str] = Field(default_factory=list)
    api_style: Literal[
        "openai_compatible", "openai_responses", "anthropic", "google_gemini", "ollama", "mock"
    ]
    base_url: str | None = None
    api_key_env: str | None = None
    timeout_sec: float = Field(default=60, gt=0)
    temperature: float = Field(default=0.2, ge=0)
    max_tokens: int = Field(default=8192, gt=0)

    @field_validator("models")
    @classmethod
    def normalize_models(cls, values: list[str]) -> list[str]:
        names = [name.strip() for name in values]
        if not all(names):
            raise ValueError("Model IDs must be nonempty")
        return list(dict.fromkeys(names))

    def effective_key(self) -> str:
        return self.api_key or (os.getenv(self.api_key_env, "") if self.api_key_env else "")

    def evaluation_models(self) -> list["ProviderConfig"]:
        entries = []
        for model in dict.fromkeys([self.model, *self.models]):
            vendor = (
                self.vendor
                if self.api_style == "mock"
                else infer_vendor_from_model(model, self.vendor)
            )
            entries.append(self.model_copy(update={"model": model, "vendor": vendor}))
        return entries

    def secrets(self) -> set[str]:
        env = os.getenv(self.api_key_env, "") if self.api_key_env else ""
        credentials = {
            value
            for header, value in self.extra_headers.items()
            if re.search("auth|key|token|secret|cookie", header, re.IGNORECASE)
        }
        return {s for s in (self.api_key, env, *credentials) if s}

    def __repr_args__(self):
        for name, value in super().__repr_args__():
            if name == "models":
                value = [self.redact(model) for model in value]
            yield name, self.redact(value) if isinstance(value, str) else value

    def redact(self, value: str) -> str:
        for secret in sorted(self.secrets() | self._redaction_secrets, key=len, reverse=True):
            # Providers can echo an escaped credential inside a JSON-valued response.
            escaped = json.dumps(secret, ensure_ascii=False)[1:-1]
            value = value.replace(escaped, "[REDACTED]").replace(secret, "[REDACTED]")
        return value


class LLMMessage(Model):
    role: Literal["system", "user", "assistant"]
    content: str


def infer_vendor_from_model(model_name: str, fallback_vendor: str = "custom") -> str:
    name = model_name.rsplit("/", 1)[-1].lower()
    for prefixes, vendor in (
        (("gpt", "o1", "o3", "o4"), "openai"),
        (("claude",), "anthropic"),
        (("gemini",), "google"),
        (("kimi", "moonshot"), "kimi"),
        (("grok",), "xai"),
    ):
        if name.startswith(prefixes):
            return vendor
    return next(
        (v for v in ("deepseek", "qwen", "glm", "minimax", "doubao") if name.startswith(v)),
        fallback_vendor,
    )


class LLMResponse(Model):
    vendor: str
    model: str
    content: str
    parsed_json: dict[str, Any] | None = None
    latency_ms: float = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


BUILTIN_PROVIDERS: dict[str, ProviderConfig] = {
    vendor: ProviderConfig(
        vendor=vendor, model=model, api_style=style, base_url=url, api_key_env=env
    )
    for vendor, model, style, url, env in (
        (
            "openai",
            "gpt-4.1-mini",
            "openai_compatible",
            "https://api.openai.com/v1",
            "OPENAI_API_KEY",
        ),
        (
            "google",
            "gemini-3.7-flash",
            "google_gemini",
            "https://generativelanguage.googleapis.com",
            "GEMINI_API_KEY",
        ),
        (
            "anthropic",
            "claude-haiku-4-5",
            "anthropic",
            "https://api.anthropic.com",
            "ANTHROPIC_API_KEY",
        ),
        (
            "deepseek",
            "deepseek-flash",
            "openai_compatible",
            "https://api.deepseek.com",
            "DEEPSEEK_API_KEY",
        ),
        (
            "qwen",
            "qwen-plus",
            "openai_compatible",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "DASHSCOPE_API_KEY",
        ),
        (
            "glm",
            "glm-4.7",
            "openai_compatible",
            "https://open.bigmodel.cn/api/paas/v4",
            "ZHIPUAI_API_KEY",
        ),
        (
            "kimi",
            "moonshot-v1-32k",
            "openai_compatible",
            "https://api.moonshot.cn/v1",
            "MOONSHOT_API_KEY",
        ),
        (
            "minimax",
            "MiniMax-M2.7",
            "openai_compatible",
            "https://api.minimaxi.com/v1",
            "MINIMAX_API_KEY",
        ),
        (
            "doubao",
            "doubao-seed-2-1-pro-260915",
            "openai_compatible",
            "https://ark.cn-beijing.volces.com/api/v3",
            "ARK_API_KEY",
        ),
        ("ollama", "qwen3:8b", "ollama", "http://localhost:11434", None),
        ("mock", "deterministic", "mock", None, None),
    )
}


def resolve_provider(
    vendor: str,
    model: str | None = None,
    base_url: str | None = None,
    api_key_env: str | None = None,
) -> ProviderConfig:
    if vendor.lower() == "active":
        from .store import ProviderStoreManager

        config = ProviderStoreManager().get_active()
        if config is None:
            raise LLMError("No active provider profile")
    else:
        config = BUILTIN_PROVIDERS.get(vendor.lower())
    if not config:
        raise LLMError(f"Unknown provider: {vendor}")
    overrides = {"model": model, "base_url": base_url, "api_key_env": api_key_env}
    return config.model_copy(update={k: v for k, v in overrides.items() if v is not None})


def extract_json_object(text: str) -> dict[str, Any]:
    def invalid_constant(value):
        raise ValueError(f"Non-JSON number {value}")

    # raw_decode respects quoted braces and stops before trailing prose.
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.IGNORECASE | re.DOTALL)
    candidate = fenced[1].strip() if fenced else text
    start = candidate.find("{")
    prefix = candidate[:start]
    # A leading array is a different contract even when it contains an object.
    array = prefix.rfind("[")
    inside_array = array > prefix.rfind("]")
    if start >= 0 and not inside_array:
        try:
            value, end = json.JSONDecoder(parse_constant=invalid_constant).raw_decode(
                candidate, start
            )
            if isinstance(value, dict) and (not fenced or not candidate[end:].strip()):
                return value
        except ValueError:
            pass
    raise LLMResponseFormatError("Expected one valid JSON object in the model response")


def _transport_message(exc):
    if isinstance(exc, httpx.TimeoutException):
        return "Request timed out"
    cause = exc
    details = []
    while cause is not None:
        details.append(str(cause).lower())
        cause = cause.__cause__
    diagnostic = " ".join(details)
    for markers, message in (
        (("ssl", "tls", "certificate"), "SSL/TLS handshake failed"),
        (("refused", "10061", "errno 111"), "Connection refused"),
        (
            ("dns", "getaddrinfo", "name resolution", "name or service", "unreachable", "nodename"),
            "DNS/Host unreachable",
        ),
    ):
        if any(marker in diagnostic for marker in markers):
            return message
    return "Provider transport failed"


class UnifiedLLMClient:
    def __init__(
        self,
        config: ProviderConfig,
        transport: httpx.BaseTransport | None = None,
        handler: Callable[[list[LLMMessage]], str] | None = None,
    ):
        self.config = config
        self.transport = transport
        self.handler = handler
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.request_count = 0
        self.reported_models: set[str] = set()

    def _request(self, messages, max_tokens):
        cfg = self.config
        options = {"temperature": cfg.temperature, "max_tokens": max_tokens}
        all_messages = [m.model_dump() for m in messages]
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        turns = [m for m in all_messages if m["role"] != "system"]

        if cfg.api_style == "openai_responses":
            return "/responses", {
                "model": cfg.model,
                "input": turns,
                "instructions": system,
                "max_output_tokens": max_tokens,
            }
        if cfg.api_style == "anthropic":
            return (
                "/messages",
                {"model": cfg.model, "messages": turns, "system": system, **options},
            )
        if cfg.api_style == "google_gemini":
            payload = {
                "contents": [
                    {
                        "role": "model" if m["role"] == "assistant" else "user",
                        "parts": [{"text": m["content"]}],
                    }
                    for m in turns
                ],
                "generationConfig": {
                    "temperature": cfg.temperature,
                    "maxOutputTokens": max_tokens,
                },
            }
            if system:
                payload["systemInstruction"] = {"parts": [{"text": system}]}
            return (
                f"/v1beta/models/{quote(cfg.model, safe='')}:generateContent",
                payload,
            )
        if cfg.api_style == "ollama":
            return (
                "/api/chat",
                {
                    "model": cfg.model,
                    "messages": all_messages,
                    "stream": False,
                    "options": {"temperature": cfg.temperature, "num_predict": max_tokens},
                },
            )
        return (
            "/chat/completions",
            {"model": cfg.model, "messages": all_messages, **options},
        )

    def _parse(self, data, expect_json=False):
        usage = data.get("usage") or {}
        if self.config.api_style == "openai_responses":
            content = data.get("output_text") or "".join(
                part["text"]
                for item in data["output"]
                for part in item.get("content", [])
                if "text" in part
            )
            return content, usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        if self.config.api_style == "anthropic":
            content = "".join(p["text"] for p in data["content"] if p.get("type") == "text")
            return content, usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        if self.config.api_style == "google_gemini":
            parts = data["candidates"][0]["content"]["parts"]
            usage = data.get("usageMetadata", {})
            return (
                "".join(p.get("text", "") for p in parts if not p.get("thought")),
                usage.get("promptTokenCount", 0),
                usage.get("candidatesTokenCount", 0),
            )
        if self.config.api_style == "ollama":
            return (
                data["message"]["content"],
                data.get("prompt_eval_count", 0),
                data.get("eval_count", 0),
            )
        message = data["choices"][0]["message"]
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                block["text"]
                for block in content
                if isinstance(block, dict) and isinstance(block.get("text"), str)
            )
        if content is None or isinstance(content, str) and not content.strip():
            if expect_json:
                for field in ("reasoning_content", "reasoning"):
                    reasoning = message.get(field)
                    if isinstance(reasoning, str):
                        try:
                            content = json.dumps(extract_json_object(reasoning), ensure_ascii=False)
                            break
                        except LLMResponseFormatError:
                            pass
            if not content or not content.strip():
                raise LLMResponseFormatError(
                    "Model returned empty content (reasoning may have consumed output tokens; try higher max_tokens or a non-reasoning model)"
                )
        return (
            content,
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )

    def _endpoint(self, path, listing=False):
        cfg = self.config
        url = httpx.URL(cfg.base_url)
        if cfg.full_url and not listing:
            return url
        base, separator, query = url.raw_path.partition(b"?")
        base = base.rstrip(b"/")
        if listing and cfg.full_url:
            # Model discovery is a sibling of the configured generation endpoint.
            base = re.sub(
                rb"/(?:chat/completions|responses|messages|api/chat|v1beta/models/[^/]+:generateContent)$",
                b"",
                base,
            )
        if cfg.api_style in {"openai_compatible", "openai_responses", "anthropic"} and not base:
            base = b"/v1"
        elif (
            cfg.api_style == "anthropic"
            and not cfg.full_url
            and not re.search(rb"/v\d+(?:/|$)", base)
        ):
            # Preserve the native /v1/messages route behind unversioned proxy prefixes.
            base += b"/v1"
        parts = path.encode("ascii").split(b"/")[1:]
        # For example, /v1beta/models may already be present on a relay root.
        for length in range(len(parts), 0, -1):
            if base.endswith(b"/" + b"/".join(parts[:length])):
                parts = parts[length:]
                break
        if parts:
            base += b"/" + b"/".join(parts)
        return url.copy_with(raw_path=base + separator + query)

    def _send(self, messages, max_tokens, attempts, *, timeout_sec=None):
        path, payload = self._request(messages, max_tokens)
        return self._http(path, payload, attempts, timeout_sec=timeout_sec)

    def _send_stream(
        self, messages, max_tokens, attempts, on_event, *, expect_json, timeout_sec=None
    ):
        path, payload = self._request(messages, max_tokens)
        payload = {**payload, "stream": True}
        url, headers, timeout = self._prepare_http(path, listing=False, timeout_sec=timeout_sec)
        try:
            with httpx.Client(timeout=timeout, transport=self.transport) as client:
                for attempt in range(attempts):
                    self.request_count += 1
                    try:
                        with client.stream("POST", url, headers=headers, json=payload) as response:
                            if not response.is_success:
                                if attempt + 1 < attempts and (
                                    response.status_code == 429 or response.status_code >= 500
                                ):
                                    time.sleep(0.25 * 2**attempt)
                                    continue
                                raise _http_error(response.status_code)
                            ctype = response.headers.get("content-type", "").lower()
                            if "text/event-stream" not in ctype:
                                response.read()
                                return self._content(response, expect_json)
                            return self._consume_openai_stream(response, on_event, expect_json)
                    except httpx.DecodingError:
                        raise LLMResponseFormatError("Invalid HTTP response encoding") from None
                    except httpx.TransportError as exc:
                        if attempt + 1 == attempts:
                            raise LLMTransientError(_transport_message(exc)) from None
                    time.sleep(0.25 * 2**attempt)
        except (httpx.InvalidURL, UnicodeError):
            raise LLMError("Invalid provider URL or HTTP header") from None

    def _consume_openai_stream(self, response, on_event, expect_json):
        cfg = self.config
        thinking_parts: list[str] = []
        content_parts: list[str] = []
        thinking_chars = 0
        output_chars = 0
        last_emit = 0.0
        last_channel = "idle"
        usage: dict[str, Any] = {}
        reported: str | None = None

        def push(channel: str, force: bool = False):
            nonlocal last_emit, last_channel
            now = time.perf_counter()
            if not force and channel == last_channel and now - last_emit < 0.18:
                return
            last_emit = now
            last_channel = channel
            thinking_text = "".join(thinking_parts)
            content_text = "".join(content_parts)
            on_event(
                {
                    "type": "llm_delta",
                    "channel": channel,
                    "thinking_chars": thinking_chars,
                    "output_chars": output_chars,
                    "thinking_preview": cfg.redact(thinking_text)[-1200:],
                    "output_preview": cfg.redact(content_text)[-800:],
                }
            )

        for raw_line in response.iter_lines():
            line = raw_line.strip()
            if not line or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                chunk = json.loads(payload)
            except ValueError:
                continue
            if isinstance(chunk.get("model"), str):
                reported = chunk["model"]
            if isinstance(chunk.get("usage"), dict):
                usage = chunk["usage"]
            choices = chunk.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                continue
            delta = choices[0].get("delta") or {}
            if not isinstance(delta, dict):
                continue
            reasoning_piece = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning_piece, str) and reasoning_piece:
                thinking_parts.append(reasoning_piece)
                thinking_chars += len(reasoning_piece)
                push("thinking")
            content_piece = delta.get("content")
            if isinstance(content_piece, list):
                content_piece = "".join(
                    b["text"]
                    for b in content_piece
                    if isinstance(b, dict) and isinstance(b.get("text"), str)
                )
            if isinstance(content_piece, str) and content_piece:
                content_parts.append(content_piece)
                output_chars += len(content_piece)
                push("content")

        if thinking_chars or output_chars:
            push("content" if output_chars else "thinking", force=True)

        synthetic = {
            "choices": [
                {
                    "message": {
                        "content": "".join(content_parts),
                        "reasoning_content": "".join(thinking_parts),
                    }
                }
            ],
            "usage": usage,
            "model": reported,
        }
        content, prompt, completion = self._parse(synthetic, expect_json)
        if not isinstance(content, str) or not content.strip():
            raise LLMResponseFormatError("Invalid provider response envelope")
        return (
            cfg.redact(content),
            int(prompt),
            int(completion),
            reported,
        )

    def list_models(self) -> list[str]:
        style = self.config.api_style
        if style == "mock":
            return ["deterministic"]
        path = {"google_gemini": "/v1beta/models", "ollama": "/api/tags"}.get(style, "/models")
        collection, field = (
            ("models", "name") if style in {"ollama", "google_gemini"} else ("data", "id")
        )
        names = set()
        seen_cursors = set()
        params = {}
        while True:
            response = self._http(path, None, 1, params)
            if not response.is_success:
                raise LLMError(f"Model discovery returned HTTP {response.status_code}")
            data, ids = self._model_page(response, collection, field)
            names.update(ids)
            if style == "google_gemini" and data.get("nextPageToken"):
                param, cursor = "pageToken", data["nextPageToken"]
            elif style == "anthropic" and data.get("has_more"):
                param, cursor = "after_id", data.get("last_id")
            else:
                return sorted(names)
            if (
                not isinstance(cursor, str)
                or not cursor
                or cursor in seen_cursors
                or self.config.redact(cursor) != cursor
            ):
                raise LLMResponseFormatError("Invalid model list cursor")
            seen_cursors.add(cursor)
            params = {param: cursor}

    def _model_page(self, response, collection, field):
        try:
            data = response.json()
            items = data[collection]
            if not isinstance(items, list):
                raise TypeError
            names = set()
            for item in items:
                name = item[field].strip()
                if self.config.api_style == "google_gemini":
                    name = name.removeprefix("models/")
                if name and self.config.redact(name) == name:
                    names.add(name)
            return data, names
        except (TypeError, KeyError, ValueError, AttributeError):
            raise LLMResponseFormatError("Invalid model list envelope") from None

    def _prepare_http(self, path, listing=False, params=None, timeout_sec=None):
        cfg = self.config
        key = cfg.effective_key()
        if cfg.api_key_env and not key:
            raise LLMError(f"Set {cfg.api_key_env} for {cfg.vendor}")
        if not cfg.base_url:
            raise LLMError("Provider requires a base URL")
        default_header = {"anthropic": "x-api-key", "google_gemini": "x-goog-api-key"}
        header = cfg.auth_header or default_header.get(cfg.api_style, "Authorization")
        prefix = cfg.auth_prefix
        if prefix is None:
            prefix = "Bearer " if header.lower() == "authorization" else ""
        try:
            headers = httpx.Headers(cfg.extra_headers)
            if cfg.api_style == "anthropic":
                headers.setdefault("anthropic-version", "2023-06-01")
            if key:
                headers[header] = prefix + key
            url = self._endpoint(path, listing=listing)
            if params:
                url = url.copy_merge_params(params)
            if (cfg.name or cfg.full_url or cfg.api_key) and key and key in str(url):
                raise LLMError("Supply the API key in an authentication header")
            return url, headers, timeout_sec or cfg.timeout_sec
        except (httpx.InvalidURL, UnicodeError):
            raise LLMError("Invalid provider URL or HTTP header") from None

    def _http(self, path, payload, attempts, params=None, *, timeout_sec=None):
        url, headers, timeout = self._prepare_http(
            path, listing=payload is None, params=params, timeout_sec=timeout_sec
        )
        try:
            with httpx.Client(timeout=timeout, transport=self.transport) as client:
                for attempt in range(attempts):
                    self.request_count += 1
                    try:
                        if payload is None:
                            response = client.get(url, headers=headers)
                        else:
                            response = client.post(url, headers=headers, json=payload)
                    except httpx.DecodingError:
                        raise LLMResponseFormatError("Invalid HTTP response encoding") from None
                    except httpx.TransportError as exc:
                        if attempt + 1 == attempts:
                            raise LLMTransientError(_transport_message(exc)) from None
                    else:
                        if (
                            response.is_success
                            or attempt + 1 == attempts
                            or not (response.status_code == 429 or response.status_code >= 500)
                        ):
                            return response
                    time.sleep(0.25 * 2**attempt)
        except (httpx.InvalidURL, UnicodeError):
            raise LLMError("Invalid provider URL or HTTP header") from None

    def _content(self, response, expect_json=False):
        try:
            data = response.json()
            content, prompt, completion = self._parse(data, expect_json)
            if not isinstance(content, str) or not content.strip():
                raise ValueError
            return (
                self.config.redact(content),
                int(prompt),
                int(completion),
                data.get("modelVersion") or data.get("model"),
            )
        except LLMResponseFormatError:
            raise
        except (ValueError, KeyError, IndexError, AttributeError, TypeError):
            raise LLMResponseFormatError("Invalid provider response envelope") from None

    def ping(self) -> ProviderPingResult:
        start = time.perf_counter()
        cfg = self.config
        status = None
        ok, message = True, "OK"
        try:
            if cfg.api_style != "mock":
                response = self._send([LLMMessage(role="user", content="Reply OK")], 8, 1)
                status = response.status_code
                if not response.is_success:
                    raise LLMError(f"HTTP {status}")
                try:
                    self._content(response)
                except LLMResponseFormatError as exc:
                    if "reasoning" in str(exc).lower():
                        message = "OK（推理模型已连通）"
                    else:
                        raise
        except LLMError as exc:
            ok, message = False, str(exc)
        return ProviderPingResult(
            ok=ok,
            vendor=cfg.redact(cfg.vendor),
            model=cfg.redact(cfg.model),
            latency_ms=(time.perf_counter() - start) * 1000,
            status_code=status,
            message=cfg.redact(message),
        )

    def chat(
        self,
        messages: list[LLMMessage],
        expect_json: bool = False,
        *,
        max_tokens: int | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> LLMResponse:
        cfg = self.config
        start = time.perf_counter()
        prompt = completion = 0
        effective_max_tokens = max_tokens or cfg.max_tokens
        effective_timeout = max(cfg.timeout_sec, 120.0) if effective_max_tokens >= 8192 else None
        if cfg.api_style == "mock":
            content = (
                self.handler(messages)
                if self.handler
                else '{"review": "Offline deterministic review"}'
            )
        else:
            if cfg.api_style == "openai_compatible" and expect_json:
                hint = "Return only the requested JSON object. Omit reasoning and commentary."
                messages = list(messages)
                if messages and messages[0].role == "system":
                    messages[0] = messages[0].model_copy(
                        update={"content": messages[0].content + "\n" + hint}
                    )
                else:
                    messages.insert(0, LLMMessage(role="system", content=hint))
            if cfg.api_style == "openai_compatible" and on_event is not None:
                content, prompt, completion, reported = self._send_stream(
                    messages,
                    effective_max_tokens,
                    3,
                    on_event,
                    expect_json=expect_json,
                    timeout_sec=effective_timeout,
                )
            else:
                response = self._send(
                    messages,
                    effective_max_tokens,
                    3,
                    timeout_sec=effective_timeout,
                )
                if not response.is_success:
                    raise _http_error(response.status_code)
                content, prompt, completion, reported = self._content(response, expect_json)
            if isinstance(reported, str):
                self.reported_models.add(cfg.redact(reported))
        self.total_prompt_tokens += prompt
        self.total_completion_tokens += completion
        return LLMResponse(
            vendor=cfg.vendor,
            model=cfg.model,
            content=content,
            parsed_json=extract_json_object(content) if expect_json else None,
            prompt_tokens=prompt,
            completion_tokens=completion,
            latency_ms=(time.perf_counter() - start) * 1000,
        )
