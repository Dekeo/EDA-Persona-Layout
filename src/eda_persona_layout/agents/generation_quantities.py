"""Quantity evidence for the 555 kits, independent of any proposed circuit.

Positions always refer to the original Python string (zero-based, end exclusive).
Normalize only for lexical matching. A correction supersedes observations of the
same subject and leaves the original observations available to the reviewer.
"""

import re
import unicodedata
from dataclasses import dataclass, replace
from itertools import pairwise

from ..core.revision_meta import sha256

MAIN = "main_count"
STATUS = "indicator_count"
BATTERY = "battery"
TOTAL = "led_total"
_DEVICES = {
    "TLC555": "TLC555",
    "TP4056": "TP4056",
    "BCV47": "BCV47",
    "usb_port": "USB-C 充电口",
    "cell_port": "电池接口",
    "power_switch": "电源开关",
}
_NAMES = {
    MAIN: "呼吸主灯",
    STATUS: "充电指示灯",
    BATTERY: "电池配置",
    TOTAL: "LED 总数",
    **{key: name + " 数量" for key, name in _DEVICES.items()},
}
_DEFAULTS = {MAIN: 1, STATUS: 1, BATTERY: "1S"}
_UNITS = {
    MAIN: "颗",
    STATUS: "颗",
    BATTERY: "串并联",
    TOTAL: "颗",
    **{key: "颗" if key.isupper() else "个" for key in _DEVICES},
}
_FORMAL = str.maketrans("壹贰貳叁參肆伍陆陸柒捌玖拾佰仟", "一二二三三四五六六七八九十百千")
_CHINESE = "零〇一二两兩三四五六七八九十百千万"
_NUM = rf"(?:[0-9]+(?:\.[0-9]+)?|[{_CHINESE}]+|[单双多几数])"
# A bare 并 is a unit at the end of a pack or before its next term.
# In 主灯数量8并且... and D2并非... it is a conjunction.
PARALLEL_UNIT = rf"并(?=$|联|接|组|锂|电(?:芯|池)|供电|{_NUM}串)"
_CLASSIFIER = (
    rf"(?:[颗顆粒枚个個盏只片块塊节節串组路支盞对排列]|{PARALLEL_UNIT}|(?:pcs?|pieces?)(?=led|[^a-z]|$)"
    r"|[×*x-](?=(?:red|红色?)?(?:led|灯|主灯|呼吸灯|电池|电芯|锂电)))"
)
_QUANTITY = re.compile(
    rf"(?:(?<![a-z0-9.])|(?<=led)|(?<=leds)|(?<=ledx))(?P<value>{_NUM})(?P<unit>{_CLASSIFIER})?"
)
# S and P belong to the same cell arrangement. One P alone does not specify S.
_PACK = re.compile(
    rf"(?<![0-9.])(?P<a>{_NUM})(?P<x>[sp串]|{PARALLEL_UNIT})(?:(?P<b>{_NUM})(?P<y>[ps并串]))?"
)
_CHEMISTRY = r"li[-‐‑]?(?:po|ion)|lithium(?:battery)?"
_CELL_COUNT = re.compile(rf"(?<![0-9.])(?P<count>{_NUM})[-‐‑]?cells?")
_DEVICE = re.compile(
    rf"(?<![a-z0-9])(?:(?P<chip>(?:tlc)?555|tp4056|bcv47)(?=(?![a-z0-9])|x{_NUM})|"
    r"(?P<usb_port>(?:(?:usb(?:-?type)?|type)-?c)(?:充电)?(?:接口|连接器|母座|端口|口)?|充电口)|"
    r"(?P<cell_port>(?:锂)?电池(?:接口|连接器|插座))|(?P<power_switch>(?:电源)?开关))"
)
_DEVICE_COUNT = rf"(?P<n>{_NUM})(?P<u>[只个片枚颗粒座]|pcs?)"
_BEFORE_DEVICE = re.compile(rf"(?<![a-z0-9.]){_DEVICE_COUNT}的?$")
_MULTIPLIER = re.compile(rf"(?P<u>[x×*])(?P<n>{_NUM})(?:[只个片枚颗粒座]|pcs?)?")
_PER_BOARD = re.compile(r"每(?:一?[块片张个])?(?:电路板|板子?|pcb)(?:上)?")
_LINK = (
    rf"的?(?:{_PER_BOARD.pattern})?(?:数量|共|共计)?(?:必须|需要|须|需|请)?"
    r"(?:使用|采用|装配|安装|用|为|取|要|装|有|=|:)?"
)
_AFTER_DEVICE = re.compile(rf"(?:芯片|定时器)?{_LINK}{_DEVICE_COUNT}")
_LAMP = r"(?:发光二极管|leds?(?:灯珠?|光源)?|灯(?:珠|泡|环)?|光源)"
_COLOR = r"(?:红色?|红光)?"
_OBJECT = re.compile(
    rf"(?P<indicator_count>(?:充电|电源|工作|供电)?(?:状态)?指示(?!区)(?:用)?{_COLOR}(?:{_LAMP})?"
    rf"|(?:充电(?:状态)?|状态){_COLOR}{_LAMP}|(?:指示|显示)充电(?:状态)?)"
    rf"|(?P<main_count>(?:呼吸(?:效果)?(?:用|的)?主?|主(?:呼吸|发光)?|发光){_COLOR}{_LAMP}"
    r"|(?:负责|用于|进行|用来|实现)呼吸(?:效果)?)"
    rf"|(?P<battery>(?:锂(?:离子|聚合物)?|锂离子动力)?电(?:池组?|芯)|锂电(?:单元)?|单体(?:电池)?|锂离子单元|电源|供电|{_CHEMISTRY})"
    rf"|(?P<generic>{_COLOR}{_LAMP}(?![位窗孔座]))"
)
_FIELD_NOUN = rf"(?:{_DEVICE.pattern}|{_OBJECT.pattern})"
_FIELD_COUNT = rf"{_NUM}(?:{_CLASSIFIER}|座)"
_FIELDS = (
    re.compile(_FIELD_COUNT + _FIELD_NOUN),
    re.compile(_FIELD_NOUN + _LINK + _FIELD_COUNT),
)
_RELATION = re.compile(r"串联|串连|串接|串起来|串在一起|并联|并连|并接|并起来|并在一起")
_NON_CELL = re.compile(r"(?<![a-z])[rcduqj]\d+|电阻|电容|电感|二极管|指示|灯|led")
_SERIES_PART = re.compile(r"(?:独立的?)?(?:[0-9.]+(?:ω|欧姆?))?(?:均流|限流)?电阻")
_CHANGE = re.compile(
    r"更正|纠正|修正|修订为|改为|改用|改成|改作|改回|改(?:主灯|充电指示灯|电池)(?:数量)?为|"
    r"调整[为到]|换为|换成|最终(?:确定|以|用|要|为|采用|决定)"
)
_IMPRECISE = re.compile(
    r"(?:(?:至少|至多|最多|不(?:得|能|应|可)?(?:少于|低于|超过|多于|高于)|"
    r"不止|并非|不是|大约|约为?|大概|约莫|大于|小于|多于|少于|超过|不到|不满)"
    r"(?:使用|采用|用|放|装|是|要|需|为)*|[<>≥≤~±/\-])$"
)
_UNRESOLVED = re.compile(r"待定|未定|未知|不确定|待确认|待核|若干|多少|待选|需要确认|\?+")
_ROLE_COUNT = re.compile(r"数量|数目|颗数|(?<![这那])个数|节数|灯数|串数|并数")
_ONE_LAMP_REF = re.compile(
    r"(?<![a-z0-9])d(?P<index>[1-9][0-9]*)(?:的|数量|共|取|需要|要|指定|为|是|用|=|:|×)*$"
)
_ADD = re.compile(r"[+]|另(?:外|有|加|配)|外加|加上|后加|再加|再接|还(?:需|有|得)|额外|加$")
_JOIN = re.compile(rf"(?:[、与和及]|{_ADD.pattern}|搭配|各配)")
_AGGREGATE = re.compile(r"总计|合计|全部|总共|一共|加起来|灯中|共计|共$")
_EXCLUDING = re.compile(r"不(?:含|算|包括|计入|计)(?:充电)?(?:状态)?指示灯?")
_BETWEEN = re.compile(
    rf"{_NUM}{_CLASSIFIER}?(?:和|与){_NUM}{_CLASSIFIER}?.*(?:之间|决定|未定|待定)"
)
_CLAUSE = re.compile(r"[^\n\r,，。；;！？!?、]+")
_ROLE_AFTER = re.compile(r"(?:均|全(?:部)?|都|专)(?:为|是|作(?:为)?|用作)")
# Quantities next to these nouns are not interchangeable with a lamp or a cell.
_OTHER = re.compile(
    r"孔|窗口|按键|板子?|控制器|芯片|定时器|电阻|电容|电感|螺丝|螺柱|开关|接口|连接器|插座|电池座|"
    r"测试点|通道|焊盘|位置|方案|模块|mm|毫米|hz|ma|mah|秒|欧|伏|毫安|uf|nf|pf|ω"
)


