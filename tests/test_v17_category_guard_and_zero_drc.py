"""Offline regressions for semantic references, catalogue identity and two-layer repairs."""

import itertools

import pytest

from eda_persona_layout.agents.normalization import normalize_plan
from eda_persona_layout.agents.schemas import ArchitecturePlan
from eda_persona_layout.core.models import BoardOutline, CircuitDesign
from eda_persona_layout.eda import lcsc_resolver as resolver
from eda_persona_layout.eda.native_builder import (
    _connection_targets,
    _position_wire_names,
    _write_routes,
)
from eda_persona_layout.placement import autorouter as router
from eda_persona_layout.placement.autorouter import Pad, RoutingResult, TrackSegment


def part(ref, name, pins="12", role="passive", package="0603"):
    return {
        "designator": ref,
        "name": name,
        "value": "",
        "role": role,
        "package": package,
        "pins": [{"number": i, "name": label, "net": f"N{i}"} for i, label in enumerate(pins, 1)],
    }


def circuit(*parts):
    return ArchitecturePlan.model_validate(
        normalize_plan(
            {
                "project_name": "Fixture",
                "board": {"width_mm": 24, "height_mm": 20},
                "components": list(parts),
            }
        )
    ).to_design()


def candidate(title, package, pins, code="C1234", **attrs):
    return {
        "uuid": "dev",
        "symbol": {"uuid": "sym"},
        "footprint": {"uuid": "fp", "title": package},
        "displayTitle": title,
        "attributes": {"Supplier Part": code, **attrs},
        "pins": [{"pinNumber": str(i), "pinName": p} for i, p in enumerate(pins, 1)],
    }


def test_normalization_preserves_existing_references_and_topology():
    parts = [
        part("R_CC1", "CC1 sink resistor 5.1k"),
        part("R_LED_CHG", "LED current resistor 330R"),
        part("C_BULK", "VLOAD bulk capacitor 10uF 16V X7R"),
        part("C_TIMING", "Timing capacitor 100nF 50V X7R"),
        part("D_CHG", "Charge LED", "AK", "led"),
        part("LED_1", "LED", "AK", "led"),
        part("L_OUT", "Power inductor 4.7 µH"),
        part("R1", "Resistor 1k"),
    ]
    raw = {
        "project_name": "test",
        "board": {"width_mm": 20, "height_mm": 20},
        "components": parts,
        "nets": [{"net_name": "N1", "nodes": [("R_CC1", 1), ["C_BULK", "1"]]}],
        "power_rails": [{"net_name": "N1", "nominal_v": 3, "source_designator": "LED_1"}],
    }
    data = normalize_plan(raw)
    assert data == normalize_plan(data)
    assert parts[0]["designator"] == "R_CC1" and parts[0]["value"] == ""
    d = ArchitecturePlan.model_validate(data)
    assert not d.validate_integrity()
    assert [(c.designator, c.value) for c in d.components] == [
        ("R2", "5.1k"),
        ("R3", "330R"),
        ("C1", "10uF"),
        ("C2", "100nF"),
        ("D1", ""),
        ("D2", ""),
        ("L1", "4.7µH"),
        ("R1", "1k"),
    ]
    assert d.components[1].name == parts[1]["name"]
    assert d.power_rails[0].source_designator == "D2"
    assert d.nets[0].nodes[:2] == [("R2", "1"), ("C1", "1")]


