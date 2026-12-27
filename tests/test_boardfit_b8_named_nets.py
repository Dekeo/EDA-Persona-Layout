"""An explicit endpoint must agree with independent native and CSV reads."""

import json
import shutil

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native
from test_boardfit_b8_native_diagnostics import damage

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation


@pytest.mark.parametrize(
    "text,endpoint,net",
    [
        ("Ｊ２．１ 接 ＢＡＴ", "J2.1", "BAT"),
        ("J2 引脚 2 接地", "J2.2", "GND"),
        ("D1.1=LEDK", "D1.1", "LEDK"),
        ("D2.2→VBUS", "D2.2", "VBUS"),
        ("U2 的第6脚接到 RAMP", "U2.6", "RAMP"),
        ("R1.2 接 GND", "R1.2", "GND"),
        ("S1.2 连接至 VIN", "S1.2", "VIN"),
        ("J1.A5 接 CC1", "J1.A5", "CC1"),
        ("U1.4 接 VBUS", "U1.4", "VBUS"),
    ],
)
def test_named_terminal_has_one_auditable_network(text, endpoint, net):
    brief = WISH + "。" + text + "。"
    record = inspect_request(brief)
    assert not record["problems"]
    row = record["items"][endpoint]
    assert row["source"] == "explicit" and row["expected"] == net
    (span,) = row["spans"]
    assert brief[span["start"] : span["end"]] == text


@pytest.mark.parametrize(
    "text,term",
    [
        ("J2.1接VBUS", "J2.1"),
        ("J2.2 接 BAT", "J2.2"),
        ("D2.1 接 RAMP", "D2.1"),
        ("D2 接到 RAMP", "D2"),
        ("U1.6 = NC", "U1.6"),
        ("U1.9 接地", "U1.9"),
        ("U2.3 接 VIN", "U2.3"),
        ("U2.6 接 GND", "U2.6"),
        ("R4.1 接到未知网", "R4.1"),
        ("R4.1 = VBUS / IND", "R4.1"),
        ("J2.1 接 BAT。J2.1 接 GND", "J2.1"),
        ("D2.2=IND。R4.1=IND", "R4"),
        ("D1.2接VIN，主灯需要8颗", "D1.2"),
    ],
)
def test_unavailable_terminal_or_contradictory_topology_is_retained(text, term):
    record = inspect_request(WISH + "。" + text)
    assert record["problems"] and any(term in p["message"] for p in record["problems"])


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_check_requested_pin_in_every_source(tmp_path, strategy):
    text = WISH + "。D1.1接LEDK。J2.1=BAT。J2 引脚2接地。U2.6 接 RAMP"
    folder = tmp_path / "verified"
    result, calls = generate(folder, text, strategy)
    assert calls == 1 and result.ok, result.critic_report
    report = check_generation(folder, text)
    assert report["passed"]
    rows = {r["key"]: r for r in report["requirement_check"]["rows"]}
    for endpoint, net in {"D1.1": "LEDK", "J2.1": "BAT", "J2.2": "GND", "U2.6": "RAMP"}.items():
        row = rows[endpoint]
        assert row["expected"] == row["actual"] == net
        assert row["refs"] == [endpoint.split(".")[0]]
        assert set(row["proof"]) == {"logical", "schematic", "pcb", "bom"}
        assert all(v["terminals"][endpoint] == net for v in row["proof"].values())
    if strategy == "modules":
        bad = shutil.copytree(folder, tmp_path / "tamper")
        damage(bad, "pad_power")
        result = check_generation(bad, text)
        assert not result["passed"] and "J2.1" in result["error"]


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_wrong_endpoint_does_not_start_a_model(tmp_path, strategy):
    text = WISH + "。D2.1接RAMP"
    result, calls = generate(tmp_path / "unsupported", text, strategy)
    assert calls == 0 and not result.ok and not native(tmp_path)
    assert "D2.1" in str(result.critic_report)


def test_indicator_order_is_not_auto_fixed(tmp_path):
    text = WISH + "。D2.2 接 VBUS"
    result, calls = generate(
        tmp_path / "wrong", text, "modules", values={"indicator_series": "R_LED"}
    )
    assert calls == 1 and not result.ok and not native(tmp_path)
    assert "D2.2" in str(result.critic_report) and "IND" in str(result.critic_report)
    result, calls = generate(
        tmp_path / "right", text, "modules", values={"indicator_series": "LED_R"}
    )
    assert result.ok and calls == 1
    stored = json.loads((tmp_path / "right" / "generation_review.json").read_bytes())
    assert any(row["key"] == "D2.2" and row["actual"] == "VBUS" for row in stored["rows"])
