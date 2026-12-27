"""Read-only ranking, local advice and measurement sheets for the 6+4 fixture."""

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from eda_persona_layout.boardfit.b5_brief import compare_advice, read_advice
from eda_persona_layout.boardfit.b5_examples import B5_TEXT, make_original
from eda_persona_layout.boardfit.b5_intake import (
    blank_sheet,
    decode_sheet,
    example_sheet,
    inspect_sheet,
)
from eda_persona_layout.boardfit.b5_review import (
    fixture_pair,
    order_key,
    rank_fixture,
    select_fixture,
)
from eda_persona_layout.boardfit.cases import run_cases
from eda_persona_layout.boardfit.replacement import SourceBundle, _scope, assess, exchange_for
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.cli import app
from eda_persona_layout.llm.local_gguf import LocalGGUF


@pytest.fixture(scope="module")
def board(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("fixture"))


@pytest.fixture
def studio(tmp_path):
    with format_edition(None):
        yield Studio(tmp_path / "out")


@pytest.fixture
def draft(studio, board):
    return studio.open_project(*board)


def raw(data):
    return json.dumps(data, ensure_ascii=False).encode()


def test_ranking_locks_and_bound_choice(studio, draft):
    data = rank_fixture(studio, draft)
    assert not studio._plans and not studio.root.exists()
    assert data["counts"] == {"eligible": 3, "review": 1, "blocked": 3}
    assert data["recommended"] == "direct"
    assert data["scope"]["mentioned"] == ["外壳", "安装孔", "按键", "灯窗"]
    assert len(data["scope"]["fixed_components"]) == 23
    assert set(data["scope"]["direct_nets"]) == {"VBUS", "GND", "CC1", "CC2", "SHIELD"}
    assert len(data["scope"]["protected_nets"]) == 10
    assert data["advice"]["status"] == "not_run" and data["advice"]["raw"] is None
    assert not data["advice"]["mock"] and not data["advice"]["can_approve"]
    rows = {r["key"]: r for r in data["candidates"]}
    assert list(rows)[:3] == ["direct", "negative", "shift"]
    assert not any("id" in row for row in rows.values())
    assert rows["unknown"]["issues"][0]["focus"] == {"view": "pads", "mark": "10"}
    assert rows["mismatch"]["issues"][0]["focus"] == {"view": "pads", "mark": "8"}
    assert rows["shoulder"]["issues"][0]["focus"]["mark"] == "plug_shoulder"
    assert rows["shift"]["states"]["direct"]["along_error_mm"] == pytest.approx(0.35)
    assert rows["shift"]["states"]["compensated"]["along_error_mm"] == 0
    assert (
        rows["shift"]["metrics"]["track_length_mm"] < rows["negative"]["metrics"]["track_length_mm"]
    )
    # Earlier criteria beat total length. An unrelated net edit also beats displacement in priority.
    synthetic = deepcopy(rows["direct"])
    synthetic["metrics"]["other_nets"] = ["VIN"]
    assert order_key(rows["shift"]) < order_key(synthetic)
    assert order_key(rows["negative"]) < order_key(rows["shift"])
    with pytest.raises(ValueError, match="请先确认"):
        select_fixture(studio, draft, data, "direct", approve_scope=False)
    for key in ("unknown", "mismatch", "shoulder", "tall", "not-a-candidate"):
        with pytest.raises(ValueError, match="硬约束"):
            select_fixture(studio, draft, data, key, approve_scope=True)
    plan = select_fixture(studio, draft, data, "shift", approve_scope=True)
    assert plan["approval_digest"] and plan["id"]
    altered = deepcopy(data)
    altered["candidates"][0]["metrics"]["via_count"] = 0
    with pytest.raises(StalePlan):
        select_fixture(studio, draft, altered, "direct", approve_scope=True)
    with pytest.raises(ValueError, match="失效"):
        studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
    assert not studio.root.exists()


def test_comparison_without_operator_consent_cannot_construct_an_exchange(draft):
    bundle = SourceBundle()
    for k, v in fixture_pair("shift").items():
        bundle.add(k, v)
    item, _, _ = assess(draft, bundle, "J1", B5_TEXT, comparison_only=True, approve_scope=True)
    assert item["outcome"] == "compensated" and not item["approved_scope"]
    with pytest.raises(ValueError, match="未确认"):
        exchange_for(item)


@pytest.mark.parametrize(
    "text,reason",
    [
        ("J1 停产，外壳必须改。", "受保护"),
        ("移动 J1 的开孔，按键不动。", "受保护"),
        ("J1 换型，去掉所有安装孔。", "受保护"),
        ("更换 J1，一起移动 J1 和 D1。", "受保护"),
        ("更换 J1，要把旁边的 R8 一块挪开。", "受保护"),
        ("保留外壳安装孔，停产。", "位号"),
        ("J2 停产，请更换 J2。", "J2"),
        ("J1 需要备选，USB_DP 和 USB_DM 两条线禁止改动。", "USB_DP"),
        ("替换 J1，之后整板重排。", "超出"),
    ],
)
def test_out_of_scope_requirements_fail_before_ranking(studio, draft, text, reason):
    with pytest.raises(ValueError, match=reason):
        rank_fixture(studio, draft, text)
    assert not studio.root.exists() and not studio._plans


