"""A required path can still be bypassed, shorted or driven by an unnoticed extra pin."""

from collections import defaultdict

import pytest

from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.core.models import NetConnection, PinDef
from eda_persona_layout.critic.breathing import function_findings, review_breathing
from eda_persona_layout.critic.critic import DesignCritic
from eda_persona_layout.eda.eprj3 import Eprj3IO


@pytest.fixture
def board():
    return breathing_light("Extra terminal").to_design()


def rebuild(design):
    terminals = defaultdict(list)
    for c in design.components:
        for p in c.pins:
            if p.net:
                terminals[p.net].append((c.designator, p.number))
    design.nets = [NetConnection(net_name=k, nodes=v) for k, v in terminals.items()]
    return design


@pytest.mark.parametrize(
    "ref, number, label, net",
    [
        ("U2", "3", "OUT", "GND"),
        ("U2", "3", "NC", "VIN"),
        ("U1", "6", "STDBY", "BAT"),
        ("U1", "10", "extra", "RAMP"),
        ("J1", "A1", "GND", "VBUS"),
        ("Q1", "4", "NC", "LEDK"),
        ("U2", "9", "NC", "GND"),
    ],
)
def test_unverified_additional_connections_block_functional_release(board, ref, number, label, net):
    board.get_component(ref).pins.append(PinDef(number=number, name=label, net=net))
    assert not rebuild(board).validate_integrity()
    report = review_breathing(board)
    assert not report["passed"]
    assert any(
        (ref, number) in e.terminals and net in e.net_names for e in function_findings(report)
    )
    assert not DesignCritic.audit(board, require_breathing=True).passed


@pytest.mark.parametrize(
    "ref, number, label, net",
    [
        ("U2", "3", "OUT", None),
        ("U1", "6", "NC", None),
        ("U1", "6", "NC", "NC_6"),
        ("U2", "3", "OUT", "NC_3"),
    ],
)
def test_explicit_isolated_outputs_are_not_guessed_connections(board, ref, number, label, net):
    board.get_component(ref).pins.append(PinDef(number=number, name=label, net=net))
    result = review_breathing(rebuild(board))
    assert result["passed"], result["errors"]
    assert f"{ref}.{number}" in result["isolated"]


def test_shared_nc_label_does_not_waive_the_electrical_connection(board):
    for ref, pin in [("U1", "6"), ("U2", "3")]:
        board.get_component(ref).pins.append(PinDef(number=pin, name="NC", net="NC_5"))
    report = review_breathing(rebuild(board))
    assert not report["passed"]
    assert "U1.6" in str(report["errors"]) and "U2.3" in str(report["errors"])


@pytest.mark.parametrize("a, b", [("VBUS", "GND"), ("VIN", "BAT"), ("RAMP", "DIS")])
def test_extra_shorting_bridge_fails_even_if_every_required_path_still_exists(board, a, b):
    jumper = board.get_component("R4").model_copy(deep=True)
    jumper.designator = "R8"
    jumper.value = "0"
    jumper.pins[0].net, jumper.pins[1].net = a, b
    board.components.append(jumper)
    problems = review_breathing(rebuild(board))
    assert not problems["passed"]
    assert {"R8.1", "R8.2"} <= {pin for r in problems["errors"] for pin in r["terminals"]}


@pytest.mark.parametrize(
    "ref, name",
    [
        ("U1", "not a TP4056"),
        ("U2", "TLC5550"),
        ("U2", "not TLC555"),
        ("Q1", "BCV470"),
        ("J1", "unidentified connector"),
        ("J2", "Unprotected 1S battery"),
        ("J2", "不带保护的锂电池"),
        ("R3", "not a resistor"),
    ],
)
def test_substrings_and_a_matching_package_are_not_evidence_of_a_part(board, ref, name):
    board.get_component(ref).name = name
    assert not review_breathing(board)["passed"]


@pytest.mark.parametrize(
    "ref, number, label",
    [
        ("U2", "1", "VCC"),
        ("U1", "3", "BAT"),
        ("D1", "2", "K"),
        ("D2", "1", "A"),
        ("J1", "A5", "GND"),
        ("Q1", "2", "C"),
        ("J2", "1", "GND"),
    ],
)
def test_known_function_names_cannot_contradict_pin_numbers(board, ref, number, label):
    p = next(p for p in board.get_component(ref).pins if p.number == number)
    p.name = label
    report = review_breathing(board)
    assert not report["passed"]
    assert any((ref, number) in item.terminals for item in function_findings(report))


def test_numeric_pin_labels_do_not_change_connectivity(board):
    for part in board.components:
        for pin in part.pins:
            if part.role not in {"led", "connector"}:
                pin.name = pin.number
    assert review_breathing(board)["passed"]


def test_duplicate_logical_endpoint_is_located_before_export(board, tmp_path):
    net = board.nets[0]
    net.nodes.append(net.nodes[0])
    ref, pin = net.nodes[0]
    assert any("duplicate" in s and f"{ref}.{pin}" in s for s in board.validate_integrity())
    with pytest.raises(ValueError, match="duplicate"):
        Eprj3IO.write(board, tmp_path / "duplicate")
    assert not list(tmp_path.iterdir())


def test_declared_timing_capacitor_rating_must_cover_the_power_assumption(board):
    board.get_component("C3").rated_voltage = 0.8
    result = review_breathing(board)
    assert not result["passed"]
    assert not result["paths"]["timer"]["passed"]
    assert "C3" in str(result["errors"])


def test_signal_net_cannot_be_redeclared_as_an_additional_supply(board):
    rail = board.power_rails[0].model_copy(deep=True)
    rail.net_name = "CTRL"
    rail.source_designator = "U2"
    rail.nominal_v = 3.7
    rail.is_ground = False
    board.power_rails.append(rail)
    result = review_breathing(board)
    assert not result["passed"]
    assert "CTRL" in str(result["errors"])
