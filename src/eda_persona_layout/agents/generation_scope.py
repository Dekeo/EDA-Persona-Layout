"""New-board admission. User evidence, library constraints and vetoes stay separate."""

import re
from itertools import pairwise

from ..core.revision_meta import digest
from .generation_branches import collect_branches
from .generation_passives import PARAMETER_REFS, collect_nominals
from .generation_quantities import (
    BATTERY,
    MAIN,
    STATUS,
    RequirementError,
    compact_map,
    light_choice,
    read_quantities,
    require_supported,
)
from .generation_wiring import collect_wiring


def is_light_brief(text):
    """Include partial descriptions that can select the 555 demonstration.

    The full five-attribute prompt is necessary for the constrained-model
    library, but never required to catch a bad pack or component declaration.
    """
    normalized, _ = compact_map(text)
    return bool(
        re.search(r"呼吸(?:灯|主灯|led)|breath|渐亮渐暗|灯环|(?<![0-9])555(?![0-9])", normalized)
        or (
            "充电" in normalized
            and re.search(
                r"锂电|电池|电芯|主灯|灯板|灯珠|指示灯|状态灯|led|[rc]\d+|\d+[sp]\b", normalized
            )
        )
    )


def _permission(text):
    # Absence of a veto never grants access to an existing project.
    from ..boardfit.port_brief import write_permission

    return write_permission(text, preliminary=True, operation="new")


def require_generation_request(brief):
    if is_light_brief(brief.wish_text):
        record = inspect_request(brief.wish_text)
        require_supported(record)
        return record
    permission = _permission(brief.wish_text)
    if not permission["allowed"]:
        raise RequirementError(permission["reason"], code="WRITE_RESTRICTED")
    return None


# The two accepted arrangements start at the positive supply. Reversed
# descriptions, extra branches or a third part require a separate review.
_LIMITER = r"(?:r4?|(?:限流)?电阻)"
_LIGHT = r"(?:led|d2|指示灯)"
_ORDER = re.compile(
    r"(?:^|(?<=[,。;!]))(?:请|要求)?充电(?:状态)?指示灯?(?:支路)?(?:串联)?(?:顺序)?"
    r"(?:从(?:电源端|vbus)(?:到(?:chrg|充电状态脚))?)?(?:采用|用|设定为|为|是|:|=)?"
    rf"(?:(?P<limiter>先{_LIMITER}后{_LIGHT}|{_LIMITER}(?:→|->|_){_LIGHT})"
    rf"|先{_LIGHT}后{_LIMITER}|{_LIGHT}(?:→|->|_){_LIMITER})(?=$|[,。;!])"
)
_UNSUPPORTED = re.compile(
    r"(?:不要|无需|不能|禁止|不带保护|无保护|未保护|无充电|去掉|取消|不需要|不装|不用|不含|不许|不使用|"
    r"旧板|原板|旧壳|原壳|外壳|机壳|保留|现有|保持|复用|原工程|已有|壳体|板厚|板框|板宽|板长|板边|安装孔|"
    r"灯位|灯窗|旧窗|对位|长宽|宽度|长度|pcb[长宽厚]|拼接|(?:板|pcb)?[顶底]层|[正背]面(?:布置|安装|布局|[0-9一二两三四五六七八九])|"
    r"第[0-9一二两三四五六七八九十]+[个颗枚只盏](?:灯)?(?:只|兼|也|用来|负责)|普通555|"
    r"限高|接口位置|位置固定|开孔|尺寸|坐标|只报告|只读|只分析|仅分析|仅报告|只要报告|待批|"
    r"蓝牙|遥控|调光|无线|蜂鸣|声音|温度|传感器|屏幕|显示屏|太阳能|光敏|升压|降压|稳压|"
    r"断电记忆|调节|流水|交替|分组|双路驱动|恒流驱动|数据[线传]|[二两三四五六七八九十多\d]档|"
    r"电流|周期|频率|定时电[阻容]|设定电阻|编程电阻|发射极电阻|亮度|可调|"
    r"指示(?:灯|支路)?(?:接|连接|位于|次序|顺序|先|从|串联|并联|支路|改|应)|"
    r"限流电阻|led_r|r_led|r4|vbus|chrg|"
    r"rgb|[蓝白绿紫黄橙青粉](?:[色灯光]|led)|[暖冷]白|彩灯|多色|三色|双色|"
    r"bluetooth|wi[-_]?fi|(?:usb|type)[-_]?c?[-_]?pd|pd快充|快充|mcu|ws28|ne555|lm555|"
    r"[一二两三四五六七八九十百千万](?:秒|毫米|厘米|欧姆|伏|安)|"
    r"(?:无|没|不)用?保护|磷酸铁|镍氢|干电池|"
    r"[0-9](?:mm|毫米|mil|[x×*]|厘米|秒|hz|v|伏|ma|a|安|毫安|mah|毫安时|"
    r"k|ω|ohms?|[pnum]?[fh](?![a-z0-9])|千?欧|微法|法拉))"
)
# Reject other named ICs before asking the model to choose from a closed kit.
# A specified substitute is never an implicit request for its nearest match.
_PART_NUMBER = re.compile(r"(?<![a-z])[a-z]{2,}[-_]?\d{2,}[a-z0-9]*")
_KNOWN_PARTS = {"tp4056", "tlc555", "bcv47"}
# A literal veto on the source file is compatible with a new, independent
# output. Only a complete protection clause can have this scope. Never erase a
# negative verb from a combined mechanical or electrical requirement.
_ORIGINAL = r"(?:原始?(?:板|件|工程|文件|图纸|设计|项目)|源(?:文件|工程|项目|图纸))"
_KEEP = (
    r"(?:(?:请|应|继续|仍|依旧|必须|需){0,3}(?:保持(?:不变|原样|只读)|只读|仅供(?:读取|查看))|"
    r"(?:禁止|不能|不准|不许|不得|不要|勿|不可|不允许|不)(?:直接|对其)?"
    r"(?:动|动到|改|改动|修改|更改|覆写|覆盖|写入|保存|重写))"
)
_PROTECT = re.compile(
    rf"(?:请|务必|只|仅)?(?:{_ORIGINAL}{_KEEP}|{_KEEP}{_ORIGINAL}|"
    rf"{_ORIGINAL}的?(?:写入?|修改|编辑)权限?(?:已经?|仍)?(?:关闭|禁用|未开放|未开通)|"
    rf"只读(?:要求|限制)?(?:仅|只)?(?:限于|针对){_ORIGINAL})"
)
_SEPARATE_OUTPUT = re.compile(
    r"(?:新建?|全新|独立)(?:的)?(?:[一1][个份块])?(?:工程副本|电路板|pcb|副本|工程|板|项目)"
    r"|(?:生成|创建|另存为?|写入)(?:(?:本次|这次|此次)的?)?(?:[一1][个份])?(?:工程|项目)?(?:副本|拷贝)"
)


