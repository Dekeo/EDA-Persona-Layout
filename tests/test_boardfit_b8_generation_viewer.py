"""Read an explicitly selected delivery from the loopback workbench without write APIs."""

import json
import re
import shutil
from contextlib import contextmanager
from threading import Thread

import httpx
import pytest
from test_boardfit_b7_generation_check import encode, payloads, rebuild_index
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate
from typer.testing import CliRunner

from eda_persona_layout.cli import app
from eda_persona_layout.web.server import create_server


@contextmanager
def viewer(folder, workspace, **opts):
    with create_server(
        "127.0.0.1", 0, output_root=workspace, review_generation=folder, **opts
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False, timeout=60
            ) as http:
                yield http
        finally:
            server.shutdown()
            thread.join(4)


@pytest.fixture(scope="module", params=["modules", "terminals"])
def delivery(tmp_path_factory, request):
    root = tmp_path_factory.mktemp("delivery") / request.param
    r, calls = generate(root, WISH, request.param)
    assert r.ok and calls == 1
    return root


def session(http):
    config = http.post("/api/boardfit/lamp-start", json={}).raise_for_status().json()
    assert set(config) == {"session", "readonly"}
    assert config["readonly"] is True
    return {"session": config["session"]}


def test_viewer_is_read_only_with_provenance(delivery, tmp_path):
    original = payloads(delivery)
    output = tmp_path / "unused"
    with viewer(delivery, output) as http:
        for url in ("/", "/?case=555", "/?classic=1", "/?case=B5"):
            html = http.get(url).raise_for_status().text
            assert "lamp.js" in html and "b5.js" not in html
        module = http.get("/lamp.js").raise_for_status()
        for path in re.findall(r'(?:from|import) "(/[^"]+\.js)"', module.text):
            script = http.get(path).raise_for_status()
            assert script.headers["content-type"].startswith("text/javascript")
        assert "/approval_evidence.js" in module.text
        for url in ("/lamp.css", "/boardfit.css"):
            sheet = http.get(url).raise_for_status()
            for imported in re.findall(r'@import "\./([^"]+)"', sheet.text):
                dependency = http.get("/" + imported).raise_for_status()
                assert dependency.headers["content-type"].startswith("text/css")
        token = session(http)
        read = "/api/boardfit/lamp-read"
        before = http.post(read, json=token).raise_for_status().json()
        reviewed = before["provenance"]
        assert reviewed["method"] == delivery.name
        assert reviewed["source"] == "synthetic" and not reviewed["local_evidence"]
        assert len(reviewed["response_hashes"]) == 1
        assert before["requirements"]["text"] == WISH
        assert before["bom"]["J2"]["pins"]["1"] == "BAT"
        assert before["review"]["physical"]["counts"]["pending"] > 0
        assert before["review"]["passed"]
        assert not before["ready"]
        assert "response_json" not in json.dumps(before)
        assert "approval_digest" not in json.dumps(before)
        for bad in [
            {},
            {"session": "unknown"},
            token | {"path": "C:/fake"},
            token | {"copy": "f" * 32},
        ]:
            assert http.post(read, json=bad).status_code in (400, 409)
        for action in (
            "lamp-check",
            "lamp-confirm",
            "b5-save",
            "prepare",
            "confirm",
            "lamp-discard",
        ):
            assert http.post("/api/boardfit/" + action, json={"confirmed": True}).status_code == 404
        for action in ("run", "settings", "providers/ping", "wish", "extensions/install"):
            assert http.post("/api/" + action, json={}).status_code == 404
        for url in ("/api/settings", "/api/providers", "/api/runs", "/boardfit.js", "/b5.js"):
            assert http.get(url).status_code == 404
        assert http.get("/", headers={"Host": "intranet.invalid"}).status_code == 403
        assert (
            http.post(read, json=token, headers={"Origin": "https://example.invalid"}).status_code
            == 403
        )
        after = http.post(read, json=token).raise_for_status().json()
        assert before == after
    assert payloads(delivery) == original and not output.exists()


