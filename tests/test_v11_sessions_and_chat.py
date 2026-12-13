import io
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from test_v10_routing_workspace_desktop import serving

from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.core.models import CircuitDesign
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks
from eda_persona_layout.llm.provider import ProviderConfig, UnifiedLLMClient
from eda_persona_layout.llm.store import ProviderStoreManager


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    return {
        "output_root": tmp_path / "runs",
        "manager": ProviderStoreManager(tmp_path / "private" / "providers.json"),
    }


def legacy(root, title, *, project=False, wish=None):
    folder = root / uuid4().hex
    folder.mkdir(parents=True)
    trace = {
        "ok": True,
        "traces": [
            {
                "agent": "Architect",
                "summary": title,
                "details": {},
                "step_index": 2,
                "duration_ms": 1,
                "status": "ok",
            }
        ],
    }
    (folder / "workflow_trace.json").write_text(json.dumps(trace))
    if project:
        board = folder / "Existing Board"
        board.mkdir()
        (board / "Existing Board.eprj3").write_text("{}")
    if wish:
        (folder / "ui_summary.json").write_text(json.dumps({"wish_text": wish}))
    return folder


def test_legacy_titles_metadata_and_sort(workspace):
    root = workspace["output_root"]
    project = legacy(root, "Architect title", project=True)
    trace = legacy(root, "Architect title")
    wish = "一二三四五六七八九十" * 4
    fallback = legacy(root, "Workflow stopped", wish=wish)

    def listing(client):
        return client.get("/api/runs").json()["runs"]

    with serving(**workspace) as client:
        titles = {r["id"]: r["title"] for r in listing(client)}
        assert titles == {
            project.name: "Existing Board",
            trace.name: "Architect title",
            fallback.name: wish[:28],
        }
        url = "/api/runs/" + trace.name
        updated = client.patch(
            url, json={"title": " 定时器 ", "tags": [" LED ", "v1"], "pinned": True}
        )
        assert updated.json()["run"]["title"] == "定时器"
        assert client.post(url + "/meta", json={"note": " 样板 "}).json()["run"]["tags"] == [
            "LED",
            "v1",
        ]
        for invalid in (
            {"title": ""},
            {"pinned": 1},
            {"tags": "LED"},
            {"tags": [" "]},
            {"tags": [1]},
            {"tags": ["x" * 21]},
            {"tags": ["x"] * 9},
            {"note": "x" * 201},
            {"unknown": 1},
        ):
            assert client.patch(url, json=invalid).status_code == 400
        client.patch("/api/runs/" + fallback.name, json={"note": "updated"}).raise_for_status()
        assert [r["id"] for r in listing(client)][:2] == [trace.name, fallback.name]
        before = listing(client)
    with serving(**workspace) as client:
        assert listing(client) == before
        detail = client.get(url).json()
        assert (detail["title"], detail["note"], detail["pinned"]) == ("定时器", "样板", True)
        for method, endpoint in (
            ("PATCH", ""),
            ("POST", "/meta"),
            ("DELETE", ""),
            ("POST", "/chat"),
        ):
            assert client.request(method, "/api/runs/absent" + endpoint).status_code == 404


def new_wish(client, **kwargs):
    response = client.post("/api/wish", json={"wish_text": "555呼吸灯", **kwargs})
    response.raise_for_status()
    run = response.json()
    assert run["ok"], run
    return run


def test_delete_and_confine_to_published_session(workspace):
    with serving(**workspace) as client:
        hidden = new_wish(client)
        removed = new_wish(client)
        root = workspace["output_root"]
        for run, flag in ((hidden, False), (removed, True)):
            url = "/api/runs/" + run["run_id"]
            assert client.delete(url + "?delete_files=yes").status_code == 400
            response = client.delete(url + ("?delete_files=1" if flag else ""))
            assert response.json() == {"ok": True, "deleted_files": flag}
            folder = Path(run["output_dir"])
            assert folder.exists() is not flag
            assert (folder / ".hidden").is_file() is not flag
            assert client.get(url).status_code == 404
            assert client.get(run["previews"]["pcb_preview"]).status_code == 403
            assert (
                client.get("/api/download-project", params={"id": run["run_id"]}).status_code == 404
            )
            assert (
                client.post(
                    "/api/open-project", json={"project_dir": run["project_dir"]}
                ).status_code
                == 403
            )
        for target in ("%2e%2e", "%2e%2e%2f", "%2F", root.name):
            assert client.delete("/api/runs/" + target + "?delete_files=1").status_code == 404
        assert root.is_dir()
    with serving(**workspace) as client:
        assert client.get("/api/runs").json()["runs"] == []


