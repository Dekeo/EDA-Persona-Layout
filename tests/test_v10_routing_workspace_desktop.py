import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from eda_persona_layout import desktop
from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.cli import app
from eda_persona_layout.core.models import ComponentSpec, PinDef, origin
from eda_persona_layout.critic.electrical_audit import run_electrical_audit
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge
from eda_persona_layout.llm.provider import ProviderConfig, UnifiedLLMClient
from eda_persona_layout.llm.settings import (
    AppSettings,
    AppSettingsManager,
    ModelRef,
    resolve_model_config,
)
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.web.server import create_server


@pytest.mark.parametrize(
    ("ref", "name", "flag", "downstream", "expected"),
    [
        ("F1", "series protection", False, "VBUS", set()),
        ("fu2A", "series protection", False, "USB_VBUS", {"E2_SERIES_SHORT"}),
        ("F1", "保险丝", False, "USB_VBUS", {"E2_SERIES_SHORT"}),
        ("D2", "防反接", False, "VBUS", set()),
        ("D3", "series protection", True, "VBUS", set()),
        ("F1", "ESD TVS clamp", True, "VBUS", {"E5_PROTECTION_NO_GND"}),
        ("D1", "TVS", False, "GND", set()),
    ],
)
def test_series_and_shunt_protection(ref, name, flag, downstream, expected):
    design = breathing_light("FuseBoard").to_design()
    part = ComponentSpec(
        designator=ref,
        name=name,
        role="protection",
        package="test",
        sch_pos=origin(),
        pcb_pos=origin(),
        width_mm=1,
        footprint_depth_mm=1,
        is_series_passive=flag,
        pins=[
            PinDef(number="1", name="IN", net="USB_VBUS"),
            PinDef(number="2", name="OUT", net=downstream),
        ],
    )
    design.components = [part]
    design.nets = []
    design.power_rails = []
    assert {f.code for f in run_electrical_audit(design)} == expected


@pytest.fixture
def providers(tmp_path):
    manager = ProviderStoreManager(tmp_path / "private" / "providers.json")
    cfg = ProviderConfig(
        name="relay",
        vendor="qwen",
        model="qwen-main",
        api_style="openai_compatible",
        base_url="https://relay.invalid",
        api_key="private-test-token",
        note="note private-test-token",
        models=["qwen-main", "deepseek-a"],
    )
    manager.add_or_update(cfg)
    return manager


def test_private_settings(tmp_path, monkeypatch, providers):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(providers.config_path.parent))
    manager = AppSettingsManager()
    assert manager.load() == AppSettings()
    assert manager.config_path == providers.config_path.with_name("settings.json")
    ref = ModelRef(profile="relay", model="deepseek-other")
    settings = AppSettings(
        default_model=ref, fallback_models=[ModelRef(profile="mock", model="deterministic")]
    )
    manager.save(settings)
    assert AppSettingsManager().load() == settings
    raw = manager.config_path.read_text("utf-8")
    assert "private-test-token" not in raw and "api_key" not in raw
    inferred = resolve_model_config(ref, providers)
    assert (inferred.vendor, inferred.model, inferred.api_key) == (
        "deepseek",
        "deepseek-other",
        "private-test-token",
    )
    assert providers.load().profiles["relay"].model == "qwen-main"
    assert manager.resolve_model_config(settings.fallback_models[0], providers).api_style == "mock"
    with pytest.raises(ValueError):
        resolve_model_config(ModelRef(profile="unknown", model="m"), providers)
    with pytest.raises(ValidationError):
        AppSettings.model_validate({"default_model": {**ref.model_dump(), "api_key": "secret"}})


def test_phase_labels_and_fallback_after_three_invalid_plans(tmp_path, providers):
    failed = UnifiedLLMClient(
        providers.load().profiles["relay"],
        httpx.MockTransport(
            lambda request: httpx.Response(
                200, json={"choices": [{"message": {"content": "invalid"}}]}
            )
        ),
    )
    backup = UnifiedLLMClient(
        resolve_model_config(ModelRef(profile="mock", model="deterministic"), providers)
    )
    flow = HardwareWorkflowOrchestrator(
        failed,
        critic_client=backup,
        fallback_clients=[backup],
        role_models={"architect": "primary label"},
    )
    events = []
    result = flow.run_wish(
        DesignBrief(wish_text="555"), tmp_path / "output", on_event=events.append
    )
    assert result.ok and failed.request_count == 3
    assert result.critic_report.llm_review_notes == ['{"review": "Offline deterministic review"}']
    phases = {e["agent"]: e["role_models"] for e in events if e["type"] == "phase_start"}
    assert phases["Architect"]["architect"] == "primary label"
    assert phases["Schematic"]["architect"] == "mock / deterministic"
    assert phases["Critic"] == result.provider_info["role_models"]
    assert [e["to_model"] for e in events if e["type"] == "llm_fallback"] == ["deterministic"]


