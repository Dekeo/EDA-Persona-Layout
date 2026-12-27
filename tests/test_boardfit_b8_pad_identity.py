"""A library match cannot grant an unstated electrical connection."""

import pytest

from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.core.models import PinDef
from eda_persona_layout.eda.lcsc_resolver import _map_pins, select_candidate


def test_a_declared_shield_is_not_a_signal_ground_substitute():
    port = breathing_light("local").get_component("J1")
    contacts = {pin.number: pin.name for pin in port.pins}
    port.pins.append(PinDef(number="S", name="SHIELD", net="GND"))
    assert _map_pins(port, contacts, usb=True, charger=False) is None
    match, remap = _map_pins(port, {**contacts, "E": "SHIELD"}, usb=True, charger=False)
    assert match["S"] == "E" and not remap


def test_ep_absence_cannot_be_inferred_from_a_power_connection():
    device = breathing_light("local").get_component("U1")
    contacts = {pin.number: pin.name for pin in device.pins}
    device.pins = [p for p in device.pins if p.name != "EP"]
    assert _map_pins(device, contacts, usb=False, charger=True) is None
    device.pins.append(PinDef(number="9", name="EP", net="RETURN"))
    match, remap = _map_pins(device, contacts, usb=False, charger=True)
    assert match["9"] == "9" and not remap
    assert device.pins[-1].net == "RETURN"


def _candidate(device):
    return {
        "uuid": "d",
        "displayTitle": device.name,
        "footprint": {"title": device.package, "uuid": "f"},
        "symbol": {"uuid": "s"},
        "attributes": {"Supplier Part": "C12345"},
        "pins": [{"pinNumber": p.number, "pinName": p.name} for p in device.pins],
    }


def test_duplicate_candidate_pin_numbers_are_ambiguous_even_if_labels_agree():
    device = breathing_light("local").get_component("U1")
    candidate = _candidate(device)
    assert select_candidate(device, [candidate], "project", "project-library")
    candidate["pins"].append(candidate["pins"][-1].copy())
    assert select_candidate(device, [candidate], "project", "project-library") is None


@pytest.mark.parametrize("label", ["NC", "N.C.", "NO_CONNECT", "DNC", "EP", "PAD", "SHIELD"])
def test_active_ic_cannot_drive_a_special_pad_by_number_alone(label):
    device = breathing_light("local").get_component("U2")
    candidate = _candidate(device)
    assert select_candidate(device, [candidate], "project", "project-library")
    candidate["pins"][1]["pinName"] = label
    assert select_candidate(device, [candidate], "project", "project-library") is None


def test_charger_extra_ground_cannot_create_an_inferred_parallel_connection():
    device = breathing_light("local").get_component("U1")
    candidate = _candidate(device)
    device.pins = [p for p in device.pins if p.name != "EP"]
    candidate["pins"][-1]["pinName"] = "GND"
    assert select_candidate(device, [candidate], "project", "project-library") is None


def test_ic_with_an_additional_ep_needs_an_explicit_decision():
    device = breathing_light("local").get_component("U2")
    candidate = _candidate(device)
    candidate["pins"].append({"pinNumber": "P", "pinName": "EP"})
    assert select_candidate(device, [candidate], "project", "project-library") is None
    device.pins.append(PinDef(number="P", name="EP", net="THERMAL"))
    assert select_candidate(device, [candidate], "project", "project-library")


def test_a_generic_pad_label_does_not_prove_an_ep_role():
    device = breathing_light("local").get_component("U1")
    candidate = _candidate(device)
    candidate["pins"][-1]["pinName"] = "PAD"
    assert select_candidate(device, [candidate], "project", "project-library") is None
    candidate["pins"][-1]["pinName"] = "EXPOSED PAD"
    assert select_candidate(device, [candidate], "project", "project-library")


def test_number_s1_does_not_make_explicit_nc_a_shield():
    port = breathing_light("local").get_component("J1")
    contacts = {pin.number: pin.name for pin in port.pins}
    port.pins.append(PinDef(number="S", name="SHIELD", net="GND"))
    assert _map_pins(port, {**contacts, "S1": "NC"}, usb=True, charger=False) is None


def test_active_ic_explicit_unconnected_nc_is_kept_but_cannot_be_wired():
    device = breathing_light("local").get_component("U2")
    device.pins.append(PinDef(number="AUX", name="NC"))
    candidate = _candidate(device)
    assert select_candidate(device, [candidate], "project", "project-library")
    device.pins[-1].net = "VCC"
    assert select_candidate(device, [candidate], "project", "project-library") is None
