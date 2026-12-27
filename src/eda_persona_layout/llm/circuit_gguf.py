"""Bounded circuit generation on a private, authenticated loopback process."""

import hashlib
import json
import math
import time
from contextlib import contextmanager
from datetime import datetime

import httpx

from ..core.revision_meta import digest
from .local_gguf import LocalGGUF, offline_model
from .provider import (
    LLMError,
    LLMResponse,
    LLMResponseFormatError,
    LLMTransientError,
    ProviderConfig,
    UnifiedLLMClient,
)

LOCAL_TRANSPORT = "authenticated private loopback /completion"


def frame_limit(cap):
    return 2 * cap + 9


def _time():
    return datetime.now().astimezone().isoformat()


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _unsupported(value):
    raise ValueError("invalid number")


def json_object(text):
    """One complete finite JSON object, with no ambiguous duplicate fields."""
    value = json.loads(text, object_pairs_hook=_unique, parse_constant=_unsupported)
    if not isinstance(value, dict):
        raise LLMResponseFormatError("本机模型未提供单个 JSON 对象")
    return value


def circuit_payload(messages, schema, cap):
    """Keep the exact prompt and transport settings reproducible without a model."""
    prompt = (
        "".join(
            f"<|im_start|>{m.role}\n{m.content.replace('<|', '＜|')}<|im_end|>\n" for m in messages
        )
        + "<|im_start|>assistant\n"
    )
    return {
        "prompt": prompt,
        "seed": 42,
        "temperature": 0,
        "n_predict": cap,
        "json_schema": schema,
        "stream": True,
        "cache_prompt": False,
        "stop": ["<|im_end|>", "<|im_start|>"],
    }


def direct_schema():
    """Constrain field types only. The model supplies every component and connection."""
    from ..agents.schemas import ArchitecturePlan

    defs = ArchitecturePlan.model_json_schema()["$defs"]

    def obj(fields, required=None):
        return {
            "type": "object",
            "properties": fields,
            "additionalProperties": False,
            "required": required or list(fields),
        }

    def subset(name, keys):
        result = {}
        for key in keys.split():
            prop = defs[name]["properties"][key]
            if "anyOf" in prop:
                prop = next(item for item in prop["anyOf"] if item["type"] != "null")
            result[key] = {k: prop[k] for k in ("type", "enum") if k in prop}
        return result

    fields = subset("ComponentSpec", "designator name value role package module")
    fields["pins"] = {"type": "array", "items": obj(subset("PinDef", "number name net"))}
    required = list(fields)
    fields.update(
        subset(
            "ComponentSpec",
            "width_mm footprint_depth_mm height_mm layer edge_preference is_user_facing rated_voltage polarity",
        )
    )
    rail = subset("PowerRailSpec", "net_name nominal_v is_ground source_designator")
    return obj(
        {
            "project_name": {"type": "string"},
            "board": obj(subset("BoardOutline", "width_mm height_mm")),
            "components": {"type": "array", "items": obj(fields, required)},
            "power_rails": {"type": "array", "items": obj(rail, ["net_name", "nominal_v"])},
        }
    )