def test_swapped_directory_cannot_be_deleted(workspace):
    root = workspace["output_root"]
    session = legacy(root, "board")
    with serving(**workspace) as client:
        moved = session.rename(root.parent / "outside")
        try:
            session.symlink_to(moved, target_is_directory=True)
        except OSError:
            # Junctions do not require Windows Developer Mode or symlink privilege.
            import os
            import subprocess

            if os.name != "nt":
                raise
            subprocess.run(
                ["cmd", "/d", "/c", "mklink", "/J", str(session), str(moved)], check=True
            )
        assert client.delete("/api/runs/" + session.name + "?delete_files=1").status_code == 403
        assert (moved / "workflow_trace.json").exists()


def archive(client, rid, rev):
    response = client.get("/api/download-project", params={"id": rid, "rev": rev})
    response.raise_for_status()
    with ZipFile(io.BytesIO(response.content)) as zipped:
        return {k: zipped.read(k) for k in zipped.namelist()}


def test_revise_ask_and_restart(workspace, monkeypatch):
    from types import SimpleNamespace

    from eda_persona_layout.eda.cli_bridge import LcedaCliBridge

    with serving(**workspace) as client:
        initial = new_wish(client)
        rid = initial["run_id"]
        url = "/api/runs/" + rid
        folder = Path(initial["output_dir"])
        v1 = archive(client, rid, 1)
        old = CircuitDesign.model_validate_json((folder / "design_snapshot.json").read_bytes())
        instruction = "把 USB-C 移到左边缘，板宽增加到 80 mm，并增加测试排针"
        revised = client.post(url + "/chat", json={"message": instruction}).json()
        assert revised["ok"] and revised["revision"] == revised["turn_count"] == 2, revised
        assert Path(revised["output_dir"]) == folder / "rev_2"
        new = CircuitDesign.model_validate_json(
            (folder / "rev_2/design_snapshot.json").read_bytes()
        )
        assert new.board.width_mm == 80 and new.get_component("J1").edge_preference == "left"
        assert new.get_component("J_TEST") and not old.get_component("J_TEST")
        assert len(new.components) == 1 + len(old.components) and not new.validate_integrity()
        assert [r["rev"] for r in revised["revisions"]] == [1, 2]
        v2 = archive(client, rid, 2)
        assert v1 != v2 and archive(client, rid, 1) == v1
        # The downloaded PCB must include the revised route, not just new metadata.
        pcb_bytes = next(data for name, data in v2.items() if name.endswith(".epcb2"))
        pcb = parse_document_blocks(pcb_bytes.decode("utf-8-sig"))[-1]
        assert len(list(pcb.active("LINE"))) == len(new.metadata["routing"]["tracks"]) > 0
        assert len(list(pcb.active("VIA"))) == len(new.metadata["routing"]["vias"])
        assert revised["previews"]["pcb_preview"] != initial["previews"]["pcb_preview"]
        assert all(
            client.get(r["previews"]["pcb_preview"]).is_success for r in revised["revisions"]
        )
        assert [m["role"] for m in revised["messages"]] == ["user", "assistant"] * 2
        assert any("增量修改" in e["text"] for e in revised["live_summary"]["events"])
        asked = client.post(
            url + "/chat", json={"chat_mode": "ask", "message": "板上有几个器件？"}
        ).json()
        assert asked["revision"] == 2 and asked["turn_count"] == 3
        assert not (folder / "rev_3").exists()
        assert (
            asked["messages"][-1]["mode"] == "ask"
            and str(len(new.components)) in asked["assistant_summary"]
        )
        assert archive(client, rid, 1) == v1 and archive(client, rid, 2) == v2
        assert (
            json.loads((folder / "chat_history.json").read_bytes())["messages"] == asked["messages"]
        )
    with serving(**workspace) as client:
        persisted = client.get(url).json()
        for key in ("messages", "revisions", "assistant_summary", "revision", "turn_count"):
            assert persisted[key] == asked[key]
        assert archive(client, rid, 1) == v1 and archive(client, rid, 2) == v2
        opened = []

        def record_open(self, command):
            opened.append(command[-1])
            return SimpleNamespace(ok=True)

        monkeypatch.setattr(LcedaCliBridge, "run_command", record_open)
        for revision in persisted["revisions"]:
            client.post(
                "/api/open-project", json={"project_dir": revision["project_dir"]}
            ).raise_for_status()
            assert opened[-1] == revision["artifacts"]["eprj3"]
        (folder / "rev_2/design_snapshot.json").unlink()
        third = client.post(url + "/chat", json={"message": "height to 60 mm"}).json()
        assert third["ok"] and third["revision"] == 3
        recovered = CircuitDesign.model_validate_json(
            (folder / "rev_3/design_snapshot.json").read_bytes()
        )
        assert recovered.get_component("J_TEST") and recovered.board.height_mm == 60


