"""Fixed synthetic single-light kit. Every active terminal needs an explicit net.

The pin descriptions come from the chosen components and circuit roles. No
previous project or reference netlist is read. The model chooses the complete
logical connections, not pad locations, packages or an enclosure.
"""

import json

from ..core.revision_meta import digest
from ..llm.provider import LLMMessage
from .functional_plan import check_kit_scope, choice_schema, finish_kit, parts_and_terminals
from .generation_scope import requested_light
from .topologies import _Circuit

# Pin number, optional symbol label and functional cue. No default network.
_KIT = """J1 USB-C-6P A5:CC1/USB_sink_CC1 B5:CC2/USB_sink_CC2 A9:VBUS/USB_source_5V B9:VBUS/USB_source_5V A12:GND/USB_ground B12:GND/USB_ground
R1 CC1下拉5.1k 1/pulldown_CC1_input 2/return_ground
R2 CC2下拉5.1k 1/pulldown_CC2_input 2/return_ground
U1 TP4056单节充电 1:TEMP/TEMP_disable_low 2:PROG/PROG_set_charge_current 3:GND/signal_ground 4:VCC/VCC_cable_power 5:BAT/battery_positive 7:CHRG/CHRG_open_drain 8:CE/charge_enable_from_cable_input 9:EP/exposed_ground
R3 恒流设定 1/programming_current_input 2/programming_ground
J2 保护型1S电池座 1:正/battery_positive 2:负/battery_negative
C1 充电输入旁路10uF 1/cable_bypass_plus 2/cable_bypass_negative
C2 电芯旁路10uF 1/battery_bypass_plus 2/battery_bypass_negative
R4 充电指示串联1k 1/cable_power_input 2/series_midpoint
D2 红色充电状态LED 2:A/series_midpoint 1:K/CHRG_open_drain
S1 拨动开关 1:源/battery_positive 2:负载/switched_battery_supply
U2 TLC555 1:GND/timer_ground 2:TRIG/trigger_timing_voltage 4:RESET/reset_to_switched_battery_supply 5:CONTROL/control_voltage 6:THR/threshold_timing_voltage 7:DIS/discharge_junction 8:VCC/switched_battery_supply
R5 充电定时上臂10k 1/switched_battery_supply 2/discharge_junction
R6 充放电定时下臂 1/discharge_junction 2/timing_voltage
C3 电解定时电容 1:正/timing_voltage 2:负/timing_ground
C4 555控制端旁路10nF 1/control_voltage_bypass 2/control_ground
C5 555电源旁路100nF 1/switched_battery_supply 2/timer_ground
Q1 BCV47达林顿管 1:B/base_timing_voltage 2:E/emitter 3:C/collector_lamp_sink
R7 发射极退化电阻 1/emitter_degeneration_input 2/emitter_return
D1 红色呼吸LED 2:A/switched_battery_supply 1:K/cathode_current_sink"""
_PARTS = {
    "J1": (
        "USB Type-C power receptacle",
        "USB-C-6P",
        "connector",
        "输入接口",
        (8.9, 7.4, 3.2),
        {"edge_preference": "any", "plug_clearance_mm": 2},
    ),
    "U1": ("TP4056", "ESOP-8", "power", "Charge", (6, 5, 1.7), {}),
    "J2": (
        "Protected 1S battery",
        "JST-PH-2",
        "connector",
        "Charge",
        (8, 6, 6),
        {"edge_preference": "interior"},
    ),
    "D2": (
        "Charge LED (red)",
        "0805",
        "led",
        "Charge",
        (2, 1.25, 1),
        {"polarity": "pin1_cathode", "is_user_facing": True},
    ),
    "S1": ("Load power switch", "SPST", "button", "Panel", (5, 3, 3), {"is_user_facing": True}),
    "U2": ("TLC555", "SOIC-8", "ic", "Timer", (5, 6, 1.75), {}),
    "Q1": ("BCV47 Darlington", "SOT-23", "other", "Panel", (3, 2.4, 1.1), {}),
    "D1": (
        "Breathing LED (red)",
        "0805",
        "led",
        "Panel",
        (2, 1.25, 1),
        {"polarity": "pin1_cathode", "is_user_facing": True},
    ),
}
_PARAMETERS = {"program": "R3", "timing_r": "R6", "timing_c": "C3", "emitter": "R7"}
_FIXED = {
    "R1": "5.1k",
    "R2": "5.1k",
    "C1": "10uF",
    "C2": "10uF",
    "R4": "1k",
    "R5": "10k",
    "C4": "10nF",
    "C5": "100nF",
}
# A bijection from descriptive names to the short labels in the drawings.
_NETS = {
    "GND": "GND",
    "VBUS": "VBUS",
    "BAT": "BAT",
    "SWITCHED": "VIN",
    "CC1": "CC1",
    "CC2": "CC2",
    "PROG": "PROG",
    "SERIES_MID": "IND",
    "CHRG_SINK": "CHG",
    "DIS": "DIS",
    "CONTROL": "CTRL",
    "TIMING": "RAMP",
    "LAMP_K": "LEDK",
    "EMIT": "EMIT",
}
_INSTRUCTIONS = """You are a schematic engineer. Design the electrical connections for a NEW board. Return a JSON object. Each required key is an independent choice. Do not write files.
Choose program (R3 value), timing_r (R6), timing_c (C3), emitter (R7). Then assign ONE exact net name to every listed terminal. Never omit a key. Use pin1 as the source/high side of each resistor and bypass cap. A is positive, K is negative. Each net must have at least two pins.
Catalog of nets:
GND shared return and exposed pad ground. VBUS unswitched cable power. BAT unregulated battery positive. SWITCHED switched supply operating on battery with cable removed. CC1 and CC2 independent USB-C sink channel contacts. PROG charge current programming. SERIES_MID internal node between series charge indicator and its resistor. CHRG_SINK active-low charging indicator sink. DIS discharge junction. TIMING timing capacitor analog waveform. CONTROL timing control bypass. LAMP_K lamp cathode. EMIT emitter degeneration node.
Component notes:
- Use USB C 6P charging input in sink mode. Both CC lines need separate pulldowns, not tied together.
- A TP4056 with no thermistor requires the TEMP input low, exposed paddle grounded, CE high when USB attached. PROG current is programmed by a resistor to ground. Use one input and one battery bypass. Charge indicator is a series resistor and LED from USB power to open drain.
- Load switch disconnects only the battery-powered light circuit. Never put a switch across the cell.
- TLC555 runs astable with reset high, one upper resistor to the discharge junction, one lower resistor to the timing node. Trigger and threshold sense the timing capacitor. CONTROL needs a small bypass. The supply must be decoupled.
- The BCV47 follows the timing waveform through its base. A red lamp is the collector load. Its anode, timer power and reset share switched power. Use a resistor in the emitter return.
The words switched_battery_supply in a key refer to the SAME switched rail, available with cable removed. All 14 network names must be used. The charge IC and status indicator get power from the cable. They must still work even if the lamp switch is open. The battery side and load side of a switch must be different. Keep each resistor's terminals on different nets. Do not bridge analog and supply nets.
The available parts and pads are the following (numbers before colons):
"""


