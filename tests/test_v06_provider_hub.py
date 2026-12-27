"""Exercise the v0.6 provider hub with synthetic credentials and offline HTTP."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Thread
from urllib.parse import quote
from uuid import uuid4

import httpx
import pytest
from typer.testing import CliRunner

from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.cli import app
from eda_persona_layout.llm.provider import (
    LLMError,
    ProviderConfig,
    UnifiedLLMClient,
    mask_secret,
    resolve_provider,
)
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.web.server import create_server

CASES = Path(__file__).resolve().parents[1] / "cases"
CASE = "case01_555_breathing_led"


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "private"))
    return ProviderStoreManager()


@pytest.fixture
def profile():
    return ProviderConfig(
        name="私有 / Relay",
        vendor="relay",
        model="small",
        api_style="openai_compatible",
        base_url="https://relay.invalid/custom?q=1",
        full_url=True,
        api_key="sk-" + uuid4().hex,
        api_key_env="HUB_TEST_ENV",
        auth_header="X-Relay-Key",
        auth_prefix="Token ",
        extra_headers={"X-Client": "eda-console"},
    )


def test_store_lifecycle(manager, profile, monkeypatch):
    monkeypatch.setenv("HUB_TEST_ENV", "environment-value")
    assert not manager.load().profiles and manager.get_active() is None
    manager.add_or_update(profile, set_active=True)
    assert resolve_provider("active").api_key == profile.api_key
    assert profile.api_key not in repr(profile)
    assert mask_secret("sk-1234567890abcd") == "sk-****abcd" and mask_secret("abc") == "****"
    assert not mask_secret(None)
    if os.name != "nt":
        assert manager.config_path.stat().st_mode & 0o777 == 0o600
    (info,) = manager.list_profiles()
    assert "api_key" not in info and "extra_headers" not in info
    assert info["has_key"] and info["api_key_masked"] == mask_secret(profile.api_key)
    manager.add_or_update(profile.model_copy(update={"api_key": "", "note": "edited"}))
    assert manager.get_active().note == "edited" and manager.get_active().api_key == profile.api_key
    other = profile.model_copy(update={"name": "第二家", "enabled_for_eval": False})
    manager.add_or_update(other)
    assert manager.set_active(other.name) == other
    assert [p.name for p in manager.export_eval_entries()] == [profile.name]
    assert len(manager.export_eval_entries(False)) == 2
    assert manager.remove(other.name) and manager.get_active() is None
    assert not manager.remove(other.name)
    with pytest.raises(ValueError):
        manager.set_active("absent")
    with pytest.raises(ValueError) as err:
        ProviderConfig.model_validate({**profile.model_dump(), "api_style": profile.api_key})
    assert profile.api_key not in str(err.value)
    manager.config_path.write_text(profile.api_key)
    with pytest.raises(ValueError) as err:
        manager.load()
    assert profile.api_key not in str(err.value)


def test_store_concurrent_writers_and_repo_guard(manager, profile, tmp_path):
    def add(i):
        ProviderStoreManager(manager.config_path).add_or_update(
            profile.model_copy(update={"name": str(i)})
        )

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(add, range(8)))
    assert len(manager.list_profiles()) == 8
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    with pytest.raises(ValueError, match="Git"):
        ProviderStoreManager(repo / "cfg" / "providers.json").add_or_update(profile)
    assert not (repo / "cfg").exists()


def test_protocol_ping_and_errors(profile, monkeypatch, caplog):
    monkeypatch.setenv("HUB_TEST_ENV", "env-fallback")
    caplog.set_level("DEBUG")

    def handle(request):
        assert str(request.url) == profile.base_url and request.method == "POST"
        assert request.headers["x-relay-key"] == "Token " + profile.api_key
        assert (
            request.headers["x-client"] == "eda-console" and "Authorization" not in request.headers
        )
        assert json.loads(request.content)["max_tokens"] == 8
        return httpx.Response(201, json={"choices": [{"message": {"content": "OK"}}]})

    result = UnifiedLLMClient(profile, httpx.MockTransport(handle)).ping()
    assert result.ok and result.status_code == 201 and result.latency_ms > 0

    def timeout(req):
        raise httpx.ReadTimeout(profile.api_key)

    for handler, status in (
        (timeout, None),
        (lambda _: httpx.Response(401, text=profile.api_key), 401),
        (lambda _: httpx.Response(200, text=profile.api_key), 200),
    ):
        client = UnifiedLLMClient(profile, httpx.MockTransport(handler))
        result = client.ping()
        assert not result.ok and result.status_code == status and client.request_count == 1
        assert profile.api_key not in result.model_dump_json()
    with pytest.raises(LLMError) as err:
        client.chat([])
    assert profile.api_key not in str(err.value) and profile.api_key not in caplog.text


@pytest.mark.parametrize(
    ("vendor", "suffix", "path", "header"),
    [
        ("anthropic", "/v1/", "/v1/messages", "x-api-key"),
        ("google", "/v1beta/", "/v1beta/models/small:generateContent", "x-goog-api-key"),
        ("openai", "/v1/", "/v1/chat/completions", "authorization"),
        ("ollama", "/api/", "/api/chat", "authorization"),
    ],
)
def test_smart_roots_and_default_auth(vendor, suffix, path, header, monkeypatch):
    monkeypatch.setenv("HUB_TEST_ENV", "test-token")
    config = resolve_provider(vendor, "small", "https://example.invalid" + suffix, "HUB_TEST_ENV")

    def handle(request):
        assert request.url.path == path
        assert request.headers[header] == (
            "Bearer test-token" if header == "authorization" else "test-token"
        )
        return httpx.Response(401)

    assert UnifiedLLMClient(config, httpx.MockTransport(handle)).ping().status_code == 401


def test_cli_provider_and_saved_matrix(manager, profile, monkeypatch, tmp_path):
    runner = CliRunner()

    def call(*args):
        result = runner.invoke(app, list(args), terminal_width=180)
        assert result.exit_code == 0, (result.output, result.exception)
        assert profile.api_key not in result.output
        return result.output

    call(
        "provider-add",
        "--name",
        profile.name,
        "--vendor",
        "relay",
        "--model",
        "small",
        "--url",
        profile.base_url,
        "--full-url",
        "--api-key",
        profile.api_key,
    )
    call("provider-use", profile.name)
    call("providers")
    second = profile.model_copy(update={"name": "备用", "vendor": "第二家", "api_key": uuid4().hex})
    manager.add_or_update(second)
    manager.add_or_update(
        profile.model_copy(update={"name": "disabled", "enabled_for_eval": False})
    )
    calls = []

    def handle(request):
        calls.append(request)
        token = request.headers.get("authorization") or request.headers["x-relay-key"]
        key = token.split()[-1]
        answer = breathing_light("Test-Board").model_dump_json()
        return httpx.Response(
            200, json={"model": "rev-" + key, "choices": [{"message": {"content": answer}}]}
        )

    original = UnifiedLLMClient.__init__
    monkeypatch.setattr(
        UnifiedLLMClient,
        "__init__",
        lambda self, cfg: original(self, cfg, httpx.MockTransport(handle)),
    )
    assert "ms" in call("provider-test", profile.name)
    report = tmp_path / "report.md"
    call(
        "eval-models",
        "--from-saved",
        "--case",
        CASE,
        "--cases-dir",
        str(CASES),
        "--out",
        str(tmp_path / "runs"),
        "--markdown-out",
        str(report),
        "--skip-official-validate",
    )
    result = json.loads(next((tmp_path / "runs").rglob("summary.json")).read_bytes())
    assert len(calls) == 3 and result["passed_vendors"] == 2
    assert {m["profile_name"] for m in result["models"]} == {profile.name, second.name}
    assert all(
        "--from-saved" in m["repro_command"] and "--only-profile" in m["repro_command"]
        for m in result["models"]
    )
    for f in [report, *(tmp_path / "runs").rglob("*.json")]:
        data = f.read_text("utf8")
        assert profile.api_key not in data and second.api_key not in data
        assert '"api_key":' not in data
    # Explicit active selection calls the saved relay. The historical default stays offline.
    call("wish", "555", "--out", str(tmp_path / "default-wish"))
    assert len(calls) == 3
    call("wish", "555", "--provider", "active", "--out", str(tmp_path / "active-wish"))
    call(
        "run-cases",
        "--provider",
        "active",
        "--case",
        CASE,
        "--cases-dir",
        str(CASES),
        "--out",
        str(tmp_path / "suite"),
        "--skip-official-validate",
    )
    call(
        "eval-models",
        "--provider",
        "active",
        "--case",
        CASE,
        "--cases-dir",
        str(CASES),
        "--out",
        str(tmp_path / "active-matrix"),
        "--markdown-out",
        str(tmp_path / "active.md"),
        "--skip-official-validate",
    )
    assert len(calls) == 6 and "--provider active" in (tmp_path / "active.md").read_text("utf8")
    call("provider-remove", profile.name)
    assert manager.get_active() is None


def test_local_server(manager, profile, tmp_path, monkeypatch):
    # The Web suite is self-contained even on machines with the official CLI installed.
    monkeypatch.setattr("eda_persona_layout.eval.cases.discover_lceda_executable", lambda: None)

    def factory(cfg):
        def handle(req):
            assert req.headers["x-relay-key"] == "Token " + profile.api_key
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": breathing_light("Hub").model_dump_json()}}]
                },
            )

        return UnifiedLLMClient(cfg, httpx.MockTransport(handle))

    root = tmp_path / "web"
    with create_server(
        port=0, output_root=root, cases_dir=CASES, manager=manager, client_factory=factory
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False, timeout=30
            ) as client:
                assert "许愿式硬件工作台" in client.get("/").text
                for asset in ("/style.css", "/app.js"):
                    assert client.get(asset).is_success
                assert client.get("/api/providers").json()["presets"]
                assert client.get("/api/presets").json()["cases"]
                assert client.post("/api/providers", json=profile.model_dump()).is_success
                path = "/api/providers/" + quote(profile.name, safe="")
                assert client.post(path + "/activate", json={}).is_success
                r = client.get("/api/providers")
                assert profile.api_key not in r.text and r.json()["active_profile"] == profile.name
                assert (
                    r.json()["profiles"][0]["has_key"] and "api_key" not in r.json()["profiles"][0]
                )
                edit = profile.model_dump(exclude={"extra_headers"})
                assert client.post(
                    "/api/providers", json={**edit, "api_key": "", "note": "updated"}
                ).is_success
                assert client.post(path + "/test", json={}).json()["ok"]
                assert (
                    client.get("/api/providers", headers={"Host": "invalid.example"}).status_code
                    == 403
                )
                assert (
                    client.delete(path, headers={"Origin": "https://invalid.example"}).status_code
                    == 403
                )
                for source in ("mock", "active"):
                    r = client.post(
                        "/api/wish",
                        json={"wish_text": "555呼吸灯", "provider": source},
                        timeout=120,
                    ).json()
                    assert r["ok"] and r["metrics"]["overall_score"] > 0
                    assert {t["agent"] for t in r["traces"]} == {
                        "Architect",
                        "Schematic",
                        "Placement",
                        "Critic",
                    }
                    assert set(r["critic_report"]["summary_by_severity"]) == {
                        "P0",
                        "P1",
                        "P2",
                        "P3",
                    }
                    for key in (
                        "sch_preview",
                        "pcb_preview",
                        "enclosure_preview",
                        "enclosure_shell",
                        "workflow_trace",
                    ):
                        assert client.get(r["previews"][key]).is_success
                # Reject both an outside file and an unpublished file under the same output root.
                unpublished = root / "other.json"
                unpublished.write_text("{}")
                for target in (
                    "../private/providers.json",
                    str(manager.config_path),
                    str(unpublished),
                ):
                    assert client.get("/api/artifact", params={"path": target}).status_code == 403
                report = client.post(
                    "/api/eval-saved", json={"profiles": [profile.name], "case_ids": [CASE]}
                ).json()
                assert report["models"][0]["passed_all"] and profile.api_key not in json.dumps(
                    report
                )
                assert client.post("/api/eval-saved", json={"profiles": []}).status_code == 400
                assert client.delete(path).is_success and client.delete(path).status_code == 404
                assert not client.get("/api/providers").json()["profiles"]
        finally:
            server.shutdown()
            thread.join()