def test_mixed_providers_routing_chat_context_and_redaction(workspace, caplog):
    caplog.set_level("INFO")
    manager = workspace["manager"]
    suppliers = [
        ("supplierA", "deepseek-test", "openai_compatible"),
        ("supplierB", "claude-test", "anthropic"),
        ("supplierC", "local-test", "ollama"),
    ]
    keys = []
    refs = []
    for name, model, style in suppliers:
        secret = name + "-private-token"
        keys.append(secret)
        manager.add_or_update(
            ProviderConfig(
                name=name,
                vendor=name,
                model=model,
                api_style=style,
                base_url=f"https://{name.lower()}.invalid",
                api_key=secret,
                auth_header="X-" + name,
                auth_prefix="",
            )
        )
        refs.append({"profile": name, "model": model})
    requests = []

    def upstream(request):
        body = json.loads(request.content)
        model = body["model"]
        idx = next(i for i, (_, m, _) in enumerate(suppliers) if m == model)
        name = suppliers[idx][0]
        assert request.url.host == name.lower() + ".invalid"
        assert request.headers["X-" + name] == keys[idx]
        assert all(k not in str(request.headers) for k in keys if k != keys[idx])
        requests.append((model, body))
        echoed = " ".join(keys)
        if idx == 1:
            assert request.url.path.endswith("/messages")
            return httpx.Response(200, json={"content": [{"type": "text", "text": echoed}]})
        if idx == 2:
            assert request.url.path.endswith("/api/chat")
            return httpx.Response(200, json={"message": {"content": echoed}})
        assert request.url.path.endswith("/chat/completions")
        if "当前工程数据" in body["messages"][0]["content"]:
            chunks = [
                {"choices": [{"delta": {field: echoed}}]}
                for field in ("reasoning_content", "content")
            ]
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                text="".join("data: " + json.dumps(c) + "\n\n" for c in chunks),
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": breathing_light("Mixed").model_dump_json()}}]
            },
        )

    with serving(
        **workspace, client_factory=lambda cfg: UnifiedLLMClient(cfg, httpx.MockTransport(upstream))
    ) as client:
        client.post(
            "/api/settings",
            json={
                "execution_mode": "role_routing",
                "role_models": {
                    "architect": refs[0],
                    "critic": refs[1],
                    "placement": refs[2],
                    "style_profiler": refs[2],
                },
            },
        ).raise_for_status()
        initial = new_wish(client, model_mode="role_routing")
        url = "/api/runs/" + initial["run_id"]
        revised = client.post(url + "/chat", json={"message": "保留板框，检查电源"}).json()
        assert revised["ok"]
        prompt = json.loads(
            [b for m, b in requests if m == refs[0]["model"]][-1]["messages"][-1]["content"]
        )
        assert (
            prompt["current_design"]["project_name"] == "Mixed"
            and len(prompt["recent_history"]) == 2
        )
        for result in (initial, revised):
            assert all(n in result["assistant_summary"] for n, _, _ in suppliers)
            assert all(k not in json.dumps(result) for k in keys)
            assert "[REDACTED]" in result["critic_report"]["llm_review_notes"][0]
        asked = client.post(
            url + "/chat", json={"chat_mode": "ask", "message": "解释电源轨"}
        ).json()
        assert "[REDACTED]" in asked["assistant_summary"]
        assert all(k not in json.dumps(asked) for k in keys)
        live = asked["messages"][-1]["live_summary"]
        assert live["thinking_chars"] and live["output_chars"]
        contexts = requests[-1][1]["messages"]
        assert "power_rails" in contexts[0]["content"] and "critic_report" in contexts[0]["content"]
        assert contexts[-1]["content"] == "解释电源轨" and len(contexts) == 6
        assert {m for m, _ in requests} == {m for _, m, _ in suppliers}
        for path in (
            Path(initial["output_dir"]) / "chat_history.json",
            Path(revised["output_dir"]) / "workflow_trace.json",
        ):
            saved = path.read_text("utf-8")
            assert all(k not in saved and k not in caplog.text for k in keys)


