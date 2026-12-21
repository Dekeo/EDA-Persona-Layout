"""Image intake, review gating and HTTP boundaries, with no model, Poppler or editor required."""

import base64
import json
import zlib
from contextlib import closing
from copy import deepcopy
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.b3_examples import B3_TEXT, DEMO, demo_record, make_original
from eda_persona_layout.boardfit.port_drawing import CALLOUTS, drawing_pdf
from eda_persona_layout.boardfit.port_records import PortRecord, verify_transcription
from eda_persona_layout.boardfit.source_page import SourcePage
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.core.revision_meta import sha256
from eda_persona_layout.llm import port_vision
from eda_persona_layout.web import port_workspace
from eda_persona_layout.web.boardfit import PanelWorkspace
from eda_persona_layout.web.server import create_server

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _file(name, content):
    return {"name": name, "content": base64.b64encode(content).decode()}


def _checked(card):
    record = deepcopy(card["record"])
    record["confirmed"] = record["pattern"]["confirmed"] = True
    for field in record["fields"].values():
        field["confirmed"] = True
    return {"token": card["token"], "record": record}


@pytest.fixture(scope="module")
def sheet(tmp_path_factory):
    project, shell = make_original(tmp_path_factory.mktemp("generated"))
    return {"project": str(project), "shell": str(shell)}


@pytest.fixture
def workspace(tmp_path, monkeypatch, sheet):
    monkeypatch.setattr(
        "eda_persona_layout.boardfit.verification.discover_lceda_executable", lambda: None
    )
    panel = PanelWorkspace(tmp_path / "desk")
    opened = panel.handle("b3-open", sheet)
    data = {"draft": opened["id"], "ref": "J1", "text": B3_TEXT, "approve_scope": True}
    for k, sample in (("old", "original"), ("new", "shift")):
        card = panel.handle("b3-load", {"draft": data["draft"], "side": k, "example": sample})
        assert not card["record"]["confirmed"]
        assert not any(row["confirmed"] for row in card["record"]["fields"].values())
        data[k] = _checked(card)
    return panel, data


def test_multipage_render_is_local_and_rejects_implicit_page(monkeypatch):
    pdf = drawing_pdf(DEMO["direct"], DEMO["tall"])
    assert pdf.startswith(b"%PDF-") and pdf.count(b"/Type /Page ") == 2
    monkeypatch.setattr("eda_persona_layout.boardfit.source_page.shutil.which", lambda _: None)
    with pytest.raises(ValueError, match="pdftoppm"):
        SourcePage.decode("sheet.pdf", pdf, 2)
    monkeypatch.setattr("eda_persona_layout.boardfit.source_page.shutil.which", lambda _: __file__)

    def fake(cmd, **kwargs):
        assert cmd[1:5] == ["-f", "2", "-l", "2"] and cmd[-1] == "-"
        assert kwargs["input"] == pdf
        return SimpleNamespace(returncode=0, stdout=PNG)

    monkeypatch.setattr("eda_persona_layout.boardfit.source_page.subprocess.run", fake)
    selected = SourcePage.decode("sheet.pdf", pdf, 2)
    assert selected.image == PNG and selected.file_hash == sha256(pdf)
    assert selected.page == 2 and selected.width == selected.height == 1
    with pytest.raises(ValueError, match="页码"):
        SourcePage.decode("sheet.pdf", pdf, 0)
    with pytest.raises(ValueError, match="页码"):
        SourcePage.decode("sheet.pdf", pdf, True)


@pytest.mark.parametrize(
    "name,raw,page",
    [
        ("https://other/a.png", PNG, 1),
        ("..\\x.png", PNG, 1),
        ("sheet.png", PNG, 2),
        ("a.gif", PNG, 1),
        ("a.jpg", PNG, 1),
        ("a.png", PNG[:-8], 1),
        ("a.pdf", PNG, 1),
        ("a.png", PNG[:16] + b"\xff\xff\xff\xff" + PNG[20:], 1),
        ("a.png", b"", 1),
    ],
)
def test_source_rejects_wrong_type_or_location(name, raw, page):
    with pytest.raises(ValueError):
        SourcePage.decode(name, raw, page)