def _keys():
    for row in _KIT.splitlines():
        ref, _, *contacts = row.split()
        for contact in contacts:
            pin, cue = contact.split("/")
            number, _, label = pin.partition(":")
            if ref == "J2":
                label = {"正": "BAT", "负": "GND"}[label]
            if ref in {"C3", "S1"}:
                label = number
            yield f"{ref}.{number}_{cue}", ref, number, label or number


def _available(ref):
    # Keep loads behind the switch and the charge indicator off the cell.
    # This only excludes impossible power domains, leaving 12-13 choices.
    if ref in {"U2", "C3", "C4", "C5", "Q1", "D1", "R5", "R6", "R7"}:
        forbidden = {"VBUS", "BAT"}
    elif ref == "S1":
        forbidden = {"VBUS"}
    elif ref in {"R4", "D2"}:
        forbidden = {"BAT", "SWITCHED"}
    else:
        forbidden = {"SWITCHED"}
    return [name for name in _NETS if name not in forbidden]


_INDICATOR = {
    "R4": {"1": "resistor_high", "2": "resistor_low"},
    "D2": {"2": "LED_anode", "1": "LED_cathode"},
}


def _contact_keys(order):
    """An explicit current order changes the prompts, never the proposed nets."""
    for key, ref, number, _ in _keys():
        if not order or ref not in _INDICATOR:
            yield key, ref, number
        elif (ref, number) == ("R4", "1"):
            pair = ("R4", "D2") if order == "R_LED" else ("D2", "R4")
            for slot, part in zip(("first", "second"), pair, strict=True):
                for pin, cue in _INDICATOR[part].items():
                    yield f"{part}.{pin}_{slot}_series_{cue}", part, pin


