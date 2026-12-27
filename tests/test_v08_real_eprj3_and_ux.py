"""v0.8 acceptance through writer, local editor, provider and console entry points."""

import io
import json
import os
from pathlib import Path
from threading import Thread
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from typer.testing import CliRunner

from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.cli import app
from eda_persona_layout.core.models import CircuitDesign
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks
from eda_persona_layout.llm.provider import LLMError, ProviderConfig, UnifiedLLMClient
from eda_persona_layout.persona.profile import get_builtin_profile
from eda_persona_layout.persona.schematic_restyler import SchematicRestyler, verify_pin_connections
from eda_persona_layout.web.server import create_server

CASES = Path(__file__).resolve().parents[1] / "cases"
requires_editor = pytest.mark.skipif(
    not discover_lceda_executable(), reason="Local editor unavailable"
)


def project(tmp_path, case, *, name="Case01"):
    if case == "01":
        design = breathing_light(name).to_design()
    else:
        design = CircuitDesign.model_validate_json(
            (CASES / "case03_buck_control_placement/board.json").read_bytes()
        )
    styled = SchematicRestyler.apply(design, get_builtin_profile("modular_netlabel"))
    return Eprj3IO.write(styled.design, tmp_path)


@pytest.mark.parametrize("case", ["01", "03"])
def test_libraries(tmp_path, case):
    folder = project(tmp_path, case)
    assert not verify_pin_connections(Eprj3IO.read(folder))
    sheet = parse_document_blocks(next(folder.rglob("*.esch2")).read_text("utf8"))
    symbols = [d for d in sheet if d.doc_type == "SYMBOL"]
    assert symbols and any(d.doc_type == "DEVICE" for d in sheet)
    for symbol in symbols:
        assert list(symbol.active("RECT"))
        attrs = list(symbol.active("ATTR"))
        for uid, pin in symbol.active("PIN"):
            assert {a["key"] for _, a in attrs if a["parentId"] == uid} >= {
                "Pin Name",
                "Pin Number",
                "Pin Type",
            }
            assert int(pin["x"]) == pin["x"] and int(pin["y"]) == pin["y"]
    pcb = parse_document_blocks(next(folder.rglob("*.epcb2")).read_text("utf8"))
    footprints = {d.uuid: d for d in pcb if d.doc_type == "FOOTPRINT"}
    devices = {d.uuid for d in pcb if d.doc_type == "DEVICE"}
    assert footprints and devices
    components = dict(pcb[-1].active("COMPONENT"))
    for body in components.values():
        assert json.loads(body["attrs"]["DeviceName"])["uuid"] in devices
    for uid, _ in pcb[-1].active("PAD_NET"):
        _, cid, num, pid = json.loads(uid)
        fp = footprints[components[cid]["attrs"]["Footprint"]]
        assert dict(fp.active("PAD"))[pid]["num"] == num
        assert {p["layerId"] for _, p in fp.active("POLY")} >= {3, 48}
    layers = {body["layerType"]: body["activeColor"] for _, body in pcb[-1].active("LAYER")}
    assert layers["TOP"] == "#FF0000" and layers["BOTTOM"] == "#0055FF"
    assert layers["TOP_SILK"] == "#FFFF00" and layers["OUTLINE"] == "#FF00FF"


def test_rebind_generated_package(tmp_path):
    design = breathing_light("Rebind").to_design()
    original = Eprj3IO.write(design, tmp_path)
    loaded = Eprj3IO.read(original)
    resistor = loaded.get_component("R1")
    resistor.package = "0805"
    resistor.width_mm, resistor.footprint_depth_mm = 2, 1.25
    edited = Eprj3IO.read(Eprj3IO.write(loaded, tmp_path / "edited"))
    assert edited.get_component("R1").package == "0805"
    assert edited.get_component("R2").package == "0603"
    pcb = edited._eprj3_source.main("PCB")
    attrs = {a["parentId"]: a["value"] for _, a in pcb.active("ATTR") if a["key"] == "Footprint"}
    components = {b["attrs"]["Designator"]: uid for uid, b in pcb.active("COMPONENT")}
    assert attrs[components["R1"]] != attrs[components["R2"]]


@requires_editor
@pytest.mark.parametrize("case", ["01", "03"])
def test_official_streams(tmp_path, case):
    bridge = LcedaCliBridge(dry_run=False)
    results = bridge.validate_project_official(project(tmp_path, case))
    assert len(results) == 3
    for path, result in results:
        assert result.ok, (path, result.stdout)
        report = result.parsed_json["value"]
        assert report["summary"]["error"] == report["summary"]["warning"] == 0
        assert not any(
            p.get("type") == "PAD_NET" and p["code"] == "REF_UNVERIFIABLE"
            for p in report["problems"]
        )