@pytest.mark.parametrize(
    "ref,name,kind,value,code",
    [
        ("R_CC1", "CC1 sink resistor 5.1k", "resistor", "5.1k", "C23186"),
        ("R_LED_CHG", "LED current resistor 330R", "resistor", "330R", "C23138"),
        ("C_BULK", "VLOAD bulk capacitor 10uF", "capacitor", "10uF", "C70225"),
        ("C_CTRL", "Control bypass capacitor 100nF 50V X7R", "capacitor", "100nF", "C14663"),
    ],
)
def test_direct_catalogue_uses_name_and_ref_even_for_exact_ids(ref, name, kind, value, code):
    c = circuit(part(ref, name)).components[0]
    c.designator, c.value = ref, ""
    assert resolver._component_kind(c) == kind
    assert resolver._suggested_lcsc_id(c) == code
    assert resolver.search_terms(c, edition="international") == [value + " 0603"]
    package = ref[0] + "0603"
    for text in (
        "发光二极管",
        "光敏三极管",
        "LED",
        "photodiode",
        "opto",
        "phototransistor",
        "MOSFET",
        "capacitor" if kind == "resistor" else "resistor",
    ):
        bad = candidate(text, package, "12", Value=value)
        c.lcsc_part = "C1234"
        assert resolver.select_candidate(c, [bad], "project", "project-library", exact=True) is None
        assert resolver.select_candidate(c, [bad], "library", "0603", fallback=True) is None
    good = candidate(
        kind,
        package,
        "12",
        code,
        Value=value,
        **{"Temperature Coefficient": "X7R", "Voltage Rating": "50V"},
    )
    assert resolver.select_candidate(c, [good], "library", "search").lcsc_id == code
    assert not resolver.select_candidate(
        c, [candidate(kind, package, "12", Value="47")], "lib", "search"
    )


@pytest.mark.parametrize(
    "name,pins,actual,polarity,wrong",
    [
        ("NPN LED driver MMBT3904", "BEC", "EBC", "NPN", "PNP"),
        ("S8050", "BCE", "BEC", "NPN", "PNP"),
        ("BC847", "BCE", "EBC", "NPN", "PNP"),
        ("S8550", "BCE", "CBE", "PNP", "NPN"),
        ("2N3904", "BEC", "CBE", "NPN", "PNP"),
        ("NMOS", "GDS", "SGD", "N-Channel", "P-Channel"),
        ("PMOS", "GDS", "GSD", "P-Channel", "N-Channel"),
    ],
)
def test_transistor_family_polarity_and_pin_permutation(name, pins, actual, polarity, wrong):
    d = circuit(part("Q1", name, pins, "analog", "SOT-23"))
    c = d.components[0]
    bjt = "B" in pins
    assert resolver._component_kind(c) == ("bjt" if bjt else "mosfet")
    opposite = ["P-MOSFET AO3423", "2N7002 N-channel", "场效应管"] if bjt else ["NPN", "PNP", "BJT"]
    for title in [wrong, *opposite]:
        row = candidate(name + " " + title, "SOT-23", actual)
        assert resolver.select_candidate(c, [row], "lib", "Q") is None
    row = candidate(name + " " + polarity, "SOT-23", "GSD" if bjt else "BEC")
    assert resolver.select_candidate(c, [row], "lib", "Q") is None
    code = resolver._suggested_lcsc_id(c) or "C1234"
    title = name.split()[-1] + " " + polarity
    hit = resolver.select_candidate(c, [candidate(title, "SOT-23", actual, code)], "lib", "Q")
    assert hit.pin_remap == {str(i): str(actual.index(p) + 1) for i, p in enumerate(pins, 1)}
    resolver.apply_pin_remaps(d, {"Q1": hit})
    assert not d.validate_integrity()
    assert {p.name: p.net for p in c.pins} == {p: f"N{i}" for i, p in enumerate(pins, 1)}


def board():
    return CircuitDesign(
        project_name="Routing",
        board=BoardOutline(width_mm=24, height_mm=20),
        components=[],
        nets=[],
    )


def test_unreachable_pair_does_not_repeat_identical_routing_attempts(monkeypatch):
    pads = [
        Pad("J1", "1", "SIG", (5, 5), 1, 1, (1,)),
        Pad("J2", "1", "SIG", (18, 10), 1, 1, (2,)),
        Pad("U1", "1", None, (5, 5), 7, 7, (1, 2)),
    ]
    original = router._route
    attempts = []

    def trace(design, pads, grid, plane, **kwargs):
        attempts.append(
            (
                grid,
                tuple(kwargs.get("priority", ())),
                kwargs.get("dense", False),
                kwargs.get("reserve", False),
                frozenset(kwargs.get("selected", ())),
            )
        )
        return original(design, pads, grid, plane, **kwargs)

    monkeypatch.setattr(router, "_route", trace)
    result = router.route_board(board(), pads, ground_plane=False)
    assert result.unrouted_pairs == [("SIG", "J1.1", "J2.1")]
    assert len(attempts) == len(set(attempts))


