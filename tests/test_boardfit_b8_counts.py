"""Requirements stay attached to a noun, a unit, and the current instruction."""

import pytest
from test_boardfit_b7_modules import SELECTION, WISH

from eda_persona_layout.agents.functional_plan import assemble_modules, module_messages
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.boardfit.planner import design_template


def request(text):
    return DesignBrief(wish_text=WISH + "。" + text)


@pytest.mark.parametrize(
    "text",
    [
        "锂电池只用一块，主灯只做一颗",
        "主灯用１枚，充电状态灯另配１枚",
        "一块受保护的锂离子电池供电，指示灯另算",
        "充电指示灯一颗，另有一颗呼吸主灯",
        "供电明确为１Ｓ１Ｐ，红色主灯×１",
        "供电一节，主灯一个，充电指示灯一个",
        "用一颗主 LED，D2 是充电指示灯",
        "电池原来想用2S。更正为1S。主灯1颗",
        "原计划八颗主灯，现更正为一颗主灯",
        "呼吸灯需要8颗。更正，主灯确定用一颗",
        "定时器编号 U2，采用 TLC555，主灯１只",
        "两颗灯中一颗是主灯，另一颗指示充电状态",
        "一颗呼吸灯加一颗充电指示灯，共两颗 LED",
    ],
)
def test_exact_supported_scope(text):
    plan, _ = assemble_modules(request(text), SELECTION)
    assert plan.get_component("D1").name.startswith("Breathing")
    assert plan.get_component("D2").name.startswith("Charge")


@pytest.mark.parametrize(
    "text",
    [
        "两块带保护的锂电串接供电",
        "锂电池使用两块",
        "电芯的数量是二，接法待定",
        "电源用两节，串起来",
        "二串锂离子单元",
        "供电要２Ｓ１Ｐ",
        "电池配置一串两并",
        "两个单体并接作为电源",
        "锂电池并联",
        "电源需要两个锂电单元，并联供电",
        "锂电池从一节改为两节串联",
        "电芯2节，可能串联也可能并联",
        "电池一节或两节都行",
        "需要1至2块锂电池",
        "电池1S，另一处要求2S",
        "电池用一块。更正为两块并联",
        "电池节数待定",
        "锂电池2个，接法不重要",
        "电池采用 2 × 18650",
        "锂电池采用两块18650供电",
        "供电由两枚互相串联的电芯提供",
    ],
)
def test_incomplete_or_unsupported_power_cannot_inherit_1s(text):
    with pytest.raises(ValueError, match="电池|电芯"):
        module_messages(request(text))


@pytest.mark.parametrize(
    "text",
    [
        "呼吸灯一共要八颗，另带1个充电指示灯",
        "红色主 LED 的数量指定为 8",
        "面板主灯装满８枚",
        "主灯取八个",
        "主灯分别装八只，指示灯一只",
        "主灯不用单颗，改成8颗",
        "充电状态灯1只，另加八颗主发光二极管",
        "主灯共八颗，D2 不算主灯",
    ],
)
def test_eight_is_distinct_from_single_and_status(text):
    b = request(text)
    with pytest.raises(ValueError, match="主灯|灯组"):
        assemble_modules(b, SELECTION)
    plan, _ = assemble_modules(b, SELECTION | {"light": "ring8_red"})
    assert len([c for c in plan.components if c.role == "led"]) == 9


@pytest.mark.parametrize(
    "text",
    [
        "呼吸灯需要三颗",
        "主灯数量：未知",
        "主灯要1到8颗",
        "一至八个呼吸灯",
        "主灯总计至少1枚",
        "最多8颗主灯",
        "一颗主灯，主灯必须八颗",
        "主灯是 1，主灯也是 8",
        "主灯改成两只",
        "主灯数量 1.5 个",
        "主灯数量需要确认",
        "需要零个状态灯",
        "充电指示灯要两个",
        "主灯一颗，充电状态指示灯用八个",
        "呼吸灯共一颗，另有三枚电源指示灯",
        "一颗呼吸主灯和一颗状态灯，共计八颗 LED",
        "主灯和指示灯合计一颗",
        "主灯要很多颗",
    ],
)
def test_no_guessing_ranges_roles_or_conflicting_counts(text):
    with pytest.raises(ValueError, match="灯|LED"):
        module_messages(request(text))


def test_panel_uses_the_same_electrical_requirements_without_changing_move_commands():
    assert design_template("制作 555 呼吸灯，主灯需要 8 颗，另设充电指示灯 1 颗") == "ring"
    assert design_template("制作 555 呼吸灯，主灯需要 1 颗") == "single"
    with pytest.raises(ValueError, match="电池"):
        design_template("制作 555 呼吸灯，电池要用两块串联")
    assert design_template("请把 1 颗 LED 右移 1 mm") is None