_LED_REF = re.compile(r"(?<![a-z0-9])d[0-9]+(?![a-z0-9])")
_LIST_SEPARATOR = re.compile(r"(?:和|与|及|以及|加|\+|&|/)")
_RANGE_SEPARATOR = re.compile(r"(?:至|到|~|—|–|-)")
_ROLE = re.compile(
    r"(?P<main_count>呼吸(?:主灯|灯|led)?|主(?:灯|led|发光二极管)|渐亮渐暗|渐变)"
    r"|(?P<indicator_count>(?:充电)?(?:状态)?指示(?:灯|led|充电)?|充电(?:状态)?灯|状态灯)"
)
_CROSS_ROLE = re.compile(
    r"(?:指示灯|状态灯|充电灯).{0,5}(?:也要|兼作|同时|也做|都要|负责|用来)呼吸"
    r"|(?:主灯|呼吸灯).{0,5}(?:兼作|同时|负责|也要)(?:充电)?指示"
    r"|(?:报警|工作|电源|供电|故障|满电|低电量)(?:状态)?指示(?:灯|led)"
)
_EXCLUDE_STATUS = re.compile(r"(?:主灯|呼吸灯).*?(不含)(?:充电)?(?:状态)?指示灯?")
_NEGATIVE_ROLE = re.compile(
    r"不(?:应当|应|能|要|可)?(?:算(?:作|入|在)?|计入|当作?|用作|用于|作为?|是|属于)|非"
)
_EXCLUDE_FROM_MAIN = re.compile(
    rf"(?:充电)?(?:状态)?指示灯?({_NEGATIVE_ROLE.pattern})(?:呼吸主?|主)灯"
)
_SHARED = re.compile(
    r"(?<!不)(?:兼任|兼作|兼做|同时(?:担当|担任|作为|负责)|共用(?:同|一)|同一(?:颗|个|只|盏|枚))"
    r"|既.{1,10}又|(?:并且?|而且|且|还|又)(?:要|参与|承担|负责|作为?|用作)?(?:呼吸|(?:充电)?指示)"
    r"|(?:主灯|呼吸灯)(?:里(?:面)?|中|之中)?(?:含有?|包含|包括)"
)
_USB = r"(?:(?:usb|type)[_-]?c?|usb)(?:接口|口)?"
_EXCLUSIVE = r"(?:仅|只)(?:能|允许)?(?:通过|使用|采用|接|靠|用|来自|由)?"
_POWER_CONFLICT = re.compile(
    rf"{_EXCLUSIVE}{_USB}(?:来|做|直接)?供电|(?:电源|供电)(?:要求)?{_EXCLUSIVE}{_USB}"
    r"|裸(?:锂电(?:芯|池)?|电芯|电池)|(?:未|不)(?:带|配备|含|加|装)(?:外部)?保护(?:板|电路)?"
    r"|unprotected|withoutprotection"
)
_ONLY_LAMP = re.compile(
    r"(?P<board>(?:整|全)(?:个|块|张)?(?:板|pcb|工程)(?:上)?)?"
    r"(?:仅|只)(?:需(?:要)?|要|有|留|装|用|放|允许)(?:保留|设置|放置|安装|使用|有)?"
)


