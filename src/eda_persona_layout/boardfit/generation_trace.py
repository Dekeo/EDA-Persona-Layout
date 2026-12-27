"""Consistency of the recorded local invocation and downstream workflow."""

from datetime import datetime
from math import isfinite

from ..llm.circuit_gguf import LOCAL_TRANSPORT, frame_limit


def _number(value):
    return type(value) in (float, int) and isfinite(value)


def _runtime(provider, settings):
    model = settings["model"]
    return (
        provider["profile"] == provider["vendor"] == "llama.cpp"
        and provider["api_style"] == "openai_compatible"
        and isinstance(model, str)
        and model.strip()
        and model == provider["model"]
        and provider["role_models"]["architect"] == "llama.cpp / " + model
        and settings["transport"] == LOCAL_TRANSPORT
        and _number(settings["temperature"])
        and all(
            type(settings[k]) is int
            for k in ("threads", "context_size", "gpu_layers", "seed", "max_tokens", "max_requests")
        )
        and settings["threads"] > 0
        and settings["gpu_layers"] == 0
        and settings["context_size"] >= settings["max_tokens"] > 0
        and _number(settings["timeout_s"])
        and 0 < settings["timeout_s"] <= 1200
        # In-memory transports can have valid payloads and unit-test settings.
        # The synthetic checksum and mock names can never attest a local model.
        and (
            not settings["process_owned"]
            or (
                model.strip().lower() not in ("mock", "synthetic")
                and settings["weight_sha256"] != "0" * 64
            )
        )
    )


def _timings(settings, calls):
    prior = None
    cap = settings["max_tokens"]
    for call in calls:
        start, end = (datetime.fromisoformat(call[k]) for k in ("start", "end"))
        elapsed, first = call["seconds"], call["first_fragment_s"]
        if not (
            start.tzinfo
            and end.tzinfo
            and end >= start
            and (prior is None or prior <= start)
            and _number(elapsed)
            and _number(first)
            and 0 <= first <= elapsed
            and first <= settings["timeout_s"] + 0.001
            # The monotonic clock starts after the start notification and
            # stops after decoding. Allow one second for logging and clock
            # granularity, but never treat implausible timings as evidence.
            and elapsed <= settings["timeout_s"] + 1
            and abs((end - start).total_seconds() - elapsed) <= 1
            and type(call["fragments"]) is int
            and 1 <= call["fragments"] <= frame_limit(cap)
            and type(call["completion_tokens"]) is int
            and 0 <= call["completion_tokens"] <= cap
            and type(call["prompt_tokens"]) is int
            and 0 <= call["prompt_tokens"] <= settings["context_size"] - call["completion_tokens"]
            and type(call["max_tokens"]) is int
            and call["max_tokens"] == cap
            and type(call["output_bytes"]) is int
            and call["output_bytes"] > 0
        ):
            return False
        if settings["process_owned"] and not (elapsed > 0 and call["completion_tokens"] > 0):
            return False
        prior = end
    return True


def consistent_execution(trace, settings, calls, parts):
    """Constrained modes have one proposed assembly and at most one pin review."""
    rows = trace["traces"]
    expected = ["Architect"] * len(calls) + ["Schematic", "Placement", "Critic"]
    return (
        _runtime(trace["provider_info"], settings)
        and _timings(settings, calls)
        and type(trace["repair_rounds"]) is int
        and trace["repair_rounds"] == len(calls) - 1
        and [r["agent"] for r in rows] == expected
        and all(
            type(r["step_index"]) is int and r["step_index"] == n and r["status"] == "ok"
            for n, r in enumerate(rows, 1)
        )
        and rows[-4]["details"]["components"] == len(parts)
        and rows[-3]["details"]["equivalent"] is True
        and rows[-3]["details"]["title_block_intrusions"] == []
        and type(rows[-1]["details"]["round"]) is int
        and rows[-1]["details"]["round"] == trace["repair_rounds"]
        and not rows[-1]["details"]["findings"]
    )