def test_named_net_locks_beat_model_and_comma_does_not_lock_j1(studio, draft):
    text = "更换 J1，S1 不动，禁止移动按键、灯窗和安装孔。VBUS 和 GND 两条线不能改。"
    data = rank_fixture(studio, draft, text)
    scope = data["scope"]
    assert not scope["locked"]
    assert set(scope["intent"]["locks"]) == {"S1", "D1", "D2", "H1", "H2", "H3", "H4"}
    assert set(scope["allowed_nets"]) == {"CC1", "CC2", "SHIELD"}
    assert [r["key"] for r in data["candidates"] if r["status"] == "eligible"] == ["direct"]
    assert all(
        any("VBUS" in i["message"] for i in r["issues"])
        for r in data["candidates"]
        if r["key"] in ("negative", "shift")
    )
    preview = rank_fixture(studio, draft, "只读评估 J1，任何网络不允许重布。")
    assert preview["scope"]["preview_only"] and not preview["scope"]["allowed_nets"]
    assert not preview["recommended"] and preview["counts"]["eligible"] == 0
    assert not studio.root.exists()


def test_local_advice_never_silently_grants_permission(draft, monkeypatch):
    with pytest.raises(TypeError):
        read_advice(B5_TEXT, model=object())
    prompt = "J1 停产。灯窗和开关保留，只能移动 J1，不允许重布 VBUS 和 GND。只分析。"
    item = {
        "ref": "J9",
        "replacement_reason": "停产",
        "keep_quote": "not in the brief",
        "keep_shell": True,
        "keep_mounts": False,
        "keep_buttons": False,
        "keep_windows": False,
        "movement_quote": "",
        "movement": "仅接口",
        "traces_quote": "",
        "protect_nets": [],
        "traces": "未说明",
        "preview_quote": "",
        "preview_only": False,
    }
    model = LocalGGUF("local-test", "a" * 64, None, None, None)

    def respond(messages, schema):
        assert messages[-1].content == prompt and len(messages) == 2
        assert set(schema["properties"]["protect_nets"]["items"]["enum"]) == {"J1", "VBUS", "GND"}
        return SimpleNamespace(
            content=json.dumps(item), parsed_json=item, model="test", latency_ms=10
        )

    monkeypatch.setattr(model, "chat_structured", respond)
    advice = read_advice(prompt, model)
    scope = _scope(draft, "J1", prompt, [], [], anchored=True)
    assert advice["status"] == "observed" and not advice["can_approve"]
    assert advice["raw"] == json.dumps(item) and advice["unmatched_quotes"] == ["keep_quote"]
    assert scope["preview_only"] and {"VBUS", "GND"} <= set(scope["protected"])
    assert len(compare_advice(advice, prompt, scope, "J1")) >= 4
    item["approve"] = True
    refused = read_advice(prompt, model)
    assert (
        refused["status"] == "failed" and refused["values"] is None and not refused["can_approve"]
    )


@pytest.mark.parametrize(
    "key,status,field",
    [
        ("direct", "review", "identity"),
        ("shift", "review", "identity"),
        ("unknown", "review", "candidate.pattern"),
        ("tall", "blocked", "candidate.center_z"),
        ("shoulder", "blocked", "candidate.reach"),
        ("mismatch", "blocked", "candidate.pattern.pads"),
    ],
)
def test_measured_parameters_never_unlock_an_exchange(studio, draft, board, key, status, field):
    before = project_hash(board[0])
    packet = example_sheet(draft, key)
    report = inspect_sheet(raw(packet), project=board[0])
    assert (
        report["mode"] == "read_only" and report["origin"] == "synthetic" and not report["writable"]
    )
    assert report["status"] == status and any(
        issue["field"] == field for issue in report["findings"]
    )
    assert report["copy"]["before"] == report["copy"]["after"] == before == project_hash(board[0])
    assert len(report["copy"]["patterns"]["candidate"]) == 10
    assert report["copy"]["schematic"]["connected_pins"] == 60
    assert "id" not in report and not studio._plans and not studio.root.exists()
    if key == "shift":
        assert report["states"]["alignment_delta_mm"] == [0, -0.35]
        assert not report["states"]["direct"]["ok"] and report["states"]["aligned"]["ok"]