def compact_map(text):
    """Keep an index through width, case, whitespace and micro-sign conversion."""
    chars, index = [], []
    for i, char in enumerate(text):
        for c in unicodedata.normalize("NFKC", char).casefold():
            if not c.isspace():
                chars.append("u" if c == "μ" else c)
                index.append(i)
    return "".join(chars), index


class RequirementError(ValueError):
    """A business constraint, not a model transport failure."""

    def __init__(self, message, *, code="REQUIREMENT_CONFLICT", record=None):
        self.code = code
        self.record = record
        super().__init__(message)


def _number(raw):
    if raw in ("单", "一"):
        return 1
    if raw in ("双", "两", "兩"):
        return 2
    if raw.isascii() and raw.isdigit():
        return int(raw) if len(raw) < 8 else None
    # Only exact single digits can be selected by the present library. Retain
    # a readable value for common larger numbers without truncating a phrase.
    if raw in "零〇":
        return 0
    digits = "一二三四五六七八九"
    if raw in digits and len(raw) == 1:
        return digits.index(raw) + 1
    if re.fullmatch(r"[一二三四五六七八九]?十[一二三四五六七八九]?", raw):
        tens, ones = raw.split("十")
        return 10 * (_number(tens) if tens else 1) + (_number(ones) if ones else 0)
    return None