@contextmanager
def serving(**kwargs):
    with create_server(port=0, **kwargs) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}", timeout=120, trust_env=False
            ) as client:
                yield client
        finally:
            server.shutdown()
            thread.join()


def test_offline_ui_blocks_profiles_before_client_construction(tmp_path, providers):
    attempts = []

    def factory(cfg):
        attempts.append(cfg.api_style)
        raise ValueError("禁止实例化供应商客户端")

    providers.set_active("relay")
    root = tmp_path / "offline"
    with serving(
        manager=providers, output_root=root, client_factory=factory, offline_models=True
    ) as http:
        assert http.get("/api/status").json()["offline_models"] is True
        for path in ("providers/models", "providers/ping", "providers/relay/test", "eval-saved"):
            r = http.post("/api/" + path, json={"name": "relay"})
            assert r.status_code == 403 and r.json()["code"] == "offline_models"
        for mode in ("single", "role_routing", "active"):
            r = http.post("/api/wish", json={"model_mode": mode, "wish": "555"})
            assert r.status_code == 403 and r.json()["code"] == "offline_models"
        draft = http.post("/api/boardfit/open", json={"template": "single"}).json()
        local = http.post(
            "/api/boardfit/plan",
            json={"draft": draft["id"], "text": "按单灯模板定位按键", "model": "mock"},
        )
        assert local.status_code == 200 and local.json()["model"] == "Mock"
    assert not attempts and not (root / "evaluations").exists()


