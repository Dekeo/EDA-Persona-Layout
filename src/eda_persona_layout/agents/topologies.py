"""Offline reference circuits. Pin assignments, rails and mechanical envelopes are explicit."""

from collections import defaultdict

from ..core.mcu import F030, F103
from ..core.models import BoardOutline, ComponentSpec, NetConnection, PinDef, PowerRailSpec, origin
from ..placement.breath555 import RING_LEDS
from .schemas import ArchitecturePlan


class _Circuit:
    def __init__(self):
        self.parts = []
        self.rails = [PowerRailSpec(net_name="GND", nominal_v=0, is_ground=True)]

    def rail(self, net, volts, source):
        self.rails.append(PowerRailSpec(net_name=net, nominal_v=volts, source_designator=source))

    def part(self, ref, name, package, role, module, size, terminals, **attrs):
        # Each terminal is number:name=net. Omitted package pins are unused.
        pins = []
        for assignment in terminals.split():
            terminal, net = assignment.split("=")
            number, _, label = terminal.partition(":")
            pins.append(PinDef(number=number, name=label or number, net=net))
        w, d, h = size
        self.parts.append(
            ComponentSpec(
                designator=ref,
                name=name,
                package=package,
                role=role,
                module=module,
                width_mm=w,
                footprint_depth_mm=d,
                height_mm=h,
                sch_pos=origin(),
                pcb_pos=origin(),
                pins=pins,
                **attrs,
            )
        )

    def resistor(self, ref, value, a, b, module):
        self.part(
            ref,
            "Resistor",
            "0603",
            "passive",
            module,
            (1.6, 0.8, 0.55),
            f"1={a} 2={b}",
            value=value,
            rated_voltage=50,
            is_series_passive=True,
        )

    def cap(self, ref, value, a, b, module, *, polarized=False, bypass=False):
        self.part(
            ref,
            "Electrolytic capacitor" if polarized else "MLCC",
            "SMD-CAN-4" if polarized else "0805",
            "decoupling" if bypass else "passive",
            module,
            (4.3, 4.3, 5.5) if polarized else (2, 1.25, 1.25),
            f"1={a} 2={b}",
            value=value,
            rated_voltage=10,
            polarity="pin1_anode" if polarized else "none",
        )

    def usb(self, module):
        self.part(
            "J1",
            "USB Type-C power receptacle",
            "USB-C-6P",
            "connector",
            module,
            (8.9, 7.4, 3.2),
            "A5:CC1=CC1 B5:CC2=CC2 A9:VBUS=VBUS B9:VBUS=VBUS A12:GND=GND B12:GND=GND",
            edge_preference="any",
            plug_clearance_mm=2,
        )
        self.resistor("R1", "5.1k", "CC1", "GND", module)
        self.resistor("R2", "5.1k", "CC2", "GND", module)
        self.rail("VBUS", 5, "J1")

    def build(self, name):
        nodes = defaultdict(list)
        for c in self.parts:
            for p in c.pins:
                if p.net:
                    nodes[p.net].append((c.designator, p.number))
        return ArchitecturePlan(
            project_name=name,
            board=BoardOutline(width_mm=70, height_mm=48),
            components=self.parts,
            nets=[NetConnection(net_name=k, nodes=v) for k, v in nodes.items()],
            power_rails=self.rails,
        )


def rc_low_pass(name="RC-Low-Pass"):
    """A two-terminal input header feeds an unloaded, single-pole filter."""
    c = _Circuit()
    module = "RC"
    c.part(
        "J1",
        "Input header",
        "HDR-1x2",
        "connector",
        module,
        (5.08, 2.54, 8.5),
        "1=IN 2=GND",
        edge_preference="any",
    )
    c.resistor("R1", "10k", "IN", "OUT", module)
    c.cap("C1", "100nF", "OUT", "GND", module)
    return c.build(name or "RC-Low-Pass")


