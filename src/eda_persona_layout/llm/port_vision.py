"""Opt-in visual transcription. Accept pixels only, never fixture or project metadata."""

import base64
import json
import os
from threading import Lock
from time import perf_counter
from urllib.parse import quote

import httpx

from ..boardfit.port_records import millimetres
from ..boardfit.source_page import raster_info
from ..core.revision_meta import sha256
from .local_gguf import LocalGGUF, offline_model
from .provider import (
    LLMError,
    ProviderConfig,
    ReasoningEffort,
    UnifiedLLMClient,
    _uses_max_completion_tokens,
    extract_json_object,
    with_reasoning,
)

PROMPT = (
    "Transcribe the connector mechanical drawing. Return only JSON. Copy the printed part "
    "model, unit, symmetric tolerance, and the signed dimension values in the printed "
    "dimension table. Keys: model, unit, tolerance, W (mouth width), H (mouth height), "
    "D (lateral center shift), Z (center over PCB), L (origin to face), P (beyond board), "
    "X, Y, T (body dimensions). All values are strings. Use an empty string for missing, "
    "never infer."
)
FIELDS = ["model", "unit", "tolerance", "W", "H", "D", "Z", "L", "P", "X", "Y", "T"]
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {k: {"type": "string", "maxLength": 24} for k in FIELDS},
    "required": FIELDS,
}
_busy = Lock()


def transcribe(model, image):
    return _transcribe_local(model, image, PROMPT, SCHEMA)


def transcribe_local_fields(model, image, *, prompt, fields):
    """Alternate literal questions for a local drawing. Never consult a provider."""
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1" or not isinstance(model, LocalGGUF):
        raise ValueError("需要离线模式和本次启动的本机 GGUF 进程")
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {k: {"type": "string", "maxLength": 24} for k in fields},
        "required": list(fields),
    }
    return _transcribe_local(model, image, prompt, schema)