def test_pass_two_rips_up_blocker_and_routes_esop(monkeypatch):
    d = board()
    pads = [
        Pad(
            "U1",
            str(i),
            net,
            (9 + 1.27 * (i - 1 if i <= 4 else 8 - i), 7 if i <= 4 else 13),
            0.6,
            1.2,
            (1,),
        )
        for i, net in enumerate(["GND", "PROG", "GND", "VBUS", None, None, None, "VBUS"], 1)
    ]
    pads.extend(
        [
            Pad("U1", "9", "GND", (10.9, 10), 3.3, 2.4, (1,)),
            Pad("R1", "1", "PROG", (10, 2), 0.8, 0.8, (1,)),
            Pad("J1", "1", "BLOCK", (4, 5.9), 0.8, 0.8, (1,)),
            Pad("J2", "1", "BLOCK", (17, 5.9), 0.8, 0.8, (1,)),
        ]
    )
    # A prior local route boxes in PROG. Rip it up and route its endpoints again.
    ring = [(9.55, 5.9), (11, 5.9), (11, 8.1), (9.55, 8.1), (9.55, 5.9)]
    old = RoutingResult(
        tracks=[TrackSegment("BLOCK", 1, a, b, 0.2) for a, b in itertools.pairwise(ring)],
        unrouted_pairs=[("PROG", "U1.2", "R1.1"), ("VBUS", "U1.8", "U1.4")],
    )
    search = router._search
    costs = []

    def record(*args):
        costs.append(args[5])
        return search(*args)

    monkeypatch.setattr(router, "_search", record)
    route = router._retry(d, pads, old, 0.25, True, ["PROG", "VBUS"])
    assert not route.unrouted_pairs and {"PROG", "VBUS", "BLOCK"} <= set(route.routed_nets)
    assert costs and max(costs) < 24 and not set(old.tracks).intersection(route.tracks)
    assert router.route_board(d, pads).unrouted_pairs == []


def test_ground_stitch_reaches_main_bottom_region():
    d = board()
    pads = [
        Pad("U2", "1", "GND", (10, 10), 1, 1, (1,)),
        Pad("J1", "1", "GND", (3, 3), 1, 1, (1, 2)),
    ]
    ring = [(6, 6), (14, 6), (14, 14), (6, 14), (6, 6)]
    seed = RoutingResult(
        tracks=[TrackSegment("BUS", 1, a, b, 0.25) for a, b in itertools.pairwise(ring)]
    )
    result = router._route(d, pads, 0.25, True, seed=seed, selected={"GND"})
    assert result.unrouted_pairs == [] and len(result.vias) == 1
    via = result.vias[0]
    assert all(6.6 < x < 13.4 for x in via.center)
    assert any(t.start == pads[0].center and t.net == "GND" for t in result.tracks)
    # A later bottom trace isolates this via. A legal second via must land outside the island.
    x, y = via.center
    box = [(x - 1, y - 1), (x + 1, y - 1), (x + 1, y + 1), (x - 1, y + 1), (x - 1, y - 1)]
    result.tracks.extend(TrackSegment("CTRL", 2, a, b, 0.2) for a, b in itertools.pairwise(box))
    repaired = router._check_stitches(d, pads, result)
    assert not repaired.unrouted_pairs and len(repaired.vias) == 2
    assert max(abs(a - b) for a, b in zip(repaired.vias[-1].center, via.center)) > 1.5


