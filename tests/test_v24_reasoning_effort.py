"""All model requests here terminate at an in-process transport or a loopback server."""

import json
import re
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from test_v10_routing_workspace_desktop import serving

from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.llm.provider import (
    LLMError,
    LLMMessage,
    ProviderConfig,
    UnifiedLLMClient,
    describe_reasoning_mapping,
    reasoning_params,
)
from eda_persona_layout.llm.settings import AppSettings, AppSettingsManager
from eda_persona_layout.llm.store import ProviderStoreManager

LEVELS = ("auto", "off", "low", "medium", "high", "max")
PROMPT = [LLMMessage(role="user", content="hello")]


def config(model, effort, style="openai_compatible"):
    return ProviderConfig(
        vendor="relay",
        api_style=style,
        base_url="https://relay.invalid",
        model=model,
        reasoning_effort=effort,
        max_tokens=600,
    )


@pytest.mark.parametrize("level", LEVELS)
def test_protocol_matrix(level):
    idx = LEVELS.index(level)
    oai = ("", "none", "low", "medium", "high", "xhigh")[idx]
    budget = (None, 0, 1024, 4096, 12288, 24576)[idx]
    for model in ("proxy/gpt-5.1", "gpt-6.3-astra", "o1", "o3-mini", "o4-mini"):
        assert reasoning_params(config(model, level)) == ({"reasoning_effort": oai} if idx else {})
    assert reasoning_params(config("gpt-4o", level)) == {}
    assert reasoning_params(config("gpt-5", level, "mock")) == {}
    assert reasoning_params(config("any", level, "openai_responses")) == (
        {"reasoning": {"effort": oai}} if idx else {}
    )
    assert reasoning_params(config("gemini-2.5-flash", level, "google_gemini")) == (
        {"generationConfig": {"thinkingConfig": {"thinkingBudget": budget}}} if idx else {}
    )
    for model in ("qwen3-8b", "Qwen/Qwen4", "qwq-32b"):
        assert reasoning_params(config(model, level)) == (
            {}
            if idx == 0
            else {"enable_thinking": False}
            if idx == 1
            else {"enable_thinking": True, "thinking_budget": (1024, 4096, 10240, 24576)[idx - 2]}
        )
    for model in ("deepseek-r1", "deepseek-reasoner", "deepseek-v3.2", "deepseek-v4"):
        assert reasoning_params(config(model, level)) == (
            {}
            if idx == 0
            else {"thinking": {"type": "disabled"}}
            if idx == 1
            else {"reasoning_effort": "high" if level == "max" else level}
        )
    for model in ("glm-4.5", "glm-5", "glm-z1"):
        assert reasoning_params(config(model, level)) == (
            {"thinking": {"type": "enabled" if idx > 1 else "disabled"}} if idx else {}
        )
    assert reasoning_params(config("qwen3", level, "ollama")) == ({"think": idx > 1} if idx else {})
    claude = config("claude", level, "anthropic")
    expected = (1024, 4096, 10000, 20000)[idx - 2] if idx > 1 else None
    assert reasoning_params(claude) == (
        {"thinking": {"type": "enabled", "budget_tokens": expected}} if expected else {}
    )
    path, payload = UnifiedLLMClient(claude)._request(PROMPT, 600)
    assert path == "/messages"
    if expected:
        assert payload["max_tokens"] > expected and "temperature" not in payload
    else:
        assert payload["max_tokens"] == 600 and payload["temperature"] == 0.2
    assert "无独立推理参数" in describe_reasoning_mapping(
        "test", "plain", "openai_compatible", level
    )


