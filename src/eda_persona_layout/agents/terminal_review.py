"""A single optional model review of failed junctions.

The original complete answer supplies every value and every terminal outside
the failed groups. A second reply must explicitly supply every flagged contact,
even if unchanged. Neither the reviewer nor its schema gets a reference board.
This code is also used offline to replay the exact two choices and their scope.
"""

import json
from collections import Counter

from ..core.revision_meta import digest
from ..llm.provider import LLMMessage
from .functional_plan import KitConnectionError, check_kit_scope
from .terminal_plan import assemble_terminals, indicator_guidance, terminal_schema

_GUIDANCE = """You are checking electrical connections. Propose one exact net name per flagged contact, including those already correct. Use only the provided keys and choices. Output JSON, no commentary. You choose the actual assignments. The other connections and component values are frozen.
Use the part pin functions. Device labels and net names are different. Net vocabulary:
GND shared return, zero volts
VBUS power from cable
BAT battery positive
SWITCHED battery supply after switch
CC1 and CC2 separate USB channel contacts
PROG isolated charge current set junction between the programming resistor and the charger
SERIES_MID internal node between status LED and resistor
CHRG_SINK open drain charge status signal for the charging {indicator}
DIS timing discharge junction of a 555 timer, separate from any LED current
CONTROL small control bypass
TIMING shared timing waveform
EMIT emitter degeneration
LAMP_K cathode current sink for the breathing lamp at the transistor collector
A current-setting resistor has one terminal on the programming pin and one at zero volts. A disabled TEMP input must be low. The current-setting pin cannot go straight to ground, battery or any power rail. An open drain status pin is not a power output. The charge indicator is a series pair from cable power to status pin. A resistor must not have both ends shorted. The lamp gets its supply after the switch. Its cathode must share the transistor collector node, never the ground node. The common return is shared by the input, charger, cell and timer. Use each net at least twice."""


def _issues(findings):
    return {(f["path"], f["function"], tuple(sorted(f["terminals"].items()))) for f in findings}


class TerminalReview:
    """Construct only after an otherwise complete answer failed the function check."""

    def __init__(self, brief, initial, findings):
        self.brief = brief
        self.initial = initial.copy()
        flagged = {p for issue in findings for p in issue["terminals"]}
        all_pins = {k: v for k, v in terminal_schema(brief)["properties"].items() if "." in k}
        fields = {k: v for k, v in all_pins.items() if k.partition("_")[0] in flagged}
        if not fields or len(fields) > 24 or len(fields) != len(flagged):
            raise ValueError("本次只支持局部端子复核。接线错误范围过大或无法定位，请人工核对。")
        self.schema = {
            "type": "object",
            "properties": fields,
            "required": list(fields),
            "additionalProperties": False,
        }
        counts = Counter(initial[k] for k in all_pins)
        vocabulary = dict.fromkeys(n for options in all_pins.values() for n in options["enum"])
        rare = [n for n in vocabulary if counts[n] < 2]
        groups = {f["function"]: list(f["terminals"]) for f in findings}
        feedback = (
            "Board brief: "
            + brief.wish_text
            + "\nFailed groups (pin numbers only): "
            + json.dumps(groups, ensure_ascii=False)
            + "\nUnused or single-ended nets in the defective circuit: "
            + json.dumps(rare)
            + "\nRe-evaluate these pin functions independently."
        )
        order = check_kit_scope(brief).get("indicator_series")
        guidance = _GUIDANCE.format(indicator="indicator branch" if order else "LED cathode")
        guidance += indicator_guidance(order)
        self.messages = [
            LLMMessage(role="system", content=guidance),
            LLMMessage(role="user", content=feedback),
        ]
        self.record = {
            "version": 1,
            "status": "rejected",
            "initial_selection_sha256": digest(initial),
            "findings": findings,
            "reviewed": list(fields),
            "changed": {},
        }

    def apply(self, patch):
        """Strictly combine two model replies, then re-evaluate all paths."""
        fields = self.schema["properties"]
        if (
            not isinstance(patch, dict)
            or patch.keys() != fields.keys()
            or any(value not in fields[k]["enum"] for k, value in patch.items())
        ):
            raise ValueError("端子复查回复不完整、越界或选项无效，未采用。")
        delta = {k: [self.initial[k], v] for k, v in patch.items() if self.initial[k] != v}
        self.record.update(changed=delta, patch_sha256=digest(patch))
        if not delta:
            self.record["status"] = "stalled"
            raise ValueError("复查没有改变任何端子，停止重复生成。")
        chosen = self.initial | patch
        try:
            plan, assembly = assemble_terminals(self.brief, chosen)
        except KitConnectionError as exc:
            old, new = _issues(self.record["findings"]), _issues(exc.findings)
            self.record.update(
                status="improved" if new < old else "stalled" if new == old else "regressed",
                remaining=exc.findings,
            )
            raise
        self.record.update(status="verified", effective_sha256=digest(chosen))
        return plan, assembly