def test_official_report_targets_and_repair():
    pads = [
        Pad("U2", "1", "GND", (12, 10), 1, 1, (1,)),
        Pad("U1", "3", "GND", (5, 6), 1, 1, (1,)),
        Pad("R3", "1", "PROG", (6, 3), 0.8, 0.8, (1,)),
        Pad("U1", "2", "PROG", (17, 3), 0.8, 0.8, (1,)),
    ]
    report = {
        "pcb_drc": [
            {
                "name": "Connection Error",
                "list": [
                    {
                        "name": "GND",
                        "list": [
                            {"net": "GND", "obj1": {"suffix": "(GND): U2_1"}},
                            {"net": "PROG", "pos": {"x": 17 / 0.254, "y": 3 / 0.254}},
                        ],
                    }
                ],
            }
        ]
    }
    route = RoutingResult()
    targets = _connection_targets(report, pads, route)
    assert targets == [pads[0], pads[3]]
    repaired = router.repair_connections(board(), pads, route, targets)
    assert not repaired.unrouted_pairs and repaired.routed_nets == ["PROG"]
    assert repaired.vias and any(t.net == "GND" for t in repaired.tracks)

    class Session:
        def __init__(self):
            self.calls = []

        def invoke(self, script, payload, timeout):
            self.calls.append(payload)
            if len(self.calls) == 3:
                return {"pcb_warnings": [], "silkscreen": {}}
            assert "rebuildAllCopperRegions" in script and "pcb_Drc.check" in script
            first = len(self.calls) == 1
            return {
                "pcb_drc": report["pcb_drc"] if first else [],
                "ratline_count": 2 if first else 0,
                "pour_layers": [1, 2],
                "pcb_warnings": [],
            }

    session = Session()
    final, actual = _write_routes(session, {}, board(), pads, route, lambda _: None)
    assert session.calls[1]["replace"] == {"layers": [1, 2]}
    assert final.vias and session.calls[1]["vias"]
    assert actual["pcb_drc"] == [] and actual["ratline_count"] == 0
    assert actual["connection_repairs"][0]["ratline_count"] == 2


def test_adjacent_signal_labels_stay_on_the_wire_and_alternate():
    attrs = [{"key": "NET", "value": name, "parentId": name} for name in ("CTRL", "TIMING")]
    lines = [
        {"lineGroup": a["value"], "startX": 500, "endX": 520, "startY": y, "endY": y}
        for a, y in zip(attrs, (510, 500))
    ]

    class Sheet:
        def active(self, key):
            return enumerate({"ATTR": attrs, "LINE": lines}.get(key, ()))

    _position_wire_names(Sheet())
    assert [a["align"] for a in attrs] == ["CENTER_BOTTOM", "CENTER_TOP"]
    assert [a["y"] for a in attrs] == [510, 500]
    assert all(500 <= a["x"] <= 520 for a in attrs)