def indicator_guidance(order):
    if not order:
        return ""
    prompt = (
        "first the resistor then the LED."
        if order == "R_LED"
        else "first the LED then the resistor."
    )
    return (
        "\nThe user specifies the order of the two series components in the charging indicator. "
        "Read from positive power toward the open drain. The first component goes between cable "
        "power and the midpoint. The second component goes between the midpoint and the charge status sink. "
        "Orient the resistor with pin 1 on its high side, pin 2 on its low side. "
        "Orient the status LED with its anode on its high side and its cathode on its low side. "
        "This indicator must not share nets with the breathing LED, the emitter or ground. "
        f"The order from the positive end is: {prompt} The components are listed in order of current flow. "
        "The high terminal of the first part draws cable power (VBUS). "
        "The low terminal of the second part connects to an open drain, not to ground. "
        "Only the two inner contacts share SERIES_MID. Use SERIES_MID twice. "
        "The current passes from VBUS through the first component to SERIES_MID, then through "
        "the second component to CHRG_SINK. No direct short between the two ends of any part. "
        "The status current is independent from the breathing lamp."
    )


def terminal_schema(brief=None):
    order = _single(brief).get("indicator_series") if brief else None
    values = choice_schema()["properties"]
    props = {key: values[key] for key in _PARAMETERS}
    for key, ref, _ in _contact_keys(order):
        # With a specified series branch, all four contacts have the same
        # three options. The domain permits shorts and the opposite order.
        options = (
            ["VBUS", "SERIES_MID", "CHRG_SINK"] if order and ref in _INDICATOR else _available(ref)
        )
        props[key] = {"type": "string", "enum": options}
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


def _single(brief):
    required = check_kit_scope(brief)
    if requested_light(brief.wish_text) != "single_red":
        raise ValueError("逐脚选网目前支持单灯。八灯环可使用模块组合方式。")
    return required


def terminal_messages(brief):
    required = _single(brief)
    order = required.pop("indicator_series", None)
    catalog = "\n".join(
        " ".join(field.partition("/")[0] for field in row.split()) for row in _KIT.splitlines()
    )
    system = _INSTRUCTIONS + catalog
    if required:
        system += (
            "\nThe user specifies component values, not connections. "
            "Changing a resistance does not short or remove that resistor. "
            "Only one end of a current programming resistor is on the shared return. "
            "The other end and the PROG pin form a distinct programming node, never a power rail. "
            "Do not confuse TEMP (disable low), PROG (current set) and CHRG (indicator sink). "
            "An indicator's anode and cathode must be different nodes."
            "\nThe user requires these exact values: " + json.dumps(required)
        )
    system += indicator_guidance(order)
    return [
        LLMMessage(role="system", content=system),
        LLMMessage(role="user", content=brief.wish_text),
    ]


