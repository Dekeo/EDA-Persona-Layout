"""Exercise the real extension registry, prompt construction and concurrent loopback API."""

import json
import os
import stat
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event, Lock
from types import SimpleNamespace

import httpx
import pytest
from test_v10_routing_workspace_desktop import serving
from typer.testing import CliRunner

from eda_persona_layout import resources, skill_install
from eda_persona_layout.agents import orchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.topologies import rc_low_pass
from eda_persona_layout.cli import app
from eda_persona_layout.extensions import plugins, skills
from eda_persona_layout.extensions.registry import HAND, POWER
from eda_persona_layout.llm.provider import UnifiedLLMClient, resolve_provider
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.web import server

PLUGINS = "/api/extensions/plugins"
SKILLS = "/api/extensions/skills"


@pytest.fixture
def client(tmp_path):
    assert Path(os.environ["EDA_PERSONA_CONFIG_DIR"]).is_relative_to(tmp_path)
    with serving(output_root=tmp_path / "runs") as http:
        yield http


def post(client, url, **body):
    response = client.post(url, json=body)
    assert response.is_success, response.text[:600]
    return response.json()


def reject(response):
    assert response.status_code == 400, response.text[:600]
    assert response.json()["error"]


def bundle(folder):
    folder.mkdir()
    (folder / "plugin.json").write_text(
        json.dumps(
            {
                "id": "studio-probe",
                "name": "Probe",
                "version": "1.2.0",
                "skills": ["skills/probe"],
                "style_presets": ["preset.json"],
                "price_tables": ["cost.json"],
            }
        )
    )
    skill = folder / "skills" / "probe"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: Probe\nroles:\n  - critic\n---\nprobe_hint")
    (folder / "preset.json").write_text(
        '{"profile_name":"probe_style","module_gap_mm":18,"preferred_passive_package":"0805"}'
    )
    (folder / "cost.json").write_text(
        json.dumps(
            [
                {
                    "lcsc_part": "C100",
                    "source": "probe",
                    "currency": "CNY",
                    "valid_until": "2030-01-01",
                    "tiers": [[1, "0.10"]],
                    "moq": 10,
                    "pack_multiple": 1,
                }
            ]
        )
    )
    return folder