def test_routing_and_workspace(tmp_path, providers, monkeypatch):
    requests = []

    def upstream(request):
        model = json.loads(request.content)["model"]
        requests.append(model)
        if model == "qwen-main":
            return httpx.Response(429)
        if model == "qwen-timeout":
            raise httpx.ReadTimeout("timeout")
        if model == "bad-advisor":
            return httpx.Response(401)
        answer = (
            breathing_light("Routed555").model_dump_json()
            if model.startswith("deepseek")
            else "review by " + model
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    def factory(cfg):
        return UnifiedLLMClient(cfg, httpx.MockTransport(upstream))

    def ref(model):
        return {"profile": "relay", "model": model}

    opened = []

    def open_eda(self, cmd):
        opened.append(cmd)
        raise OSError("unavailable")

    monkeypatch.setattr(LcedaCliBridge, "run_command", open_eda)
    monkeypatch.chdir(tmp_path)
    selected = iter([str(tmp_path), None])
    args = {"manager": providers, "output_root": tmp_path / "default", "client_factory": factory}
    saved = tmp_path / "保存"
    with serving(**args, pick_directory=lambda _: next(selected)) as client:
        initial = client.get("/api/settings").json()
        assert (
            initial["effective_output_root"]
            == initial["default_output_root"]
            == str(args["output_root"])
        )
        assert initial["model_catalog"] == [
            {
                "profile": "relay",
                "vendor": "qwen",
                "note": "note [REDACTED]",
                "is_active": False,
                "models": ["qwen-main", "deepseek-a"],
            }
        ]
        local = client.post("/api/settings", json={"output_root": "drafts"})
        assert local.json()["effective_output_root"] == str(tmp_path / "drafts")
        assert client.post("/api/pick-directory").json() == {
            "path": str(tmp_path),
            "cancelled": False,
        }
        assert client.post("/api/pick-directory").json() == {"path": None, "cancelled": True}
        for invalid in (
            {"output_root": "../elsewhere"},
            {"output_root": str(providers.config_path)},
            {"max_repair_rounds": 6},
        ):
            assert client.post("/api/settings", json=invalid).status_code == 400
        settings = {
            "execution_mode": "role_routing",
            "output_root": str(saved),
            "default_model": ref("deepseek-default"),
            "fallback_models": [ref("qwen-timeout"), ref("deepseek-backup")],
            "role_models": {
                "architect": ref("qwen-main"),
                "critic": ref("qwen-review"),
                "placement": ref("bad-advisor"),
                "schematic": ref("schematic"),
            },
            "auto_open_in_eda": True,
            "max_repair_rounds": 2,
        }
        resp = client.post("/api/settings", json=settings)
        assert resp.json() == client.get("/api/settings").json()
        assert resp.json()["effective_output_root"] == str(saved)
        status = client.get("/api/status").json()
        assert status["desktop_mode"] and status["execution_mode"] == "role_routing"
        assert status["role_models"]["critic"] == "relay / qwen-review"
        run = client.post(
            "/api/wish", json={"wish_text": "555", "model_mode": "role_routing"}
        ).json()
        assert run["ok"] and run["saved_root"] == str(saved)
        assert run["open_warning"] and opened[-1][-1] == run["artifacts"]["eprj3"]
        info = run["provider_info"]
        assert info["model"] == "deepseek-backup" and info["critic_model"] == "qwen-review"
        assert run["role_models"] == info["role_models"] == run["live_summary"]["role_models"]
        assert run["role_models"]["architect"] == "relay / deepseek-backup"
        assert run["critic_report"]["llm_review_notes"] == ["review by qwen-review"]
        by_agent = {t["agent"]: t["details"] for t in run["traces"]}
        assert list(by_agent) == ["Architect", "Schematic", "Placement", "Critic"]
        assert set(requests) == {
            "qwen-main",
            "qwen-timeout",
            "deepseek-backup",
            "qwen-review",
            "schematic",
            "bad-advisor",
        }
        assert run["live_summary"]["total_stages"] == run["live_summary"]["stage_index"] == 4
        assert by_agent["Schematic"]["advisor_note"] == "review by schematic"
        assert "不可用" in by_agent["Placement"]["advisor_note"]
        events = [e for e in run["live_summary"]["events"] if e["type"] == "llm_fallback"]
        assert [(e["from_model"], e["to_model"]) for e in events] == [
            ("qwen-main", "qwen-timeout"),
            ("qwen-timeout", "deepseek-backup"),
        ]
        assert requests.count("qwen-main") == requests.count("qwen-timeout") == 3

        other = tmp_path / "本次"
        single = client.post(
            "/api/wish",
            json={
                "model_mode": "single",
                **ref("deepseek-direct"),
                "output_root": str(other),
                "wish_text": "555",
            },
        ).json()
        assert single["ok"] and single["saved_root"] == str(other)
        assert (
            single["provider_info"]["model"] == "deepseek-direct" and providers.get_active() is None
        )
        assert Path(single["project_dir"]).is_relative_to(other)
        legacy = client.post(
            "/api/wish", json={"wish_text": "555", "output_root": str(other)}
        ).json()
        assert legacy["ok"] and legacy["provider_info"]["vendor"] == "mock"
        for item in (single, run):
            assert client.get(item["previews"]["pcb_preview"]).is_success
            assert client.get("/api/download-project", params={"id": item["run_id"]}).is_success
        assert (
            client.post("/api/open-project", json={"project_dir": str(tmp_path)}).status_code == 403
        )
        folder = Path(run["output_dir"])
        (folder / "private.json").write_text("{}")
        for key in (
            str(providers.config_path),
            run["run_id"] + "/private.json",
            "../sch_preview.svg",
            str(folder / "pcb_preview.svg"),
        ):
            assert client.get("/api/artifact", params={"path": key}).status_code == 403
        assert client.get("/api/runs/" + run["run_id"]).json() == run
    with serving(**args) as client:
        history = client.get("/api/runs").json()["runs"]
        assert [(r["id"], r["title"]) for r in history] == [(run["run_id"], "Routed555")]
        recovered = client.get("/api/runs/" + run["run_id"]).json()
        for name in ("traces", "critic_report", "role_models", "metrics", "previews"):
            assert recovered[name] == run[name]
        assert client.get(recovered["previews"]["sch_preview"]).is_success
        assert (
            client.get(
                "/api/artifact", params={"path": run["run_id"] + "/private.json"}
            ).status_code
            == 403
        )


def test_picker_unavailable_and_history_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setitem(sys.modules, "tkinter", None)
    for i in range(32):
        folder = tmp_path / str(i)
        folder.mkdir()
        trace = folder / "workflow_trace.json"
        trace.write_text('{"traces":[],"ok":true,"exit_code":0}')
        (folder / "critic_report.json").write_text('{"passed":true,"exit_code":0}')
        os.utime(trace, (1000 + i, 1000 + i))
    with serving(output_root=tmp_path) as client:
        resp = client.post("/api/pick-directory")
        assert resp.status_code == 501 and "目录" in resp.json()["error"]
        assert [r["id"] for r in client.get("/api/runs").json()["runs"]] == [
            str(i) for i in range(31, 1, -1)
        ]


def test_desktop_missing_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)
    with pytest.raises(RuntimeError, match="uv pip install pywebview"):
        desktop.launch_desktop_app()


def test_desktop_cli_window_and_shutdown(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    windows = []

    def create_window(title, url, **size):
        windows.append((title, url, size))

        def dialog(kind, directory):
            assert kind == 42 and directory == str(tmp_path)
            return (str(tmp_path),)

        return SimpleNamespace(create_file_dialog=dialog)

    def start():
        title, url, size = windows[0]
        assert title == "BoardFit AI" and size == {"width": 900, "height": 700}
        with httpx.Client(base_url=url, trust_env=False) as client:
            assert client.get("/api/status").json()["desktop_mode"]
            assert client.post("/api/pick-directory").json()["path"] == str(tmp_path)

    monkeypatch.setitem(
        sys.modules,
        "webview",
        SimpleNamespace(create_window=create_window, start=start, FOLDER_DIALOG=42),
    )
    result = CliRunner().invoke(
        app,
        [
            "desktop",
            "--output-root",
            str(tmp_path),
            "--cases-dir",
            str(tmp_path),
            "--width",
            "900",
            "--height",
            "700",
        ],
    )
    assert result.exit_code == 0, result.exception
    with httpx.Client(trust_env=False) as client, pytest.raises(httpx.ConnectError):
        client.get(windows[0][1])
