"""Explicit component assignments keep their complete literal and designator."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation


@pytest.mark.parametrize(
    "literal",
    [
        "R1 的 5.Ω1k",
        "R1 = 5.1kΩΩ",
        "C2 用 10uFΩ",
        "R6 用 82kΩΩ",
        "R3=1.2e4Ω",
        "R4 的值为 1kΩΩ",
        "R1 指定为 5.1kW",
        "C3 = 10Fµ",
        "C3= 22uF 以上",
        "C1：10.µF",
        "C2=0",
        "R6=NaN",
        "R1=Infinity",
        "C2=-Inf",
        "C2 用 10uF + 10uF",
        "R6=82k 或 100k",
        "R1 = 5.10 kΩ / 1206",
        "C2= 1 0uF",
        "R1 = 5.1 kΩ ?",
        "C9 = 10uF",
        "R8 取 51Ω",
        "C2 取 1uF",
        "R6=",
        "C2：待定",
    ],
)
@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_invalid_reference_stops_before_inference(tmp_path, literal, strategy):
    result, calls = generate(tmp_path, WISH + "。" + literal, strategy)
    assert calls == 0 and not result.ok and not native(tmp_path)
    finding = result.critic_report.findings_by_designator["project"][0]
    assert finding["code"] != "ENV_ERROR"
    assert literal in finding["message"], finding


@pytest.mark.parametrize(
    "literal,key,value",
    [
        ("R1 的值为 5.1kΩ", "R1", "5.1k"),
        ("Ｒ１＝５．１ｋΩ", "R1", "5.1k"),
        ("R1 取 5100 Ω", "R1", "5.1k"),
        ("C2 用 10µF", "C2", "10uF"),
        ("C2：10 μF", "C2", "10uF"),
        ("C2=10000nF", "C2", "10uF"),
        ("R6 用 82kΩ", "timing_r", "82k"),
        ("C3=22uF", "timing_c", "22uF"),
        ("R7=270Ω", "emitter", "270"),
        ("R3 取 12000 欧姆", "program", "12k"),
        ("R4=1k", "R4", "1k"),
    ],
)
def test_valid_raw_text_maps_back_to_original_statement(literal, key, value):
    rec = inspect_request(WISH + "。" + literal)
    assert not rec["problems"]
    row = rec["items"][key]
    assert row["expected"] == value
    assert row["source"] == "explicit"
    assert any(s["text"] == literal for s in row["spans"])


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_supported_component_assignments_must_be_seen_on_each_view(tmp_path, strategy):
    text = WISH + "。R1=5.1kΩ，C2=10μF，R6=82kΩ"
    result, calls = generate(tmp_path, text, strategy)
    assert result.ok and calls == 1, result.critic_report.findings_by_designator
    report = check_generation(tmp_path, text)
    assert report["passed"]
    rows = {row["key"]: row for row in report["requirement_check"]["rows"]}
    for key, ref in [("R1", "R1"), ("C2", "C2"), ("timing_r", "R6")]:
        row = rows[key]
        assert row["expected"] == row["actual"]
        assert all(r["refs"] == [ref] for r in row["proof"].values())
    assert report["requested"] == {"timing_r": "82k"}


def test_multiple_names_for_one_field_do_not_weaken_a_conflict():
    rec = inspect_request(WISH + "。R6=82kΩ，定时电阻 100kΩ")
    assert any(p["key"] == "timing_r" and "冲突" in p["message"] for p in rec["problems"])