def test_discovery_skill_crud_budget_and_bundled_host(client, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert {item["id"] for item in client.get(PLUGINS).json()["builtin"]} == {
        "builtin-eda-cli",
        "builtin-stm32-firmware",
        "builtin-spice-sim",
        "builtin-step-assembly",
    }
    data = client.get(SKILLS).json()
    assert {item["id"]: item["effective_enabled"] for item in data["skills"]} == {
        POWER: True,
        HAND: False,
    }
    assert {h["target"] for h in data["hosts"]} == {"codex", "claude", "antigravity"}
    assert data["active_budget_chars"] == 4000
    reject(client.delete(f"{SKILLS}/{POWER}"))
    reject(client.delete(f"{PLUGINS}/builtin-eda-cli"))
    reject(client.post(PLUGINS + "/toggle", json={"id": "builtin-spice-sim", "enabled": False}))
    post(client, SKILLS + "/toggle", id=HAND, enabled=True)
    assert HAND in skills.collect_active_skill_context("critic")[1]
    folder = tmp_path / "my-rules"
    folder.mkdir()
    document = "---\nname: Check\ndescription: Header only\nversion: 2.0\n---\nUse probes."
    (folder / "SKILL.md").write_text(document)
    post(client, SKILLS + "/import", path=str(folder))
    detail = client.get(SKILLS + "/my-rules").json()
    assert detail["content"] == document and detail["chars"] == len("Use probes.")
    assert detail["roles"] == ["architect"] and detail["source"] == "user"
    assert "Header only" not in skills.collect_active_skill_context("architect")[1]
    assert "Use probes." not in skills.collect_active_skill_context("critic")[1]
    reject(client.post(SKILLS + "/import", json={"path": str(folder)}))
    post(
        client,
        SKILLS + "/create",
        id="test-rule",
        name="rule",
        roles=["architect"],
        body="x" * 5000,
    )
    assert len(skills.collect_active_skill_context("architect")[1]) == 4000
    assert client.get(SKILLS).json()["active_chars"]["architect"] == 4000
    for key in ("test-rule", "my-rules"):
        post(client, SKILLS + "/toggle", id=key, enabled=False)
        assert not skills.get_skill(key)["effective_enabled"]
        assert client.delete(f"{SKILLS}/{key}").is_success
        reject(client.get(f"{SKILLS}/{key}"))
    destination = tmp_path / "hosts"
    post(client, SKILLS + "/install-host", target="custom", dest=str(destination))
    installed = destination / "eda-persona-layout" / "SKILL.md"
    assert installed.is_file()
    installed.write_text("old")
    reject(
        client.post(
            SKILLS + "/install-host",
            json={"target": "custom", "dest": str(destination), "force": False},
        )
    )
    post(client, SKILLS + "/install-host", target="custom", dest=str(destination))
    assert installed.read_text("utf8") != "old"
    for item in data["hosts"]:
        post(client, SKILLS + "/install-host", target=item["target"])
    assert all(h["installed"] for h in client.get(SKILLS).json()["hosts"])


def test_relocated_wheel_host_skill(tmp_path, monkeypatch):
    root = tmp_path / "target"
    source = root / "share" / skill_install.NAME / "skills" / skill_install.NAME
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text("from installed wheel")
    monkeypatch.delenv("EDA_PERSONA_SKILL_DIR", raising=False)
    monkeypatch.setattr(resources, "__file__", str(root / "eda_persona_layout" / "resources.py"))
    root_package = SimpleNamespace(locate_file=root.joinpath, files=[])
    monkeypatch.setattr(resources, "distribution", lambda name: root_package)
    host = skills.install_bundled_skill("custom", tmp_path / "external")
    assert (host / "SKILL.md").read_text() == "from installed wheel"


def test_wheel_case_directory_from_record_in_workbench(tmp_path, monkeypatch):
    site = tmp_path / "env" / "Lib" / "site-packages"
    site.mkdir(parents=True)
    case_id = "case01_555_breathing_led"
    record = Path("../../share") / resources.PACKAGE_NAME / "cases" / case_id / "case.json"
    case = site / record
    case.parent.mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "cases" / case_id / "case.json"
    case.write_bytes(source.read_bytes())
    package = SimpleNamespace(locate_file=site.joinpath, files=[record])
    monkeypatch.setattr(resources, "distribution", lambda name: package)
    monkeypatch.setattr(resources, "__file__", str(site / "eda_persona_layout" / "resources.py"))
    monkeypatch.chdir(tmp_path)
    with serving(output_root=tmp_path / "runs") as client:
        cases = client.get("/api/presets").json()["cases"]
        assert [c["case_id"] for c in cases] == [case_id]


def test_real_agent_messages_and_trace_follow_next_run(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-local")
    calls = []

    def handle(request):
        messages = json.loads(request.content)["messages"]
        calls.append(messages[0])
        answer = "review" if "audit" in messages[-1]["content"] else rc_low_pass().model_dump_json()
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    client = UnifiedLLMClient(resolve_provider("openai"), httpx.MockTransport(handle))
    workflow = orchestrator.HardwareWorkflowOrchestrator(client, client)
    skills.create_custom_skill(
        "trace-me", "设计规则", "metadata-only", ["architect", "critic"], "TRACE_23_HINT"
    )
    skills.create_custom_skill("review-me", "复核", "", ["critic"], "ONLY_FOR_CRITIC")
    for enabled in (True, False):
        calls.clear()
        skills.set_skill_enabled("trace-me", enabled)
        folder = tmp_path / str(enabled)
        result = workflow.run_wish(
            DesignBrief(wish_text="RC 低通", include_enclosure=False), folder
        )
        assert result.ok, result.critic_report
        assert len(calls) == 2 and all(m["role"] == "system" for m in calls)
        for message in calls:
            assert ("TRACE_23_HINT" in message["content"]) == enabled
            assert "metadata-only" not in message["content"]
        assert (
            "ONLY_FOR_CRITIC" not in calls[0]["content"]
            and "ONLY_FOR_CRITIC" in calls[1]["content"]
        )
        trace = json.loads((folder / "workflow_trace.json").read_bytes())
        assert (
            {
                "id": "trace-me",
                "name": "设计规则",
                "source": "user",
                "roles": ["architect", "critic"],
            }
            in trace["active_skills"]
        ) == enabled
        assert "TRACE_23_HINT" not in str(trace)


def test_directory_zip_presets_prices_and_teardown(client, tmp_path):
    root = bundle(tmp_path / "bundle")
    (root / "untrusted.py").write_text("raise RuntimeError('never run')")
    installed = post(client, PLUGINS + "/install", path=str(root))
    assert (
        installed["skills_count"]
        == installed["style_presets_count"]
        == installed["price_tables_count"]
        == 1
    )
    assert Path(installed["install_dir"]).is_relative_to(tmp_path / "config" / "plugins")
    assert not (Path(installed["install_dir"]) / "untrusted.py").exists()
    assert "probe_hint" in skills.collect_active_skill_context("critic")[1]
    assert "probe_hint" not in skills.collect_active_skill_context("architect")[1]
    reject(client.delete(SKILLS + "/probe"))
    assert client.get("/api/presets").json()["style_labels"]["probe_style"] == ""
    run = post(
        client,
        "/api/wish",
        wish_text="RC 低通",
        style_preset="probe_style",
        include_enclosure=False,
        require_acceptance=True,
    )
    assert run["ok"] and run["style_profile"]["module_gap_mm"] == 18
    snapshot = json.loads((Path(run["output_dir"]) / "design_snapshot.json").read_bytes())
    assert next(p["package"] for p in snapshot["components"] if p["designator"] == "R1") == "0805"
    url = "/api/runs/" + run["run_id"] + "/delivery-check/run"
    table = "studio-probe/cost.json"
    assert table in client.get("/api/presets").json()["price_tables"]
    cost = post(client, url, scope="pcb_only", rev=1, price_table_id=table)["cost"]
    assert cost["inputs"]["price_table"][0]["source"] == "probe"
    assert cost["price_table_id"] == table
    post(client, PLUGINS + "/toggle", id="studio-probe", enabled=False)
    assert skills.get_skill("probe")["disabled_reason"] == "plugin_disabled"
    assert not skills.get_skill("probe")["effective_enabled"]
    assert "probe_hint" not in skills.collect_active_skill_context("critic")[1]
    assert "probe_style" not in client.get("/api/presets").json()["styles"]
    assert not plugins.get_plugin_price_tables()
    reject(client.post(url, json={"scope": "pcb_only", "rev": 1, "price_table_id": table}))
    post(client, PLUGINS + "/toggle", id="studio-probe", enabled=True)
    assert skills.get_skill("probe")["effective_enabled"]
    assert "probe_style" in plugins.get_plugin_presets()
    post(client, SKILLS + "/toggle", id="probe", enabled=False)
    post(client, PLUGINS + "/toggle", id="studio-probe", enabled=False)
    assert client.delete(PLUGINS + "/studio-probe").is_success
    assert not Path(installed["install_dir"]).exists()
    state = json.loads((tmp_path / "config" / "extensions_state.json").read_bytes())
    assert state == {"schema_version": 1, "disabled_plugins": [], "disabled_skills": [HAND]}
    example = tmp_path / "demo.zip"
    example.write_bytes(client.get(PLUGINS + "/template").content)
    post(client, PLUGINS + "/install", path=str(example))
    assert skills.get_skill("probe-check")["source"] == "plugin:bench-demo"
    assert "bench_demo" in plugins.get_plugin_presets()
    assert plugins.get_plugin_price_tables()
    post(client, PLUGINS + "/toggle", id="bench-demo", enabled=False)
    assert (
        not plugins.get_plugin_presets()
        and not skills.get_skill("probe-check")["effective_enabled"]
    )
    assert client.delete(PLUGINS + "/bench-demo").is_success
    assert not client.get(PLUGINS).json()["installed"]


def test_invalid_manifests_and_failed_update_keep_previous_install(client, tmp_path):
    root = bundle(tmp_path / "incoming")
    manifest = root / "plugin.json"
    valid = json.loads(manifest.read_bytes())
    post(client, PLUGINS + "/install", path=str(root))
    for changes in (
        {"id": "../escape"},
        {"id": "builtin-eda-cli"},
        {"id": "CON"},
        {"id": "x"},
        {"schema_version": True},
        {"skills": ["../probe"]},
        {"skills": ["skills/absent"]},
        {"skills": ["skills/" + POWER]},
        {"style_presets": ["C:/evil.json"]},
        {"price_tables": ["..\\evil.json"]},
        {"exec": "script.py"},
        {"name": ""},
        {"version": 2},
    ):
        manifest.write_text(json.dumps({**valid, **changes}))
        reject(client.post(PLUGINS + "/install", json={"path": str(root), "overwrite": True}))
    for name, bad in (
        ("plugin.json", "{"),
        ("preset.json", '{"profile_name":"invalid","grid_mm":0}'),
        ("cost.json", '[{"currency":"USD"}]'),
        ("skills/probe/SKILL.md", "---\nroles: [admin]\n---\nHello"),
    ):
        manifest.write_text(json.dumps(valid))
        file = root / name
        old = file.read_bytes()
        file.write_text(bad)
        reject(client.post(PLUGINS + "/install", json={"path": str(root), "overwrite": True}))
        file.write_bytes(old)
    for key in ("../id", "abc.txt", POWER, "probe", "CON", "con"):
        reject(
            client.post(
                SKILLS + "/create",
                json={"id": key, "name": "bad", "body": "oops", "overwrite": True},
            )
        )
    reject(client.post(SKILLS + "/toggle", json={"id": POWER, "enabled": "false"}))
    assert skills.get_skill("probe")["body"] == "probe_hint"
    assert plugins.get_plugin_presets()["probe_style"].module_gap_mm == 18
    assert [p.name for p in (tmp_path / "config" / "plugins").iterdir()] == ["studio-probe"]


def test_zip_slip_links_and_expansion_limit(client, tmp_path):
    archive = tmp_path / "bad.zip"
    link = zipfile.ZipInfo("jump")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    for entry in (
        "../evil.txt",
        "C:/evil.txt",
        "folder\\..\\evil.txt",
        "/absolute",
        "dir/file:stream",
        "nul",
        link,
        "large.bin",
    ):
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("plugin.json", '{"id":"bad","name":"Unsafe","version":"1.0"}')
            z.writestr(
                entry, b"x" * (10 * 1024 * 1024 + 1) if entry == "large.bin" else b"somewhere"
            )
        reject(client.post(PLUGINS + "/install", json={"path": str(archive)}))
    assert not list(tmp_path.rglob("evil.txt"))
    assert not client.get(PLUGINS).json()["installed"]


def test_cli_lifecycle(tmp_path):
    runner = CliRunner()
    root = bundle(tmp_path / "bundle")
    for group, command, key, source in (
        ("plugins", "install", "studio-probe", root),
        ("skills", "import", "probe", root / "skills" / "probe"),
    ):
        for args in (
            [command, str(source)],
            ["list"],
            ["disable", key],
            ["enable", key],
            ["remove", key],
        ):
            response = runner.invoke(app, [group, *args])
            assert response.exit_code == 0, response.output
            if args == ["list"]:
                assert key in response.output
        assert runner.invoke(app, [group, "remove", key]).exit_code != 0


@pytest.mark.parametrize("native", [False, True])
def test_parallel_wishes_separate_progress_and_native_queue(tmp_path, monkeypatch, native):
    """Synchronize at the actual model transport and solver, then hold the first native build."""
    manager = ProviderStoreManager()
    monkeypatch.setenv("OPENAI_API_KEY", "local-test")
    manager.add_or_update(
        resolve_provider("openai").model_copy(update={"name": "test"}), set_active=True
    )
    both_models, both_layouts = Barrier(2, timeout=20), Barrier(2, timeout=20)
    release, first = Event(), Event()
    count_lock = Lock()
    calls = []
    original_solver = orchestrator.PhysicsEnclosurePlacer.solve

    def model(request):
        name = json.loads(json.loads(request.content)["messages"][1]["content"])["wish"]
        both_models.wait()
        return httpx.Response(
            200, json={"choices": [{"message": {"content": rc_low_pass(name).model_dump_json()}}]}
        )

    def solve(*args, **kwargs):
        both_layouts.wait()
        return original_solver(*args, **kwargs)

    def build(self, design, *args, **kwargs):
        with count_lock:
            calls.append(("start", design.project_name))
        first.set()
        assert release.wait(30)
        with count_lock:
            calls.append(("end", design.project_name))
        # Force the real fallback and publication path without starting a desktop engine.
        raise ValueError("test native fallback")

    if native:
        monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY")
    monkeypatch.setattr(server, "discover_lceda_executable", lambda edition: "stub")
    # Auto selection defers discovery to the orchestrator. Keep the queue test
    # independent of both the local installation and any active editor.
    monkeypatch.setattr(orchestrator, "discover_lceda_executable", lambda: "stub")
    monkeypatch.setattr(orchestrator.LcedaCliBridge, "run_mode", lambda self: "HALF_OFFLINE")
    monkeypatch.setattr(orchestrator.NativeLcedaBuilder, "build", build)
    monkeypatch.setattr(orchestrator.PhysicsEnclosurePlacer, "solve", staticmethod(solve))

    def factory(config):
        return UnifiedLLMClient(config, httpx.MockTransport(model))

    names = ["Alpha", "Beta"]
    with (
        serving(manager=manager, output_root=tmp_path / "runs", client_factory=factory) as http,
        ThreadPoolExecutor(2) as pool,
    ):
        jobs = [
            pool.submit(
                post,
                http,
                "/api/wish",
                wish_text=name,
                model_mode="active",
                include_enclosure=False,
                progress_id=name,
            )
            for name in names
        ]
        try:
            if native:
                assert first.wait(20)
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    states = [
                        http.get("/api/progress", params={"id": name}).json() for name in names
                    ]
                    if (
                        sum("正在排队等待本机 EDA 客户端" in s["live"]["message"] for s in states)
                        == 1
                    ):
                        break
                    time.sleep(0.03)
                else:
                    pytest.fail("missing queue progress")
                for name, state in zip(names, states, strict=True):
                    assert any(
                        t["agent"] == "Architect" and t["summary"] == name for t in state["traces"]
                    )
                assert len(calls) == 1
        finally:
            release.set()
        results = [f.result(timeout=60) for f in jobs]
        assert len({r["run_id"] for r in results}) == len({r["output_dir"] for r in results}) == 2
        for name, result in zip(names, results, strict=True):
            assert result["ok"] and result["title"] == name
            assert Path(result["output_dir"]) == tmp_path / "runs" / result["run_id"]
            assert (Path(result["output_dir"]) / "workflow_trace.json").is_file()
            assert http.get("/api/progress", params={"id": name}).json() == {
                "traces": [],
                "live": None,
            }
        if native:
            assert [op for op, _ in calls] == ["start", "end", "start", "end"]
        else:
            assert not calls
            # The same two-party solver barrier proves that separate session locks don't
            # serialize revision work. Each revision is published under its own origin.
            revisions = [
                pool.submit(
                    post,
                    http,
                    f"/api/runs/{run['id']}/chat",
                    message="将 J1 移到左侧边缘",
                    model_mode="mock",
                    chat_mode="revise",
                    include_enclosure=False,
                )
                for run in results
            ]
            for run, revision in zip(results, revisions, strict=True):
                updated = revision.result(timeout=60)
                assert updated["ok"] and updated["revision"] == 2 and updated["id"] == run["id"]
                assert Path(updated["output_dir"]) == Path(run["output_dir"]) / "rev_2"
            assert not calls