@dataclass(frozen=True)
class _Mention:
    subject: str
    value: int | None
    unit: str
    start: int
    end: int
    relation: str = ""
    parallel: int | None = None
    ambiguous: bool = False


def _bind(fragment, number, objects, last):
    """Attach one quantity by its unit, noun, and intervening grammatical links."""
    prefix, suffix = fragment[: number.start()], fragment[number.end() :]
    unit, value = number["unit"] or "", number["value"]
    unit = unit.translate(str.maketrans("塊節顆個", "块节颗个"))
    if prefix.endswith("第"):
        return None
    if (
        value in {"单", "双", "多", "数", "几"}
        and not unit
        and (
            re.match(r"独|体|元|量|少|据|码|字|时|位|路驱动", suffix)
            or prefix.endswith(("数", "系", "参", "个", "颗", "节", "灯"))
        )
    ):
        return None
    if not unit and (
        value in {"555", "18650", "21700", "2835", "0805", "0603"}
        or (value == "一" and re.match("共|起|定|律|致|样|并|款|种|处|台|下|共计", suffix))
    ):
        return None
    if (
        not unit
        and re.match(r"(?:[a-zΩω]|毫|秒|伏|安|厘米)", suffix)
        and not re.match(r"led", suffix)
    ):
        return None
    if not unit and re.search(r"(?<![a-z])(?:d|j|r|u|c|q|h|cc|tp|tlc)$", prefix):
        return None
    if (
        unit
        and (_OTHER.match(suffix) or _SERIES_PART.match(suffix))
        and not suffix.startswith("灯")
    ):
        return None
    if unit in ("节", "块") and re.match(r"(?:新的?|[0-9]+)?(?:pcb|板|电路板|灯板)", suffix):
        return None
    if (
        unit == "块"
        and _number(value) == 1
        and re.search(r"(?:做|设计|制作|开发|需要|想要|生成|定制|画|来|要)$", prefix)
        and re.match(r"(?:由|可充电的)?锂(?:离子)?电池?供电的.{0,24}(?:板|pcb)", suffix)
    ):
        # A relative clause modifies the board. The classifier preceding
        # that clause is not a user declaration of single-cell chemistry.
        return None
    power = unit in ("节", "块", "串", "并")
    if power and unit in ("串", "并") and suffix.startswith("联") and not objects:
        return BATTERY if last == BATTERY else None
    ranked = []
    for noun in objects:
        if noun.start() < number.end() and noun.end() > number.start():
            continue
        left = noun.end() <= number.start()
        gap = (
            fragment[noun.end() : number.start()] if left else fragment[number.end() : noun.start()]
        )
        # A parenthetical label or an exclusion is not the measured object.
        if any(m.start() <= noun.start() < m.end() for m in _EXCLUDING.finditer(fragment)):
            continue
        gap = _PER_BOARD.sub("", _EXCLUDING.sub("", gap))
        if len(gap) > 20 or _JOIN.search(gap) or _OTHER.search(gap.replace("保护板", "")):
            continue
        # An intervening value normally belongs to a different phrase.
        if _QUANTITY.search(gap) and re.search(
            r"(?<![a-z0-9])\d{1,3}(?!\d)|[一二两三四五六七八九十][颗个枚节只]", gap
        ):
            continue
        subject = noun.lastgroup
        if power and subject != BATTERY:
            continue
        if (
            subject == BATTERY
            and noun[0] in ("电源", "供电")
            and (not unit or (not power and suffix and re.match(r"红|灯|主|呼吸|led", suffix)))
        ):
            continue
        if not unit and not left and gap and value not in ("双", "单"):
            continue
        if (
            not unit
            and left
            and gap
            and not re.search(r"数|要|需|为|是|共|用|取|等于|[:=x*×]|装|配|定|设|选|从|到|改", gap)
        ):
            continue
        if unit == "组" and noun[0].endswith("灯环") and _number(value) == 1:
            continue
        if noun[0].endswith("灯环") and unit == "个" and _number(value) == 1 and not left:
            continue
        if subject == "generic":
            subject = MAIN
            if _AGGREGATE.search(gap if left else prefix) and not (
                noun[0].startswith("红") and left
            ):
                subject = TOTAL
            elif (
                left
                and re.match(r"(?:用来|负责|表示|显示|指示|作为|用作)?充电(?:状态|指示)", suffix)
                or not left
                and re.match(
                    rf"{_COLOR}{_LAMP}(?:用来|负责|表示|显示|指示|作为|用作)?充电(?:状态|指示)",
                    suffix,
                )
            ):
                subject = STATUS
        elif subject == STATUS and left and re.search(r"合计|总计|加起来|总共", gap):
            subject = TOTAL
        if (
            subject == MAIN
            and not left
            and re.match(r"(?:红色?)?(?:灯|leds?)(?:中|里|包含|包括)", suffix)
        ):
            subject = TOTAL
        # In "role + verb + quantity + role + quantity" a finite verb binds
        # to the preceding noun, even when no punctuation separates the roles.
        predicate = left and re.search(
            r"(?:数量|需要|明确|要|取|是|为|用|设|装|配|定|共|选|:|=)$", gap
        )
        score = len(gap) + (3 if noun[0] in ("供电", "电源") or noun.lastgroup == "generic" else 0)
        if predicate and noun.lastgroup != "generic":
            score -= min(len(gap) + 1, 5)
        ranked.append((score, subject))
    if ranked:
        return min(ranked, key=lambda x: x[0])[1]
    if unit in ("节", "串", "并"):
        return BATTERY
    if last and (
        _CHANGE.search(prefix)
        or re.fullmatch(
            r"(?:数量|只|共|需要|需|要求|用|要|共计|确定|改|为|是|:|请|给|选|配|但|也|还|另|加|再|后|接|有|必须|想|调整到)*",
            prefix,
        )
    ):
        if unit == "块" and last != BATTERY:
            return None
        if unit or (_ROLE_COUNT.search(prefix) or _CHANGE.search(prefix)):
            return last
    return None