def _exclusive_lamp_scope(record):
    """A limit before the noun may cover the whole board, not just D2."""
    main = record["items"][MAIN]
    for span in record["items"][STATUS]["spans"]:
        before, _ = compact_map(record["text"][span["start"] : span["quantity_start"]])
        limit = _ONLY_LAMP.fullmatch(before)
        if not limit or (not limit["board"] and main["source"] == "explicit"):
            continue
        record["problems"].append(
            {
                "key": STATUS,
                "code": "REQUIREMENT_UNRESOLVED",
                "spans": [span],
                "message": f"「{span['text']}」是否还保留独立的呼吸主灯？请明确主灯数量，充电指示灯 D2 另计。",
            }
        )


def _role_clauses(normalized):
    # Retain enumeration marks between adjacent members of the same list.
    # Each replacement has length one, so the original offsets still apply.
    clauses = re.compile(r"[^,。;!?、]+")
    chars = list(normalized)
    assigned = False
    for first, second in pairwise(clauses.finditer(normalized)):
        if first.end() + 1 == second.start() and chars[first.end()] in ",、":
            # "主灯用 D1、D3 至 D9，D2 只作充电指示" has two assignments.
            assigned = assigned or bool(_ROLE.search(first[0]))
            if (
                re.search(r"(?<![a-z0-9])d\d+$", first[0])
                and _LED_REF.match(second[0])
                and not (assigned and _ROLE.search(second[0]))
            ) or (re.search(rf"(?:{_ROLE.pattern})$", first[0]) and _ROLE.match(second[0])):
                chars[first.end()] = "和"
                continue
        assigned = False
    return clauses.finditer("".join(chars))


def _listed_refs(text, refs):
    labels = [refs[0][0].upper()]
    for first, second in pairwise(refs):
        gap = text[first.end() : second.start()]
        if _RANGE_SEPARATOR.fullmatch(gap):
            # The kit ends at D9. Never allocate an unbounded range from an
            # input reference. Out-of-kit endpoints are rejected by role.
            if len(first[0]) == len(second[0]) == 2:
                a, b = int(first[0][1]), int(second[0][1])
                step = 1 if a < b else -1
                labels.extend(f"D{n}" for n in range(a + step, b, step))
        elif not _LIST_SEPARATOR.fullmatch(gap):
            return None
        labels.append(second[0].upper())
    return labels


def _assignments(text, roles, problem, span):
    """Match device lists as units before resolving individual local pairs."""
    refs = list(_LED_REF.finditer(text))
    if not roles or not refs:
        return
    labels = _listed_refs(text, refs) if len(refs) > 1 else None
    if labels and (roles[-1].end() <= refs[0].start() or refs[-1].end() <= roles[0].start()):
        first, last = (
            (roles[-1], refs[0]) if roles[-1].end() <= refs[0].start() else (refs[-1], roles[0])
        )
        gap = text[first.end() : last.start()]
        if len(roles) == 1:
            for label in labels:
                yield label, roles[0].lastgroup, gap, first.end()
        elif re.search(r"分别|依次|按顺序|一一对应", text) and len(labels) == len(roles):
            for label, role in zip(labels, roles, strict=True):
                yield label, role.lastgroup, gap, first.end()
        else:
            problem(MAIN, span, f"「{span['text']}」请逐一说明哪些位号用于呼吸，哪个指示充电。")
        return
    for ref in refs:
        possible = []
        for role in roles:
            first, last = (role, ref) if role.end() <= ref.start() else (ref, role)
            gap = text[first.end() : last.start()]
            if len(gap) > 10 or re.search(r"[、,。;和与及+]|另|(?:电阻|引脚|电池|芯片)", gap):
                continue
            possible.append((len(gap), role.lastgroup, gap, first.end()))
        if possible:
            _, key, gap, start = min(possible)
            yield ref[0].upper(), key, gap, start