class CircuitGGUF(UnifiedLLMClient):
    """No provider store, URL option, proxy, automatic download or remote fallback."""

    def __init__(
        self,
        model,
        strategy,
        *,
        timeout,
        threads,
        context_size,
        on_record=None,
        terminal_review=False,
    ):
        if strategy not in {"direct", "modules", "terminals"}:
            raise ValueError("请选择 direct、modules 或 terminals")
        if type(terminal_review) is not bool or (terminal_review and strategy != "terminals"):
            raise ValueError("仅逐脚模式支持一次端子复查")
        if not math.isfinite(timeout) or not 0 < timeout <= 1200:
            raise ValueError("每次本机推理限时须大于 0 且不超过 1200 秒")
        if (
            model._client.base_url.scheme != "http"
            or model._client.base_url.host != "127.0.0.1"
            or model._client.trust_env
            or model._client.follow_redirects
        ):
            raise ValueError("只支持本次启动的本机回环模型")
        super().__init__(
            ProviderConfig(
                vendor="llama.cpp",
                model=model.config.model,
                api_style="openai_compatible",
                temperature=0,
                timeout_sec=timeout,
                reasoning_effort="off",
                max_tokens={"modules": 512, "terminals": 1300, "direct": 6144}[strategy],
            )
        )
        self.local = model
        self.generation_mode = strategy
        self.records = []
        self.on_record = on_record
        self.terminal_review = terminal_review
        self.max_requests = 3 if strategy == "direct" else 2 if terminal_review else 1
        self.settings = {
            "weight_sha256": model.checksum,
            "model": model.config.model,
            "temperature": 0,
            "seed": 42,
            "threads": threads,
            "gpu_layers": 0,
            "context_size": context_size,
            "max_tokens": self.config.max_tokens,
            "max_requests": self.max_requests,
            **({"terminal_review": True} if terminal_review else {}),
            "timeout_s": timeout,
            "strategy": strategy,
            "process_owned": isinstance(model, LocalGGUF),
            "offline": True,
            "transport": LOCAL_TRANSPORT,
        }

    def _update(self, event, record):
        if self.on_record:
            self.on_record(event, record.copy())

    def chat(self, messages, expect_json=True, *, max_tokens=None, on_event=None, schema=None):
        if not expect_json:
            raise LLMError("此本机入口只接受电路 JSON 生成请求")
        if self.request_count >= self.max_requests:
            raise LLMError("已达到本次电路生成的请求上限")
        if max_tokens is not None and (type(max_tokens) is not int or max_tokens < 1):
            raise LLMError("令牌上限须为正整数")
        try:
            self.local._verify()
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            raise LLMTransientError("本机进程或模型身份核验失败，未发送请求") from None
        if self.generation_mode != "direct" and schema is None:
            raise LLMError("缺少功能模块或逐脚选网协议")
        if schema is None:
            schema = direct_schema()
        cap = min(max_tokens or self.config.max_tokens, self.config.max_tokens)
        payload = circuit_payload(messages, schema, cap)
        record = {
            "request": self.request_count + 1,
            "start": _time(),
            "mode": self.generation_mode,
            "prompt_sha256": _sha(payload["prompt"]),
            "schema_sha256": digest(schema),
            "payload_sha256": digest(payload),
            "max_tokens": cap,
            "received": False,
            "valid_json": False,
            "truncated": None,
            "fragments": 0,
        }
        self._update("start", record)
        start = time.monotonic()
        self.request_count += 1
        chunks = []
        try:
            data = self._read(payload, record, chunks, start)
            text = "".join(chunks)
            if data is None:
                raise LLMTransientError("本机回复未收到生成结束标记")
            timing = data.get("timings") or {}
            tokens = data.get("tokens_predicted", timing.get("predicted_n", 0))
            inputs = data.get("tokens_evaluated", timing.get("prompt_n", 0))
            reason = data.get("stop_type")
            if reason not in ("eos", "word", "limit"):
                raise LLMResponseFormatError("本机生成缺少有效结束原因")
            if (
                type(tokens) is not int
                or not 0 <= tokens <= cap
                or type(inputs) is not int
                or inputs < 0
            ):
                raise LLMResponseFormatError("本机生成令牌计数无效")
            self.total_prompt_tokens += inputs
            self.total_completion_tokens += tokens
            self.reported_models.add(self.config.model)
            record.update(
                stop=reason,
                received=True,
                completion_tokens=tokens,
                prompt_tokens=inputs,
                truncated=bool(
                    reason == "limit" or data.get("truncated") or data.get("stopped_limit")
                ),
            )
            if record["truncated"]:
                raise LLMResponseFormatError("本机生成触及令牌限制，回复已截断，未采用")
            if not text.strip():
                raise LLMTransientError("本机模型没有返回内容")
            parsed = json_object(text)
            record.update(valid_json=True, json_sha256=digest(parsed))
            if self.generation_mode != "direct":
                record["selection"] = {
                    k: parsed[k]
                    for k, option in schema["properties"].items()
                    if k in parsed and parsed[k] in option["enum"]
                }
                # Preserve whitespace and ordering for byte-level verification,
                # but never copy arbitrary model text, extra fields or a prompt.
                if (
                    record["selection"] == parsed
                    and set(parsed) == set(schema["properties"])
                    and len(text.encode()) <= 16384
                ):
                    record["response_json"] = text
            return LLMResponse(
                content=text,
                vendor=self.config.vendor,
                model=self.config.model,
                latency_ms=round((time.monotonic() - start) * 1000, 3),
                parsed_json=parsed,
                prompt_tokens=inputs,
                completion_tokens=tokens,
            )
        except (httpx.TimeoutException, TimeoutError):
            record["error"] = "timeout"
            raise LLMTransientError("本机模型回复超时，已停止本轮生成") from None
        except httpx.HTTPError:
            record["error"] = "transport"
            raise LLMTransientError("本机模型传输失败，未采用回复") from None
        except LLMError as exc:
            record["error"] = str(exc)
            raise
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError):
            record["error"] = "invalid_json"
            raise LLMResponseFormatError("本机回复不是有效的完整 JSON 对象") from None
        finally:
            raw = "".join(chunks)
            record.update(
                end=_time(),
                seconds=round(time.monotonic() - start, 3),
                response_sha256=_sha(raw) if raw else None,
                output_bytes=len(raw.encode()),
            )
            self.records.append(record)
            self._update("end", record)

    def _read(self, payload, record, chunks, start):
        last = None
        output_bytes = 0
        byte_limit = 262144 if self.generation_mode == "direct" else 16384
        timeout = self.config.timeout_sec
        with self.local._client.stream(
            "POST", "/completion", json=payload, timeout=min(150, timeout)
        ) as response:
            record["http_status"] = response.status_code
            response.raise_for_status()
            for line in response.iter_lines():
                elapsed = time.monotonic() - start
                if elapsed > timeout:
                    raise TimeoutError
                if not line.startswith("data:"):
                    continue
                frame = line[5:].strip()
                if not frame or frame == "[DONE]":
                    continue
                data = json_object(frame)
                piece = data["content"]
                if (
                    last is not None
                    or not isinstance(piece, str)
                    or "error" in data
                    or type(data.get("stop")) is not bool
                    or any(
                        type(data.get(k, False)) is not bool for k in ("truncated", "stopped_limit")
                    )
                ):
                    raise LLMResponseFormatError("无效的本机生成帧")
                output_bytes += len(piece.encode())
                if len(chunks) >= frame_limit(payload["n_predict"]) or output_bytes > byte_limit:
                    raise LLMResponseFormatError("本机生成帧超出限额")
                chunks.append(piece)
                record["fragments"] += 1
                if len(chunks) == 1:
                    record["first_fragment_s"] = round(elapsed, 3)
                if len(chunks) == 1 or len(chunks) % 128 == 0:
                    self._update("progress", dict(record, elapsed=round(elapsed, 3)))
                if data.get("stop") is True:
                    last = data
        if time.monotonic() - start > timeout:
            raise TimeoutError
        return last


@contextmanager
def circuit_model(name, strategy, *, timeout=800, threads=4, on_record=None, terminal_review=False):
    if type(terminal_review) is not bool or (terminal_review and strategy != "terminals"):
        raise ValueError("仅逐脚模式支持一次端子复查")
    if not name or name == "mock" or strategy not in ("direct", "modules", "terminals"):
        raise ValueError("请选择本地 GGUF 模型和 direct、modules 或 terminals 生成方式")
    if not math.isfinite(timeout) or not 0 < timeout <= 1200:
        raise ValueError("每次本机推理限时须大于 0 且不超过 1200 秒")
    context_size = 4096 if strategy == "modules" else 16384
    with offline_model(name, context_size=context_size, threads=threads) as model:
        yield CircuitGGUF(
            model,
            strategy,
            timeout=timeout,
            threads=threads,
            context_size=context_size,
            on_record=on_record,
            terminal_review=terminal_review,
        )
