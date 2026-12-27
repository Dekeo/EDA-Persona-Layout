"""A shared number must suit each part, including the first one in the phrase."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation


@pytest.mark.parametrize(
    "tail,keys,expected",
    [
        ("R1、R2均采用5.1kΩ", ["R1", "R2"], "5.1k"),
        ("R1 和 R2 都用 5.1kΩ", ["R1", "R2"], "5.1k"),
        ("R1=R2=5100Ω", ["R1", "R2"], "5.1k"),
        ("Ｒ１，Ｒ２各取５．１ｋΩ", ["R1", "R2"], "5.1k"),
        ("C1、C2各装10µF", ["C1", "C2"], "10uF"),
        ("C2与C1=10μF", ["C2", "C1"], "10uF"),
        ("C2、C1同取10uF", ["C2", "C1"], "10uF"),
        ("C1的容量用10μF", ["C1"], "10uF"),
        ("5.1千欧用于R1和R2", ["R1", "R2"], "5.1k"),
        ("10微法拉作为C2", ["C2"], "10uF"),
        ("5.1 kΩ 给 R1", ["R1"], "5.1k"),
        ("82kΩ用于R6", ["timing_r"], "82k"),
        ("R1（5.1kΩ）", ["R1"], "5.1k"),
    ],
)
def test_consistent_nominals_keep_every_designator_and_literal(tail, keys, expected):
    brief = WISH + "。" + tail
    record = inspect_request(brief)
    assert not record["problems"]
    for key in keys:
        item = record["items"][key]
        assert item["expected"] == expected and item["source"] == "explicit"
        (span,) = item["spans"]
        assert brief[span["start"] : span["end"]] == span["text"] == tail


@pytest.mark.parametrize(
    "tail,ref",
    [
        ("R6与R1=5.1kΩ", "R6"),
        ("U1、R1取5.1kΩ", "U1"),
        ("D1和C2选10μF", "D1"),
        ("R1与R6=82kΩ", "R1"),
        ("R1和C2取10uF", "R1"),
        ("C2和R1取5.1kΩ", "C2"),
        ("R1、R2、R3用12k", "R2"),
        ("R6，R1用5.1kΩ", "R6"),
        ("R10、R1选5.1kΩ", "R10"),
        ("5.1kΩ用于C2", "C2"),
        ("C1与C2均为10uFΩ", "C1"),
        ("请勿把R1设为5.1kΩ", "R1"),
        ("别将C2指定为10uF", "C2"),
        ("请避免使用82kΩ作为R6", "R6"),
        ("R1设为５．¹kΩ", "R1"),
        ("C2=1⁰µF", "C2"),
        ("R1=(5.1kΩ)Ω", "R1"),
    ],
)
def test_conflicting_group_cannot_leave_the_first_reference_at_its_default(tail, ref):
    record = inspect_request(WISH + "。" + tail)
    assert any(ref in p["message"] for p in record["problems"]), record["problems"]


@pytest.mark.parametrize(
    "tail",
    [
        "容量为5mF",
        "电容取47pF",
        "改为1mH",
        "电阻选3千欧",
        "C2容量错了，要1mF",
        "充电电容改成2.2法拉",
    ],
)
def test_unbound_device_value_needs_clarification(tail):
    record = inspect_request(WISH + "。" + tail)
    assert record["problems"]


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_model_receives_only_consistent_shared_assignments(tmp_path, strategy):
    wrong = WISH + "。R1 与 R6 取 82kΩ"
    result, calls = generate(tmp_path / "wrong", wrong, strategy)
    assert not result.ok and calls == 0 and not native(tmp_path)
    assert (
        "R1 与 R6 取 82kΩ" in result.critic_report.findings_by_designator["project"][0]["message"]
    )
    text = WISH + "。R1、R2均采用5.1kΩ，C1与C2取10μF，82kΩ用于R6"
    result, calls = generate(tmp_path / "right", text, strategy)
    assert result.ok and calls == 1
    report = check_generation(tmp_path / "right", text)
    assert report["passed"]
    rows = {r["key"]: r for r in report["requirement_check"]["rows"]}
    for key in ["R1", "R2", "C1", "C2", "timing_r"]:
        row = rows[key]
        assert row["source"] == "explicit" and row["expected"] == row["actual"]
        assert all(v["value"] == row["expected"] for v in row["proof"].values())
    assert report["requested"] == {"timing_r": "82k"}