@pytest.mark.parametrize(
    "model,effort,expected",
    [
        ("gemini-3-flash-preview", "off", "MINIMAL"),
        ("gemini-3-pro-preview", "medium", "LOW"),
        ("gemini-3.1-pro-preview", "medium", "MEDIUM"),
        ("gemini-3.1-flash-lite-image", "low", "MINIMAL"),
        ("gemini-3.1-flash-lite-image", "medium", "MINIMAL"),
        ("gemini-3.1-flash-lite-image", "high", "HIGH"),
        ("gemini-3.8-flash", "off", "LOW"),
        ("gemini-4-neon", "max", "XHIGH"),
        ("gemini-4-carbon", "max", "HIGH"),
    ],
)
def test_gemini_level_in_place_of_budget(model, effort, expected):
    cfg = config(model, effort, "google_gemini")
    generation = UnifiedLLMClient(cfg)._request(PROMPT, 600)[1]["generationConfig"]
    assert generation["thinkingConfig"] == {"thinkingLevel": expected}
    assert generation["temperature"] == 0.2
    assert expected in describe_reasoning_mapping("google", model, cfg.api_style, effort)


@pytest.mark.parametrize(
    "style,stream",
    [("openai_compatible", True), ("openai_compatible", False), ("openai_responses", False)],
)
def test_bounded_xhigh_then_strip_and_existing_recovery(style, stream):
    cfg = config("gpt-5.2", "max", style)
    seen = []

    def serve(request):
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            return httpx.Response(400, text="xhigh is not available")
        if len(seen) == 2:
            return httpx.Response(400, text="reasoning not supported")
        return httpx.Response(
            200, json={"output_text": "OK", "choices": [{"message": {"content": "OK"}}]}
        )

    client = UnifiedLLMClient(cfg, httpx.MockTransport(serve))
    assert client.chat(PROMPT, on_event=(lambda e: None) if stream else None).content == "OK"
    assert client.request_count == 3
    if style == "openai_responses":
        assert [p.get("reasoning") for p in seen] == [{"effort": "xhigh"}, {"effort": "high"}, None]
    else:
        assert [p.get("reasoning_effort") for p in seen] == ["xhigh", "high", None]
        assert seen[0]["max_completion_tokens"] >= 32768
    assert client.reasoning_info()["reasoning_fallback"] is True
    assert client.reasoning_info()["reasoning_effective"] == {}
    assert cfg.reasoning_effort == "max"


def test_gemini_xhigh_downgrade_keeps_the_generation_config():
    cfg = config("gemini-4-neon", "max", "google_gemini")
    seen = []

    def serve(request):
        seen.append(json.loads(request.content)["generationConfig"])
        if len(seen) == 1:
            return httpx.Response(400, text="XHIGH not supported here")
        if len(seen) == 2:
            return httpx.Response(400, text="unexpected thinkingConfig")
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

    client = UnifiedLLMClient(cfg, httpx.MockTransport(serve))
    assert client.chat(PROMPT).content == "OK"
    base = {"temperature": 0.2, "maxOutputTokens": 600}
    assert seen == [
        {**base, "thinkingConfig": {"thinkingLevel": "XHIGH"}},
        {**base, "thinkingConfig": {"thinkingLevel": "HIGH"}},
        base,
    ]
    assert client.reasoning_info()["http_400_adaptations"] == ["xhigh_to_high", "strip_reasoning"]


def test_combined_legacy_adaptations_and_unrelated_error():
    seen = []

    def respond(request):
        seen.append(json.loads(request.content))
        return httpx.Response(
            400,
            text=("use max_completion_tokens", "temperature", "thinking_budget", "invalid message")[
                len(seen) - 1
            ],
        )

    client = UnifiedLLMClient(config("qwen3", "medium"), httpx.MockTransport(respond))
    with pytest.raises(LLMError, match="400"):
        client.chat(PROMPT)
    assert len(seen) == 4 and "max_completion_tokens" in seen[-1]
    assert not {"temperature", "max_tokens", "enable_thinking", "thinking_budget"}.intersection(
        seen[-1]
    )