def test_viewer_reopens_the_files_and_never_caches_a_pass(delivery, tmp_path):
    folder = shutil.copytree(delivery, tmp_path / "copy")
    with viewer(folder, tmp_path / "unused") as http:
        token = session(http)
        read = "/api/boardfit/lamp-read"
        assert http.post(read, json=token).json()["review"]["passed"]
        csv = next(folder.glob("*_bom.csv"))
        csv.write_bytes(csv.read_bytes() + b"?")
        damaged = payloads(folder)
        rejected = http.post(read, json=token)
        assert rejected.status_code in (400, 409)
        assert "review" not in rejected.json()
        assert payloads(folder) == damaged


@pytest.mark.parametrize(
    "tail",
    [
        ["--case", "B5"],
        ["--case", "A"],
        ["--case", "555", "--local-model", "not-a-model"],
    ],
)
def test_conflicting_startup_flags_are_rejected_before_model_or_server(tmp_path, tail):
    out = CliRunner().invoke(
        app, ["ui", "--review-generation", str(tmp_path), "--no-browser", *tail]
    )
    assert out.exit_code == 2 and "只读" in out.output


def old_copy(delivery, folder):
    root = shutil.copytree(delivery, folder)
    for name in ("generation_review.json", "generation_requirements.json"):
        (root / name).unlink()
    trace = root / "workflow_trace.json"
    record = json.loads(trace.read_bytes())
    for k in ("requirement_check", "requirements_revision", "evidence_files", "proposal_check"):
        record["delivery"].pop(k)
    encode(trace, record)
    receipt = next(root.glob("*_origin.json"))
    record = json.loads(receipt.read_bytes())
    record.pop("requirements_revision")
    encode(receipt, record)
    rebuild_index(root)
    return root


def test_archive_requires_the_original_text_at_startup(delivery, tmp_path):
    root = old_copy(delivery, tmp_path / "old")
    original = payloads(root)
    output = tmp_path / "unused"
    with pytest.raises(ValueError, match="--wish-text"), viewer(root, output):
        pytest.fail("there was no original text")
    read = "/api/boardfit/lamp-read"
    with viewer(root, output, review_wish=WISH) as http:
        token = session(http)
        result = http.post(read, json=token).raise_for_status().json()
        assert result["requirements"]["text"] == WISH
        assert result["provenance"]["requirements_source"] == "legacy_original_text"
        assert result["review"]["passed"] and not result["provenance"]["local_evidence"]
        assert http.post(read, json=token | {"text": WISH}).status_code == 409
        assert http.post("/api/boardfit/lamp-confirm", json=token).status_code == 404
    assert payloads(root) == original and not output.exists()


@pytest.mark.parametrize("archive", [False, True])
def test_a_different_input_cannot_be_substituted_at_startup(delivery, tmp_path, archive):
    root = old_copy(delivery, tmp_path / "old") if archive else delivery
    original = payloads(root)
    with viewer(root, tmp_path / "unused", review_wish=WISH + "。电池为2S。") as http:
        response = http.post("/api/boardfit/lamp-read", json=session(http))
        assert response.status_code == 400
        assert "原话" in response.json()["error"]
        assert "review" not in response.json()
    assert payloads(root) == original


def test_supplying_original_text_does_not_hide_a_missing_evidence_file(delivery, tmp_path):
    root = shutil.copytree(delivery, tmp_path / "damaged")
    (root / "generation_requirements.json").unlink()
    original = payloads(root)
    with viewer(root, tmp_path / "unused", review_wish=WISH) as http:
        result = http.post("/api/boardfit/lamp-read", json=session(http))
        assert result.status_code == 400 and "review" not in result.json()
    assert payloads(root) == original


def test_ui_cannot_accept_a_new_request_from_a_review_only_parameter():
    out = CliRunner().invoke(app, ["ui", "--case", "555", "--wish-text", WISH, "--no-browser"])
    assert out.exit_code == 2 and "--review-generation" in out.output
