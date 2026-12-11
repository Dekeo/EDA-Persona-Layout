"""Synchronous, SDK-free model providers. Credentials only travel in request headers."""

import json
import os
import re
import time
from collections.abc import Callable
from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import Field

from ..core.models import Model


class LLMError(ValueError):
    """Safe to surface in a workflow trace."""


class LLMResponseFormatError(LLMError):
    pass


class ProviderConfig(Model):
    vendor: str
    model: str
    api_style: Literal["openai_compatible", "anthropic", "google_gemini", "ollama", "mock"]
    base_url: str | None = None
    api_key_env: str | None = None
    timeout_sec: float = Field(default=60, gt=0)
    temperature: float = Field(default=0.2, ge=0)
    max_tokens: int = Field(default=4096, gt=0)


class LLMMessage(Model):
    role: Literal["system", "user", "assistant"]
    content: str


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

    def _request(self, messages, key):
        cfg = self.config
        options = {"temperature": cfg.temperature, "max_tokens": cfg.max_tokens}
        all_messages = [m.model_dump() for m in messages]
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        turns = [m for m in all_messages if m["role"] != "system"]
        bearer = {"Authorization": f"Bearer {key}"} if key else {}
        if cfg.api_style == "anthropic":
            headers = {"anthropic-version": "2023-06-01", "x-api-key": key}
            return (
                "/v1/messages",
                headers,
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
                    "maxOutputTokens": cfg.max_tokens,
                },
            }
            if system:
                payload["systemInstruction"] = {"parts": [{"text": system}]}
            return (
                f"/v1beta/models/{quote(cfg.model, safe='')}:generateContent",
                {"x-goog-api-key": key},
                payload,
            )
        if cfg.api_style == "ollama":
            return (
                "/api/chat",
                bearer,
                {
                    "model": cfg.model,
                    "messages": all_messages,
                    "stream": False,
                    "options": {"temperature": cfg.temperature, "num_predict": cfg.max_tokens},
                },
            )
        return (
            "/chat/completions",
            bearer,
            {"model": cfg.model, "messages": all_messages, **options},
        )

    def _parse(self, data):
        usage = data.get("usage") or {}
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
        return (
            data["choices"][0]["message"]["content"],
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )

    def chat(self, messages: list[LLMMessage], expect_json: bool = False) -> LLMResponse:
        cfg = self.config
        start = time.perf_counter()
        prompt = completion = 0
        if cfg.api_style == "mock":
            content = (
                self.handler(messages)
                if self.handler
                else '{"review": "Offline deterministic review"}'
            )
        else:
            key = os.getenv(cfg.api_key_env, "") if cfg.api_key_env else ""
            if cfg.api_key_env and not key:
                raise LLMError(f"Set {cfg.api_key_env} for {cfg.vendor}")
            if not cfg.base_url:
                raise LLMError("Provider requires a base URL")
            path, headers, payload = self._request(messages, key)
            with httpx.Client(timeout=cfg.timeout_sec, transport=self.transport) as client:
                for attempt in range(3):
                    self.request_count += 1
                    try:
                        response = client.post(
                            cfg.base_url.rstrip("/") + path, headers=headers, json=payload
                        )
                    except httpx.InvalidURL:
                        raise LLMError(f"Invalid base URL for {cfg.vendor}") from None
                    except httpx.TransportError:
                        if attempt == 2:
                            raise LLMError(
                                f"{cfg.vendor} transport failed after three attempts"
                            ) from None
                    else:
                        if response.is_success:
                            break
                        status = response.status_code
                        if attempt == 2 or not (status == 429 or 500 <= status < 600):
                            raise LLMError(f"{cfg.vendor} returned HTTP {status}")
                    time.sleep(0.25 * 2**attempt)
            try:
                data = response.json()
                content, prompt, completion = self._parse(data)
                reported = data.get("modelVersion") or data.get("model")
                if isinstance(reported, str):
                    self.reported_models.add(
                        reported.replace(key, "[REDACTED]") if key else reported
                    )
                if not isinstance(content, str) or not content.strip():
                    raise ValueError
                prompt, completion = int(prompt), int(completion)
            except (ValueError, KeyError, IndexError, AttributeError, TypeError):
                raise LLMResponseFormatError(f"Invalid {cfg.api_style} response envelope") from None
            if key:
                content = content.replace(key, "[REDACTED]")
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
