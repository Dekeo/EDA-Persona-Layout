"""Independent functional checks use numbered terminals, not the names of nets."""

import pytest

from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.core.models import NetConnection
from eda_persona_layout.critic.breathing import review_breathing
from eda_persona_layout.critic.electrical_audit import run_electrical_audit


def rebuild(board):
    groups = {}
    for part in board.components:
        for pin in part.pins:
            if pin.net:
                groups.setdefault(pin.net, []).append((part.designator, pin.number))
    board.nets = [NetConnection(net_name=k, nodes=v) for k, v in groups.items()]
    return board


def sample():
    return breathing_light("Synthetic").to_design()


@pytest.mark.parametrize("ring", [False, True])
def test_measured_paths_include_numbered_endpoints_and_component_values(ring):
    result = review_breathing(breathing_light("Example", ring=ring).to_design())
    assert result["passed"], result["errors"]
    assert set(result["paths"]) == {"charge", "supply", "timer", "drive"}
    assert all(item["passed"] and item["terminals"] for item in result["checks"])
    assert {"U2.2", "U2.6", "Q1.1"} <= set(result["paths"]["timer"]["terminals"])
    assert "R3" in result["values"] and result["values"]["R3"] == "10k"


@pytest.mark.parametrize(
    ("ref", "number", "dest", "where"),
    [
        ("J1", "B5", "CC1", "charge"),
        ("J1", "A12", "VIN", "charge"),
        ("U1", "4", "BAT", "charge"),
        ("U1", "5", "VIN", "charge"),
        ("U1", "2", "CTRL", "charge"),
        ("U1", "3", "CHG", "charge"),
        ("U1", "9", None, "charge"),
        ("C1", "1", "VIN", "charge"),
        ("C2", "2", "CC1", "charge"),
        ("S1", "2", "VBUS", "supply"),
        ("U2", "8", "BAT", "supply"),
        ("U2", "4", "GND", "supply"),
        ("U2", "6", "DIS", "timer"),
        ("R5", "1", "BAT", "timer"),
        ("R6", "1", "GND", "timer"),
        ("C3", "2", "DIS", "timer"),
        ("Q1", "1", "LEDK", "drive"),
        ("D1", "2", "VBUS", "drive"),
        ("R7", "1", "RAMP", "drive"),
        ("D2", "1", "VBUS", "charge"),
    ],
)
def test_one_corrupt_connection_is_localised_without_relying_on_singletons(
    ref, number, dest, where
):
    board = sample()
    pin = next(p for p in board.get_component(ref).pins if p.number == number)
    pin.net = dest
    result = review_breathing(rebuild(board))
    assert not result["passed"] and not result["paths"][where]["passed"]
    assert ref in str(result["errors"])


def test_renamed_nodes_and_refs_still_have_the_same_roles():
    board = sample()
    names = {net.net_name: f"N{i}" for i, net in enumerate(board.nets)}
    refs = {c.designator: c.designator + "7" for c in board.components}
    for c in board.components:
        c.designator = refs[c.designator]
        for pin in c.pins:
            pin.net = names[pin.net]
    for rail in board.power_rails:
        rail.net_name = names[rail.net_name]
        rail.source_designator = refs.get(rail.source_designator)
    result = review_breathing(rebuild(board))
    assert result["passed"], result["errors"]


@pytest.mark.parametrize("damage", ["value", "collapse", "fake", "missing", "empty", "polarity"])
def test_evidence_cannot_be_faked_with_names_or_disconnected_pins(damage):
    board = sample()
    if damage == "value":
        board.get_component("R1").value = "0"
    elif damage == "polarity":
        board.get_component("C3").polarity = "pin1_cathode"
    elif damage == "missing":
        board.components.remove(board.get_component("R6"))
    else:
        for part in board.components:
            for pin in part.pins:
                if damage == "collapse":
                    pin.net = "GND"
                elif damage == "fake":
                    pin.name = "NC"
                else:
                    pin.net = None
    result = review_breathing(rebuild(board))
    assert not result["passed"] and result["errors"]


def test_electrical_findings_keep_machine_readable_pin_ids():
    board = sample()
    protection = board.get_component("R3")
    protection.role = "protection"
    protection.name = "TVS"
    protection.is_series_passive = False
    protection.pins[1].net = "BAD"
    problems = {x.code: x for x in run_electrical_audit(rebuild(board))}
    assert problems["E5_PROTECTION_NO_GND"].terminals == [("R3", "1"), ("R3", "2")]
    assert problems["E7_DANGLING_SINGLE_PIN_NET"].terminals == [("R3", "2")]