def test_slash_voltage_cap_and_partial_typec_16p_resolution():
    from eda_persona_layout.core.models import ComponentSpec, PinDef, origin

    cap = ComponentSpec(
        designator="C1",
        name="VBUS bulk capacitor",
        value="10uF/10V",
        role="passive",
        package="0603",
        width_mm=1.6,
        footprint_depth_mm=0.8,
        sch_pos=origin(),
        pcb_pos=origin(),
        pins=[PinDef(number="1", name="1", net="VBUS"), PinDef(number="2", name="2", net="GND")],
    )
    cap_row = candidate(
        "CL21A106KAYNNNE",
        "C0805",
        ["1", "2"],
        code="C15850",
        Capacitance="10uF",
        **{"Voltage Rating": "25V"},
    )
    assert resolver.select_candidate(
        cap.model_copy(update={"package": "0805"}), [cap_row], "lib", "cap"
    )
    assert (
        resolver.select_candidate(
            cap.model_copy(update={"value": "10uF/35V", "package": "0805"}),
            [cap_row],
            "lib",
            "cap",
        )
        is None
    )

    j1 = ComponentSpec(
        designator="J1",
        name="USB-C input",
        value="USB-C 16P",
        role="connector",
        package="TYPE-C-16P",
        width_mm=9.0,
        footprint_depth_mm=7.5,
        sch_pos=origin(),
        pcb_pos=origin(),
        pins=[
            PinDef(number="1", name="GND", net="GND"),
            PinDef(number="2", name="VBUS", net="VBUS"),
            PinDef(number="3", name="CC1", net="CC1"),
            PinDef(number="4", name="CC2", net="CC2"),
            PinDef(number="9", name="VBUS", net="VBUS"),
            PinDef(number="10", name="GND", net="GND"),
        ],
    )
    typec_16 = {
        **candidate("TYPE-C-31-M-12", "USB-C_SMD-TYPE-C-31-M-12_1", [], code="C165948"),
        "pins": [
            {"pinNumber": n, "pinName": p}
            for n, p in [
                ("A1B12", "GND"),
                ("B1A12", "GND"),
                ("A4B9", "VBUS"),
                ("B4A9", "VBUS"),
                ("A5", "CC1"),
                ("B5", "CC2"),
                ("A6", "DP1"),
                ("B6", "DP2"),
                ("A7", "DN1"),
                ("B7", "DN2"),
                ("A8", "SBU1"),
                ("B8", "SBU2"),
                ("1", "EH"),
                ("2", "EH"),
                ("3", "EH"),
                ("4", "EH"),
            ]
        ],
    }
    hit = resolver.select_candidate(j1, [typec_16], "lib", "typec")
    assert hit is not None and hit.lcsc_id == "C165948"


def test_polarity_synonyms_normalize_cleanly():
    raw = {
        "project_name": "Pol",
        "board": {"width_mm": 30, "height_mm": 20},
        "components": [
            {**part("D1", "Red LED", "AK", "led"), "polarity": "polarized"},
            {**part("D2", "Green LED", "KA", "led"), "polarity": True},
            {**part("C1", "Cap 10uF", "12", "passive"), "polarity": "unpolarized"},
            {**part("C2", "Elec 100uF", "12", "passive"), "polarity": "pin1_positive"},
            {**part("D3", "Diode", "12", "other"), "polarity": "cathode_pin1"},
        ],
    }
    plan = ArchitecturePlan.model_validate(normalize_plan(raw))
    assert [c.polarity for c in plan.components] == [
        "pin1_anode",
        "pin1_cathode",
        "none",
        "pin1_anode",
        "pin1_cathode",
    ]


def test_tp4056_named_decoupling_cap_and_2n7002_mosfet_resolve():
    from eda_persona_layout.core.models import ComponentSpec, PinDef, origin

    cap = ComponentSpec(
        designator="C2",
        name="TP4056 VCC decoupling",
        value="100nF",
        role="decoupling",
        package="0603",
        width_mm=1.6,
        footprint_depth_mm=0.8,
        sch_pos=origin(),
        pcb_pos=origin(),
        pins=[
            PinDef(number="1", name="VBUS", net="VBUS"),
            PinDef(number="2", name="GND", net="GND"),
        ],
    )
    cap_row = candidate(
        "CC0603KRX7R9BB104", "C0603", ["1", "2"], code="C14663", Capacitance="100nF"
    )
    hit = resolver.select_candidate(cap, [cap_row], "lib", "cap")
    assert hit is not None and hit.lcsc_id == "C14663"

    mos = ComponentSpec(
        designator="Q1",
        name="LED driver MOSFET",
        value="2N7002",
        role="other",
        package="SOT-23",
        width_mm=2.9,
        footprint_depth_mm=1.3,
        sch_pos=origin(),
        pcb_pos=origin(),
        pins=[
            PinDef(number="1", name="GATE", net="LED_GATE"),
            PinDef(number="2", name="SOURCE", net="GND"),
            PinDef(number="3", name="DRAIN", net="LED_DRIVE"),
        ],
    )
    mos_row = {
        **candidate("2N7002_C8545", "SOT-23-3P", [], code="C8545"),
        "pins": [
            {"pinNumber": "1", "pinName": "G"},
            {"pinNumber": "2", "pinName": "S"},
            {"pinNumber": "3", "pinName": "D"},
        ],
    }
    assert resolver._suggested_lcsc_id(mos) == "C8545"
    mos_hit = resolver.select_candidate(mos, [mos_row], "lib", "2N7002")
    assert mos_hit is not None and mos_hit.lcsc_id == "C8545"