def _uncertain(text, start, end):
    before = text[:start]
    after = text[end:]
    return bool(
        _IMPRECISE.search(before)
        or re.match(
            r"(?:左右|以上|以下|以内|上下|起步|起码|多颗|余颗|半|[~至到—–±/\-]|或|还是|(?:个|颗)?不等)",
            after,
        )
        or re.search(rf"{_NUM}{_CLASSIFIER}?(?:至|到|或|还是|~|—|–|-)$", before)
        or _BETWEEN.search(text)
    )


def _pack_tokens(text, offsets, pattern=_PACK):
    """Whitespace separates ASCII words even if it is optional inside a pack."""
    for match in pattern.finditer(text):
        start, end = match.span()
        if (
            start
            and offsets[start] <= offsets[start - 1] + 1
            and re.search("[a-z]", text[start - 1])
            and not re.search(rf"(?:{_CHEMISTRY})$", text[:start])
        ):
            continue
        if (
            end < len(text)
            and offsets[end] <= offsets[end - 1] + 1
            and re.match("[a-z]", text[end])
            and not re.match(rf"(?:{_CHEMISTRY}|x{_NUM})", text[end:])
        ):
            continue
        yield match


def _devices(text):
    """Bind quantities adjoining a named part before any general lamp/cell rule."""
    for device in _DEVICE.finditer(text):
        name = device.lastgroup
        if name == "chip":
            name = "TLC555" if device[0] == "555" else device[0].upper()
        for count in (
            _BEFORE_DEVICE.search(text, 0, device.start()),
            _AFTER_DEVICE.match(text, device.end()),
            _MULTIPLIER.match(text, device.end()),
        ):
            if not count:
                continue
            start, end = min(count.start("n"), count.start("u")), count.end()
            if start >= device.end() and re.match(
                r"引脚|脚位|触点|焊盘|电阻|电容|测试点|灯|主灯|指示灯|cc", text[end:]
            ):
                continue
            yield _Mention(
                name,
                _number(count["n"]),
                count["u"],
                start,
                end,
                ambiguous=_uncertain(text, start, end),
            )