@requires_editor
def test_headless_placement(tmp_path):
    bridge = LcedaCliBridge(dry_run=False)
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1":
        try:
            mode = bridge.run_mode()
        except ValueError:
            pytest.skip("Cannot verify a running offline client")
        if mode != "OFFLINE":
            pytest.skip("Live placement requires a fully offline desktop in offline-only runs")
    # The desktop client retains project names across independent pytest directories.
    root = project(tmp_path, "01", name=f"Case01_{uuid4().hex[:12]}")
    design = Eprj3IO.read(root)
    opened = CliRunner().invoke(app, ["open-in-eda", str(root), "--headless", "--live"])
    assert opened.exit_code == 0, opened.output
    session = bridge.project_session(root / (root.name + ".eprj3"), None)
    try:
        placement, health = bridge.apply_pcb_placement_live(design, session)
        assert placement.ok, placement.stdout
        assert health.parsed_json["value"]["componentCount"] == len(design.components) > 0
    finally:
        assert bridge.run_command(
            [bridge.executable, "session", "close", "--session", session, "--destroy", "true"]
        ).ok


def test_console_delivery(tmp_path, monkeypatch):
    opened = []

    def simulate(bridge, cmd):
        assert not bridge.dry_run
        opened.append(cmd)
        return type("Result", (), {"ok": True})()

    monkeypatch.setattr(LcedaCliBridge, "run_command", simulate)
    with create_server(port=0, output_root=tmp_path) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False
            ) as client:
                page = client.get("/").text
                assert all(
                    s in page for s in ('id="lightbox"', 'id="close-wish-result"', "/app.js")
                )
                assert "showModal()" in client.get("/app.js").text
                assert client.get("/api/download-project?id=unknown").status_code == 404
                assert (
                    client.post(
                        "/api/open-project", json={"project_dir": str(tmp_path)}
                    ).status_code
                    == 403
                )
                run = client.post("/api/wish", json={"wish_text": "555呼吸灯"}, timeout=120).json()
                path = Path(run["project_dir"])
                assert client.post("/api/open-project", json={"project_dir": str(path)}).is_success
                assert opened[-1][-1] == str(path / (path.name + ".eprj3"))
                download = client.get("/api/download-project", params={"id": run["run_id"]})
                assert download.is_success
                with ZipFile(io.BytesIO(download.content)) as z:
                    files = [Path(f) for f in z.namelist()]
                    assert all(f.parts[0] == path.name for f in files)
                    assert {f.suffix for f in files} >= {".eprj3", ".esch2", ".epcb2", ".ecfg"}
                    assert {f.name for f in files} >= {
                        "enclosure_spec.json",
                        "enclosure_shell.scad",
                    }
        finally:
            server.shutdown()
            thread.join()


def client_for(handler):
    return UnifiedLLMClient(
        ProviderConfig(
            vendor="custom",
            model="test",
            api_style="openai_compatible",
            base_url="https://provider.invalid",
        ),
        httpx.MockTransport(handler),
    )


@pytest.mark.parametrize(
    "message",
    [
        {"content": [{"type": "text", "text": '{"ok":'}, {"text": "true}"}]},
        {"content": None, "reasoning_content": 'Final result: {"ok":true}'},
        {"content": "", "reasoning": '```json\n{"ok":true}\n```'},
    ],
)
def test_response_content(message):
    def handle(request):
        assert json.loads(request.content)["max_tokens"] == 8192
        return httpx.Response(200, json={"choices": [{"message": message}]})

    assert client_for(handle).chat([], expect_json=True).parsed_json == {"ok": True}


def test_empty_response():
    def handle(request):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "", "reasoning": "unfinished"}}]}
        )

    with pytest.raises(LLMError, match="Model returned empty content"):
        client_for(handle).chat([], expect_json=True)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (httpx.ConnectError("SSL certificate secret"), "SSL/TLS handshake failed"),
        (httpx.ConnectError("Connection refused secret"), "Connection refused"),
        (httpx.ConnectError("getaddrinfo failed secret"), "DNS/Host unreachable"),
        (httpx.ReadTimeout("secret"), "Request timed out"),
    ],
)
def test_transport_diagnosis(exc, expected):
    def handle(request):
        raise exc

    with pytest.raises(LLMError) as error:
        client_for(handle).chat([])
    assert str(error.value) == expected