def test_settings_api_and_traces(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    prefs = AppSettingsManager(tmp_path / "settings.json")
    prefs.config_path.write_text('{"max_repair_rounds":4}')
    assert prefs.load().reasoning_effort == "auto"
    with pytest.raises(ValidationError):
        AppSettings(reasoning_effort="medium", bad=True)
    with serving(
        manager=ProviderStoreManager(tmp_path / "providers.json"), output_root=tmp_path / "projects"
    ) as web:
        patch = web.patch("/api/settings", json={"reasoning_effort": "high"})
        assert patch.status_code == 200
        assert prefs.load().reasoning_effort == "high" and prefs.load().max_repair_rounds == 4
        assert web.patch("/api/settings", json={"reasoning_effort": "typo"}).status_code == 400
        assert (
            web.post(
                "/api/run", json={"wish_text": "555呼吸灯", "reasoning_effort": 42}
            ).status_code
            == 400
        )
        run = web.post("/api/run", json={"wish_text": "555呼吸灯"}).raise_for_status().json()
        assert run["ok"] and run["provider_info"]["reasoning_effort"] == "high"
        info = json.loads((Path(run["output_dir"]) / "workflow_trace.json").read_bytes())[
            "provider_info"
        ]
        assert info["reasoning_effort"] == "high" and info["reasoning_fallback"] is False
        assert "无独立推理参数" in info["reasoning_mapping"]
        rid = run["run_id"]
        reply = (
            web.post(
                "/api/chat", json={"run_id": rid, "message": "板子多大", "reasoning_effort": "off"}
            )
            .raise_for_status()
            .json()
        )
        assert reply["messages"][-1]["mode"] == "ask" and reply["revision"] == 1
        assert reply["messages"][-1]["reasoning"]["reasoning_effort"] == "off"
        rev = (
            web.post(
                f"/api/runs/{rid}/revise",
                json={"message": "将 R1 改为 10k", "reasoning_effort": "max"},
            )
            .raise_for_status()
            .json()
        )
        assert rev["revision"] == 2 and rev["provider_info"]["reasoning_effort"] == "max"
        assert web.get("/api/status").json()["last_reasoning"]["reasoning_effort"] == "max"
        assert web.get("/api/settings").json()["settings"]["reasoning_effort"] == "high"


@pytest.mark.parametrize(
    "model,style,effort,rejected",
    [
        ("gpt-5", "openai_compatible", "off", "reasoning_effort"),
        ("gpt-5", "openai_responses", "max", "reasoning"),
        ("gemini-2.5-flash", "google_gemini", "high", "thinkingConfig"),
        ("gemini-3-flash", "google_gemini", "off", "thinkingLevel"),
        ("claude", "anthropic", "max", "thinking"),
        ("qwen4", "openai_compatible", "max", "enable_thinking"),
        ("qwq", "openai_compatible", "low", "thinking_budget"),
        ("deepseek-v4", "openai_compatible", "low", "reasoning_effort"),
        ("glm-5", "openai_compatible", "off", "thinking"),
        ("qwen3", "ollama", "off", "think"),
        ("qwen3", "openai_compatible", "high", "max_tokens exceeds the token limit"),
        ("gpt-5", "openai_compatible", "max", "max_completion_tokens exceeds maximum"),
        ("gemini-2.5-flash", "google_gemini", "max", "maxOutputTokens too large"),
    ],
)
def test_400_strips_nested_or_flat_fields_and_extra_budget(model, style, effort, rejected):
    cfg = config(model, effort, style)
    seen = []

    def serve(request):
        seen.append(json.loads(request.content))
        if len(seen) == 1 or len(seen) > 2:
            return httpx.Response(400, text="unsupported " + rejected)
        return httpx.Response(
            200,
            json={
                "output_text": "OK",
                "choices": [{"message": {"content": "OK"}}],
                "message": {"content": "OK"},
                "content": [{"type": "text", "text": "OK"}],
                "candidates": [{"content": {"parts": [{"text": "OK"}]}}],
            },
        )

    client = UnifiedLLMClient(cfg, httpx.MockTransport(serve))
    assert client.chat(PROMPT).content == "OK"
    assert len(seen) == 2
    plain = client._base_request(PROMPT, 600)[1]
    if style == "anthropic":
        plain.pop("temperature")
    assert seen[-1] == plain
    info = client.reasoning_info()
    assert info["reasoning_fallback"] and info["http_400_adaptations"] == ["strip_reasoning"]
    assert info["reasoning_effort"] == effort and not info["reasoning_effective"]


def test_streaming_fallback_preserves_events_and_never_echoes_a_relay_error():
    responses = []
    cfg = config("gpt-6", "max")

    def stream(request):
        body = json.loads(request.content)
        assert body["stream"]
        if body["reasoning_effort"] == "xhigh":
            return httpx.Response(400, text="Unsupported value XHIGH / sensitive error text")
        assert body["reasoning_effort"] == "high"
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text='data: {"choices":[{"delta":{"content":"answer"}}]}\n\ndata: [DONE]\n\n',
        )

    client = UnifiedLLMClient(cfg, httpx.MockTransport(stream))
    assert client.chat(PROMPT, on_event=responses.append).content == "answer"
    assert responses[-1]["output_preview"] == "answer"
    assert client.reasoning_info()["reasoning_effective"] == {"reasoning_effort": "high"}
    assert client.reasoning_info()["http_400_adaptations"] == ["xhigh_to_high"]
    assert "sensitive" not in json.dumps([responses, client.reasoning_info()])