def add_1s_charger(c, *, source, program, indicator):
    """Return the cell rail. Indicator order is measured relative to VBUS."""
    charge = "Charge"
    if indicator not in {"R_LED", "LED_R"}:
        raise ValueError("Unknown series indicator connection")
    c.part(
        "U1",
        "TP4056",
        "ESOP-8",
        "power",
        charge,
        (6, 5, 1.7),
        f"1:TEMP=GND 2:PROG=PROG 3:GND=GND 4:VCC={source} 5:BAT=BAT 7:CHRG=CHG 8:CE={source} 9:EP=GND",
    )
    c.resistor("R3", program, "PROG", "GND", charge)
    c.part(
        "J2",
        "Protected 1S battery",
        "JST-PH-2",
        "connector",
        charge,
        (8, 6, 6),
        "1:BAT=BAT 2:GND=GND",
        edge_preference="interior",
    )
    c.rail("BAT", 3.7, "J2")
    c.cap("C1", "10uF", source, "GND", charge, bypass=True)
    c.cap("C2", "10uF", "BAT", "GND", charge)
    a, b = (source, "IND") if indicator == "R_LED" else ("IND", "CHG")
    c.resistor("R4", "1k", a, b, charge)
    c.part(
        "D2",
        "Charge LED (red)",
        "0805",
        "led",
        charge,
        (2, 1.25, 1),
        "2:A=IND 1:K=CHG" if indicator == "R_LED" else f"2:A={source} 1:K=IND",
        polarity="pin1_cathode",
        is_user_facing=True,
    )
    return "BAT"


def add_power_switch(c, *, supply):
    c.part(
        "S1",
        "Load power switch",
        "SPST",
        "button",
        "Panel",
        (5, 3, 3),
        f"1={supply} 2=VIN",
        is_user_facing=True,
    )
    # CMOS timer operates directly from the switched single-cell supply.
    c.rail("VIN", 3.7, "S1")
    return "VIN"


def add_555_timer(c, *, power, resistance, capacitance):
    timer = "Timer"
    c.part(
        "U2",
        "TLC555",
        "SOIC-8",
        "ic",
        timer,
        (5, 6, 1.75),
        f"1:GND=GND 2:TRIG=RAMP 4:RESET={power} 5:CTRL=CTRL 6:THR=RAMP 7:DIS=DIS 8:VCC={power}",
    )
    c.resistor("R5", "10k", power, "DIS", timer)
    c.resistor("R6", resistance, "DIS", "RAMP", timer)
    c.cap("C3", capacitance, "RAMP", "GND", timer, polarized=True)
    c.cap("C4", "10nF", "CTRL", "GND", timer)
    c.cap("C5", "100nF", power, "GND", timer, bypass=True)
    return "RAMP"


def add_ramp_driver(c, *, power, signal, emitter, ring):
    panel = "Panel"
    # Darlington emitter follower converts the timing ramp to LED current.
    c.part(
        "Q1",
        "BCV47 Darlington",
        "SOT-23",
        "other",
        panel,
        (3, 2.4, 1.1),
        f"1:B={signal} 2:E=EMIT 3:C=LEDK",
    )
    c.resistor("R7", emitter, "EMIT", "GND", panel)
    # D2 remains the charge indicator. Each parallel branch has its own ballast.
    for i, ref in enumerate(RING_LEDS if ring else ("D1",)):
        anode = f"LED_A{i + 1}" if ring else power
        if ring:
            c.resistor(f"R{i + 8}", "51", power, anode, panel)
        c.part(
            ref,
            "Breathing LED (red)",
            "0805",
            "led",
            panel,
            (2, 1.25, 1),
            f"2:A={anode} 1:K=LEDK",
            polarity="pin1_cathode",
            is_user_facing=True,
        )


def add_mounting_holes(c):
    for i in range(1, 5):
        c.part(
            f"H{i}",
            "M2.5 mounting hole",
            "NPTH-2.7",
            "mounting_hole",
            "机械安装孔",
            (2.7, 2.7, 0),
            "",
            keepout_radius_mm=3.2,
        )


def breathing_light(name, *, ring=False, indicator="R_LED"):
    """Preserve the original deterministic template and component order."""
    c = _Circuit()
    c.usb("输入接口")
    cell = add_1s_charger(c, source="VBUS", program="10k", indicator=indicator)
    power = add_power_switch(c, supply=cell)
    ramp = add_555_timer(c, power=power, resistance="100k", capacitance="22uF")
    add_ramp_driver(c, power=power, signal=ramp, emitter="220", ring=ring)
    add_mounting_holes(c)
    plan = c.build(name or ("BREATH-555" if ring else "555-Breathing-Light"))
    if ring:
        plan.board.height_mm = 36
    return plan