def _build(name, values, nets):
    circuit = _Circuit()
    for rail, volts, source in (("VBUS", 5, "J1"), ("BAT", 3.7, "J2"), ("VIN", 3.7, "S1")):
        circuit.rail(rail, volts, source)
    groups = {}
    for _, ref, pin, label in _keys():
        groups.setdefault(ref, []).append(f"{pin}:{label}={nets[f'{ref}.{pin}']}")
    for ref, assignments in groups.items():
        if ref in _PARTS:
            part, package, role, group, dimensions, attrs = _PARTS[ref]
            circuit.part(
                ref, part, package, role, group, dimensions, " ".join(assignments), **attrs
            )
            continue
        if ref in {"R1", "R2"}:
            group = "输入接口"
        elif ref in {"R3", "R4", "C1", "C2"}:
            group = "Charge"
        else:
            group = "Panel" if ref == "R7" else "Timer"
        args = ref, values[ref], nets[ref + ".1"], nets[ref + ".2"], group
        if ref.startswith("R"):
            circuit.resistor(*args)
        else:
            circuit.cap(*args, polarized=ref == "C3", bypass=ref in {"C1", "C5"})
    return finish_kit(circuit, name)


def assemble_terminals(brief, raw):
    """Map labels one-to-one. Never infer a missing pin or repair a bad value."""
    required = _single(brief)
    order = required.get("indicator_series")
    props = terminal_schema(brief)["properties"]
    if not isinstance(raw, dict) or raw.keys() - props.keys():
        raise ValueError("逐脚回复不是规定的对象或含未许可字段，停止生成")
    invalid = [key for key, field in props.items() if raw.get(key) not in field["enum"]]
    if invalid:
        raise ValueError("缺少或无效的参数、引脚选择 " + "、".join(invalid))
    for key, value in required.items():
        if key != "indicator_series" and raw[key] != value:
            raise ValueError(f"模型返回的 {key} 与指定值 {value} 不同，未替换参数，停止生成。")
    links = {k: [ref] for k, ref in _PARAMETERS.items()}
    values = _FIXED | {ref: raw[k] for k, ref in _PARAMETERS.items()}
    nets = {}
    for key, ref, pin in _contact_keys(order):
        nets[f"{ref}.{pin}"] = _NETS[raw[key]]
        links[key] = [ref]
    plan = _build(brief.project_name or "BoardFit-Terminals", values, nets)
    observed = parts_and_terminals(plan)
    actual = {
        f"{ref}.{pin}": value
        for ref, part in observed.items()
        for pin, value in part["pins"].items()
    }
    if actual != nets or len(actual) != len(props) - len(_PARAMETERS):
        raise ValueError("生成后的端点与逐脚回复不一致，停止生成")
    # The function check already established a single, continuous series
    # pair. Now compare the supply end and the explicit resistor pin roles.
    if order:
        actual_order = "LED_R" if actual["D2.2"] == actual["J1.A9"] else "R_LED"
        if actual_order != order:
            raise ValueError(f"充电指示灯的串联顺序为 {actual_order}，与要求 {order} 不同。")
        upstream = actual["J1.A9"] if actual_order == "R_LED" else actual["D2.1"]
        if actual["R4.1"] != upstream:
            raise ValueError("充电指示支路的电阻高低端与端子声明不同。")
    return plan, {
        "version": 1,
        "choices": raw.copy(),
        "requested": required,
        **({"indicator_series": actual_order} if order else {}),
        "selection_sha256": digest(raw),
        "net_names": _NETS.copy(),
        "selected_terminals": nets,
        "links": links,
        "parts_sha256": digest(observed),
        "expanded_by_program": "单灯器件表、端子功能提示、固定阻容、供电域、封装外形、安装孔、板框、布线及外壳",
        "unverified": "按外部受保护单节电池设计。实物料号、充电参数、热设计、封装库与装配待核实。",
    }
