"""The CLI and read-only HTTP handler audit the same typed before/after measurements."""

import json
from copy import deepcopy
from hashlib import sha256

import pytest
from typer.testing import CliRunner

from eda_persona_layout.boardfit.b5_intake import inspect_sheet, intro_sheet
from eda_persona_layout.cli import app
from eda_persona_layout.web.b5_workspace import B5Workspace


def data(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()


@pytest.fixture(scope="module")
def example():
    return intro_sheet()


def test_supplement_one_gap_and_undo(example, tmp_path):
    partial = deepcopy(example)
    partial["candidate"]["pattern"]["insertion_mm"] = None
    raw, previous = data(example), data(partial)
    work = B5Workspace(tmp_path / "no-write")
    result = work.handle(
        "b5-inspect",
        {"raw": raw.decode(), "before_raw": previous.decode(), "max_shift_mm": "0.320"},
    )
    assert result["travel"]["status"] == "within"
    assert result["datum"]["opening"] == example["opening"]
    assert result["datum"]["conditions"] == example["conditions"]
    assert result["datum"]["candidate"]["insertion_mm"] == 4
    before = result["comparison"]
    assert before["same_subject"] and not before["writable"]
    assert before["previous"]["status"] == "missing"
    assert before["previous"]["input_sha256"] == sha256(previous).hexdigest()
    assert before["previous"]["limit_mm"] == 0.32
    assert before["current"]["intersection"] == [-0.32, -0.30]
    field = "candidate.pattern.insertion_mm"
    assert field in before["cleared_missing"]
    (delta,) = before["changes"]
    assert (delta["field"], delta["previous"], delta["current"]) == (field, None, 4)
    assert delta["source_before"] == delta["source_after"]
    assert (
        delta["source_after"]["evidence"] == example["candidate"]["pattern"]["insertion_evidence"]
    )
    assert not before["added_blockers"] and not before["added_missing"]
    reversed_result = work.handle(
        "b5-inspect", {"raw": previous.decode(), "before_raw": raw.decode(), "max_shift_mm": 0.32}
    )
    assert reversed_result["comparison"]["added_missing"] == before["cleared_missing"]
    assert reversed_result["travel"]["best"] is None
    assert not work.sessions and not work.studio._plans and not work.studio.root.exists()


def test_cli_and_web_agree_on_correction_source_and_limit(example, tmp_path):
    fixed = deepcopy(example)
    reading = fixed["candidate"]["fields"]["offset"]
    reading.update(corrected="0.36", method="manual", annotation="复核 · 右侧标注 D")
    first, last = tmp_path / "first.json", tmp_path / "last.json"
    raw1, raw2 = data(example), data(fixed)
    first.write_bytes(raw1)
    last.write_bytes(raw2)
    result = CliRunner().invoke(
        app,
        [
            "boardfit-inspect",
            "--file",
            str(last),
            "--max-shift-mm",
            "0.32",
            "--before-file",
            str(first),
            "--before-max-shift-mm",
            "0.299",
        ],
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    work = B5Workspace(tmp_path / "desk")
    web = work.handle(
        "b5-inspect",
        {
            "raw": raw2.decode(),
            "before_raw": raw1.decode(),
            "max_shift_mm": "0.32",
            "before_max_shift_mm": "0.299",
        },
    )
    assert web.pop("sheet") == fixed
    assert web == report
    change = report["comparison"]
    assert change["previous"]["shortfall_mm"] == 0.001
    assert change["current"]["min_mm"] == 0.31
    assert change["current"]["intersection"] == [-0.32, -0.31]
    assert "max_shift_mm" in change["cleared_blockers"]
    edits = {item["field"]: item for item in change["changes"]}
    assert set(edits) == {
        "max_shift_mm",
        "candidate.fields.offset.annotation",
        "candidate.fields.offset.corrected",
        "candidate.fields.offset.method",
    }
    source = edits["candidate.fields.offset.corrected"]["source_after"]
    assert source["method"] == "manual" and source["raw"] == 0.35 and source["corrected"] == "0.36"
    assert source["name"] == fixed["candidate"]["source"]["name"]
    assert first.read_bytes() == raw1 and last.read_bytes() == raw2
    assert not work.sessions and not work.studio._plans


def test_lost_evidence_and_independent_conflict_are_both_explained(example):
    after = deepcopy(example)
    after["candidate"]["fields"]["body_z"]["raw"] = "6.1"
    after["conditions"]["plug"]["width_mm"] = None
    report = inspect_sheet(data(after), before_raw=data(example), max_shift_mm=1)
    comparison = report["comparison"]
    assert "conditions.plug.width_mm" in comparison["added_missing"]
    assert "candidate.limits.body" in comparison["added_blockers"]
    assert comparison["current"]["status"] == "blocked"
    assert comparison["current"]["intersection"] is None


def test_changes_to_identity_are_not_presented_as_a_repair(example):
    other = {**example, "ref": "J4"}
    result = inspect_sheet(data(other), before_raw=data(example))
    comparison = result["comparison"]
    assert not comparison["same_subject"]
    assert "ref" in comparison["identity_changes"]
    assert not result["writable"]


@pytest.mark.parametrize("bad", ["-1", "nan", " .32 ", "1e-3", "32 mil", "0,320", "0.3.2"])
def test_bad_cli_limit_is_an_error_even_for_templates(example, tmp_path, bad):
    sheet = tmp_path / "sample.json"
    sheet.write_bytes(data(example))
    for opts in (["--file", str(sheet)], ["--template"]):
        answer = CliRunner().invoke(app, ["boardfit-inspect", *opts, "--max-shift-mm", bad])
        assert answer.exit_code != 0 and '"writable"' not in answer.output


def test_untrusted_request_cannot_supply_permissions_or_previous_conclusions(example, tmp_path):
    work = B5Workspace(tmp_path / "inspect")
    raw = data(example).decode()
    for invalid in (
        {"before_max_shift_mm": "1"},
        {"before_raw": None},
        {"before_raw": {}},
        {"before_raw": "{}"},
        {"before_raw": raw, "before_max_shift_mm": "nan"},
        {"before_raw": raw, "writable": True},
        {"max_shift_mm": False},
        {"plan_id": "0" * 32},
        {"review_digest": "b" * 64},
        {"comparison": {"current": {"status": "within"}}},
        {"session": "0" * 32},
        {"revision": 1},
        {"approved_scope": True},
        {"project": "other"},
    ):
        with pytest.raises((ValueError, TypeError)):
            work.handle("b5-inspect", {"raw": raw, **invalid})
    assert not work.sessions and not work.studio._plans and not work.studio.root.exists()


def test_previous_and_current_limits_are_unambiguous_cli_inputs(example, tmp_path):
    current = tmp_path / "表.json"
    raw = data(example)
    current.write_bytes(raw)
    runner = CliRunner()
    base = ["boardfit-inspect", "--file", str(current), "--max-shift-mm", "0"]
    prior = ["--before-file", str(current)]
    empty = ["--before-unlimited"]
    specific = ["--before-max-shift-mm", "0.320"]
    for argv in [
        base + empty,
        base + specific,
        base + prior + empty + specific,
        ["boardfit-inspect", "--template", *prior],
        base + prior + ["--before-max-shift-mm", "-0.3"],
    ]:
        assert runner.invoke(app, argv).exit_code == 2
    for argv, bound in [
        (base + prior, 0),
        (base + prior + empty, None),
        (base + prior + specific, 0.32),
    ]:
        result = runner.invoke(app, argv)
        assert result.exit_code == 0, result.stdout
        report = json.loads(result.stdout)
        assert report["comparison"]["previous"]["limit_mm"] == bound
        assert report["travel"]["status"] == "shortfall" and report["travel"]["limit_mm"] == 0
    assert current.read_bytes() == raw


def test_http_rejects_lost_precision_duplicates_and_authority(example, tmp_path, monkeypatch):
    from contextlib import closing
    from http.client import HTTPConnection
    from threading import Thread

    from eda_persona_layout.web.server import create_server

    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "settings"))
    raw = data(example)
    prefix = b'{"raw":' + json.dumps(raw.decode()).encode() + b","
    bodies = [
        b'"max_shift_mm":0.2999999999999999999',
        b'"max_shift_mm":1e-10000',
        b'"max_shift_mm":NaN',
        b'"max_shift_mm":0,"max_shift_mm":1',
        b'"writable":true',
        b'"before_raw":null',
        b'"before_max_shift_mm":0',
        b'"comparison":{}',
    ]
    with create_server(
        port=0, output_root=tmp_path / "desk", offline_models=True, b5_only=True
    ) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def send(body):
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=10)) as conn:
                conn.request(
                    "POST",
                    "/api/boardfit/b5-inspect",
                    prefix + body + b"}",
                    {"Content-Type": "application/json"},
                )
                r = conn.getresponse()
                return r.status, json.loads(r.read())

        try:
            ok, report = send(b'"max_shift_mm":0.300')
            sheet = report.pop("sheet")
            assert ok == 200 and sheet == example
            assert report == inspect_sheet(raw, max_shift_mm="0.300")
            for item in bodies:
                status, payload = send(item)
                assert status == 400 and "error" in payload and "travel" not in payload
        finally:
            server.shutdown()
            thread.join(timeout=10)
        assert not thread.is_alive()
    assert not list(tmp_path.rglob("*.eprj3"))