def stm32f103(name):
    """USB power only. Leave unassigned ports for the common breakout planner."""
    c = _Circuit()
    supply, core, clock, debug = "USB + 3V3", "MCU", "HSE", "Reset + SWD"
    c.usb(supply)
    c.parts[0].package = "TYPE-C-SMD_TYPE-C-6P_1"
    c.parts[0].width_mm, c.parts[0].footprint_depth_mm = 10, 7.8
    c.parts[0].edge_preference = "left"
    c.part(
        "U1",
        "AMS1117-3.3",
        "SOT-223",
        "power",
        supply,
        (8.4, 7, 1.9),
        "1:GND=GND 2:VOUT=3V3 3:VIN=VBUS 4:VOUT=3V3",
        value="AMS1117-3.3",
    )
    c.rail("3V3", 3.3, "U1")
    c.cap("C1", "10uF", "VBUS", "GND", supply, bypass=True)
    c.cap("C2", "22uF", "3V3", "GND", supply, bypass=True)
    c.resistor("R3", "1k", "3V3", "LED_A", supply)
    c.part(
        "D1",
        "Red power LED",
        "0603",
        "led",
        supply,
        (2.4, 1.2, 0.8),
        "1:A=LED_A 2:K=GND",
        value="RED",
        polarity="pin1_anode",
    )
    signals = {5: "OSC_IN", 6: "OSC_OUT", 7: "NRST", 34: "SWDIO", 37: "SWCLK", 44: "BOOT0"}
    signals.update(dict.fromkeys(F103.supplies, "3V3"))
    signals.update(dict.fromkeys(F103.grounds, "GND"))
    c.part("U2", F103.model, F103.package, "mcu", core, (10, 10, 1.6), "", value=F103.model)
    c.parts[-1].pins = [
        PinDef(number=str(i), name=label, net=signals.get(i))
        for i, label in enumerate(F103.names, 1)
    ]
    for index in range(3, 8):
        c.cap(f"C{index}", "100nF", "3V3", "GND", "Bypass", bypass=True)
    c.cap("C8", "1uF", "3V3", "GND", "Bypass", bypass=True)
    c.cap("C9", "10uF", "3V3", "GND", "Bypass", bypass=True)
    c.part(
        "Y1",
        "8MHz crystal",
        "CRYSTAL-SMD-4P-5032",
        "crystal",
        clock,
        (5.6, 4, 1.2),
        "1=OSC_IN 2=GND 3=OSC_OUT 4=GND",
        value="8MHz",
    )
    c.cap("C10", "18pF", "OSC_IN", "GND", clock)
    c.cap("C11", "18pF", "OSC_OUT", "GND", clock)
    c.resistor("R4", "10k", "3V3", "NRST", debug)
    c.resistor("R5", "10k", "BOOT0", "GND", debug)
    c.cap("C12", "100nF", "NRST", "GND", debug)
    c.part(
        "SW1",
        "Momentary reset",
        "SW-SMD-2P-3x4",
        "button",
        debug,
        (5, 3, 2),
        "1=NRST 2=GND",
        value="RESET",
    )
    c.part(
        "J2",
        "SWD header",
        "HDR-1x5",
        "connector",
        debug,
        (12.7, 2.54, 8.5),
        "1=3V3 2=SWDIO 3=SWCLK 4=NRST 5=GND",
        edge_preference="right",
        value="SWD",
    )
    for part in c.parts:
        if part.package in {"0603", "0805"}:
            part.width_mm, part.footprint_depth_mm = (
                (2.4, 1.2) if part.package == "0603" else (3.5, 1.5)
            )
    plan = c.build(name or "STM32F103C8T6-Minimal")
    plan.metadata["reference_layout"] = "stm32f103"
    plan.dfm.min_copper_to_edge_mm = 0.35
    plan.dfm.min_component_clearance_mm = 1.2
    plan.dfm.min_via_drill_mm = 0.32
    plan.dfm.min_annular_ring_mm = 0.18
    return plan


