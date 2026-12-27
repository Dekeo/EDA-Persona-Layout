"""Separate cell arrangement, parallel lamp branches and the status branch."""

import re

from .generation_quantities import BATTERY, MAIN, PARALLEL_UNIT

_STATUS_LED = r"(?:充电(?:状态)?指示灯(?:d2)?|d2)"
_STATUS_R = r"(?:(?:限流)?电阻(?:r4)?|r4)"
_JOIN = r"(?:和|与|、)"
_PAIR = re.compile(
    rf"(?:{_STATUS_LED}{_JOIN}{_STATUS_R}|{_STATUS_R}{_JOIN}{_STATUS_LED})(?:要|必须)?串联"
)
_PER_LAMP = re.compile(
    r"(?:每(?:一?[颗只个路])(?:主灯|灯|led)?|各自?|分别)"
    r"(?:各自?|都)?(?:有|用|要|配|装)?(?:单独|独立的?)?"
    r"(?:串联?|串接|接入)?(?:一[个颗只枚]|1[个颗只枚])?"
    r"(?:独立的?)?(?:51(?:\.0+)?(?:ω|欧姆?))?(?:均流|限流)?电阻"
)
_BRANCH_CONSTRAINT = re.compile(
    r"串联|串接|串起来|串在一起|并联|并接|并起来|并在一起|均流|限流"
    rf"|[rdc]\d+[串并][rdc]\d+|[0-9一二三四五六七八九两](?:串|{PARALLEL_UNIT})"
    r"|[0-9一二三四五六七八九十两][个颗只枚](?:[0-9.]+(?:ω|欧姆?))?(?:均流|限流)?电阻"
)
_LAMP = re.compile(r"主灯|呼吸灯|灯环|led|[颗盏]|均流")
_UNCLEAR = re.compile(r"不|勿|(?<!分)别|禁止|无需|直接|共用|指示|充电|d2|电池|电芯")
_CLAUSE = re.compile(r"[^,。;!?\r\n]+")


def _item(record, key, span):
    if key == "main_branches":
        label, value, unit = "独立均流支路（每路 51Ω）", 8, "路"
    else:
        label, value, unit = "充电指示支路", "D2 串联 R4", "接法"
    item = record["items"].setdefault(
        key,
        {"source": "explicit", "label": label, "expected": value, "unit": unit, "spans": []},
    )
    item["spans"].append(span)


def collect_branches(record, text, offsets, covered, problem):
    """Keep unknown branch requests visible instead of assuming a circuit by count."""
    original = record["text"]
    ring = record["items"][MAIN]["expected"] == 8
    clauses = list(_CLAUSE.finditer(text))
    # Superseded cell instructions stay attached to their original subject.
    battery = [fact for fact in record["history"] if fact["key"] == BATTERY]
    per_lamp = {}
    for i, clause in enumerate(clauses):
        if ring and not _UNCLEAR.search(clause[0]) and (qualified := _PER_LAMP.search(clause[0])):
            per_lamp[i] = qualified
    for i, clause in enumerate(clauses):
        line = clause[0]
        start, end = offsets[clause.start()], offsets[clause.end() - 1] + 1
        span = {"start": start, "end": end, "text": original[start:end]}
        if _PAIR.fullmatch(line):
            _item(record, "indicator_pair", span)
            covered.append(clause.span())
            continue
        if i in per_lamp:
            a, b = per_lamp[i].span()
            covered.append((clause.start() + a, clause.start() + b))
            _item(record, "main_branches", span)
        for link in _BRANCH_CONSTRAINT.finditer(line):
            a, b = clause.start() + link.start(), clause.start() + link.end()
            if any(left <= a and b <= right for left, right in covered):
                continue
            if any(s["start"] <= offsets[a] < s["end"] for s in battery):
                continue
            # “并联” alone does not say whether the LEDs share one resistor.
            if (
                link[0] == "并联"
                and _LAMP.search(line)
                and not _UNCLEAR.search(line)
                and (i in per_lamp or i + 1 in per_lamp)
            ):
                if i not in per_lamp:
                    _item(record, "main_branches", span)
                continue
            problem(
                "wiring",
                span,
                f"「{span['text']}」无法按本库核对串并联或限流接法。"
                "八颗主灯使用各自独立的 51Ω 均流支路，D2 与 R4 单独串联。请确认连接对象和接法。",
            )
            break