def _compound(text, start, end):
    """Unresolved group sizes and adjacent multipliers cannot be single counts."""
    before, after = text[:start], text[end:]
    return bool(
        re.search(rf"(?<![a-z0-9.]){_NUM}[+×*]$", before)
        or re.match(rf"(?:[x×*]{_NUM}|{_NUM}组|[+加]{_NUM}(?:{_CLASSIFIER})?(?:$|{_NUM}组))", after)
    )


def _mentions(text, last, offsets):
    # Financial numerals use one code point per digit. Preserve offsets and
    # restrict this equivalence to the quantity lexer, never to the stored text.
    text = text.translate(_FORMAL)
    # Treat consecutive complete fields as separate units. Without this,
    # "一节电池八颗主灯" can give both numbers to the battery and "芯片两颗
    # 主灯八颗" can lose the chip count. Prefer the longest run, then the
    # earliest one. Only the lexical scan splits; the original clause remains.
    choices = []
    for pattern in _FIELDS:
        boundaries = [
            (left.start(), right.start())
            for left, right in pairwise(pattern.finditer(text))
            if left.end() == right.start()
        ]
        if boundaries:
            choices.append(boundaries)
    if not choices:
        return _field_mentions(text, last, offsets)
    fields = max(choices, key=lambda seq: (len(seq), -seq[0][0]))
    result = []
    for i, j in pairwise([0, *(right for _, right in fields), len(text)]):
        for m in _field_mentions(text[i:j], last, offsets[i:j]):
            result.append(replace(m, start=i + m.start, end=i + m.end))
    return result