def test_png_checksum_and_multiple_frames_cannot_hide_another_drawing():
    altered = bytearray(PNG)
    altered[altered.index(b"IDAT") + 4] ^= 1
    with pytest.raises(ValueError, match="校验"):
        SourcePage.decode("bad.png", bytes(altered))
    animation = b"acTL" + (2).to_bytes(4, "big") + bytes(4)
    chunk = (8).to_bytes(4, "big") + animation + zlib.crc32(animation).to_bytes(4, "big")
    with pytest.raises(ValueError, match="单帧"):
        SourcePage.decode("table.png", PNG[:33] + chunk + PNG[33:])
    with pytest.raises(ValueError, match="完整"):
        SourcePage.decode("table.png", PNG + b"junk")


def test_layout_is_bound_to_the_example_and_never_to_the_model_name(monkeypatch):
    def page(filename, data):
        return SourcePage(filename, 1, sha256(data), data, "image/png", 1200, 889)

    pdf = drawing_pdf(*DEMO.values())
    assert port_workspace._table_layout(page("renamed.pdf", pdf))
    assert not port_workspace._table_layout(page("connectors.pdf", pdf + b" "))
    monkeypatch.setattr(port_workspace, "_example_rasters", lambda jpeg: {sha256(PNG)})
    assert port_workspace._table_layout(page("example.png", PNG))
    assert not port_workspace._table_layout(page("BF-612.png", b"independent"))

    def unavailable(jpeg):
        raise ValueError("renderer unavailable")

    monkeypatch.setattr(port_workspace, "_example_rasters", unavailable)
    assert not port_workspace._table_layout(page("example.png", PNG))


def test_duplicate_or_excessive_json_rejected():
    with pytest.raises(ValueError, match="重复"):
        PortRecord.decode(b'{"model":"X","model":"Y"}')
    with pytest.raises(ValueError, match="512"):
        PortRecord.decode(b" " * (512 * 1024 + 1))
    with pytest.raises(ValueError, match="UTF-8"):
        PortRecord.decode(b"\xff")


def test_replacing_source_or_withdrawing_scope_revokes_earlier_approval(workspace):
    panel, body = workspace
    plan = panel.handle("b3-plan", body)
    assert plan["id"]
    invalid = panel.handle("b3-plan", {**body, "approve_scope": False})
    assert invalid["id"] is None
    with pytest.raises(ValueError, match="失效"):
        panel.handle("confirm", {"id": plan["id"], "approval_digest": plan["approval_digest"]})
    later = panel.handle("b3-plan", body)
    card = panel.handle("b3-load", {"draft": body["draft"], "example": "tall", "side": "new"})
    assert not card["record"]["confirmed"]
    with pytest.raises(ValueError, match="失效"):
        panel.handle("confirm", {"id": later["id"], "approval_digest": later["approval_digest"]})
    with pytest.raises(StalePlan, match="过期"):
        panel.handle("b3-plan", body)
    with pytest.raises(StalePlan, match="过期"):
        panel.handle("b3-plan", {**body, "new": body["old"]})


def test_late_back_button_only_discards_the_plan_it_showed(workspace):
    panel, body = workspace
    old = panel.handle("b3-plan", body)
    newer = panel.handle("b3-plan", body)
    assert old["id"] != newer["id"]
    req = {"draft": body["draft"], "id": old["id"]}
    panel.handle("b3-discard", req)
    with pytest.raises(ValueError, match="失效"):
        panel.handle("confirm", {"id": old["id"], "approval_digest": old["approval_digest"]})
    candidate = panel.handle(
        "confirm", {"id": newer["id"], "approval_digest": newer["approval_digest"]}
    )
    assert candidate["id"] == newer["id"]


def test_cancelling_current_plan_cannot_leave_it_authorized(workspace):
    panel, body = workspace
    plan = panel.handle("b3-plan", body)
    panel.handle("b3-discard", {"draft": body["draft"], "id": plan["id"]})
    with pytest.raises(ValueError, match="失效"):
        panel.handle("confirm", {"id": plan["id"], "approval_digest": plan["approval_digest"]})


