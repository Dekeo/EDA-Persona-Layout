"""Bind explicit passive nominals to adjustable fields or fixed 555 components.

These declarations are intake limits. Delivered values and connections are
always read independently from each document, including the actual CSV.
"""

import re
import unicodedata
from bisect import bisect_left

from ..core.passives import nominal_si
from .generation_quantities import MAIN

FIXED_PASSIVES = {
    "R1": "5.1k",
    "R2": "5.1k",
    "C1": "10uF",
    "C2": "10uF",
    "R4": "1k",
    "R5": "10k",
    "C4": "10nF",
    "C5": "100nF",
}
PARAMETER_REFS = {
    "program": "R3",
    "timing_r": "R6",
    "timing_c": "C3",
    "emitter": "R7",
}
_BY_REF = {v: k for k, v in PARAMETER_REFS.items()}
LABELS = {
    "timing_r": "定时电阻",
    "timing_c": "定时电容",
    "program": "充电设定电阻",
    "emitter": "发射极电阻",
}
_FIELDS = {v: k for k, v in LABELS.items()} | {"充电编程电阻": "program"}
_REF = r"[a-z][0-9]+(?![a-z0-9])"
_JOIN = r"\s*(?:、|,|和|与|及|以及|=)\s*"
_NOMINAL = re.compile(
    r"(?P<role>" + "|".join(_FIELDS) + r")"
    rf"|(?<![a-z0-9])(?P<refs>{_REF}(?:{_JOIN}{_REF})*)",
    re.IGNORECASE,
)
_ASSIGN = re.compile(
    r"(?:的\s*)?(?:(?:电阻|电容|阻值|容量|容值|数值|值)\s*)?"
    r"(?:(?:都|均|各自?|同)\s*)?"
    r"(?:(?:必须|需要|务必|要求|应当|应该|应|须|请|要|需)\s*)?"
    r"(?:(?:选用|取值|设定|设置|指定|采用|使用|换成|换为|改成|改为|改用|调到|调整为|"
    r"选|用|取|设|定|装|按|等于)\s*)?(?:为|是|=|:)?\s*"
)
_BOUNDARY = re.compile(r"[,。;!、\r\n]|和|并且|且|以及|与|同时")
_BEFORE_REF = re.compile(
    r"(?:请|指定|采用|使用|选用|用|选)?\s*(?P<value>[0-9.±+\-].*?)\s*"
    r"(?:用于|作为|用作|给|的)\s*"
)
_VETO = re.compile(
    r"(?:请勿|勿|别|避免|不得|无需|不许|不可|不要|禁止|不应)(?:\s*(?:将|把|给|使用|选择|用))?\s*$"
)
_UNIT_VALUE = re.compile(r"\d[.\d]*\s*(?:[mkpnuµμ]?[ΩΩFf]|[kK]|千?欧|微法)")
# Avoid mistaking a designator, arrow, or label alone for a numeric assignment.
_VALUE_START = re.compile(r"[0-9.±+\-]|(?:nan|inf(?:inity)?)\b", re.IGNORECASE)


def _width_normalized(text):
    normalized, offsets = [], []
    for index, char in enumerate(text):
        value = unicodedata.normalize("NFKC", char)
        # Converting superscripts, fractions and circled digits can alter a
        # nominal's magnitude. Width conversion alone is safe for digits.
        if not char.isdecimal() and any(c.isdecimal() for c in value):
            value = char
        for item in value:
            normalized.append(item)
            offsets.append(index)
    return "".join(normalized), offsets


def selected_value(kind, literal, options):
    # The entire suffix must have the expected dimension. Do not turn
    # concatenations like '千欧Ω' or '微法F' into a valid nominal.
    normalized = re.sub(r"千欧姆?$", "kΩ", literal)
    normalized = re.sub(r"欧姆?$", "Ω", normalized)
    normalized = re.sub(r"微法拉?$", "uF", normalized)
    si = nominal_si(kind, normalized)
    return next(value for value in options if nominal_si(kind, value) == si)


def supported_nominal(kind, raw, options):
    """Validate a complete value in a wiring clause, retaining case and dimension."""
    literal, _ = _width_normalized(raw)
    try:
        return selected_value(kind, literal, options)
    except (ValueError, StopIteration):
        return None


