"""Use the same logical circuit at the JSON, domain, audit and publication boundaries."""

from copy import deepcopy

import pytest

from eda_persona_layout.agents.architect import _normalize_mounting_holes
from eda_persona_layout.agents.normalization import normalize_plan
from eda_persona_layout.agents.schemas import ArchitecturePlan, DesignBrief
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.core.models import PinDef
from eda_persona_layout.critic.critic import DesignCritic
from eda_persona_layout.eda.eprj3 import Eprj3IO


@pytest.fixture(scope="module")
def clean():
    design = template("single")
    assert not design.validate_integrity()
    assert DesignCritic.audit(design).passed
    return design


def c2(raw):
    return next(p for p in raw["components"] if p["designator"] == "C2")


@pytest.mark.parametrize("number", ["", " ", "\u3000", "\t \n", "\u200b", None, False, " 1 "])
def test_pin_identity_is_checked_before_normalizing_or_inferring_nets(clean, number):
    raw = clean.model_dump(mode="json")
    raw["nets"] = []
    c2(raw)["pins"][1]["number"] = number
    before = deepcopy(raw)
    with pytest.raises(ValueError, match=r"C2.*(?:pins\[1\]|pin 2)"):
        normalize_plan(raw)
    assert raw == before


def test_missing_number_and_missing_pin_table_are_diagnosed_in_context(clean):
    raw = clean.model_dump(mode="json")
    del c2(raw)["pins"][1]["number"]
    with pytest.raises(ValueError, match=r"C2.*pins\[1\]"):
        normalize_plan(raw)
    del c2(raw)["pins"]
    with pytest.raises(ValueError, match=r"C2.*pins"):
        normalize_plan(raw)


@pytest.mark.parametrize("number", [" ", "\u3000", "", "1"])
def test_model_construction_cannot_bypass_normalization(clean, number):
    raw = clean.model_dump(mode="json")
    c2(raw)["pins"][1]["number"] = number
    with pytest.raises(ValueError, match=r"C2.*pins\[1\]"):
        ArchitecturePlan.model_validate(raw)