def _field_mentions(text, last, offsets):
    objects = list(_OBJECT.finditer(text))
    # "灯 x 8" and "电池 x 2" have a multiplier, while "X8" alone may be
    # a component reference. Keep all character offsets into the original.
    for noun in objects:
        if text.startswith("x", noun.end()):
            text = text[: noun.end()] + "×" + text[noun.end() + 1 :]
    power = any(o.lastgroup == BATTERY for o in objects)
    # Do not carry the previous clause's battery across an explicitly named
    # lamp or component. An explicit cell unit or S/P pack remains binding.
    load = bool(_NON_CELL.search(text))
    relation = _RELATION.search(text) if power or (last == BATTERY and not load) else None
    links = ""
    if relation:
        links = "series" if relation[0].startswith("串") else "parallel"
    multiple_links = len({m[0][0] for m in _RELATION.finditer(text)}) > 1
    found = list(_devices(text))
    packs = [(m.start, m.end) for m in found]
    for match in _pack_tokens(text, offsets, _CELL_COUNT):
        count = _number(match["count"])
        ambiguous = _uncertain(text, *match.span()) or _compound(text, *match.span())
        found.append(_Mention(BATTERY, count, "cell", *match.span(), links, ambiguous=ambiguous))
        packs.append(match.span())
    for match in _pack_tokens(text, offsets):
        if match["x"] in "串并" and load and not power:
            packs.append(match.span())
            continue
        if match["x"] in "串并" and not (power or last == BATTERY or match["y"]):
            continue
        series = match["x"] in "s串"
        count = _number(match["a"])
        other = _number(match["b"]) if match["b"] else None
        s, p = (count, other) if series else (other, count)
        bad = bool(match["b"] and (match["y"] in "s串") == series)
        # A series-only 1S still means one cell in the reviewed 1S kit.
        arrangement = "series" if s is not None and p in (None, 1) else "parallel"
        invalid = (
            bad
            or multiple_links
            or _uncertain(text, *match.span())
            or _compound(text, *match.span())
            or (p is None and bool(match["b"]) and series)
        )
        if links == "parallel" and arrangement == "series":
            invalid = True
        if s == 1 and p in (None, 1) and links == "series" and match["x"] == "s":
            invalid = True
        found.append(_Mention(BATTERY, s, match["x"], *match.span(), arrangement, p, invalid))
        packs.append(match.span())

    for match in _QUANTITY.finditer(text):
        if any(start <= match.start() < end for start, end in packs):
            continue
        unit = match["unit"] or ""
        if match["value"] in ("数", "几", "多") and not unit:
            continue
        predecessor = max(
            (m for m in found if m.end <= match.start()), key=lambda m: m.end, default=None
        )
        subject = _bind(text, match, objects, predecessor.subject if predecessor else last)
        if not subject:
            # A designator identifies one position. A quantity stated for a
            # lone reference is not a request to duplicate that reference.
            ref = _ONE_LAMP_REF.search(text[: match.start()]) if unit else None
            if ref and _number(match["value"]) != 1:
                key = STATUS if ref["index"] == "2" else MAIN
                found.append(_Mention(key, None, unit, *match.span(), ambiguous=True))
            continue
        count = _number(match["value"])
        uncertain = (
            _uncertain(text, *match.span())
            or _compound(text, *match.span())
            or unit in {"对", "组", "排", "列"}
            or (subject == BATTERY and multiple_links)
        )
        found.append(
            _Mention(
                subject,
                count,
                unit,
                *match.span(),
                links if subject == BATTERY else "",
                ambiguous=uncertain,
            )
        )

    # A ring denotes the reviewed eight driven branches, distinct from its
    # one indicator. Explicit non-eight counts still participate in conflicts.
    ring = re.search(r"灯环|ledring", text)
    if ring:
        found.append(_Mention(MAIN, 8, "环", *ring.span()))
    if relation and not any(m.subject == BATTERY for m in found):
        found.append(
            _Mention(
                BATTERY,
                None,
                "",
                *relation.span(),
                links,
                ambiguous=multiple_links or bool(_UNRESOLVED.search(text)),
            )
        )
    if power and (extra := re.search(r"备用|备份|翻倍", text)):
        found.append(_Mention(BATTERY, None, "", *extra.span(), ambiguous=True))

    if not found and (
        marker := _ROLE_COUNT.search(text) or _UNRESOLVED.search(text) or _BETWEEN.search(text)
    ):
        target = next((n.lastgroup for n in objects if n.lastgroup != "generic"), None)
        if target or objects:
            found.append(_Mention(target or MAIN, None, "", *marker.span(), ambiguous=True))
    return sorted(found, key=lambda m: m.start)


