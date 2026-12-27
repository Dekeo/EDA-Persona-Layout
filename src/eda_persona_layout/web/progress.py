"""Collect live workflow and chat events for concurrent progress requests."""

import time
from contextlib import contextmanager

from ..agents.schemas import WORKFLOW_STAGES


@contextmanager
def track_progress(progress, lock, job, workflow, *, ask=False):
    cfg = workflow.primary_client.config
    started_perf = time.perf_counter()
    live_init = {
        "status": "running",
        "active_agent": WORKFLOW_STAGES[0],
        "stage_index": 1,
        "total_stages": 1 if ask else len(WORKFLOW_STAGES),
        "elapsed_ms": 0.0,
        "model": cfg.redact(cfg.model),
        "role_models": workflow.role_models.copy(),
        "vendor": cfg.redact(cfg.vendor),
        "api_style": cfg.api_style,
        "attempt": 1,
        "max_attempts": 3 if cfg.api_style != "mock" else 1,
        "max_tokens": max(cfg.max_tokens, 8192),
        "channel": "idle",
        "message": "正在回答工程问题…" if ask else "正在启动硬件设计工作流…",
        "thinking_chars": 0,
        "output_chars": 0,
        "thinking_preview": "",
        "output_preview": "",
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }
    with lock:
        if job in progress:
            raise ValueError
        progress[job] = {
            "started_perf": started_perf,
            "traces": [],
            "live": live_init,
            "events": [],
        }

    def append_event(agent_name: str, kind: str, text: str, **fields):
        entry = {
            "ts_ms": round((time.perf_counter() - started_perf) * 1000, 1),
            "agent": agent_name,
            "type": kind,
            "text": cfg.redact(text),
            **fields,
        }
        events = progress[job]["events"]
        events.append(entry)
        if len(events) > 40:
            del events[:-40]

    def on_trace(step):
        with lock:
            if job in progress:
                progress[job]["traces"].append(step.model_dump())

    def on_event(event):
        with lock:
            state = progress.get(job)
            if state is None:
                return
            live = state["live"]
            kind = event.get("type", "")
            agent_name = event.get("agent") or live["active_agent"]
            live["active_agent"] = agent_name
            if "role_models" in event:
                live["role_models"] = event["role_models"]
            if kind == "phase_start":
                live["stage_index"] = event.get("stage_index", live["stage_index"])
                live["total_stages"] = event.get("total_stages", live["total_stages"])
                live["message"] = event.get("message") or live["message"]
                append_event(agent_name, kind, live["message"])
            elif kind == "delivery_progress":
                live["message"] = event["message"]
                append_event(agent_name, kind, live["message"])
            elif kind == "llm_fallback":
                live["message"] = event["message"]
                append_event(
                    agent_name,
                    kind,
                    live["message"],
                    from_model=event["from_model"],
                    to_model=event["to_model"],
                )
            elif kind == "llm_start":
                live["attempt"] = event.get("attempt", live["attempt"])
                live["max_attempts"] = event.get("max_attempts", live["max_attempts"])
                live["max_tokens"] = event.get("max_tokens", live["max_tokens"])
                live["model"] = event.get("model", live["model"])
                live["vendor"] = event.get("vendor", live["vendor"])
                live["channel"] = "thinking"
                live["thinking_chars"] = 0
                live["output_chars"] = 0
                live["thinking_preview"] = ""
                live["output_preview"] = ""
                live["message"] = event.get("message") or live["message"]
                append_event(agent_name, kind, live["message"])
            elif kind == "llm_delta":
                channel = event.get("channel", "thinking")
                live["channel"] = channel
                live["thinking_chars"] = event.get("thinking_chars", live["thinking_chars"])
                live["output_chars"] = event.get("output_chars", live["output_chars"])
                if "thinking_preview" in event:
                    live["thinking_preview"] = event["thinking_preview"]
                if "output_preview" in event:
                    live["output_preview"] = event["output_preview"]
                if channel == "content":
                    live["message"] = (
                        f"{live['model']} 正在输出回答（已生成 {live['output_chars']} 字）…"
                    )
                else:
                    live["message"] = (
                        f"{live['model']} 正在思考电路方案（已思考 {live['thinking_chars']} 字）…"
                    )
            elif kind == "llm_retry":
                live["attempt"] = event.get("next_attempt", live["attempt"])
                live["max_tokens"] = event.get("next_max_tokens", live["max_tokens"])
                live["message"] = event.get("message") or live["message"]
                append_event(agent_name, kind, live["message"])
            elif kind == "llm_done":
                live["channel"] = "idle"
                live["prompt_tokens"] = event.get("prompt_tokens", live["prompt_tokens"])
                live["completion_tokens"] = event.get(
                    "completion_tokens", live["completion_tokens"]
                )
                live["message"] = event.get("message") or live["message"]
                append_event(agent_name, kind, live["message"])
            elif kind == "phase_done":
                summary = event.get("summary", "")
                status_label = event.get("status", "ok")
                append_event(agent_name, kind, f"{status_label} · {summary}")

    try:
        yield on_trace, on_event, progress[job]
    finally:
        with lock:
            progress.pop(job, None)


def live_summary(state, ok):
    return {
        **state["live"],
        "status": "done" if ok else "failed",
        "elapsed_ms": round((time.perf_counter() - state["started_perf"]) * 1000, 1),
        "events": list(state["events"]),
    }
