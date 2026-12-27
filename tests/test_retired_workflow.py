"""Negative API and compatibility coverage. Only synthetic settings and loopback HTTP."""

import json
from importlib.util import find_spec
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_v10_routing_workspace_desktop import serving
from typer.testing import CliRunner

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.cli import app
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.llm.settings import AppSettings, AppSettingsManager, RoleRoutingConfig
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.web.workspace import migrate_copy_metadata

ROLES = ("architect", "schematic", "placement", "critic")
FORMER = "style_profiler"


def test_removed_commands_and_python_paths(tmp_path):
    runner = CliRunner()
    help_text = runner.invoke(app, ["--help"], terminal_width=180).output
    wish = runner.invoke(app, ["wish", "--help"], terminal_width=180).output
    assert "boardfit" in help_text and "--provider" in wish
    out = tmp_path / "no-output"
    for command in ("profile-list", "profile-extract", "restyle", "diff-learn"):
        assert command not in help_text
        assert runner.invoke(app, [command, str(tmp_path), "--out", str(out)]).exit_code == 2
    for option in ("--ref", "--profile"):
        assert option not in wish
        args = ["wish", "555", option, str(tmp_path), "--out", str(out)]
        assert runner.invoke(app, args).exit_code == 2
    assert not out.exists()
    for module in ("learner", "profiler"):
        assert find_spec("eda_persona_layout.persona." + module) is None
    client = UnifiedLLMClient(resolve_provider("mock"))
    with pytest.raises(ValueError):
        HardwareWorkflowOrchestrator(client, role_clients={FORMER: client})
    with pytest.raises(ValueError):
        HardwareWorkflowOrchestrator(client, role_models={FORMER: "unused"})
    with pytest.raises(TypeError):
        HardwareWorkflowOrchestrator(client).run_upgrade(
            tmp_path, out, reference_projects=[tmp_path]
        )


def test_strict_settings_preserve_other_bindings(tmp_path):
    store = AppSettingsManager(tmp_path / "settings.json")

    def ref(model):
        return {"profile": "lab", "model": model}

    bindings = {role: ref(role) for role in ROLES}
    valid = {
        "execution_mode": "role_routing",
        "reasoning_effort": "high",
        "default_model": ref("main"),
        "fallback_models": [ref("first"), ref("second")],
        "role_models": bindings,
        "max_repair_rounds": 2,
        "lceda_edition": "international",
    }
    old = {**valid, "role_models": {**bindings, FORMER: ref("retired")}}
    original = json.dumps(old).encode()
    store.config_path.write_bytes(original)
    assert store.load() == AppSettings.model_validate(valid)
    assert store.config_path.read_bytes() == original
    with pytest.raises(ValidationError):
        RoleRoutingConfig.model_validate(old["role_models"])
    with pytest.raises(ValidationError):
        AppSettings.model_validate(old)
    store.save_effort("low")
    assert store.load() == AppSettings.model_validate({**valid, "reasoning_effort": "low"})
    assert FORMER not in json.loads(store.config_path.read_bytes())["role_models"]
    old["role_models"]["unknown"] = None
    store.config_path.write_text(json.dumps(old))
    with pytest.raises(ValueError, match="Invalid settings"):
        store.load()


