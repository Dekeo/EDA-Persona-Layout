"""v0.7 provider discovery, Agent Skill delivery, live orchestration and evidence."""

import json
from pathlib import Path
from threading import Thread

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from eda_persona_layout.cli import app, demo_design
from eda_persona_layout.eda.cli_bridge import CliExecResult, LcedaCliBridge
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eval.sync_acceptance import CASES, sync_model_matrix_to_acceptance
from eda_persona_layout.llm.provider import (
    LLMMessage,
    ProviderConfig,
    UnifiedLLMClient,
    infer_vendor_from_model,
)
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.web.server import create_server

ROOT = Path(__file__).resolve().parents[1]
RUN = CliRunner()


def config(**changes):
    return ProviderConfig.model_validate(
        dict(
            {
                "name": "relay",
                "model": "gpt-small",
                "vendor": "custom",
                "base_url": "https://relay.invalid",
                "api_style": "openai_responses",
            },
            **changes,
        )
    )


@pytest.mark.parametrize(
    "output",
    [
        {"output_text": "answer"},
        {"output": [{"type": "reasoning"}, {"content": [{"text": "ans"}, {"text": "wer"}]}]},
    ],
)
def test_responses(output):
    def handle(req):
        assert req.url.path == "/v1/responses"
        assert json.loads(req.content) == {
            "model": "gpt-small",
            "input": [{"role": "user", "content": "question"}],
            "instructions": "rules",
            "max_output_tokens": 8192,
        }
        return httpx.Response(
            200,
            json={
                **output,
                "model": "gpt-snapshot",
                "usage": {"input_tokens": 7, "output_tokens": 2},
            },
        )

    client = UnifiedLLMClient(config(), httpx.MockTransport(handle))
    response = client.chat(
        [LLMMessage(role="system", content="rules"), LLMMessage(role="user", content="question")]
    )
    assert (response.content, response.prompt_tokens, response.completion_tokens) == (
        "answer",
        7,
        2,
    )
    assert client.reported_models == {"gpt-snapshot"}


@pytest.mark.parametrize(
    ("style", "base", "endpoint"),
    [
        ("openai_compatible", "", "/v1/chat/completions"),
        ("anthropic", "", "/v1/messages"),
        ("anthropic", "/api/v3/", "/api/v3/messages"),
        ("anthropic", "/relay/", "/relay/v1/messages"),
        ("openai_responses", "/api/paas/v4", "/api/paas/v4/responses"),
        ("openai_compatible", "/compatible-mode/v1", "/compatible-mode/v1/chat/completions"),
    ],
)
def test_generation_endpoints(style, base, endpoint):
    def handle(req):
        assert req.url.path == endpoint
        return httpx.Response(401)

    cfg = config(api_style=style, base_url="https://relay.invalid" + base)
    assert UnifiedLLMClient(cfg, httpx.MockTransport(handle)).ping().status_code == 401


@pytest.mark.parametrize(
    ("style", "base", "full", "path", "group", "field"),
    [
        ("openai_compatible", "", False, "/v1/models", "data", "id"),
        ("openai_responses", "/api/v3/responses", True, "/api/v3/models", "data", "id"),
        ("anthropic", "/v1", False, "/v1/models", "data", "id"),
        ("google_gemini", "/v1beta", False, "/v1beta/models", "models", "name"),
        ("ollama", "/api/chat", True, "/api/tags", "models", "name"),
    ],
)
def test_model_lists(style, base, full, path, group, field):
    def handle(req):
        assert req.method == "GET" and req.url.path == path and req.url.query == b"region=test"
        prefix = "models/" if style == "google_gemini" else ""
        return httpx.Response(200, json={group: [{field: prefix + n} for n in ["z", "a", "z"]]})

    cfg = config(
        api_style=style, base_url="https://relay.invalid" + base + "?region=test", full_url=full
    )
    assert UnifiedLLMClient(cfg, httpx.MockTransport(handle)).list_models() == ["a", "z"]
    assert UnifiedLLMClient(config(api_style="mock")).list_models() == ["deterministic"]


def test_vendor_inference():
    groups = {
        "openai": ["GPT-x", "o1", "o3-mini", "o4"],
        "anthropic": ["relay/claude-x"],
        "google": ["gemini-2"],
        "deepseek": ["deepseek-chat"],
        "qwen": ["Qwen3"],
        "glm": ["GLM-4"],
        "kimi": ["moonshot-a", "kimi"],
        "minimax": ["MiniMax-x"],
        "doubao": ["doubao-x"],
        "xai": ["grok-x"],
        "relay": ["unknown"],
    }
    for vendor, models in groups.items():
        assert all(infer_vendor_from_model(n, "relay") == vendor for n in models)
    assert infer_vendor_from_model("unknown") == "custom"


