"""Explicit pin-to-net requirements for teaching circuits.

Feasibility is the intersection of supported branches. The maps here are
never provided to a model and never used to substitute its design. Each
actual terminal is read again in the four independent inventories.
"""

import re
from bisect import bisect_left
from functools import lru_cache
from types import MappingProxyType

from .generation_passives import supported_nominal
from .generation_quantities import MAIN, compact_map

_REF = r"(?<![a-z0-9])(?P<ref>[a-z]{1,2}[0-9]+)"
_PIN = r"(?P<pin>\.[a-z]?\d+(?:号?脚)?|(?:的)?(?:引脚|脚位|pin)[a-z]?\d+|(?:的)?第?[a-z]?\d+号?脚)"
_ACTION = r"(?:必须|请|要求|应|需要|要|需|都)?(?:直接|改为|改)?(?:连接|接(?!口)|连(?!接器))"
_VERB = rf"(?:{_ACTION}|属于|=|:|→|->)(?:到|入|至)?(?:网络)?"
_ASSIGN = re.compile(_REF + _PIN + rf"(?:{_VERB}(?P<net>.*)|(?:和|与)(?P<other>.+?)相(?:连|接))$")
_TERMINAL = re.compile(_REF + _PIN)
_NET = re.compile(r"[a-z][a-z0-9_]*|地(?:线)?")
_WIRE = re.compile(_REF + r"(?:的)?(?:" + _ACTION + r"(?!器)|(?:结点|节点|网络|脚位|引脚|焊盘))")
_PACKAGE_NAME = r"(?:[a-z]{2,}(?:-[a-z]+)*-?\d+[a-z]?|\d{4})"
_PACKAGE = re.compile(
    r"(?:请|要求|图纸上?)?" + _REF + r"(?:的)?(?P<first>封装)?"
    r"(?:必须|要求|需|要)?(?:选用|指定|采用|使用|选|用|设)?(?:是|为|:|=)?"
    rf"(?P<name>{_PACKAGE_NAME})(?P<last>封装)?"
)
_FOOTPRINT = re.compile(
    r"封装|焊盘|裸露[片脚]|散热片|(?:第?[0-9]+号?脚|(?:引脚|脚位)[a-z]?\d+)"
    r"|(?<![a-z])(?:ep|nc)(?![a-z])|(?:[a-z]{0,3}sop|soic|dip|sot|qf[np]|bga)-?\d+"
    r"|实物(?:装配|验证|核验|核对|封装)"
)
_NEGATIVE = re.compile(r"不|未|否|禁|别|非|勿|避免|取消|撤销|如果|假设|示例")
_UNIT = re.compile(r"[^,，。;；!！?？、\r\n]+")
_PENDING = {"U1.6", "U1.9", "U2.3"}

# A pair of CC terminals is neither two USB receptacles nor an LED branch.
# Bind a complete pair declaration. Ordinary J1.A5 -> CC1 assignments still
# go to the generic endpoint parser below.
_CC_CLAUSE = re.compile(r"[^,，。;；!！?？\r\n]+")
_BULLET = re.compile(r"^\s*[-*•●▪🔌]\s+")
_CC_SIGNAL = re.compile(r"(?<![a-z])cc(?:[12])?(?![a-z])")
_CC_PAIR = r"(?:cc1[、和与及+/]cc2|cc2[、和与及+/]cc1)"
_CC_PREFIX = r"(?:(?:(?:usb(?:-?type)?|type)-?c|j1|充电口)(?:接口)?的?)?"
_CC_LOADS = re.compile(
    _CC_PREFIX
    + _CC_PAIR
    + r"(?:请|需|必须)?(?:各自?|分别|均|都)(?:独立)?(?:接入|连接|通过|使用|采用|设|用|有|接|配)?"
    r"(?:[1一][颗只枚个])?(?:独立的?)?(?P<value>[0-9]+(?:\.[0-9]+)?(?:k(?:ω|ohms?)?|ω|千?欧姆?|ohms?))?"
    r"(?:下拉(?:电阻)?|电阻)(?:(?:接|接到|到|至)(?:地|gnd))?"
)
_CC_GENERIC = re.compile(
    _CC_PREFIX + r"(?:有|带|配置|用|需要)?(?:[2两二][只颗个根路])?cc下拉(?:电阻)?"
)
_CC_ISOLATION = re.compile(
    _CC_PREFIX + _CC_PAIR + r"(?:不得|禁止|不要|不可|不能)(?:短接|短路|相连|共用下拉电阻)"
    r"|(?:请勿|不要|禁止|不得)(?:把|将)?(?:cc1短路到cc2|cc2短路到cc1)"
)


def _cc_clauses(record, offsets, covered, problem):
    source = record["text"]
    for clause in _CC_CLAUSE.finditer(source):
        text, indices = compact_map(clause[0])
        if not _CC_SIGNAL.search(text):
            continue
        # A separated list marker is outside the source span. Keep any
        # unknown sign, checkbox or negative marker as part of the request.
        if marker := _BULLET.match(clause[0]):
            skip = bisect_left(indices, marker.end())
            text, indices = text[skip:], indices[skip:]
        if _ASSIGN.search(text) or not re.search(
            r"cc[12].*cc[12]|短|拉|阻|共用|一起|接|连|悬空|浮空|开路|断开|并联|串联", text
        ):
            continue
        start, end = clause.start() + indices[0], clause.start() + indices[-1] + 1
        span = {"start": start, "end": end, "text": source[start:end]}
        a, b = bisect_left(offsets, start), bisect_left(offsets, end)
        covered.append((a, b))
        loads = _CC_LOADS.fullmatch(text)
        if loads and loads["value"]:
            left = clause.start() + indices[loads.start("value")]
            right = clause.start() + indices[loads.end("value") - 1] + 1
            if not supported_nominal("resistor", source[left:right], ["5.1k"]):
                loads = None
        if not (loads or _CC_GENERIC.fullmatch(text) or _CC_ISOLATION.fullmatch(text)):
            problem(
                "cc_paths",
                span,
                f"「{span['text']}」与样板的 CC 接法不符或含义不明。"
                "样板的 CC1、CC2 分别经一只 5.1kΩ 电阻接地。请逐路确认连接和阻值。",
            )
            continue
        item = record["items"].setdefault(
            "cc_paths",
            {
                "source": "explicit",
                "label": "CC 独立下拉",
                "expected": 2,
                "unit": "路",
                "spans": [],
            },
        )
        item["spans"].append(span)