@pytest.mark.parametrize(
    "edge,rotation,x,y,along,delta",
    [
        ("left", 0, 3.4, 27, 27, [0, -0.35]),
        ("bottom", 90, 27, 3.4, 27, [0.35, 0]),
        ("right", 180, 66.6, 27, 27, [0, 0.35]),
        ("top", -90, 27, 44.6, 27, [-0.35, 0]),
    ],
)
def test_board_motion_in_local_coordinate_frame(draft, edge, rotation, x, y, along, delta):
    data = example_sheet(draft)
    data["opening"].update(edge=edge, center_along_edge_mm=along)
    data["board"].update(angle_deg=rotation, x_mm=x, y_mm=y)
    result = inspect_sheet(raw(data))
    assert result["states"]["alignment_delta_mm"] == delta
    assert result["states"]["aligned"]["along_error_mm"] == 0
    assert result["status"] == "review" and not result["writable"]


def test_incomplete_schema_does_not_guess_missing_dimensions(draft):
    report = inspect_sheet(raw(blank_sheet()))
    assert not report["states"] and report["status"] == "review"
    data = example_sheet(draft)
    data["board"]["board_thickness_mm"] = None
    data["candidate"]["fields"]["reach"]["tolerance"] = None
    data["conditions"]["min_tip_length_mm"] = None
    report = inspect_sheet(raw(data))
    assert not report["states"] and report["status"] == "review"
    assert {"board.board_thickness_mm", "candidate.reach", "conditions"} <= {
        r["field"] for r in report["findings"]
    }
    data = example_sheet(draft)
    data["board"]["angle_deg"] = 90
    assert inspect_sheet(raw(data))["status"] == "blocked"
    data["board"]["angle_deg"] = 0
    data["origin"] = "measured"
    data["candidate"]["fields"]["offset"].update(raw="0.50", corrected="0.35")
    proof = inspect_sheet(raw(data))
    reading = next(r for r in proof["fields"]["candidate"] if r["key"] == "offset")
    assert reading["mm"] == 0.35 and reading["raw"] == "0.50" and reading["corrected"] == "0.35"
    assert proof["origin"] == "mixed" and not proof["writable"]


def test_reordered_duplicate_tab_rows_do_not_hide_conflicts(draft):
    data = example_sheet(draft)
    old, new = (data[k]["pattern"] for k in ("original", "candidate"))
    for p in (old, new):
        for row in p["pads"]:
            if row["role"] == "anchor":
                row["number"] = "7"
        p["shields"] = ["7"] * 4
    new["pads"].reverse()
    equal = inspect_sheet(raw(data))
    assert len([p for p in equal["pads"] if p["pin"] == "7"]) == 4
    assert not any(p["differences"] for p in equal["pads"])
    new["pads"][2]["net"] = "GND"
    changed = inspect_sheet(raw(data))
    assert (
        changed["status"] == "blocked"
        and sum("net" in p["differences"] for p in changed["pads"]) == 1
    )
    new["datum"] = "other"
    new["pads"][1]["x"] = 7.99
    assert not any("x" in p["differences"] for p in inspect_sheet(raw(data))["pads"])


def test_strict_json_and_cli_inspection(draft, tmp_path):
    data = example_sheet(draft)
    for invalid in [
        b'{"k":0,"k":1}',
        b"<html>",
        b"a" * 524289,
        raw(data | {"url": "x"}),
        raw(data | {"unit": "in"}),
    ]:
        with pytest.raises(ValueError):
            decode_sheet(invalid)
    runner = CliRunner()
    result = runner.invoke(app, ["boardfit-inspect", "--template"])
    assert result.exit_code == 0 and json.loads(result.stdout) == blank_sheet()
    path = tmp_path / "measurements.json"
    path.write_bytes(raw(data))
    result = runner.invoke(app, ["boardfit-inspect", "--file", str(path)])
    assert result.exit_code == 0 and not json.loads(result.stdout)["writable"]
    assert path.read_bytes() == raw(data)
    assert (
        runner.invoke(app, ["boardfit-inspect", "--template", "--file", str(path)]).exit_code != 0
    )


def test_replay_runs_without_a_client_and_preserves_existing_output(tmp_path):
    root = tmp_path / "replay"
    root.mkdir()
    sentinel = root / "existing.txt"
    sentinel.write_text("intact", encoding="utf8")
    with format_edition(None):
        outcome = run_cases(root, "B5")["B5"]
    assert outcome["outcome"] == "passed"
    assert sentinel.read_text(encoding="utf8") == "intact"
    detail = outcome["evidence"]
    assert detail["real_exchange"] == "not_achieved" and detail["origin"] == "synthetic"
    assert detail["source_unchanged"] and detail["denied"]["stale_plan"]["refused"]
    assert detail["groups"]["shift"]["decision"] == "rolled_back"
    assert detail["groups"]["shift"]["editable_rechecked"]
    assert detail["groups"]["negative"]["decision"] == "rejected"
    assert len(list(Path(detail["catalogue"]).parent.rglob("readback.json"))) == 3