@pytest.mark.parametrize("number", ["", " ", "\u3000", "\u200b", "1"])
def test_rebuilding_the_netlist_does_not_launder_a_bad_pin(clean, tmp_path, number):
    broken = clean.model_copy(deep=True)
    second = broken.get_component("C2").pins[1]
    second.number = number
    if number == "1":
        second.net = broken.get_component("C2").pins[0].net  # Duplicate even on one net.
    for net in broken.nets:
        net.nodes = [
            (part.designator, pin.number)
            for part in broken.components
            for pin in part.pins
            if pin.net == net.net_name
        ]
    errors = broken.validate_integrity()
    assert any("C2" in msg and "pins[1]" in msg for msg in errors)
    report = DesignCritic.audit(broken)
    assert not report.passed
    assert any(x["code"] == "INTEGRITY" for x in report.findings_by_designator["C2"])
    with pytest.raises(ValueError, match="C2"):
        Eprj3IO.write(broken, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("pin", ["", "\u3000", "Z99"])
def test_explicit_nodes_cannot_invent_logical_pins(clean, tmp_path, pin):
    broken = clean.model_copy(deep=True)
    broken.nets[0].nodes.append(("C2", pin))
    assert any("C2" in msg for msg in broken.validate_integrity())
    assert not DesignCritic.audit(broken).passed
    with pytest.raises(ValueError, match="C2"):
        Eprj3IO.write(broken, tmp_path)
    assert not list(tmp_path.iterdir())


def test_contradictory_explicit_net_cannot_be_published(clean, tmp_path):
    raw = clean.model_dump(mode="json")
    explicit = next(n for n in raw["nets"] if n["net_name"] == "VBUS")
    explicit["nodes"].append(["C2", "2"])
    broken = ArchitecturePlan.model_validate(normalize_plan(raw)).to_design()
    assert any("C2.2 assigned to multiple nets" in msg for msg in broken.validate_integrity())
    assert not DesignCritic.audit(broken).passed
    with pytest.raises(ValueError, match="C2.2"):
        Eprj3IO.write(broken, tmp_path)
    assert not list(tmp_path.iterdir())


def test_separate_unused_package_pins_and_alphanumeric_numbers_survive(clean):
    raw = clean.model_dump(mode="json")
    usb = next(c for c in raw["components"] if c["designator"] == "J1")
    usb["pins"].extend([PinDef(number=n, name="NC").model_dump() for n in ("A6", "B6")])
    c2(raw)["pins"][1]["number"] = 2
    normalized = normalize_plan(raw)
    parsed = ArchitecturePlan.model_validate(normalized).to_design()
    assert not parsed.validate_integrity()
    assert not any(n.net_name.startswith("NC") for n in parsed.nets)
    assert [(p.number, p.net) for p in parsed.get_component("J1").pins[-2:]] == [
        ("A6", None),
        ("B6", None),
    ]
    assert parsed.get_component("C2").pins[1].number == "2"
    assert DesignCritic.audit(parsed).passed


@pytest.mark.parametrize(
    "row", [["C2"], ["C2", None], ["C2", "2", 1], [], ["", "1"], ["C2", False]]
)
def test_bad_node_shape_is_rejected_before_inference_and_critic(clean, tmp_path, row):
    raw = clean.model_dump(mode="json")
    nodes = raw["nets"][0]["nodes"]
    idx = len(nodes)
    nodes.append(row)
    with pytest.raises(ValueError, match=rf"nodes\[{idx}\]"):
        normalize_plan(raw)
    broken = clean.model_copy(deep=True)
    broken.nets[0].nodes.append(row)
    assert any(f"nodes[{idx}]" in msg for msg in broken.validate_integrity())
    assert not DesignCritic.audit(broken).passed
    with pytest.raises(ValueError, match=rf"nodes\[{idx}\]"):
        Eprj3IO.write(broken, tmp_path)
    assert not list(tmp_path.iterdir())


def test_removing_logical_table_after_import_does_not_reclassify_it_as_a_bare_footprint(
    clean, tmp_path
):
    path = Eprj3IO.write(clean, tmp_path / "seed")
    copy = Eprj3IO.read(path)
    assert copy.get_component("C2").pins
    copy.get_component("C2").pins.clear()
    assert any("C2" in msg for msg in copy.validate_integrity())
    assert not DesignCritic.audit(copy).passed
    with pytest.raises(ValueError, match="C2"):
        Eprj3IO.write(copy, tmp_path / "attempt")
    assert not (tmp_path / "attempt").exists()


def test_removing_both_table_and_explicit_nodes_is_still_missing_evidence(clean):
    broken = clean.model_copy(deep=True)
    broken.get_component("C2").pins.clear()
    for n in broken.nets:
        n.nodes = [row for row in n.nodes if row[0] != "C2"]
    assert any("C2.pins" in msg for msg in broken.validate_integrity())
    assert not DesignCritic.audit(broken).passed


def test_deleting_every_pin_and_net_does_not_turn_a_circuit_into_a_geometry_fixture(
    clean, tmp_path
):
    broken = clean.model_copy(deep=True)
    for part in broken.components:
        part.pins.clear()
    broken.nets.clear()
    broken.power_rails.clear()
    assert not DesignCritic.audit(broken).passed
    with pytest.raises(ValueError, match="logical pin table removed"):
        Eprj3IO.write(broken, tmp_path / "empty")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("bad", ["signal", "multiple", "wrong_number", "disagree", "missing"])
def test_mechanical_policy_cannot_erase_electrical_faults(clean, bad):
    raw = clean.model_dump(mode="json")
    hole = next(c for c in raw["components"] if c["role"] == "mounting_hole")
    ref = hole["designator"]
    ground = next(n for n in raw["nets"] if n["net_name"] == "GND")
    hole["pins"] = [{"number": "1", "name": "mount", "net": "GND"}]
    if bad == "signal":
        hole["pins"][0]["net"] = "RAMP"
    elif bad == "multiple":
        hole["pins"].append({"number": "2", "name": "mount", "net": "GND"})
    elif bad == "wrong_number":
        ground["nodes"].append([ref, "2"])
    elif bad == "disagree":
        raw["nets"].append({"net_name": "FAULT", "nodes": [[ref, "1"]]})
    elif bad == "missing":
        hole["pins"] = []
        ground["nodes"].append([ref, "1"])
    plan = ArchitecturePlan.model_validate(normalize_plan(raw))
    with pytest.raises(ValueError, match=ref):
        _normalize_mounting_holes(plan, DesignBrief(wish_text="555"))


def test_separate_npth_policy_cites_the_original_ground_connection(clean):
    raw = clean.model_dump(mode="json")
    hole = next(c for c in raw["components"] if c["role"] == "mounting_hole")
    hole["pins"] = [{"number": "1", "name": "grounded screw", "net": "GND"}]
    plan = ArchitecturePlan.model_validate(normalize_plan(raw))
    _normalize_mounting_holes(plan, DesignBrief(wish_text="555"))
    assert plan.metadata["npth_conversion"] == [
        {"ref": hole["designator"], "pin": "1", "net": "GND"}
    ]
    assert plan.get_component(hole["designator"]).pins == []
    assert not plan.validate_integrity()


def test_generated_mounting_hole_cannot_launder_an_unknown_pin(clean):
    raw = clean.model_dump(mode="json")
    raw["components"] = [
        c for c in raw["components"] if c["role"] != "mounting_hole" or c["designator"] == "H1"
    ]
    raw["nets"][0]["nodes"].append(["H2", "1"])
    plan = ArchitecturePlan.model_validate(normalize_plan(raw))
    with pytest.raises(ValueError, match="H2"):
        _normalize_mounting_holes(plan, DesignBrief(wish_text="555"))