def _bind(record, ref, span, literal, role, limits, required, problem):
    key = _BY_REF.get(ref, ref)
    if ref[0] not in "RC":
        problem(key, span, f"「{span['text']}」{ref} 不是阻容位号，请分别指明标称值。")
        return
    kind = "capacitor" if ref.startswith("C") else "resistor"
    allowed = limits.get(key)
    raw = f"{ref}「{span['text']}」"
    if not allowed:
        problem(key, span, f"{raw}超出当前器件表。请核对位号和方案。")
        return
    if role and key == "emitter" and re.fullmatch(r"[0-9.]+", literal):
        problem(key, span, f"{raw}发射极电阻请标明 Ω 或欧姆。")
        return
    try:
        value = selected_value(kind, literal, allowed)
    except ValueError:
        problem(key, span, f"{raw}无法核对完整数值和单位。请检查量纲、数字及尾缀。")
        return
    except StopIteration:
        problem(key, span, f"{raw}超出可核对范围，请选用{'、'.join(allowed)}。")
        return
    if key in PARAMETER_REFS and required.setdefault(key, value) != value:
        problem(key, span, f"{raw}与先前的{LABELS[key]}冲突，请明确唯一要求。")
    item = record["items"].setdefault(
        key,
        {
            "label": LABELS.get(key, ref + " 标称值"),
            "expected": value,
            "source": "explicit",
            "spans": [],
            "unit": "Ω" if kind == "resistor" else "F",
            "required_refs": [ref],
        },
    )
    item["spans"].append(span)
    if ref not in _BY_REF:
        item["passive_kind"] = kind
        record["limits"][key] = list(allowed)


def _read_assignment(text, match, role, refs):
    """Use the complete value attached to a single reference or an explicit list."""
    left = match.start()
    limit = _BOUNDARY.search(text, match.end())
    stop = limit.start() if limit else len(text)
    tail = text[match.end() : stop].strip()
    if role:
        named = re.match(rf"{refs[0]}(?![a-z0-9])", tail, re.IGNORECASE)
        if named:
            tail = tail[named.end() :].strip()
    prefix = re.split(r"[,。;!、\r\n]", text[:left])[-1]
    if not tail and (reverse := _BEFORE_REF.fullmatch(prefix.lstrip())):
        left -= len(prefix.lstrip())
        literal = reverse["value"].strip()
    else:
        assignment = _ASSIGN.match(tail)
        literal = tail[assignment.end() :].strip()
        if literal.startswith("(") and literal.endswith(")"):
            literal = literal[1:-1].strip()
        if (
            not role
            and not assignment[0]
            and not _VALUE_START.match(literal)
            and not _UNIT_VALUE.search(literal)
        ):
            return None
    veto = _VETO.search(prefix)
    if veto:
        left -= len(prefix) - veto.start()
    return left, len(text[:stop].rstrip()), literal, bool(veto)


def collect_nominals(record, options, offsets, covered, required, problem):
    source = record["text"]
    text, indices = _width_normalized(source)
    limits = {key: [value] for key, value in FIXED_PASSIVES.items()}
    limits.update({key: options[key] for key in PARAMETER_REFS})
    if record["items"][MAIN]["expected"] == 8:
        limits.update({f"R{i}": ["51"] for i in range(8, 16)})
    end = 0
    for match in _NOMINAL.finditer(text):
        if match.start() < end:
            continue
        index = bisect_left(offsets, indices[match.start()])
        if any(a <= index < b for a, b in covered):
            continue
        role = match["role"]
        refs = (
            [PARAMETER_REFS[_FIELDS[role]]]
            if role
            else re.findall(_REF, match["refs"].upper(), re.IGNORECASE)
        )
        if not any(ref[0] in "RC" for ref in refs):
            continue
        if not (result := _read_assignment(text, match, role, refs)):
            continue
        left, end, literal, veto = result
        a, b = indices[left], indices[end - 1] + 1
        span = {"start": a, "end": b, "text": source[a:b]}
        covered.append((bisect_left(offsets, a), bisect_left(offsets, b)))
        if veto:
            problem(
                "nominal",
                span,
                f"「{span['text']}」有禁止使用的数值，请指定允许的元件标称值。",
            )
            continue
        for ref in dict.fromkeys(refs):
            _bind(record, ref, span, literal, role, limits, required, problem)