def controller(name, *, buck=False, esp=False, test_out=None):
    c = _Circuit()
    supply, cpu, io = "Supply", "Control", "Interfaces"
    c.usb(supply)
    if buck:
        c.part(
            "U1",
            "TLV62569",
            "SOT-23-5",
            "power",
            supply,
            (3, 2.9, 1.1),
            "1:EN=VBUS 2:GND=GND 3:SW=SW 4:VIN=VBUS 5:FB=FB",
        )
        c.part(
            "L1",
            "Power inductor",
            "SMD-4x4",
            "passive",
            supply,
            (4, 4, 2),
            "1=SW 2=3V3",
            value="2.2uH",
            is_series_passive=True,
        )
        c.resistor("R3", "450k", "3V3", "FB", supply)
        c.resistor("R4", "100k", "FB", "GND", supply)
    else:
        c.part(
            "U1",
            "AP2112K-3.3",
            "SOT-23-5",
            "power",
            supply,
            (3, 2.9, 1.1),
            "1:VIN=VBUS 2:GND=GND 3:EN=VBUS 5:VOUT=3V3",
        )
    c.rail("3V3", 3.3, "U1")
    c.cap("C1", "10uF", "VBUS", "GND", supply, bypass=True)
    c.cap("C2", "22uF", "3V3", "GND", supply)
    if esp:
        c.part(
            "U2",
            "ESP32-WROOM-32E",
            "WROOM-32E",
            "mcu",
            cpu,
            (18, 25.5, 3.1),
            "1:GND=GND 2:VDD=3V3 3:EN=RST 15:GND=GND 25:IO0=BOOT 33:IO21=SDA 34:RXD=RX "
            "35:TXD=TX 36:IO22=SCL 38:GND=GND 39:EP=GND",
        )
        vdd = next(pin for pin in c.parts[-1].pins if pin.name == "VDD")
        vdd.offset.x, vdd.offset.y = -8.5, 5.08
        c.cap("C3", "1uF", "RST", "GND", cpu)
        c.part("S2", "Boot", "TACT", "button", cpu, (4, 3, 2), "1=BOOT 2=GND", is_user_facing=True)
        debug = "1=3V3 2=TX 3=RX 4=GND"
    else:
        c.part(
            "U2",
            "STM32F030F4P6",
            "TSSOP-20",
            "mcu",
            cpu,
            (6.5, 6.4, 1.2),
            "1:BOOT0=GND 2:PF0=XI 3:PF1=XO 4:NRST=RST 5:VDDA=3V3 15:VSS=GND "
            "16:VDD=3V3 17:PA9=SCL 18:PA10=SDA 19:PA13=SWD 20:PA14=CLK",
        )
        wiring = {p.name: p.net for p in c.parts[-1].pins}
        if test_out is not None:
            if test_out not in ("PA5", "PA6"):
                raise ValueError("The test board supports PA5 or PA6")
            wiring[test_out] = "TEST_OUT"
        c.parts[-1].pins = [
            PinDef(number=str(i), name=label, net=wiring.get(label))
            for i, label in enumerate(F030.names, 1)
        ]
        if test_out is not None:
            c.part("TP1", "Test point", "TP-1MM", "other", io, (1.5, 1.5, 0), "1=TEST_OUT")
        c.part("Y1", "8MHz crystal", "3225", "crystal", cpu, (3.2, 2.5, 0.8), "1=XI 2=XO")
        c.cap("C3", "18pF", "XI", "GND", cpu)
        c.cap("C4", "18pF", "XO", "GND", cpu)
        debug = "1=3V3 2=SWD 3=CLK 4=GND"
    c.cap("C5", "100nF", "3V3", "GND", cpu, bypass=True)
    c.cap("C6", "10uF" if esp else "100nF", "3V3", "GND", cpu, bypass=True)
    c.resistor("R5", "10k", "3V3", "RST", cpu)
    c.part("S1", "Reset", "TACT", "button", io, (4, 3, 2), "1=RST 2=GND", is_user_facing=True)
    c.part(
        "J2",
        "UART header" if esp else "SWD header",
        "HDR-1x4",
        "connector",
        io,
        (10, 2.54, 6),
        debug,
        plug_clearance_mm=1,
    )
    c.part(
        "J3",
        "Sensor header",
        "JST-SH-4",
        "connector",
        io,
        (6, 4.3, 3),
        "1=3V3 2=SDA 3=SCL 4=GND",
        plug_clearance_mm=1,
    )
    c.resistor("R6", "4.7k", "SDA", "3V3", io)
    c.resistor("R7", "4.7k", "SCL", "3V3", io)
    return c.build(
        name or ("Buck-Controller" if buck else "ESP32-Minimal" if esp else "STM32-Minimal")
    )


def stm32_fixture(variant):
    """Two revisions of the same board with a single moved test signal."""
    return controller("STM32-Test", test_out={"old": "PA5", "new": "PA6"}[variant])
