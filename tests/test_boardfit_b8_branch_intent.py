"""Series and parallel qualifiers belong to the branch they describe."""

import pytest
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate, native

from eda_persona_layout.agents.generation_scope import inspect_request
from eda_persona_layout.boardfit.generation_check import check_generation


@pytest.mark.parametrize(
    "tail",
    [
        "R1和R2并联",
        "C1和C2串联",
        "D1与D2串联",
        "R1串R2",
        "R1与D2串联",
        "主灯两串四并",
        "主灯八颗串联",
        "呼吸灯需要8颗，串联使用",
        "主灯八颗并联",
        "8颗主灯直接并联",
        "主灯八颗串联，每颗都有独立限流电阻",
        "主灯8颗，每颗各串一个 100Ω 电阻",
        "8颗主灯，每颗串两只电阻",
        "主灯八颗一共一颗电阻",
        "主灯8颗，共用一只限流电阻",
        "每个LED要独立限流",
        "充电指示灯并联限流电阻",
        "充电指示灯与R5串联",
    ],
)
def test_unavailable_wiring_stays_with_the_affected_load(tail):
    brief = WISH + "。" + tail
    record = inspect_request(brief)
    assert record["items"]["battery"]["source"] == "default"
    assert record["problems"] and any(
        p["key"] == "wiring" and any(span["text"] in tail for span in p["spans"])
        for p in record["problems"]
    )


@pytest.mark.parametrize(
    "tail",
    [
        "两块串联锂电池给主灯供电",
        "给呼吸灯供电用两节串联",
        "电芯两节，并联",
        "锂电池用2S，主灯8颗",
        "采用串联电池给主灯供电",
    ],
)
def test_cell_configuration_is_still_checked_when_the_load_is_mentioned(tail):
    record = inspect_request(WISH + "。" + tail)
    assert record["items"]["battery"]["source"] == "explicit"
    assert any(p["key"] == "battery" for p in record["problems"])


@pytest.mark.parametrize(
    "tail",
    [
        "先说两块电池串联。更正为一节电池",
        "电池要两节串联。更正：电池为1S",
        "给电池组2串1并，改成1S",
    ],
)
def test_a_corrected_cell_arrangement_is_not_an_outstanding_lamp_order(tail):
    record = inspect_request(WISH + "。" + tail)
    assert any(h["key"] == "battery" and h["superseded"] for h in record["history"])
    assert record["items"]["battery"]["expected"] == "1S"
    assert not record["problems"]


@pytest.mark.parametrize(
    "tail,lamps",
    [
        ("主灯数量8并且1只指示灯", 8),
        ("主灯数量为1并带USB-C", 1),
        ("8颗灯珠，D2并不计入总数", 8),
        ("D2并非呼吸灯", 1),
        ("主灯8并配一颗充电指示灯", 8),
        ("锂电池1并且有保护", 1),
        ("电池数量1并带保护", 1),
    ],
)
def test_conjunction_after_a_count_or_ref_is_not_a_parallel_branch(tail, lamps):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    assert record["items"]["main_count"]["expected"] == lamps
    assert record["items"]["battery"]["expected"] == "1S"


@pytest.mark.parametrize(
    "tail",
    [
        "主灯8颗，每颗各自串联独立的51Ω均流电阻",
        "八颗主灯且每颗串一个51Ω电阻",
        "8颗主灯并联，每颗都有独立限流电阻",
        "主灯八颗，每颗都要独立的均流电阻",
        "八灯环，每颗单独串一个电阻",
        "主灯8颗并联，各有独立均流电阻",
        "主灯需要8颗，每颗串一个51Ω限流电阻",
        "8颗主灯各有一颗均流电阻",
        "呼吸主灯并联八颗，各自有均流电阻",
        "电池1S，主灯八颗，分别装一颗51Ω均流电阻",
    ],
)
def test_one_resistor_per_branch_is_not_an_extra_lamp(tail):
    record = inspect_request(WISH + "。" + tail)
    assert not record["problems"]
    assert record["items"]["main_count"]["expected"] == 8
    assert record["items"]["main_branches"]["expected"] == 8
    expected = "explicit" if "电池1S" in tail else "default"
    assert record["items"]["battery"]["source"] == expected


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_wrong_load_topology_never_contacts_a_model(tmp_path, strategy):
    result, calls = generate(tmp_path, WISH + "。八颗主灯串联", strategy)
    assert not result.ok and calls == 0 and not native(tmp_path)
    assert "八颗主灯串联" in result.critic_report.findings_by_designator["project"][0]["message"]


@pytest.mark.parametrize("strategy", ["modules", "terminals"])
def test_series_pair_is_verified_independently_of_the_order(tmp_path, strategy):
    text = WISH + "。充电指示灯D2和电阻R4串联。"
    result, calls = generate(tmp_path, text, strategy)
    assert result.ok and calls == 1
    report = check_generation(tmp_path, text)
    assert report["passed"]
    row = next(r for r in report["requirement_check"]["rows"] if r["key"] == "indicator_pair")
    for proof in row["proof"].values():
        assert proof["refs"] == ["D2", "R4"]
        assert proof["value"] == "D2 串联 R4"


def test_eight_separate_branches_are_proven_in_the_files(tmp_path):
    text = WISH + "。主灯8颗，每颗串一个51Ω限流电阻。"
    result, calls = generate(tmp_path, text, "modules", values={"light": "ring8_red"})
    assert calls == 1 and result.ok, result.critic_report
    report = check_generation(tmp_path, text)
    assert report["passed"]
    row = next(r for r in report["requirement_check"]["rows"] if r["key"] == "main_branches")
    assert row["expected"] == row["actual"] == 8
    assert set(row["proof"]) == {"logical", "schematic", "pcb", "bom"}
    for proof in row["proof"].values():
        mapping = proof["branches"]
        assert set(mapping) == {"D1", *(f"D{i}" for i in range(3, 10))}
        assert set(mapping.values()) == {f"R{i}" for i in range(8, 16)}
        for lamp, resistor in mapping.items():
            assert proof["terminals"][f"{lamp}.2"] in {
                proof["terminals"][f"{resistor}.1"],
                proof["terminals"][f"{resistor}.2"],
            }