def test_loopback_routes_and_input_rejection(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    manager = ProviderStoreManager()
    personal = manager.config_path.with_name("personal_style.json")
    personal.parent.mkdir(exist_ok=True)
    personal.write_bytes(b"must not be opened")
    reference = tmp_path / "archived"
    reference.mkdir()
    marker = reference / "template.json"
    marker.write_text('{"profile_name": "old"}')
    opened = []
    original = Path.open

    def watch(path, *args, **kwargs):
        if path == personal or path.is_relative_to(reference):
            opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", watch)
    clients = []

    def factory(config):
        clients.append(config.model)
        return UnifiedLLMClient(config)

    with serving(
        output_root=root, manager=manager, client_factory=factory, offline_models=True
    ) as http:
        http.headers["Origin"] = str(http.base_url).rstrip("/")
        assert http.get("/api/status").is_success
        for method, route in [
            ("GET", "style/personal"),
            ("PUT", "style/personal"),
            ("POST", "style/extract"),
            ("POST", "style/learn-from-edit"),
            ("POST", "style/learn-apply"),
            ("POST", "style/learn-undo"),
            ("POST", "style/reset"),
            ("POST", "restyle"),
        ]:
            body = (
                {}
                if method == "GET"
                else {"json": {"project_paths": [str(reference)], "save": True}}
            )
            assert http.request(method, "/api/" + route, **body).status_code == 404
        assert http.post("/api/settings", json={"role_models": {FORMER: None}}).status_code == 400
        assert not clients
        request = {"wish_text": "单极点 RC 低通", "model_mode": "mock", "include_enclosure": False}
        run = http.post("/api/wish", json=request).raise_for_status().json()
        assert run["ok"] and clients == ["deterministic"]
        rid = run["run_id"]
        run_path = "/api/runs/" + rid
        chat = {"run_id": rid, "message": "解释电源", "model_mode": "mock"}
        for field, value in [
            ("reference_projects", [str(reference)]),
            ("personal_style", {}),
            ("use_personal_style", False),
            ("use_personal_style", True),
            ("once", {}),
        ]:
            with pytest.raises(ValidationError):
                DesignBrief(wish_text="555", **{field: value})
            for path, body in [
                ("/api/wish", request),
                ("/api/run", request),
                ("/api/chat", chat),
                (run_path + "/chat", chat),
                (run_path + "/revise", chat),
                (run_path + "/change-plan/preview", chat),
                (run_path + "/rollback", chat),
            ]:
                response = http.post(path, json={**body, field: value})
                assert response.status_code == 400 and "不支持的字段" in response.json()["error"]
        assert clients == ["deterministic"]
        assert (
            http.post("/api/wish", json={**request, "style_preset": str(marker)}).status_code == 400
        )
        assert clients == ["deterministic"]
        assert len(http.get("/api/runs").json()["runs"]) == 1
        assert http.get(run_path).json()["turn_count"] == 1
    assert not opened
    with original(personal, "rb") as handle:
        assert handle.read() == b"must not be opened"


def test_migration_through_restore_and_chat(tmp_path):
    root = tmp_path / "runs"
    old = {"profile": "missing", "model": "retired-model"}
    manager = ProviderStoreManager(tmp_path / "cfg" / "providers.json")
    settings = manager.config_path.with_name("settings.json")
    settings.parent.mkdir()
    settings.write_text(
        json.dumps(
            {
                "role_models": {
                    FORMER: old,
                    "architect": {"profile": "mock", "model": "deterministic"},
                },
                "execution_mode": "role_routing",
            }
        )
    )
    settings_bytes = settings.read_bytes()
    calls = []

    def factory(config):
        calls.append(config.model)
        return UnifiedLLMClient(config)

    opts = {"output_root": root, "manager": manager, "client_factory": factory}
    with serving(**opts) as http:
        run = (
            http.post("/api/wish", json={"wish_text": "555", "model_mode": "role_routing"})
            .raise_for_status()
            .json()
        )
        assert run["ok"] and calls == ["deterministic"]
        assert tuple(run["role_models"]) == ROLES
        folder = Path(run["output_dir"])
        assert not (folder / "style_profile.json").exists()
        endpoint = "/api/runs/" + run["run_id"]
    history = folder / "chat_history.json"
    saved = json.loads(history.read_bytes())
    answer = saved["messages"][-1]
    answer["role_models"][FORMER] = "retired-model"
    answer["reasoning"]["reasoning_roles"][FORMER] = old
    answer["content"] = answer["content"].replace(
        "Architect(", "Style Profiler(retired-model) → Architect("
    )
    live = answer["live_summary"]
    live.update(stage_index=5, total_stages=5)
    live["role_models"][FORMER] = "retired-model"
    live["events"].insert(0, {"type": "phase_start", "agent": "Style Profiler"})
    history.write_text(json.dumps(saved))
    summary = folder / "ui_summary.json"
    ref = str(tmp_path / "absent")
    summary.write_text(
        json.dumps(
            {
                **json.loads(summary.read_bytes()),
                "style_preset": ref,
                "reference_projects": [ref],
                "use_personal_style": True,
            }
        )
    )
    trace = folder / "workflow_trace.json"
    frozen = trace.read_bytes()
    with serving(**opts) as http:
        data = http.get(endpoint).raise_for_status().json()
        assert data["style_preset"] == "modular_netlabel"
        assert data["live_summary"]["total_stages"] == data["live_summary"]["stage_index"] == 4
        assert "Architect(" in data["assistant_summary"]
        ask = (
            http.post(endpoint + "/chat", json={"message": "有多少器件？", "chat_mode": "ask"})
            .raise_for_status()
            .json()
        )
        assert ask["messages"][-1]["live_summary"]["total_stages"] == 1
        revised = (
            http.post(endpoint + "/revise", json={"message": "保持原板框"})
            .raise_for_status()
            .json()
        )
        assert revised["ok"] and revised["revision"] == 2
        for obj in (
            data,
            ask,
            revised,
            json.loads(history.read_bytes()),
            json.loads(summary.read_bytes()),
        ):
            assert all(
                word not in json.dumps(obj)
                for word in (
                    FORMER,
                    "Style Profiler",
                    "retired-model",
                    "use_personal_style",
                    "reference_projects",
                )
            )
    assert calls == ["deterministic"] * 3
    assert trace.read_bytes() == frozen and settings.read_bytes() == settings_bytes


def test_old_sidecars_are_not_cloned_into_new_revisions():
    trace = {
        "traces": [
            {"agent": "Style Profiler", "step_index": 1},
            {"agent": "Architect", "step_index": 2},
        ],
        "provider_info": {"role_models": {FORMER: "obsolete", "architect": "main"}},
    }
    snapshot = {
        "metadata": {
            "style_profile": {
                "profile_name": "personal",
                "wiring_style": "hybrid",
                "preferred_lcsc_parts": {"old": "part"},
            },
            "routing": {"tracks": [1]},
        }
    }
    files = {
        Path("workflow_trace.json"): json.dumps(trace).encode(),
        Path("style_profile.json"): b"obsolete",
        Path("design_snapshot.json"): json.dumps(snapshot).encode(),
        Path("board/board.epcb2"): b"unchanged",
    }
    migrate_copy_metadata(files)
    assert Path("style_profile.json") not in files
    assert json.loads(files[Path("workflow_trace.json")]) == {
        "traces": [{"agent": "Architect", "step_index": 1}],
        "provider_info": {"role_models": {"architect": "main"}},
    }
    metadata = json.loads(files[Path("design_snapshot.json")])["metadata"]
    assert metadata["style_profile"] == {"profile_name": "archived", "wiring_style": "hybrid"}
    assert (
        metadata["routing"] == {"tracks": [1]} and files[Path("board/board.epcb2")] == b"unchanged"
    )
    once = files.copy()
    migrate_copy_metadata(files)
    assert files == once
