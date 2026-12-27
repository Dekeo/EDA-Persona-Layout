"""Restricted module selection for a new, locally generated breathing light."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from ..core.revision_meta import digest
from ..critic.breathing import requests_breathing, review_breathing
from ..llm.provider import LLMMessage
from .generation_scope import module_requirements, requested_light, require_kit_choice
from .topologies import (
    _Circuit,
    add_1s_charger,
    add_555_timer,
    add_mounting_holes,
    add_power_switch,
    add_ramp_driver,
)


class ModuleChoice(BaseModel):
    """Every input is required. No semantic defaults or guessed connections."""

    model_config = ConfigDict(extra="forbid", strict=True)

    inlet: Literal["USB-C_CC", "DC_jack", "none"]
    cell: Literal["protected_1S", "2S", "none"]
    charger: Literal["TP4056", "none"]
    timer: Literal["TLC555", "external_clock", "none"]
    drive: Literal["BCV47", "logic_only", "none"]
    light: Literal["single_red", "ring8_red", "none"]
    charger_input: Literal["inlet.VBUS", "cell.BAT", "unconnected"]
    load_power: Literal["switch.OUT", "inlet.VBUS", "unconnected"]
    brightness: Literal["timer.RAMP", "timer.OUT", "unconnected"]
    return_path: Literal["common_GND", "isolated"]
    indicator_series: Literal["R_LED", "LED_R"]
    program: Literal["10k", "12k", "15k"]
    timing_r: Literal["68k", "82k", "100k", "120k", "150k"]
    timing_c: Literal["10uF", "22uF"]
    emitter: Literal["220", "270", "330"]


def choice_schema():
    raw = ModuleChoice.model_json_schema()
    return {
        "type": "object",
        "properties": {
            k: {"type": "string", "enum": f["enum"]} for k, f in raw["properties"].items()
        },
        "required": raw["required"],
        "additionalProperties": False,
    }


def check_kit_scope(brief):
    if not requests_breathing(brief.wish_text):
        raise ValueError("此组合库只支持明确提出锂电、Type-C 充电和 555 呼吸灯的新板需求")
    if brief.change_plan or brief.enclosure or not brief.include_enclosure:
        raise ValueError("既有工程、既定外壳或裸板请选专用流程，不能套用新板的机械条件")
    options = {k: f["enum"] for k, f in choice_schema()["properties"].items()}
    return module_requirements(brief, options)


def module_messages(brief):
    required = check_kit_scope(brief)
    options = {k: f["enum"] for k, f in choice_schema()["properties"].items()}
    system = (
        "你负责从本机功能库挑选一份可组装的新板设计。只返回 JSON，逐项选择，"
        "不要输出思考过程、坐标或文件操作。按照需求判断供电来源、充电、时基、驱动和接口。"
        "分别检查插线充电和拔线用电两种状态。每个输入字段都要选择能量或信号的上游来源。"
        "charger_input 指充电管理器的取电端。inlet.VBUS 是插线后的外部电源，"
        "cell.BAT 是充电目标，不能由电池给自己充电。"
        "load_power 指灯和定时器在拔线后的取电端，switch.OUT 是电池经过开关的输出。"
        "可选器件中 TP4056 对应单节充电，TLC555 提供定时斜坡 RAMP 和数字脉冲 OUT，"
        "BCV47 跟随模拟信号，logic_only 只通断。非隔离模块需要公共回路。"
        "没有要求环形时用单灯。indicator_series 表示从供电端至充电状态脚的串联顺序。"
        "选择充电设定电阻 program、定时电阻 timing_r、定时电容 timing_c 和发射极电阻 emitter。"
        "选项中的 none 和 unconnected 代表不需要该功能或连接。请独立判断，不能遗漏要求。"
        + json.dumps(options, separators=(",", ":"), ensure_ascii=False)
    )
    if required:
        system += "用户明确指定了以下参数，请按原文选择。" + json.dumps(
            required, ensure_ascii=False
        )
    if requested_light(brief.wish_text) == "ring8_red":
        system += "用户要求 8 颗呼吸主灯，充电指示灯另计。请核对 light 选择的实际主灯数。"
    if "indicator_series" in required:
        system += (
            "两个选项都可限流。请从 VBUS 沿充电指示支路到 CHRG 读一遍。"
            "LED_R 为先 LED 后电阻，R_LED 为先电阻后 LED。"
            "首个器件决定 indicator_series 下划线左侧的名称，必须符合用户给出的顺序。"
        )
    return [
        LLMMessage(role="system", content=system),
        LLMMessage(role="user", content=brief.wish_text),
    ]


def _require_connections(choice, brief):
    # Each port has a direction and a purpose. Never substitute a module
    # or reroute a bad selection into an apparently complete design.
    require_kit_choice(brief.wish_text, light=choice.light, cell=choice.cell)
    failures = []
    if choice.inlet != "USB-C_CC":
        failures.append("Type-C 输入需要双 CC 下拉")
    if choice.cell != "protected_1S" or choice.charger != "TP4056":
        failures.append("锂电充电需要本库支持的受保护单节电池和充电管理器")
    if choice.timer != "TLC555" or choice.drive != "BCV47":
        failures.append("缺少可核对的 555 时基或模拟驱动级")
    if choice.charger_input != "inlet.VBUS":
        failures.append("充电器输入未接外部供电端")
    if choice.load_power != "switch.OUT":
        failures.append("负载未由电池经开关供电")
    if choice.brightness != "timer.RAMP":
        failures.append("亮度控制需要定时斜坡，数字输出不能提供连续渐变")
    if choice.return_path != "common_GND":
        failures.append("缺少公共回路")
    if failures:
        raise ValueError(" / ".join(failures))


def parts_and_terminals(design):
    return {
        c.designator: {
            "name": c.name,
            "value": c.value,
            "package": c.package,
            "role": c.role,
            "pins": {p.number: p.net for p in c.pins},
        }
        for c in design.components
    }


def assembly_record(design, choice):
    inventory = parts_and_terminals(design)
    links = {
        "inlet": ["J1", "R1", "R2"],
        "cell": ["J2", "C2"],
        "charger": ["U1", "C1", "D2", "R4"],
        "timer": ["U2", "R5", "R6", "C3", "C4", "C5"],
        "drive": ["Q1", "R7"],
        "light": [ref for ref, c in inventory.items() if c["role"] == "led" and ref != "D2"],
        "charger_input": ["J1", "U1"],
        "load_power": ["J2", "S1", "U2", "D1"],
        "brightness": ["U2", "C3", "Q1"],
        "return_path": ["J1", "U1", "J2", "U2", "R7"],
        "indicator_series": ["U1", "D2", "R4"],
        "program": ["R3"],
        "timing_r": ["R6"],
        "timing_c": ["C3"],
        "emitter": ["R7"],
    }
    return {
        "version": 1,
        "choices": choice.model_dump(),
        "selection_sha256": digest(choice.model_dump()),
        "links": links,
        "parts_sha256": digest(inventory),
        "expanded_by_program": "引脚表、CC 下拉、外围元件、封装外形、安装孔、板框、布线及外壳",
        "unverified": "外部受保护单节电池为设计假设。实物料号、充电参数、热设计、封装库与装配仍待核实。",
    }


def assemble_modules(brief, raw):
    required = check_kit_scope(brief)
    try:
        choice = ModuleChoice.model_validate(raw)
    except ValidationError as exc:
        fields = sorted({".".join(map(str, e["loc"])) or "object" for e in exc.errors()})
        raise ValueError("功能选择缺失或无效，未采用 " + "、".join(fields)) from None
    _require_connections(choice, brief)
    for key, value in required.items():
        if getattr(choice, key) != value:
            raise ValueError(f"模型返回的 {key} 与指定值 {value} 不同，未替换参数，停止生成。")
    plan = expand_choice(choice, brief.project_name or "BoardFit-Modules")
    return plan, {**assembly_record(plan.to_design(), choice), "requested": required}


def expand_choice(choice: ModuleChoice, name: str):
    """Expand the selected component set. Preview alone confers no permission."""
    ring = choice.light == "ring8_red"
    circuit = _Circuit()
    circuit.usb("输入接口")
    ports = {"inlet.VBUS": "VBUS"}
    cell = add_1s_charger(
        circuit,
        source=ports[choice.charger_input],
        program=choice.program,
        indicator=choice.indicator_series,
    )
    ports["switch.OUT"] = add_power_switch(circuit, supply=cell)
    ports["timer.RAMP"] = add_555_timer(
        circuit,
        power=ports[choice.load_power],
        resistance=choice.timing_r,
        capacitance=choice.timing_c,
    )
    add_ramp_driver(
        circuit,
        power=ports[choice.load_power],
        signal=ports[choice.brightness],
        emitter=choice.emitter,
        ring=ring,
    )
    return finish_kit(circuit, name, ring=ring)


class KitConnectionError(ValueError):
    """A complete, structurally valid proposal failed the independent path audit."""

    def __init__(self, review):
        self.findings = review["errors"]
        issues = [
            f"{e['function']} " + " ".join(f"{p}={n}" for p, n in e["terminals"].items())
            for e in self.findings[:8]
        ]
        super().__init__("未通过逐脚功能核对，停止生成。" + " / ".join(issues))


def finish_kit(circuit, name, *, ring=False):
    """Both methods use identical mechanical limits and a separate graph audit."""
    add_mounting_holes(circuit)
    plan = circuit.build(name)
    if ring:
        plan.board.height_mm = 36
    plan.metadata["reference_layout"] = "breath555_ring" if ring else "breath555"
    plan.dfm.min_copper_to_edge_mm = 0.35
    plan.dfm.min_trace_spacing_mm = 0.26
    plan.dfm.min_via_drill_mm = 0.32
    plan.dfm.min_annular_ring_mm = 0.18
    design = plan.to_design()
    design.require_integrity()
    review = review_breathing(design)
    if not review["passed"]:
        raise KitConnectionError(review)
    return plan