# The server checks the selected file again before approving a pending plan.
def test_file_replacement_and_edited_metadata_cannot_reuse_snapshot(workspace, tmp_path):
    panel, body = workspace
    path = tmp_path / "checked.json"
    path.write_text(demo_record("shift").model_dump_json(), encoding="utf8")
    data = {"draft": body["draft"], "side": "new", "path": str(path)}
    card = panel.handle("b3-file", data)
    assert card["record"]["fields"]["offset"]["method"] == "json"
    body["new"] = _checked(card)
    for change in ("raw", "name", "method"):
        bad = deepcopy(body)
        record = bad["new"]["record"]
        if change == "name":
            record["source"]["name"] = "different"
        else:
            record["fields"]["offset"][change] = "manual" if change == "method" else "+0.51"
        with pytest.raises(StalePlan):
            panel.handle("b3-plan", bad)
    plan = panel.handle("b3-plan", body)
    assert plan["replacement"]["attachments"]["new-source.json"] == sha256(path.read_bytes())
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(StalePlan, match="核定尺寸"):
        panel.handle("confirm", {"id": plan["id"], "approval_digest": plan["approval_digest"]})


def test_local_mock_never_receives_truth_or_paths(monkeypatch):
    outbound = []
    values = dict.fromkeys(port_vision.FIELDS, "")

    class Fake:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "modalities": {"vision": True},
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(values)}}],
                "usage": {},
            }

        def post(self, url, **kwargs):
            outbound.append((url, kwargs))
            return self

        def get(self, url, **kwargs):
            assert url == "/props"
            return self

    mock = SimpleNamespace(
        _client=Fake(),
        projector_sha="fixture",
        _verify=lambda: None,
        _alias="offline",
        config=SimpleNamespace(model="mock"),
        checksum="test",
    )
    result = port_vision.transcribe(mock, PNG)
    assert result["confirmed"] is False
    url, request = outbound[0]
    assert url == "/v1/chat/completions"
    content = request["json"]["messages"]
    assert len(content) == 1 and len(content[0]["content"]) == 2
    pixels, prompt = content[0]["content"]
    assert pixels["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert prompt == {"type": "text", "text": port_vision.PROMPT}
    assert not any(term in prompt["text"] for term in ("BF-612", "0.35", "connectors.pdf"))
    assert result["image_sha256"] == sha256(PNG)
    mock.projector_sha = None
    with pytest.raises(ValueError, match="投影"):
        port_vision.transcribe(mock, PNG)


def test_vision_raw_must_survive_manual_correction_and_reopen(workspace, monkeypatch, sheet):
    panel, body = workspace
    local = {"draft": body["draft"], "side": "new"}
    image = panel.handle("b3-file", {**local, **_file("fixture.png", PNG)})
    assert all(row["raw"] is None for row in image["record"]["fields"].values())
    expected = demo_record("shift").model_dump()
    values = {
        **{i.code: expected["fields"][k]["raw"] for k, i in CALLOUTS.items()},
        "model": "BF-612",
        "tolerance": "+/- 0.03 mm",
        "unit": "mm",
        "D": "+0.53",
    }
    mock = {
        "type": "local_vision",
        "model": "test-double",
        "image_sha256": sha256(PNG),
        "values": values,
    }
    seen = []

    def local_mock(data):
        seen.append(data)
        return mock

    monkeypatch.setattr("eda_persona_layout.web.port_workspace.read_image", local_mock)
    card = panel.handle("b3-vision", {**local, "token": image["token"]})
    assert seen == [PNG] and card["record"]["model"] == ""
    assert card["record"]["drawing_model"] == "BF-612"
    unverified = PortRecord.model_validate(card["record"])
    with pytest.raises(ValueError, match="视觉原文"):
        verify_transcription(unverified, None)
    with pytest.raises(ValueError, match="视觉原文"):
        verify_transcription(unverified, {**mock, "type": "mock"})
    with pytest.raises(ValueError, match="视觉原文"):
        verify_transcription(unverified, {**mock, "values": {**values, "D": "0.35"}})
    assert not card["record"]["pattern"]["pads"]
    assert not card["record"]["fields"]["offset"]["confirmed"]
    new = body["new"] = _checked(card)
    r = new["record"]
    r["model"] = "BF-612"
    r["pattern"] = expected["pattern"]
    r["pattern"]["confirmed"] = True
    for key, row in r["fields"].items():
        row["annotation"] = key + " · 人工核对"
    r["fields"]["offset"]["corrected"] = "+0.35"
    plan = panel.handle("b3-plan", body)
    assert plan["replacement"]["delta_mm"] == [0, -0.35]
    run = panel.handle("confirm", {"id": plan["id"], "approval_digest": plan["approval_digest"]})
    prior = project_hash(sheet["project"])
    reopened = PanelWorkspace(panel.studio.root)
    snap = reopened.handle("b3-frozen", {"id": run["id"]})["new"]
    assert snap["vision"] == mock
    assert snap["record"]["fields"]["offset"]["raw"] == "+0.53"
    assert snap["record"]["fields"]["offset"]["corrected"] == "+0.35"
    assert base64.b64decode(snap["image"]["content"]) == PNG
    stored = Path(run["baseline"]["project"]).parent.parent
    assert PortRecord.load(stored / "new-connector.json")[0].model == "BF-612"
    (stored / "new-drawing.png").write_bytes(PNG + b"changed")
    with pytest.raises(StalePlan):
        reopened.handle("b3-frozen", {"id": run["id"]})
    assert prior == run["inputs"]["source_hash"] == project_hash(sheet["project"])


def test_linked_json_requires_matching_image_and_page(workspace):
    panel, body = workspace
    local = {"draft": body["draft"], "side": "new"}
    rec = demo_record("shift")
    rec.source.kind = "drawing"
    rec.source.image_sha256 = rec.source.sha256 = sha256(PNG)
    card = panel.handle(
        "b3-file", {**local, **_file("measure.json", rec.model_dump_json().encode())}
    )
    assert card["image"] is None
    body["new"] = _checked(card)
    with pytest.raises(ValueError, match="原图"):
        panel.handle("b3-plan", body)
    image = {**local, **_file("image.png", PNG), "link": card["token"]}
    # A different, still valid PNG must get as far as the page identity check.
    note = b"tEXtRevision\x002"
    extra = (len(note) - 4).to_bytes(4, "big") + note + zlib.crc32(note).to_bytes(4, "big")
    updated = PNG[:33] + extra + PNG[33:]
    with pytest.raises(StalePlan, match="摘要"):
        panel.handle("b3-file", {**image, **_file("other.png", updated)})
    live = panel.handle("b3-file", image)
    body["new"] = _checked(live)
    plan = panel.handle("b3-plan", body)
    assert plan["id"]
    assert plan["replacement"]["attachments"]["new-drawing.png"] == sha256(PNG)


def test_browser_file_size_exception_is_narrow_and_same_origin(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "settings"))
    with create_server(port=0, output_root=tmp_path / "http", offline_models=True) as server:
        t = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
        t.start()

        def post(action, **extra):
            content = json.dumps({"data": "x" * (257 * 1024)})
            # The origin and size guards run before reading a body. Sending a large,
            # rejected payload races TCP shutdown on Windows. Exercise the headers alone.
            if extra or action == "b3-plan":
                extra["Content-Length"] = str(len(content))
                content = None
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=5)) as conn:
                conn.request(
                    "POST",
                    "/api/boardfit/" + action,
                    content,
                    {"Content-Type": "application/json", **extra},
                )
                res = conn.getresponse()
                return res.status, res.read()

        try:
            assert post("b3-file", Origin="http://other.invalid")[0] == 403
            assert post("b3-plan")[0] == 413
            status, content = post("b3-file")
            assert status == 400 and "草稿" in json.loads(content)["error"]
        finally:
            server.shutdown()
            t.join(timeout=3)