@pytest.mark.parametrize("cycle", [True, False])
def test_discovery_pagination(cycle):
    def handle(req):
        assert req.url.params["region"] == "test"
        page = req.url.params.get("pageToken")
        data = {"models": [{"name": "models/b" if page else "models/a"}]}
        if cycle or not page:
            data["nextPageToken"] = "next-page"
        return httpx.Response(200, json=data)

    cfg = config(api_style="google_gemini", base_url="https://relay.invalid?region=test")
    client = UnifiedLLMClient(cfg, httpx.MockTransport(handle))
    if cycle:
        with pytest.raises(ValueError, match="cursor"):
            client.list_models()
    else:
        assert client.list_models() == ["a", "b"]
    assert client.request_count == 2


def test_web_discovery_and_selection(tmp_path, monkeypatch):
    monkeypatch.setattr("eda_persona_layout.eval.cases.discover_lceda_executable", lambda: None)
    store = ProviderStoreManager(tmp_path / "private" / "providers.json")
    key = "synthetic-credential"

    def handle(req):
        assert req.headers["authorization"] == "Bearer " + key
        if req.url.path == "/error/models":
            return httpx.Response(403, text=key)
        if req.url.path == "/broken/models":
            raise RuntimeError(f"Transport diagnostic with {key}")
        return httpx.Response(200, json={"data": [{"id": n} for n in ["gpt-a", key, "claude-b"]]})

    def factory(cfg):
        return UnifiedLLMClient(cfg, httpx.MockTransport(handle))

    with create_server(
        port=0,
        manager=store,
        client_factory=factory,
        cases_dir=ROOT / "cases",
        output_root=tmp_path / "out",
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False, timeout=30
            ) as client:
                body = config(api_key=key, models=["claude-b", "gpt-small"]).model_dump()
                url = "/api/providers/models"
                draft = {
                    "base_url": "https://relay.invalid",
                    "api_key": key,
                    "model": "",
                    "vendor": "",
                }
                assert client.post(url, json=draft).json() == {"models": ["claude-b", "gpt-a"]}
                ping_empty = client.post("/api/providers/ping", json=draft).json()
                assert ping_empty["ok"] and ping_empty["models"] == ["claude-b", "gpt-a"]
                html = client.get("/").text
                assert 'id="model-picker"' in html and 'id="ping-status"' in html
                assert client.post(url, json=body).json() == {"models": ["claude-b", "gpt-a"]}
                assert not store.load().profiles
                assert client.post("/api/providers", json=body).is_success
                assert client.post(url, json={"name": "relay", "api_key": ""}).json()["models"] == [
                    "claude-b",
                    "gpt-a",
                ]
                bad = client.post(
                    url, json={"name": "relay", "base_url": "https://relay.invalid/error"}
                )
                assert bad.is_error and key not in bad.text
                broken = client.post(
                    url, json={"name": "relay", "base_url": "https://relay.invalid/broken"}
                )
                assert broken.status_code == 502 and key not in broken.text
                assert client.post(
                    url, json={"name": "relay", "base_url": "https://other.invalid"}
                ).is_error
                # This deterministic case does not invoke the model. The selected row
                # must still be attributed correctly and cannot earn an online pass.
                one = {
                    "selections": [{"profile": "relay", "model": "claude-b"}],
                    "case_ids": [CASES[3]],
                }
                result = client.post("/api/eval-saved", json=one).json()
                assert [(m["vendor"], m["model"]) for m in result["models"]] == [
                    ("anthropic", "claude-b")
                ]
                assert result["passed_vendors"] == 0 and key not in json.dumps(result)
                one["selections"][0]["model"] = "absent"
                assert client.post("/api/eval-saved", json=one).is_error
        finally:
            server.shutdown()
            thread.join()


def test_cli_provider_models(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path))
    store = ProviderStoreManager()
    store.add_or_update(config())
    monkeypatch.setattr(UnifiedLLMClient, "list_models", lambda self: ["claude-a", "gpt-b"])
    result = RUN.invoke(app, ["provider-models", "relay", "--filter", "CLAUDE", "--save"])
    assert result.exit_code == 0 and result.output.strip() == "claude-a"
    assert store.load().profiles["relay"].models == ["claude-a"]
    assert [(p.model, p.vendor) for p in store.export_eval_entries()] == [
        ("gpt-small", "openai"),
        ("claude-a", "anthropic"),
    ]


def test_install_skill(tmp_path):
    args = ["install-skill", "--target", "custom", "--dest", str(tmp_path)]
    assert RUN.invoke(app, args).exit_code == 0
    skill = tmp_path / "eda-persona-layout"
    md = skill / "SKILL.md"
    original = md.read_text(encoding="utf8")
    header, body = original.split("---\n")[1:]
    front = yaml.safe_load(header)
    assert front["name"] == skill.name and ".eprj3" in front["description"]
    for command in [
        "wish",
        "boardfit",
        "boardfit-inspect",
        "place",
        "audit",
        "format-check",
        "open-in-eda",
        "live-apply",
        "ui",
    ]:
        assert "eda-persona " + command in body
    assert (skill / "references/workflow_cheatsheet.md").is_file()
    md.write_text("custom", encoding="utf8")
    assert RUN.invoke(app, args).exit_code != 0 and md.read_text() == "custom"
    assert (
        RUN.invoke(app, [*args, "--force"]).exit_code == 0
        and md.read_text(encoding="utf8") == original
    )
    assert RUN.invoke(app, ["install-skill", "--target", "custom"]).exit_code != 0


