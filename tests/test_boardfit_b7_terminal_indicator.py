"""An explicit order changes the pin roles, never the model's proposed wiring."""

from itertools import product

import pytest
from test_boardfit_b7_modules import WISH, client_for
from test_boardfit_b7_terminals import selection

from eda_persona_layout.agents.orchestrator import HardwareWorkflowOrchestrator
from eda_persona_layout.agents.schemas import DesignBrief
from eda_persona_layout.agents.terminal_plan import (
    assemble_terminals,
    terminal_messages,
    terminal_schema,
)
from eda_persona_layout.boardfit.generation_check import check_generation

STATUS = {
    "LED_R": {"D2.2": "VBUS", "D2.1": "SERIES_MID", "R4.1": "SERIES_MID", "R4.2": "CHRG_SINK"},
    "R_LED": {"R4.1": "VBUS", "R4.2": "SERIES_MID", "D2.2": "SERIES_MID", "D2.1": "CHRG_SINK"},
}


def specified(first):
    return DesignBrief(wish_text=WISH + "。充电指示灯串联顺序 " + first + "。定时电阻用 82 kΩ。")


def answer(spec, order):
    initial = selection()
    return {
        k: STATUS[order][k.partition("_")[0]] if k.startswith(("R4.", "D2.")) else initial[k]
        for k in terminal_schema(spec)["required"]
    }


@pytest.mark.parametrize("order", STATUS)
def test_symmetric_menu_on_four_pins_and_exhaustive_rejection(order):
    spec = specified(order)
    fields = terminal_schema(spec)["properties"]
    assert len(fields) == 60
    four = [key for key in fields if key.startswith(("R4.", "D2."))]
    assert [key.partition("_")[0] for key in four] == list(STATUS[order])
    for key in four:
        assert fields[key] == {"type": "string", "enum": ["VBUS", "SERIES_MID", "CHRG_SINK"]}
    for key in fields.keys() - set(four):
        assert fields[key] == terminal_schema()["properties"][key]
    valid = answer(spec, order)
    assert not any(f"{name}=" in terminal_messages(spec)[0].content for name in STATUS[order])
    for values in product(*(fields[key]["enum"] for key in four)):
        proposed = valid | dict(zip(four, values, strict=True))
        if proposed != valid:
            with pytest.raises(ValueError):
                assemble_terminals(spec, proposed)
            continue
        plan, detail = assemble_terminals(spec, proposed)
        assert detail["choices"] == proposed
        assert detail["requested"] == {"timing_r": "82k", "indicator_series": order}
        assert detail["indicator_series"] == order
        for key in four:
            ref, pin = key.partition("_")[0].split(".")
            component = plan.get_component(ref)
            observed = next(p.net for p in component.pins if p.number == pin)
            assert observed == detail["net_names"][proposed[key]]


@pytest.mark.parametrize("order", STATUS)
def test_opposite_but_electrically_valid_order_is_not_silently_rewritten(order):
    spec = specified(order)
    other = next(candidate for candidate in STATUS if order != candidate)
    with pytest.raises(ValueError, match="串联顺序"):
        assemble_terminals(spec, answer(spec, other))
    with pytest.raises(ValueError):
        assemble_terminals(spec, selection())
    with pytest.raises(ValueError):
        assemble_terminals(spec, answer(specified(other), other))


@pytest.mark.parametrize("order", STATUS)
def test_check_generation_replays_the_actual_roles_and_one_limited_review(tmp_path, order):
    spec = specified(order)
    wanted = answer(spec, order)
    first = next(k for k in wanted if k.startswith("D2.1"))
    calls = []

    def propose(payload):
        requested = payload["json_schema"]
        calls.append(requested)
        if len(calls) == 1:
            assert requested == terminal_schema(spec)
            return wanted | {first: "VBUS"}
        assert first in requested["required"]
        return {key: wanted[key] for key in requested["required"]}

    with client_for(propose, strategy="terminals", terminal_review=True) as client:
        result = HardwareWorkflowOrchestrator(client).run_wish(spec, tmp_path)
    assert result.ok and len(calls) == 2
    review = check_generation(tmp_path, spec.wish_text)
    assert review["passed"] and review["response_verified"] and not review["local_evidence"]
    assert review["terminal_review"]["changed"] == {first: ["VBUS", wanted[first]]}
    assert review["choices"] == wanted
    assert not check_generation(tmp_path, WISH)["passed"]
    assert not check_generation(tmp_path, spec.wish_text, require_local=True)["passed"]