@lru_cache(maxsize=4)
def _inventory(ring, order):
    from .topologies import breathing_light

    plan = breathing_light("Teaching-Scope", ring=ring, indicator=order)
    endpoints = MappingProxyType(
        {f"{p.designator}.{pin.number}": pin.net for p in plan.components for pin in p.pins}
    )
    packages = MappingProxyType({p.designator: p.package for p in plan.components})
    return endpoints, packages


def _endpoints(ring, order):
    return _inventory(ring, order)[0]


def _package_clause(record, ring, text, span, problem):
    """Bind only a drawing label. A package name is never a pad definition."""
    m = _PACKAGE.fullmatch(text)
    if not m or not (m["first"] or m["last"] or _FOOTPRINT.search(m["name"])):
        return False
    ref = m["ref"].upper()
    name = m["name"].upper()
    available = _inventory(ring, "LED_R")[1].get(ref)
    key = ref + ".package"
    item = record["items"].setdefault(
        key,
        {
            "label": ref + " 图纸封装名",
            "expected": name,
            "package_ref": ref,
            "source": "explicit",
            "unit": "图纸标识",
            "spans": [],
            "required_refs": [ref],
        },
    )
    item["spans"].append(span)
    if available != name or item["expected"] != name:
        problem(
            key,
            span,
            f"「{span['text']}」{ref} 要求 {name}，本合成方案图纸为 {available or '未列此器件'}。"
            "请核对位号与封装版本，实物脚位仍待核。",
        )
    return True


def collect_wiring(record, offsets, covered, required, problem):
    source = record["text"]
    _cc_clauses(record, offsets, covered, problem)
    ring = record["items"][MAIN]["expected"] == 8
    possible = (
        {required["indicator_series"]} if "indicator_series" in required else {"LED_R", "R_LED"}
    )
    for clause in _UNIT.finditer(source):
        text, indices = compact_map(clause[0])
        if not text:
            continue
        span = {"start": clause.start() + indices[0], "end": clause.start() + indices[-1] + 1}
        span["text"] = source[span["start"] : span["end"]]
        prefix = f"「{span['text']}」"
        start = bisect_left(offsets, span["start"])
        if any(a <= start and start + len(text) <= b for a, b in covered):
            continue
        if _package_clause(record, ring, text, span, problem):
            covered.append((start, start + len(text)))
            continue
        m = _ASSIGN.search(text)
        if not m:
            terminal = _TERMINAL.search(text)
            if terminal:
                a, b = terminal.span("ref")
                # Whitespace compaction joins the ref and nominal in "R1 5.1k".
                if re.search(r"\d\s+\d", clause[0][indices[a] : indices[b - 1] + 1]):
                    terminal = None
            if terminal:
                covered.append((start + terminal.start(), start + terminal.end()))
            if terminal or _FOOTPRINT.search(text):
                problem(
                    "physical",
                    span,
                    f"{prefix}脚位、接法或实物封装缺证。请按位号核对引脚表和推荐焊盘图，"
                    "未用脚或裸露焊盘不能凭编号推断。",
                )
            elif wire := _WIRE.search(text):
                problem(
                    "wiring", span, f"{prefix}请说明 {wire['ref'].upper()} 的具体引脚和目标网络。"
                )
            continue
        ref = m["ref"].upper()
        pin = re.search(r"[a-z]?\d+", m["pin"].replace("pin", "")).group().upper()
        key = ref + "." + pin
        target = m["net"] or m["other"] or ""
        before = text[: m.start()]
        if (
            not _NET.fullmatch(target)
            or _TERMINAL.search(before)
            or _NEGATIVE.search(before)
            or _FOOTPRINT.search(before)
        ):
            problem("wiring", span, f"{prefix}请逐条写明 {key} 应接的一个网络。")
            continue
        net = "GND" if target in {"地", "地线"} else target.upper()
        start = bisect_left(offsets, clause.start() + indices[m.start()])
        covered.append((start, start + len(m[0])))
        row = record["items"].setdefault(
            key,
            {
                "label": key + " 所接网络",
                "unit": "网络名",
                "expected": net,
                "source": "explicit",
                "endpoint": {"ref": ref, "pin": pin},
                "spans": [],
            },
        )
        row["spans"].append(span)
        if net != row["expected"]:
            problem(key, span, f"{prefix}{key} 已要求接 {row['expected']}，请确认唯一网络。")
            continue
        if key in _PENDING:
            problem(key, span, f"{prefix}{key} 的实物脚位或裸露焊盘缺证，请先查验封装资料。")
            continue
        nets = {order: _endpoints(ring, order).get(key) for order in possible}
        allowed = {order for order, actual in nets.items() if actual == net}
        if not allowed:
            seen = " 或 ".join(sorted({v for v in nets.values() if v})) or "无已核对端点"
            problem(
                key,
                span,
                f"{prefix}要求 {key} 接 {net}，当前灯组和指示顺序可提供的连接为 {seen}。请核对支路或位号。",
            )
            continue
        possible = allowed