def test_live_apply_dry_run(tmp_path):
    root = Eprj3IO.write(demo_design(), tmp_path)
    result = RUN.invoke(
        app, ["live-apply", str(root), "--session", "demo-session"], terminal_width=180
    )
    assert result.exit_code == 0 and "dry-run" in result.output
    assert result.output.count("--session demo-session") == 2
    assert "rollbackCommandGroup" in result.output and "drcLeafCount" in result.output


@pytest.mark.parametrize(
    ("placed", "nets", "violations", "ok"),
    [(6, 2, 0, True), (5, 2, 0, False), (6, 0, 0, False), (6, 2, 1, False)],
)
def test_live_results(monkeypatch, placed, nets, violations, ok):
    bridge = LcedaCliBridge("stand-in", dry_run=False)
    values = iter(
        [
            {"placed": placed},
            {
                "componentCount": 6,
                "netCount": nets,
                "ratlineCount": 0,
                "drcLeafCount": violations,
                "ok": True,
            },
        ]
    )

    def invoke(cmd, timeout):
        assert cmd[cmd.index("--session") + 1] == "test"
        return CliExecResult(True, cmd, 0, "", "", False, {"ok": True, "value": next(values)})

    monkeypatch.setattr(bridge, "run_command", invoke)
    a, b = bridge.apply_pcb_placement_live(demo_design(), "test")
    assert (a.ok and b.ok) == ok


def test_acceptance_sync(tmp_path):
    summary = tmp_path / "runs" / "summary.json"
    summary.parent.mkdir()
    acceptance = tmp_path / "ACCEPTANCE.md"
    template = (
        "# Acceptance\n\n"
        "## 三、全球模型厂商兼容性实测矩阵\n\n"
        "| 厂商 | 模型 |\n"
        "| --- | --- |\n"
        "| mock | deterministic |\n\n"
        "## 四、交付记录\n\n保留这一节。\n"
    )
    original = template.replace("\n", "\r\n")
    acceptance.write_bytes(original.encode())
    secret = "synthetic-report-credential"

    def row(vendor, model, passed=True, style="openai_compatible"):
        return {
            "vendor": vendor,
            "model": model,
            "app_version": "0.7.0",
            "api_style": style,
            "reported_models": [model + "-snapshot"],
            "passed_all": passed,
            "passed_cases": 6 if passed else 5,
            "total_cases": 6,
            "total_latency_ms": 0,
            "total_prompt_tokens": 0,
            "total_completion_tokens": 0,
            "model_requests": 0 if style == "mock" else 2,
            "repro_command": secret,
            "api_key": secret,
            "cases": [
                {
                    "case_id": c,
                    "title": c,
                    "kind": "edge" if c.startswith("edge") else "normal",
                    "passed": passed or i > 0,
                    "errors": [secret],
                }
                for i, c in enumerate(CASES)
            ],
        }

    data = {
        "run_id": "test",
        "app_version": "0.7.0",
        "case_ids": CASES,
        "total_vendors": 3,
        "passed_vendors": 2,
        "models": [
            row("OpenAI", "gpt-a", False),
            row("openai", "gpt-b"),
            row("google", "gemini"),
            row("mock", "deterministic", style="mock"),
        ],
    }
    summary.write_text(json.dumps(data), encoding="utf8")
    result = RUN.invoke(app, ["sync-acceptance", str(summary), "--acceptance", str(acceptance)])
    assert result.exit_code == 0 and "2" in result.output
    after = acceptance.read_bytes().decode()
    start = original.index("\r\n|", original.index("## 三、")) + 2
    end = original.index("\r\n\r\n## 四、", start)
    assert after.startswith(original[:start]) and after.endswith(original[end:])
    matrix = after[start : after.index("## 四、", start)]
    assert (
        matrix.count("| openai |") == 1
        and "gpt-b-snapshot" in matrix
        and "runs/openai.json" in matrix
    )
    assert "离线基线" in matrix and secret not in after
    assert (
        sync_model_matrix_to_acceptance(summary, acceptance) == 2
        and acceptance.read_bytes() == after.encode()
    )
    data["case_ids"] = [CASES[0]]
    for m in data["models"]:
        m["cases"] = m["cases"][:1]
    summary.write_text(json.dumps(data), encoding="utf8")
    assert sync_model_matrix_to_acceptance(summary, acceptance) == 0
    partial = acceptance.read_bytes()
    data["case_ids"] = ["case02_stm32_style_transfer"]
    for model in data["models"]:
        model["cases"][0]["case_id"] = data["case_ids"][0]
    summary.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match="outside the current"):
        sync_model_matrix_to_acceptance(summary, acceptance)
    assert acceptance.read_bytes() == partial