def test_slider_anchors_and_csp():
    static = Path(__file__).resolve().parents[1] / "src" / "eda_persona_layout" / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf8")
    js = (static / "app.js").read_text(encoding="utf8")
    css = (static / "style.css").read_text(encoding="utf8")
    assert sorted(re.findall(r'data-pane="([^"]+)"', html)) == sorted(
        [
            "sch",
            "pcb",
            "enclosure",
            "metrics",
            "files",
            "diff",
            "firmware",
            "simulation",
            "delivery",
        ]
    )
    for form, button in (("wish-form", "send"), ("chat-form", "chat-send")):
        composer = (
            html.split(f'id="{form}"')[1].split("</form>")[0].split('class="composer-right"')[1]
        )
        assert composer.count("data-reasoning-trigger") == 1
        assert re.search(
            r'data-reasoning-trigger[^>]*>.*?</button>\s*<button[^>]*id="' + button + '"',
            composer,
            re.DOTALL,
        )
        assert 'aria-controls="reasoning-card"' in composer
    for key in ("card", "slider", "auto", "reset", "hint", "model", "title"):
        assert html.count(f'id="reasoning-{key}"') == 1
    assert re.search(r'id="reasoning-slider"[^>]+type="range" min="0" max="4" step="1"', html)
    assert "∞" in html and "↺" in html and "Enter 发送 · Shift + Enter 换行" in html
    assert all(
        s in js
        for s in (
            "ArrowLeft",
            "ArrowRight",
            "Escape",
            "pointerdown",
            "PATCH",
            "/api/reasoning",
            "target.reasoning_effort",
        )
    )
    assert "target.include_enclosure" not in js
    assert ".reasoning-trigger" in css and ".reasoning-track" in css
    for marker in (
        'data-view="persona"',
        "个人风格与旧图重排",
        "use_personal_style",
        "style_profiler",
        "Style Profiler",
        "data-enclosure-toggle",
        "data-persona-toggle",
        "persona-state",
    ):
        assert marker not in html + js + css
    for script in static.rglob("*.js"):
        text = script.read_text(encoding="utf8")
        assert not re.search(r"innerHTML|insertAdjacentHTML|\bonclick\s*=", text, re.IGNORECASE), (
            script
        )
    assert not re.search(r"\bon\w+\s*=", html, re.IGNORECASE)
    tags = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, re.DOTALL | re.IGNORECASE)
    assert tags and all('src="/' in attrs and not body.strip() for attrs, body in tags)
    assert not re.search(r'(?:src|href)="(?:https?:)?//', html, re.IGNORECASE)