def _transcribe_local(model, image, prompt, schema):
    mime, _, _ = raster_info(image)
    if not getattr(model, "projector_sha", None):
        raise ValueError("当前进程未加载经过校验的视觉投影文件")
    start = perf_counter()
    try:
        model._verify()
        props = model._client.get("/props", timeout=5)
        props.raise_for_status()
        if props.json()["modalities"].get("vision") is not True:
            raise ValueError("本机模型未启用图片输入")
        content = [
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{mime};base64," + base64.b64encode(image).decode("ascii")
                },
            },
            {"type": "text", "text": prompt},
        ]
        response = model._client.post(
            "/v1/chat/completions",
            json={
                "model": model._alias,
                "messages": [{"role": "user", "content": content}],
                "temperature": 0,
                "seed": 42,
                "stream": False,
                "max_tokens": 400,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "measurements", "strict": True, "schema": schema},
                },
            },
            timeout=210,
        )
        response.raise_for_status()
        data = response.json()
        reply = data["choices"][0]
        message = reply["message"]["content"]
        result = json.loads(message)
        if (
            not isinstance(result, dict)
            or set(result) != set(schema["required"])
            or any(not isinstance(n, str) or len(n) > 24 for n in result.values())
            or reply.get("finish_reason") != "stop"
        ):
            raise ValueError("本机模型回复不完整，请查看原图并补录尺寸")
        model._verify()
        return {
            "type": "local_vision",
            "model": model.config.model,
            "model_sha256": model.checksum,
            "projector_sha256": model.projector_sha,
            "image_sha256": sha256(image),
            "mode": "llama-server --offline --mmproj (local) --chat-template chatml",
            "prompt": prompt,
            "schema": schema,
            "values": result,
            "raw": message,
            "usage": data["usage"],
            "seconds": round(perf_counter() - start, 3),
            "confirmed": False,
        }
    except (httpx.HTTPError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("离线视觉未返回完整 JSON，未确认任何字段，请手工核对") from exc


def read_image(image):
    """Start a dedicated server only on explicit request and release it on every path."""
    if not _busy.acquire(blocking=False):
        raise ValueError("已有本机读图任务正在进行，请稍后再试")
    try:
        start = perf_counter()
        with offline_model("qwen3-vl:4b", vision=True) as model:
            result = transcribe(model, image)
        return {**result, "total_seconds": round(perf_counter() - start, 3)}
    except (OSError, StopIteration) as exc:
        raise ValueError("本机模型或图片投影不可用，请改为手工核对。未联网下载。") from exc
    finally:
        _busy.release()


def _normalize_values(parsed):
    if not isinstance(parsed, dict) or set(parsed) != set(FIELDS):
        raise ValueError("云端视觉模型未返回完整的 12 个标准字段")
    cleaned = {}
    for key in FIELDS:
        val = parsed[key]
        if val is None:
            cleaned[key] = ""
        elif isinstance(val, bool):
            raise ValueError(f"字段 {key} 返回了布尔值而非尺寸字符串")
        elif isinstance(val, (int, float)):
            cleaned[key] = str(val)
        elif isinstance(val, str):
            cleaned[key] = val.strip()
        else:
            raise ValueError(f"字段 {key} 格式不受支持")
        limit = 80 if key in ("model", "tolerance") else 40
        if len(cleaned[key]) > limit:
            raise ValueError(f"字段 {key} 长度超出限制")
    return cleaned


def transcribe_provider(
    config: ProviderConfig,
    image: bytes,
    *,
    allow_cloud: bool = False,
    reasoning_effort: ReasoningEffort | None = None,
    prompt: str = PROMPT,
    timeout_sec: float = 120.0,
):
    """Explicit opt-in cloud vision transcription. Sends pixels and generic prompt only."""
    if not allow_cloud:
        raise ValueError("云端读图未授权；请显式传入 allow_cloud=True 后再调用")
    if config.api_style == "mock":
        raise ValueError("Mock 不能作为第二独立视觉模型")
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1":
        raise ValueError("离线模式禁止向供应商发送图片")
    if reasoning_effort is not None:
        config = config.model_copy()
        config.reasoning_effort = reasoning_effort
    mime, _, _ = raster_info(image)
    encoded = base64.b64encode(image).decode("ascii")
    client = UnifiedLLMClient(config)
    start = perf_counter()
    if config.api_style == "google_gemini":
        path = f"/v1beta/models/{quote(config.model, safe='')}:generateContent"
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inlineData": {"mimeType": mime, "data": encoded}},
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 600,
                "responseMimeType": "application/json",
            },
        }
    elif config.api_style == "anthropic":
        path = "/messages"
        payload = {
            "model": config.model,
            "max_tokens": 600,
            "temperature": 0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": mime, "data": encoded},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
    elif config.api_style == "openai_responses":
        path = "/responses"
        payload = {
            "model": config.model,
            "max_output_tokens": 2048,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_image", "image_url": f"data:{mime};base64,{encoded}"},
                        {"type": "input_text", "text": prompt},
                    ],
                }
            ],
        }
    elif config.api_style == "ollama":
        path = "/api/chat"
        payload = {
            "model": config.model,
            "stream": False,
            "options": {"temperature": 0, "num_predict": 2048},
            "messages": [{"role": "user", "content": prompt, "images": [encoded]}],
        }
    else:
        path = "/chat/completions"
        token_key = (
            "max_completion_tokens" if _uses_max_completion_tokens(config.model) else "max_tokens"
        )
        payload = {
            "model": config.model,
            token_key: 2048 if token_key == "max_completion_tokens" else 800,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{encoded}"},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        if token_key == "max_tokens":
            payload["temperature"] = 0
    try:
        original_tokens = (
            payload.get("max_tokens")
            or payload.get("max_completion_tokens")
            or payload.get("max_output_tokens")
            or payload.get("generationConfig", {}).get("maxOutputTokens")
        )
        payload = with_reasoning(config, payload)
        response = client._http(
            path, payload, attempts=2, timeout_sec=timeout_sec, original_tokens=original_tokens
        )
        if not response.is_success:
            raise LLMError(f"HTTP {response.status_code}")
        data = response.json()
        text, prompt_tokens, completion_tokens = client._parse(data, expect_json=True)
        parsed = extract_json_object(text)
        values = _normalize_values(parsed)
    except (LLMError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError(f"云端视觉模型未返回可核对的 JSON：{config.redact(str(exc))}") from exc
    elapsed = round(perf_counter() - start, 3)
    return {
        "type": "cloud_vision",
        **client.reasoning_info(),
        "vendor": config.redact(config.vendor),
        "model": config.redact(config.model),
        "api_style": config.api_style,
        "image_sha256": sha256(image),
        "prompt": prompt,
        "schema": SCHEMA,
        "values": values,
        "raw": config.redact(text),
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        "seconds": elapsed,
        "total_seconds": elapsed,
        "confirmed": False,
    }


def compare_transcriptions(first: dict, second: dict) -> dict:
    """Cross-check two independent vision transcriptions on the same image and flag disagreements."""
    if not first.get("image_sha256") or first.get("image_sha256") != second.get("image_sha256"):
        raise ValueError("交叉核对需要两份结果对应同一张输入图片摘要")
    if first.get("prompt") != second.get("prompt"):
        raise ValueError("交叉核对需要两份结果使用相同提示词")
    u1 = str(first.get("values", {}).get("unit", "")).strip()
    u2 = str(second.get("values", {}).get("unit", "")).strip()
    agreed = []
    disagreements = []
    for field in FIELDS:
        r1 = str(first.get("values", {}).get(field, "")).strip()
        r2 = str(second.get("values", {}).get(field, "")).strip()
        if field in ("model", "unit"):
            same = r1 == r2
            m1 = m2 = None
            reason = "" if same else "文本不一致"
        else:
            m1 = m2 = None
            e1 = e2 = None
            if r1:
                try:
                    m1 = millimetres(r1, u1, tolerance=field == "tolerance")
                except ValueError as exc:
                    e1 = str(exc)
            if r2:
                try:
                    m2 = millimetres(r2, u2, tolerance=field == "tolerance")
                except ValueError as exc:
                    e2 = str(exc)
            if not r1 and not r2:
                same, reason = True, ""
            elif m1 is not None and m2 is not None:
                same = abs(m1 - m2) < 1e-6
                reason = "" if same else f"换算值相差 {abs(m1 - m2):.4g} mm"
            else:
                same = False
                reason = " / ".join(filter(None, [e1, e2])) or "一方缺失或无法换算"
        if same:
            agreed.append(field)
        else:
            disagreements.append(
                {
                    "field": field,
                    "first_raw": r1,
                    "second_raw": r2,
                    "first_mm": m1,
                    "second_mm": m2,
                    "reason": reason,
                }
            )
    return {
        "image_sha256": first["image_sha256"],
        "first_model": first.get("model", ""),
        "second_model": second.get("model", ""),
        "agreed_fields": agreed,
        "disagreements": disagreements,
        "agreement_rate": round(len(agreed) / len(FIELDS), 4),
    }