def _roles(record, normalized, offsets, covered, problem):
    """Bind a named lamp to its stated role. A designator alone is not a count."""
    main = record["items"][MAIN]
    allowed = {"D1"} | ({f"D{i}" for i in range(3, 10)} if main["expected"] == 8 else set())
    known = {MAIN: allowed, STATUS: {"D2"}}
    for clause in _role_clauses(normalized):
        text = clause[0]
        if _POWER_CONFLICT.search(text):
            span = _span(record["text"], offsets, clause)
            problem(
                BATTERY,
                span,
                f"「{span['text']}」与当前供电方式冲突。样板需要带外部保护的 1S 电池，"
                "USB-C 只给充电支路供电。请核实电源和保护方式。",
            )
        if not re.search(r"d\d|指示|状态灯|充电灯", text):
            continue
        span = _span(record["text"], offsets, clause)
        roles = list(_ROLE.finditer(text))
        names = {role.lastgroup for role in roles}
        if _CROSS_ROLE.search(text) or (
            _SHARED.search(text)
            and STATUS in names
            and (MAIN in names or "其中" in text)
            and not _EXCLUDE_STATUS.search(text)
        ):
            problem(
                STATUS,
                span,
                f"「{span['text']}」指示灯用途超出可核对的独立充电状态支路，请明确用途。",
            )
        # "Quantity excluding the indicator" is an attribution of the count,
        # unlike an instruction to omit the indicator from the board.
        if (exclude := _EXCLUDE_STATUS.search(text)) and (
            main["source"] == "explicit"
            or re.search(r"数量|[0-9一二两三四五六七八九十]+[颗个只枚盏]", text)
        ):
            covered.append(tuple(clause.start() + i for i in exclude.span(1)))
        if exclude := _EXCLUDE_FROM_MAIN.search(text):
            covered.append(tuple(clause.start() + i for i in exclude.span(1)))
        for label, key, gap, start in _assignments(text, roles, problem, span):
            negated = _NEGATIVE_ROLE.search(gap)
            negative = bool(negated)
            if negated and label in allowed | {"D2"}:
                covered.append(tuple(clause.start() + start + i for i in negated.span()))
            item = record["items"][key]
            evidence = item.setdefault("role_spans", [])
            if not evidence or evidence[-1] != span:
                evidence.append(span)
            refs = item.setdefault("excluded_refs" if negative else "required_refs", [])
            if label not in refs:
                refs.append(label)
            if (label in known[key]) == negative:
                problem(
                    key,
                    span,
                    f"「{span['text']}」的 {label} 与本库{item['label']}分工冲突。"
                    "D2 仅指示充电，呼吸主灯从 D1 开始，八灯环另含 D3 至 D9。请核实位号与用途。",
                )


def requested_light(text):
    return light_choice(read_quantities(text))


def _span(original, offsets, match):
    start, end = offsets[match.start()], offsets[match.end() - 1] + 1
    return {"text": original[start:end], "start": start, "end": end}


def _known_part(match, history, offsets):
    name, sign, _ = match[0].partition("x")
    if not sign:
        return match[0] in _KNOWN_PARTS or re.fullmatch(r"leds?\d+", match[0])
    # A model suffix like X1A is not the BOM count "x 1".
    return name in _KNOWN_PARTS and any(
        row["key"].lower() == name
        and row["unit"] == "x"
        and row["quantity_start"] == offsets[match.start() + len(name)]
        and row["quantity_end"] >= offsets[match.end() - 1] + 1
        for row in history
    )