def test_legacy_conversation_rebuild_and_concurrent_turns(workspace):
    from concurrent.futures import ThreadPoolExecutor

    session = legacy(workspace["output_root"], "STM32 最小系统")
    with serving(**workspace) as client:
        url = "/api/runs/" + session.name
        result = client.post(
            url + "/chat", json={"message": "保留器件", "model_mode": "mock"}
        ).json()
        assert result["ok"] and result["revision"] == 2
        assert Path(result["project_dir"]).name == "STM32-Minimal"
        with ThreadPoolExecutor(2) as pool:
            responses = list(
                pool.map(
                    lambda message: client.post(
                        url + "/chat", json={"chat_mode": "ask", "message": message}
                    ),
                    ("供电端口在哪里？", "板宽是多少？"),
                )
            )
        assert all(r.is_success for r in responses)
        final = client.get(url).json()
        assert final["turn_count"] == 4 and final["revision"] == 2
        assert [m["id"] for m in final["messages"]] == [f"msg-{i}" for i in range(1, 9)]
        assert {m["content"] for m in final["messages"][4::2]} == {
            "供电端口在哪里？",
            "板宽是多少？",
        }


def test_revision_retry_budget_and_mock_fallback():
    from eda_persona_layout.agents.architect import ArchitectAgent
    from eda_persona_layout.agents.schemas import DesignBrief
    from eda_persona_layout.llm.provider import BUILTIN_PROVIDERS
    from eda_persona_layout.persona.profile import get_builtin_profile

    calls = []

    def invalid(request):
        body = json.loads(request.content)
        calls.append(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "reasoning_content": "no output" if len(calls) == 1 else "",
                            "content": "",
                        }
                    }
                ]
            },
        )

    primary = UnifiedLLMClient(
        ProviderConfig(
            model="primary",
            vendor="custom",
            api_style="openai_compatible",
            base_url="https://primary.invalid",
            max_tokens=1024,
        ),
        httpx.MockTransport(invalid),
    )
    architect = ArchitectAgent(primary, [UnifiedLLMClient(BUILTIN_PROVIDERS["mock"])])
    current = breathing_light("KeepMe").to_design()
    history = [{"role": "user", "content": str(index)} for index in range(8)]
    events = []
    _, revised = architect.revise_design(
        current,
        "move USB to right",
        DesignBrief(wish_text="修改"),
        get_builtin_profile("modular_netlabel"),
        history,
        on_event=events.append,
    )
    assert [call["max_tokens"] for call in calls] == [8192, 16384, 16384]
    context = json.loads(calls[0]["messages"][-1]["content"])
    assert (
        context["recent_history"] == history[-6:] and context["instruction"] == "move USB to right"
    )
    assert (
        revised.project_name == "KeepMe" and revised.get_component("J1").edge_preference == "right"
    )
    assert current.get_component("J1").edge_preference == "any" and revised.nets == current.nets
    assert any(event["type"] == "llm_fallback" for event in events)