def test_role_routing_records_the_actual_fallback_model_and_400(tmp_path):
    store = ProviderStoreManager(tmp_path / "providers.json")
    profile = config("qwen3-failed", "auto")
    profile.name = "relay"
    profile.api_key = "private-credential"
    store.add_or_update(profile)
    calls = []
    clients = []

    def respond(request):
        data = json.loads(request.content)
        calls.append(data)
        model = data["model"]
        if model == "qwen3-failed":
            return httpx.Response(200, json={"choices": [{"message": {"content": "invalid plan"}}]})
        if model == "gpt-5.1" and data.get("reasoning_effort") == "xhigh":
            return httpx.Response(400, text="xhigh unsupported private-credential")
        if model == "gpt-5.1":
            answer = breathing_light("B4Test").model_dump_json()
        else:
            answer = "review"
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    def factory(cfg):
        clients.append(cfg)
        return UnifiedLLMClient(cfg, httpx.MockTransport(respond))

    def ref(model):
        return {"profile": "relay", "model": model}

    with serving(manager=store, output_root=tmp_path / "out", client_factory=factory) as web:
        web.post(
            "/api/settings",
            json={
                "role_models": {
                    "architect": ref("qwen3-failed"),
                    "critic": ref("glm-5"),
                    "placement": ref("deepseek-v4"),
                    "schematic": ref("o4-mini"),
                },
                "fallback_models": [ref("gpt-5.1")],
                "reasoning_effort": "low",
            },
        ).raise_for_status()
        mapping = (
            web.post("/api/reasoning", json={"model_mode": "role_routing"})
            .raise_for_status()
            .json()
        )
        assert mapping["model"] == "qwen3-failed" and "24576" in mapping["mapping"]["max"]
        assert not calls and not clients
        run = (
            web.post(
                "/api/run",
                json={"wish_text": "555", "reasoning_effort": "max", "model_mode": "role_routing"},
            )
            .raise_for_status()
            .json()
        )
        assert run["ok"] and {c.reasoning_effort for c in clients} == {"max"}
        assert {c.model for c in clients} == {
            "qwen3-failed",
            "glm-5",
            "deepseek-v4",
            "o4-mini",
            "gpt-5.1",
        }
        logged = json.loads((Path(run["output_dir"]) / "workflow_trace.json").read_bytes())[
            "provider_info"
        ]
        last = web.get("/api/status").json()["last_reasoning"]
        for record in (run["provider_info"], logged, last):
            assert record["model"] == "gpt-5.1" and record["reasoning_effort"] == "max"
            assert record["reasoning_fallback"] and "xhigh" in record["reasoning_mapping"]
            assert record["reasoning_effective"] == {"reasoning_effort": "high"}
            assert record["http_400_adaptations"] == ["xhigh_to_high"]
            assert "private-credential" not in json.dumps(record)
            roles = record["reasoning_roles"]
            assert roles["primary"]["reasoning_effective"]["thinking_budget"] == 24576
            assert roles["fallback_1"]["reasoning_fallback"]
            assert roles["critic"]["reasoning_effective"] == {"thinking": {"type": "enabled"}}
        assert [c["reasoning_effort"] for c in calls if c["model"] == "gpt-5.1"] == [
            "xhigh",
            "high",
        ]
        assert web.get("/api/settings").json()["settings"]["reasoning_effort"] == "low"
        assert store.load().profiles["relay"].reasoning_effort == "auto"


def test_vision_preserves_image_json_mode_and_audits_effort(monkeypatch):
    from test_boardfit_b3_dual_vision import PNG

    from eda_persona_layout.llm import port_vision

    cfg = config("gemini-2.5-flash", "auto", "google_gemini")
    seen = []

    def upstream(request):
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            return httpx.Response(400, text="unsupported thinkingConfig")
        values = dict.fromkeys("WHDZLPXYT", "1")
        values.update({"model": "test", "unit": "mm", "tolerance": "0.01"})
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(values)}]}}]}
        )

    monkeypatch.setattr(
        port_vision,
        "UnifiedLLMClient",
        lambda c: UnifiedLLMClient(c, httpx.MockTransport(upstream)),
    )
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    with pytest.raises(ValueError, match="离线"):
        port_vision.transcribe_provider(cfg, PNG, allow_cloud=True, reasoning_effort="high")
    assert not seen
    monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY")
    info = port_vision.transcribe_provider(cfg, PNG, allow_cloud=True, reasoning_effort="high")
    assert info["reasoning_fallback"] and info["reasoning_effort"] == "high"
    assert info["type"] == "cloud_vision" and info["confirmed"] is False
    assert cfg.reasoning_effort == "auto"
    assert seen[0]["contents"] == seen[1]["contents"]
    assert seen[0]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 12288}
    assert seen[1]["generationConfig"] == {
        "temperature": 0,
        "maxOutputTokens": 600,
        "responseMimeType": "application/json",
    }