def _evidence(text):
    """Resolve only explicit replacements. Repetition alone never revokes a constraint."""
    last, correction = None, False
    history = []
    clauses = list(_CLAUSE.finditer(text))
    for i, part in enumerate(clauses):
        line, offsets = compact_map(part[0])
        if not line:
            continue
        next_change = _CHANGE.search(line)
        scope_end = part.start() + offsets[-1] + 1
        subject = last
        if i + 1 < len(clauses) and not _OBJECT.search(line) and _QUANTITY.search(line):
            # “数量为八，均为主灯” supplies the object after the number.
            # Only a linking predicate allows the following clause to bind.
            following, next_offsets = compact_map(clauses[i + 1][0])
            predicate = _ROLE_AFTER.match(following)
            if predicate and (role := _OBJECT.match(following, predicate.end())):
                subject = MAIN if role.lastgroup == "generic" else role.lastgroup
                scope_end = clauses[i + 1].start() + next_offsets[role.end() - 1] + 1
        values = _mentions(line, subject, offsets)
        if not values:
            # Only a stand-alone change marker can modify the next clause.
            # A change to a resistor never supersedes a lamp or battery fact.
            correction = bool(next_change and _CHANGE.fullmatch(line.strip(":")))
            if anchor := _OBJECT.search(line):
                last = MAIN if anchor.lastgroup == "generic" else anchor.lastgroup
            continue
        applied = set()
        for fact in values:
            key = fact.subject
            amend = correction or (next_change and next_change.start() < fact.start)
            if amend and key not in applied:
                for prior in history:
                    if prior["key"] == key:
                        prior["superseded"] = True
                applied.add(key)
            start = part.start() + offsets[0]
            end = scope_end
            q_start = part.start() + offsets[fact.start]
            previous = next(
                (r for r in reversed(history) if r["key"] == key and not r["superseded"]), None
            )
            quantity = fact.value
            if previous and last == key:
                if (
                    key == BATTERY
                    and not fact.unit
                    and fact.value is None
                    and fact.relation
                    and not fact.ambiguous
                    and not previous["ambiguous"]
                    and _RELATION.fullmatch(line[fact.start : fact.end])
                ):
                    quantity = previous["value"]
                if (
                    quantity is not None
                    and previous["ambiguous"]
                    and previous["value"] is None
                    and _ROLE_COUNT.fullmatch(
                        text[previous["quantity_start"] : previous["quantity_end"]]
                    )
                    and not _UNRESOLVED.search(previous["text"])
                ):
                    start = previous["start"]
                    history.remove(previous)
                    previous = None
            added = False
            if previous and fact.unit != "环":
                gap, _ = compact_map(text[previous["quantity_end"] : q_start])
                if _ADD.search(gap) and not _CHANGE.search(gap):
                    # A second object of the same role is a new demand. A free
                    # repetition of a previous count is just corroboration.
                    added = last == key and not re.search(
                        r"另(?:算|计|作)|(?:指示|状态)灯?另|非主灯", gap
                    )
            history.append(
                {
                    "key": key,
                    "value": quantity,
                    "unit": fact.unit,
                    "relation": fact.relation,
                    "parallel": fact.parallel,
                    "ambiguous": fact.ambiguous,
                    "additional": added,
                    "superseded": False,
                    "start": start,
                    "end": end,
                    "text": text[start:end],
                    "quantity_start": q_start,
                    "quantity_end": part.start() + offsets[fact.end - 1] + 1,
                }
            )
            last = key
        correction = False
    return history


def _issue(key, spans, message, *, code="REQUIREMENT_UNSUPPORTED"):
    source = "、".join(dict.fromkeys("「" + row["text"] + "」" for row in spans))
    return {
        "code": code,
        "key": key,
        "message": f"{_NAMES[key]}{source}。{message}",
        "spans": spans,
    }


def _resolve(key, spans):
    default = _DEFAULTS.get(key)
    if not spans:
        return default, None
    values = {row["value"] for row in spans}
    unsupported = {
        MAIN: "当前库只支持单灯或八灯环，充电指示灯另计。请明确主灯数。",
        STATUS: "此方案只带 1 颗充电状态指示灯。请确认指示灯数量。",
        BATTERY: "当前库只支持 1S 单节、带外部保护的锂电池。请核实电芯数量与串并联关系。",
        TOTAL: "请分别写明主灯和充电指示灯的数量。",
    }.get(key, f"当前库只支持 1 {_UNITS[key]}{_DEVICES.get(key, key)}，请核对器件数量。")
    if any(r["ambiguous"] for r in spans) or None in values:
        return None, _issue(
            key, spans, "范围或配置未明确。" + unsupported, code="REQUIREMENT_UNRESOLVED"
        )
    if any(row["additional"] for row in spans):
        return None, _issue(
            key,
            spans,
            "包含追加数量，请明确最终总数与作用。" + unsupported,
            code="REQUIREMENT_UNRESOLVED",
        )
    target = _arrangement(spans) if key == BATTERY else None
    if len(values) > 1 and target is None:
        return None, _issue(
            key,
            spans,
            "存在冲突，请明确哪一项是更正值。" + unsupported,
            code="REQUIREMENT_CONFLICT",
        )
    value = next(iter(values))
    if key == BATTERY:
        if target == (1, 1):
            return "1S", None
        if target is None:
            return None, _issue(
                key,
                spans,
                f"要求 {value} 个电芯，串并联关系不明确。" + unsupported,
                code="REQUIREMENT_UNRESOLVED",
            )
        serial, parallel = target
        pack = f"{serial}S" + (f"{parallel}P" if parallel != 1 else "")
        return pack, _issue(
            key, spans, f"要求 {pack}，共 {serial * parallel} 个电芯。" + unsupported
        )
    if (key == MAIN and value not in (1, 8)) or (key in {STATUS, *_DEVICES} and value != 1):
        return value, _issue(key, spans, f"要求 {value} {_UNITS[key]}。" + unsupported)
    return value, None