def test_ping_accepts_reasoning_model_empty_content():
    def handle(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "", "reasoning_content": "thinking..."}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 64},
            },
        )

    result = client_for(handle).ping()
    assert result.ok and result.status_code == 200 and "推理模型" in result.message


def test_openai_sse_streaming_emits_live_events():
    events = []
    sse_body = (
        'data: {"model":"deepseek-r","choices":[{"delta":{"reasoning_content":"Plan power rail sk-secret9999"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"{\\"ok\\": "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"true}"}}],"usage":{"prompt_tokens":10,"completion_tokens":12}}\n\n'
        "data: [DONE]\n\n"
    )

    def handle(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            content=sse_body.encode("utf-8"),
        )

    client = UnifiedLLMClient(
        ProviderConfig(
            vendor="deepseek",
            model="deepseek-r",
            api_style="openai_compatible",
            base_url="https://provider.invalid",
            api_key="sk-secret9999",
        ),
        httpx.MockTransport(handle),
    )
    reply = client.chat([], expect_json=True, on_event=events.append)
    assert reply.parsed_json == {"ok": True}
    assert any(e["type"] == "llm_delta" and e["thinking_chars"] > 0 for e in events)
    assert all("sk-secret9999" not in str(e) for e in events)


def test_architect_escalates_max_tokens_on_reasoning_exhaustion():
    from eda_persona_layout.agents.architect import ArchitectAgent
    from eda_persona_layout.agents.schemas import DesignBrief
    from eda_persona_layout.persona.profile import get_builtin_profile

    seen_budgets = []
    events = []
    valid_plan = {
        "project_name": "EscalatedBoard",
        "board": {"width_mm": 40, "height_mm": 30},
        "components": [
            {
                "designator": "J1",
                "name": "Power In",
                "role": "connector",
                "package": "HDR-2",
                "edge_preference": "left",
                "pins": [
                    {"number": "1", "name": "VBUS", "net": "VBUS"},
                    {"number": "2", "name": "GND", "net": "GND"},
                ],
            },
            {
                "designator": "R1",
                "name": "10k",
                "role": "passive",
                "package": "R0603",
                "pins": [
                    {"number": "1", "name": "1", "net": "VBUS"},
                    {"number": "2", "name": "2", "net": "GND"},
                ],
            },
        ],
        "power_rails": [
            {"net_name": "VBUS", "nominal_v": 5, "source_designator": "J1"},
            {"net_name": "GND", "nominal_v": 0, "is_ground": True},
        ],
    }

    def handle(request):
        body = json.loads(request.content)
        seen_budgets.append(body["max_tokens"])
        if len(seen_budgets) == 1:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "", "reasoning_content": "long CoT"}}]},
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(valid_plan)}}]},
        )

    client = UnifiedLLMClient(
        ProviderConfig(
            vendor="deepseek",
            model="deepseek-r",
            api_style="openai_compatible",
            base_url="https://provider.invalid",
            max_tokens=4096,
        ),
        httpx.MockTransport(handle),
    )
    _, design = ArchitectAgent(client).plan_from_wish(
        DesignBrief(wish_text="Simple power test"),
        get_builtin_profile("modular_netlabel"),
        on_event=events.append,
    )
    assert seen_budgets == [8192, 16384]
    assert design.project_name == "EscalatedBoard"
    assert any(e["type"] == "llm_retry" and e["next_max_tokens"] == 16384 for e in events)


def test_server_status_runs_and_live_summary(tmp_path):
    with create_server(port=0, output_root=tmp_path) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False
            ) as client:
                status = client.get("/api/status").json()
                assert "version" in status and isinstance(status["lceda_available"], bool)
                assert client.get("/api/runs").json() == {"runs": []}
                run = client.post("/api/wish", json={"wish_text": "555呼吸灯"}, timeout=120).json()
                assert run["live_summary"]["status"] == "done"
                assert run["live_summary"]["events"]
                runs = client.get("/api/runs").json()["runs"]
                assert len(runs) == 1 and runs[0]["id"] == run["run_id"]
                reloaded = client.get("/api/runs/" + run["run_id"]).json()
                assert reloaded["run_id"] == run["run_id"] and reloaded["ok"] is True
                assert client.get("/api/runs/missing").status_code == 404
        finally:
            server.shutdown()
            thread.join()