def _library_constraints(record, options):
    original = record["text"]
    text, offsets = compact_map(original)
    required, covered = {}, []
    issues = record["problems"]

    def problem(key, span, reason):
        issues.append(
            {"key": key, "code": "REQUIREMENT_UNSUPPORTED", "spans": [span], "message": reason}
        )

    for match in _ORDER.finditer(text):
        span = _span(original, offsets, match)
        covered.append(match.span())
        key, value = "indicator_series", "R_LED" if match["limiter"] else "LED_R"
        if required.setdefault(key, value) != value:
            problem(key, span, f"「{span['text']}」与先前的充电指示顺序冲突，请明确唯一要求。")
        item = record["items"].setdefault(
            key,
            {
                "label": "充电指示顺序",
                "expected": value,
                "source": "explicit",
                "spans": [],
                "unit": "从 VBUS 到 CHRG",
            },
        )
        item["spans"].append(span)
    collect_wiring(record, offsets, covered, required, problem)
    collect_branches(record, text, offsets, covered, problem)
    collect_nominals(record, options, offsets, covered, required, problem)
    record["requested"] = required
    _exclusive_lamp_scope(record)
    _roles(record, text, offsets, covered, problem)

    permission = record["permission"]
    independent = permission["allowed"] and _SEPARATE_OUTPUT.search(text)
    retained = {(s["start"], s["end"]) for s in permission["context"] if s["scope"] == "retained"}
    for clause in re.finditer(r"[^,。;!?、]+", text):
        if (offsets[clause.start()], offsets[clause.end() - 1] + 1) in retained:
            continue
        if independent and _PROTECT.fullmatch(clause[0]):
            continue
        unknown = []
        for pattern in (_UNSUPPORTED, _PART_NUMBER):
            for match in pattern.finditer(text, *clause.span()):
                if any(a <= match.start() and match.end() <= b for a, b in covered):
                    continue
                # "8 x LED" is a parsed component count; "8 x 10 mm" is a
                # separate board constraint and cannot be inferred from it.
                if match[0][-1] in "×x*" and any(
                    row["unit"] == match[0][-1]
                    and (
                        row["quantity_end"] == offsets[match.end() - 1] + 1
                        or row["quantity_start"] == offsets[match.end() - 1]
                    )
                    for row in record["history"]
                ):
                    continue
                if pattern == _PART_NUMBER and _known_part(match, record["history"], offsets):
                    continue
                # A superseded, explicitly negated count can be replaced.
                if match[0] in {"不用", "不要"} and any(
                    r["superseded"] and r["quantity_start"] == offsets[match.end() - 1] + 1
                    for r in record["history"]
                ):
                    continue
                unknown.append(_span(original, offsets, match))
        if unknown:
            span = _span(original, offsets, clause)
            span["uncovered"] = unknown
            reason = f"「{span['text']}」含当前功能库尚不能核对的器件、数值或外壳要求，请单独确认。"
            problem("unsupported", span, reason)


def inspect_request(text, *, options=None, single_only=False):
    """Derive the explicit contract and preserve conflicts for read-only display."""
    if options is None:
        from .functional_plan import choice_schema

        options = {k: f["enum"] for k, f in choice_schema()["properties"].items()}
    record = read_quantities(text)
    record["text"] = text
    record["permission"] = permission = _permission(text)
    record["limits"] = {
        "main_count": [1] if single_only else [1, 8],
        "indicator_count": [1],
        "battery": ["1S"],
        "protection": "外部受保护电池，实物待核",
        **{key: options[key] for key in PARAMETER_REFS},
        "indicator_series": options["indicator_series"],
    }
    if not permission["allowed"]:
        record["problems"].insert(
            0,
            {
                "key": "permission",
                "code": "WRITE_RESTRICTED",
                "spans": permission["events"],
                "message": permission["reason"],
            },
        )
    _library_constraints(record, options)
    if single_only and not record["problems"]:
        try:
            require_supported(record, single_only=True)
        except RequirementError as exc:
            record = exc.record
    record["revision"] = digest(record)
    return record


def module_requirements(brief, options):
    """Keep the existing selection protocol for parameters and ordered branches."""
    record = inspect_request(brief.wish_text, options=options)
    require_supported(record)
    return record["requested"]


def require_kit_choice(text, *, light, cell):
    record = read_quantities(text)
    expected = light_choice(record)
    for key, ok, actual in (
        (MAIN, light == expected, {"single_red": "1 颗", "ring8_red": "8 颗"}.get(light, "缺失")),
        (BATTERY, cell == "protected_1S", cell),
    ):
        if ok:
            continue
        item = record["items"][key]
        source = "、".join("「" + s["text"] + "」" for s in item["spans"]) or "默认要求"
        label = "呼吸主灯灯组" if key == MAIN else "电池配置"
        raise RequirementError(
            f"{label}{source}要求 {item['expected']}，本次选择为 {actual}。"
            "未生成工程，请核对该项后重新选择方案。",
            code="PROPOSAL_MISMATCH",
            record=record,
        )