def test_schematic_js_never_folds_vertical_power_flag_back_over_stub():
    from pathlib import Path

    script = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "eda_persona_layout"
        / "eda"
        / "native"
        / "schematic.js"
    ).read_text(encoding="utf-8")
    assert "dy===sign ? [0,15,-15,30,-30] : [15,-15,25,-25,35,-35]" in script


def test_partial_connected_lqfp48_mcu_resolves():
    from eda_persona_layout.core.models import ComponentSpec, PinDef, origin

    mcu = ComponentSpec(
        designator="U1",
        name="STM32F103C8T6 MCU",
        value="STM32F103C8T6",
        role="mcu",
        package="LQFP-48",
        width_mm=7.0,
        footprint_depth_mm=7.0,
        sch_pos=origin(),
        pcb_pos=origin(),
        pins=[
            PinDef(number="1", name="VBAT", net="+3V3"),
            PinDef(number="7", name="NRST", net="NRST"),
            PinDef(number="8", name="VSSA", net="GND"),
            PinDef(number="9", name="VDDA", net="+3V3"),
            PinDef(number="34", name="PA13/SWDIO", net="SWDIO"),
            PinDef(number="37", name="PA14/SWCLK", net="SWCLK"),
            PinDef(number="47", name="VSS_3", net="GND"),
            PinDef(number="48", name="VDD_3", net="+3V3"),
        ],
    )
    row = {
        **candidate("STM32F103C8T6", "LQFP-48_L7.0-W7.0-P0.50-LS9.0-BL", [], code="C8734"),
        "pins": [{"pinNumber": str(i), "pinName": f"P{i}"} for i in range(1, 49)],
    }
    hit = resolver.select_candidate(mcu, [row], "lib", "STM32F103C8T6")
    assert hit is not None and hit.lcsc_id == "C8734"


def test_led_net_named_pins_and_empty_value_ic_search_terms():
    from eda_persona_layout.core.models import ComponentSpec, PinDef, origin

    led = ComponentSpec(
        designator="D1",
        name="Power indicator LED",
        value="Green",
        role="led",
        package="0603",
        width_mm=1.6,
        footprint_depth_mm=0.8,
        sch_pos=origin(),
        pcb_pos=origin(),
        pins=[
            PinDef(number="1", name="LED_A", net="LED_A"),
            PinDef(number="2", name="GND", net="GND"),
        ],
    )
    led_row = {
        **candidate("19-217/GHC-YR1S2/3T", "LED0603-RD", [], code="C12624"),
        "attributes": {
            "Supplier Part": "C12624",
            "JLCPCB Part Class": "Basic Part",
            "Illumination Color": "绿光",
        },
        "pins": [{"pinNumber": "1", "pinName": "K"}, {"pinNumber": "2", "pinName": "A"}],
    }
    hit = resolver.select_candidate(led, [led_row], "lib", "0603 绿光 LED")
    assert hit is not None and hit.lcsc_id == "C12624" and hit.pin_remap == {"1": "2", "2": "1"}

    mcu = ComponentSpec(
        designator="U2",
        name="STM32F103C8T6 MCU",
        value="",
        role="mcu",
        package="LQFP-48",
        width_mm=9.0,
        footprint_depth_mm=9.0,
        sch_pos=origin(),
        pcb_pos=origin(),
        pins=[PinDef(number="1", name="VBAT", net="+3V3")],
    )
    assert "STM32F103C8T6" in resolver.search_terms(mcu)
    buck = mcu.model_copy(
        update={"designator": "U3", "name": "TPS5430DDAR Buck converter", "package": "SOIC-8"}
    )
    assert "TPS5430DDAR" in resolver.search_terms(buck)