def _arrangement(spans):
    """Intersect pack descriptions with independent total-cell statements."""
    possibilities = set()
    totals = set()
    for row in spans:
        n, p = row["value"], row["parallel"]
        if row["ambiguous"] or row["additional"] or not n or p == 0:
            return None
        if p is not None:
            possibilities.add((n, p))
        elif row["relation"] == "parallel":
            if n == 1:
                return None
            possibilities.add((1, n))
        elif row["relation"] == "series":
            if n == 1 and row["unit"] not in ("s", "串"):
                return None
            possibilities.add((n, 1))
        else:
            totals.add(n)
    if not possibilities and totals == {1}:
        return (1, 1)
    if len(possibilities) != 1:
        return None
    s, p = next(iter(possibilities))
    return (s, p) if not totals or totals == {s * p} else None


def read_quantities(text):
    """Return evidence even if permission, a range or the hardware limits block a write."""
    evidence = _evidence(text)
    items, problems = {}, []
    for key in (MAIN, STATUS, BATTERY, TOTAL, *_DEVICES):
        spans = [r for r in evidence if r["key"] == key and not r["superseded"]]
        if not spans and key not in _DEFAULTS:
            continue
        value, problem = _resolve(key, spans)
        items[key] = {
            "label": _NAMES[key],
            "expected": value,
            "source": "explicit" if spans else "default",
            "unit": _UNITS[key],
            "spans": spans,
        }
        if key in _DEVICES:
            items[key]["device_count"] = key
        if problem:
            problems.append(problem)
    if TOTAL in items and not problems:
        total = items[TOTAL]
        if total["expected"] != items[MAIN]["expected"] + items[STATUS]["expected"]:
            problems.append(
                _issue(
                    TOTAL,
                    total["spans"],
                    "总数与呼吸主灯和充电状态灯的数量不一致，请分别确认。",
                    code="REQUIREMENT_CONFLICT",
                )
            )
    cell = items[BATTERY]
    pack = (1, 1) if cell["expected"] == "1S" else _arrangement(cell["spans"])
    if pack:
        s, p = pack
        cell.update(
            cells=s * p,
            series=s,
            parallel=p,
            relation=(
                "single"
                if s == p == 1
                else "series"
                if p == 1
                else "parallel"
                if s == 1
                else "series_parallel"
            ),
        )
    else:
        unique = {s["value"] for s in cell["spans"]}
        known = len(unique) == 1 and not any(
            s["ambiguous"] or s["additional"] for s in cell["spans"]
        )
        cell.update(
            cells=next(iter(unique)) if known else None,
            series=None,
            parallel=None,
            relation="unknown",
        )
    return {
        "version": 1,
        "input_sha256": sha256(text.encode()),
        "items": items,
        "history": evidence,
        "problems": problems,
    }


def require_supported(record, *, single_only=False):
    if record["problems"]:
        problem = record["problems"][0]
        raise RequirementError(
            " / ".join(r["message"] for r in record["problems"]),
            code=problem["code"],
            record=record,
        )
    if single_only and record["items"][MAIN]["expected"] != 1:
        failure = _issue(
            MAIN,
            record["items"][MAIN]["spans"],
            "逐脚选网仅支持 1 颗主灯。需要 8 颗请选八灯环模块再核对。",
        )
        raise RequirementError(
            failure["message"], code=failure["code"], record={**record, "problems": [failure]}
        )


def light_choice(record):
    require_supported(record)
    return "ring8_red" if record["items"][MAIN]["expected"] == 8 else "single_red"
