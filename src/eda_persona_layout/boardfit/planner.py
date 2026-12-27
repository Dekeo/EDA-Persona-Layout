"""Translate a brief into reviewable constraints. All geometry stays local."""

import json
import re
from math import fsum

from pydantic import Field, field_validator

from ..core.revision_meta import StrictModel
from ..llm.provider import LLMMessage
from ..placement.constraints import HeightKeepoutZone
from .panel import PanelPoint, validate_zone


class Intent(StrictModel):
    must_do: list[str] = Field(default_factory=list)
    must_not_change: list[str] = Field(default_factory=list)
    allowed: list[str] = Field(default_factory=list)
    pending: list[str] = Field(default_factory=list)
    classification_checks: list[str] = Field(default_factory=list)
    locks: list[str] = Field(default_factory=list)
    only_move: list[str] = Field(default_factory=list)
    only_route: list[str] = Field(default_factory=list)
    protected_nets: list[str] = Field(default_factory=list)
    preferred_nets: list[str] = Field(default_factory=list)
    trace_locks: dict[str, list[str]] = Field(default_factory=dict)
    prefer_others: bool = False
    protect_others: bool = False
    protect_all: bool = False
    positions: dict[str, PanelPoint] = Field(default_factory=dict)
    translations: dict[str, tuple[float, float]] = Field(default_factory=dict)
    missing_ranges: list[float] = Field(default_factory=list)
    zones: list[HeightKeepoutZone] = Field(default_factory=list)
    board_size_mm: tuple[float, float] | None = None

    @field_validator("zones", mode="before")
    @classmethod
    def check_zones(cls, items):
        if not isinstance(items, list):
            raise TypeError("文字限高区必须是矩形列表")
        return [validate_zone(item) for item in items]


NUMBER = r"([+-]?\d+(?:\.\d+)?)"
XY_PAIR = rf"[（(]\s*{NUMBER}\s*(?:mm|毫米)?\s*[,，]\s*{NUMBER}\s*(?:mm|毫米)?\s*[）)]"
REF = r"([A-Za-z]{1,12}(?:\d+|_[A-Za-z0-9_]+))"
RANGE = rf"\s*[=为:：]?\s*{NUMBER}\s*(?:mm|毫米)?\s*[~–—至到-]\s*{NUMBER}"
NET = r"[A-Za-z0-9_+./-]+"
GROUP = r"(?:八灯环|灯环|整组灯位|面板|安装孔|指示灯|按键|接口)"
ITEM = rf"(?:{REF[1:-1]}|{GROUP})"
# A comma may begin a new command, for example "只允许移动 U1，C3 下移 1 mm".
# A following position verb cannot widen the preceding allowlist.
DENY = r"(?:不允许|不要|禁止|不能|不得|不许|严禁|不可以|不可|不准|勿|(?<![分特识区])别)"
MOVE = r"(?:移动|调整|改动|挪动|挪|移|动|改位置|改变位置|调整位置|改(?!线|变|动))"
EMPHASIS = r"(?:(?:均|都|全部|一律|必须|务必|一定|需要|要|也)\s*){0,3}"
NEXT_COMMAND = rf"(?:(?:的)?(?:中心|位置|坐标)(?!(?:保持)?不变)|(?:可|可以|能|允许){MOVE}|整体|整组|向|往|沿|[上下左右](?:移|挪)|移到|移至|移动到|移动至|改到|放在|放到|置于|设为|固定在|[（(=])"
NEXT_LOCK = (
    rf"(?:(?:原位)?(?:锁定|固定)|保持|保护原位|不动|必须|(?:的)?(?:位置|坐标)(?:保持)?不变|{DENY})"
)
ITEMS = rf"{ITEM}(?:\s*(?:[,，、和与]|以及)\s*{ITEM}(?!\d|\s*{NEXT_COMMAND}))*"


def design_template(text):
    """Recognise explicit choices among the two reviewed 555 circuits."""
    if re.search(r"\d\s*(?:厘米|英寸|(?:cm|mils?|inch(?:es)?)(?![a-z]))", text, re.IGNORECASE):
        raise ValueError("请把坐标和尺寸换算成毫米后再预览，避免单位歧义")
    # A panel movement is not a change in circuit inventory. Resolve electrical
    # quantities before a new-board template can be selected or a model asked.
    from ..agents.generation_quantities import MAIN, read_quantities, require_supported

    electrical = re.search(
        r"主灯|呼吸|电池|电芯|锂电|供电|电源|指示灯|状态灯|[0-9０-９]\s*[sSｓＳ](?![a-zA-Z])", text
    )
    if electrical:
        contract = read_quantities(text)
        require_supported(contract)
        lamp = contract["items"][MAIN]
        motion = re.search(r"移|定位|坐标|锁定|固定", text)
        if lamp["spans"] and (not motion or re.search(r"数量|制作|生成|新建|设计|需要", text)):
            return "single" if lamp["expected"] == 1 else "ring"
    choices = set()
    for count, classifier in re.findall(
        r"(?<![\d.])(\d+|[一二三四五六七八九十百两]+)\s*(颗|个|盏|只)?\s*灯环", text
    ):
        if count in ("八", "8") or (count in ("一", "1") and classifier == "个"):
            choices.add("ring")
        elif count != "555" or classifier:
            raise ValueError(f"当前面板模板支持单灯或八灯环，无法按 {count} 灯环生成")
    if re.search(
        r"单灯(?:板|模板|呼吸灯|电路|版)|(?:制作|生成|使用|做|选|新建|换成|改成)\s*(?:一个|一块)?\s*(?:555\s*)?单灯",
        text,
    ):
        choices.add("single")
    if re.search(
        r"八灯环|8\s*灯环|(?:制作|做|生成|选|新建|使用|设计|切换到|换成|改成)\s*(?:一个|一块)?\s*(?:555\s*)?灯环",
        text,
    ):
        choices.add("ring")
    for count in re.findall(
        r"(?<![a-zA-Z0-9.])(\d+|[一二三四五六七八九十]+)\s*(?:颗|个|盏|只)\s*(?:LED|发光二极管|灯珠|灯(?!窗|环))",
        text,
        re.IGNORECASE,
    ):
        if count in ("1", "一"):
            if not re.search(r"移|定位|坐标|锁定|固定", text) or re.search(
                r"制作|生成|新建|设计", text
            ):
                choices.add("single")
        elif count in ("8", "八"):
            choices.add("ring")
        else:
            raise ValueError(
                f"当前面板模板支持单灯或八灯环，无法按 {count} 个灯生成，请调整模板或导入已有工程"
            )
    if len(choices) > 1:
        raise ValueError("同时出现单灯和八灯环要求，请将目标电路明确为一个模板")
    return next(iter(choices), None)


def board_size(text):
    sizes = set()
    for match in re.finditer(
        rf"(?:板框|板子|板尺寸|板宽|PCB|电路板|单灯板|灯环板?|^)\s*(?:为|尺寸|改为|设为|是|用)?\s*[=：:]?\s*"
        rf"{NUMBER}\s*(?:mm|毫米)?\s*[xX×*]\s*{NUMBER}\s*(?:mm|毫米)?",
        text,
        re.IGNORECASE,
    ):
        sizes.add(tuple(map(float, match.groups())))
    for match in re.finditer(
        rf"(?:板框|板子|板|PCB|电路板)(?:尺寸)?\s*宽\s*[=为:：]?\s*{NUMBER}\s*(?:mm|毫米)?"
        rf"\s*[,，、]?\s*(?:板)?(?:高|长)\s*[=为:：]?\s*{NUMBER}",
        text,
        re.IGNORECASE,
    ):
        sizes.add(tuple(map(float, match.groups())))
    if len(sizes) > 1:
        raise ValueError("文字中存在多个不同板框尺寸，请保留一组")
    return next(iter(sizes), None)


def _expand_range(m):
    left, start, right, stop = m.groups()
    if right and right.upper() != left.upper():
        raise ValueError("连续位号范围必须使用相同前缀")
    a, b = int(start), int(stop)
    if not a <= b < a + 1000:
        raise ValueError("连续位号范围无效")
    return "、".join(f"{left}{i}" for i in range(a, b + 1))


def _motions(text, intent):
    step = rf"(?:向|往)?\s*[上下左右]\s*(?:平移|移动|移|挪|推)?\s*{NUMBER}\s*(?:mm|毫米)"
    target = rf"({ITEM}(?:\s*(?:[、和与]|以及)\s*{ITEM})*)\s*(?:整体|整组|一起|全部)?\s*"

    def translate(phrase, dx, dy):
        names = {n.upper() for n in re.findall(ITEM, phrase, re.IGNORECASE)}
        if names & {"八灯环", "整组灯位"}:
            names.difference_update(("八灯环", "整组灯位"))
            names.add("灯环")
        for name in sorted(names):
            old_x, old_y = intent.translations.get(name, (0.0, 0.0))
            intent.translations[name] = (old_x + dx, old_y + dy)

    def axis(m):
        if (m[1].upper() == "X") != (m[2] in "左右"):
            raise ValueError("移动方向和坐标轴相互矛盾，请核对 X 向右、Y 向上")
        return m[2]

    text = re.sub(r"沿\s*([XY])\s*轴?\s*(?:往|向)?([上下左右])", axis, text, flags=re.IGNORECASE)
    for phrase, x, y in re.findall(target + "平移\\s*" + XY_PAIR, text, re.IGNORECASE):
        translate(phrase, float(x), float(y))
    for instruction in re.finditer(
        target + step + rf"(?:\s*[,，、和与]?\s*(?:再)?\s*{step})*", text, re.IGNORECASE
    ):
        dx, dy = 0.0, 0.0
        for direction, value in re.findall(
            step.replace("[上下左右]", "([上下左右])"), instruction[0], re.IGNORECASE
        ):
            amount = float(value)
            if amount < 0:
                raise ValueError("相对移动请指定方向与正距离")
            dx += amount * ({"左": -1, "右": 1}.get(direction, 0))
            dy += amount * ({"下": -1, "上": 1}.get(direction, 0))
        if re.match(
            r"\s*[,，、和与]?\s*(?:再)?\s*(?:向|往)?[上下左右]\s*(?:移动|平移|挪|推|移)?\s*[-+]?\d",
            text[instruction.end() :],
        ):
            raise ValueError(f"{instruction[1]} 的后续移动距离不完整，请为每一步单独填写毫米数")
        translate(instruction[1], dx, dy)


def _scope(clause, intent):
    # Expand common forms such as H1–H4, without interpreting coordinate ranges.
    clause = re.sub(
        r"\b([A-Za-z]{1,8})(\d+)\s*[-~–—至]\s*([A-Za-z]{1,8})?(\d+)(?![\d.])",
        _expand_range,
        clause,
        flags=re.ASCII,
    )

    # A comma can finish an allowlist before the next, suffix-style lock.
    # Preserve lists like "C3，D2 都不动" when there is no preceding verb.
    clause = re.sub(
        rf"((?:仅|只|锁定|固定|{DENY}{MOVE})[^；，,]*?(?:[,，]\s*{ITEM}(?!\d|\s*{NEXT_LOCK}))*)[,，](?=\s*{ITEM}\s*{NEXT_LOCK})",
        r"\1；",
        clause,
    )

    def entries(phrase):
        return [n.upper() for n in re.findall(ITEM, phrase)]

    for m in re.finditer(
        rf"(?<!不)(?<!不要)(?<!取消)(?:锁定|固定|{DENY}\s*{MOVE})\s*({ITEMS})",
        clause,
    ):
        intent.locks.extend(entries(m[1]))
    for m in re.finditer(
        rf"({ITEMS})\s*{EMPHASIS}(?:(?:原位)?(?:锁定|固定)|不动|{DENY}\s*{MOVE}|保持(?:不变|原位|原样|(?:原来|原有|原始|当前)的?(?:位置|坐标))|保护原位|必须原位|(?:的)?(?:坐标|位置)(?:保持)?不变)",
        clause,
    ):
        intent.locks.extend(entries(m[1]))
    for m in re.finditer(
        rf"(?:保持|保留)\s*({ITEMS})\s*(?:的)?(?:原有|原始|原)?(?:位置|坐标|原位|原样|不变)", clause
    ):
        intent.locks.extend(entries(m[1]))
    position = r"(?:的)?(?:原来|原有|原始|当前|原)?的?(?:位置|坐标)"
    freeze = rf"(?:{DENY}|不)\s*(?:{MOVE}|改变|更改|修改|改)"
    named = rf"{ITEM}(?:\s*(?:[,，、和与]|以及)\s*{ITEM})*"
    for pattern in (
        rf"{freeze}\s*({named})\s*{position}",
        rf"({named})\s*{position}\s*{EMPHASIS}{freeze}",
    ):
        for phrase in re.findall(pattern, clause):
            intent.locks.extend(entries(phrase))
    others = r"(?:其他|其余|所有)(?:所有|全部)?(?:器件|元件|零件)"
    forbid_others = rf"{others}\s*{EMPHASIS}(?:{freeze}|锁定|锁死|保持不变)"
    for pattern in (
        rf"(?:只|仅)(?:允许|能|可|许|准)?\s*{MOVE}\s*({ITEMS})",
        rf"(?:只|仅)(?:允许|有|能|可|许|准)?(?:让)?\s*({ITEMS})\s*(?:可以|可|允许|能)?(?:{MOVE}|(?:的)?位置发生变化|(?:的)?位置变化)",
        rf"({ITEMS})\s*(?:以外|之外)\s*(?:的?(?:其余|其他|所有|全部)?(?:器件|元件|零件))?\s*{EMPHASIS}(?:{freeze}|锁定|保持不变)",
        rf"除(?:了)?\s*({ITEMS})\s*(?:以外|之外|外)\s*[,，]?\s*(?:(?:其他|其余|所有)(?:器件|元件|零件))?{EMPHASIS}(?:{freeze}|锁定|保持不变)",
        rf"除了?\s*({ITEMS})\s*[,，]\s*{forbid_others}",
        rf"({ITEMS})\s*(?:可|可以|允许){MOVE}\s*[,，]\s*{forbid_others}",
        rf"(?:锁定|固定)除(?:了)?\s*({ITEMS})\s*(?:以外|之外|外)的?(?:所有|全部|其余)?(?:器件|元件)",
        rf"({ITEMS})\s*(?:可|可以|允许){MOVE}\s*[,，]\s*{DENY}(?:其余|其他)(?:器件|元件){MOVE}",
    ):
        for phrase in re.findall(pattern, clause):
            allowed = entries(phrase)
            if intent.only_move and set(allowed) != set(intent.only_move):
                raise ValueError("存在不同的仅允许移动范围，请合并成一份位号清单")
            intent.only_move = allowed


def _height_limits(clause, intent):
    clause = re.sub(
        r"(?:高度上限|高度不得超过|高度不超过|限制高度|最大高度|最高高度|最高允许|净高上限)",
        "限高",
        clause,
    )
    if "限高" not in clause:
        return
    x_values = re.findall("X" + RANGE, clause, re.IGNORECASE)
    y_values = re.findall("Y" + RANGE, clause, re.IGNORECASE)
    corners = re.findall(
        XY_PAIR + r"\s*(?:mm|毫米)?\s*[~–—至到-]\s*" + XY_PAIR, clause, re.IGNORECASE
    )
    if corners:
        if x_values or y_values:
            raise ValueError("同一限高区请只使用两角坐标或 X、Y 范围中的一种写法")
        for x1, y1, x2, y2 in corners:
            x_values.append(sorted((x1, x2), key=float))
            y_values.append(sorted((y1, y2), key=float))
    z_values = re.findall(rf"限高\s*[=为:：]?\s*{NUMBER}\s*(?:mm|毫米)?", clause, re.IGNORECASE)
    if not z_values:
        z_values = re.findall(rf"{NUMBER}\s*(?:mm|毫米)\s*(?:的)?限高", clause, re.IGNORECASE)
    if z_values and not x_values and not y_values:
        intent.missing_ranges.extend(map(float, z_values))
        return
    if (
        not z_values
        and not x_values
        and not y_values
        and re.search(r"待确认|待测量|尚未确定|待复核", clause)
    ):
        intent.pending.append(clause.strip())
        return
    if len(x_values) != len(y_values) or len(z_values) not in (1, len(x_values)):
        raise ValueError("请为每个限高区指定完整的 X、Y 范围和限高值")
    for i, ((x1, x2), (y1, y2)) in enumerate(zip(x_values, y_values, strict=True)):
        intent.zones.append(
            HeightKeepoutZone(
                name="文字限高 " + str(len(intent.zones) + 1),
                bbox={
                    "min_x": float(x1),
                    "max_x": float(x2),
                    "min_y": float(y1),
                    "max_y": float(y2),
                },
                max_height_mm=float(z_values[i if len(z_values) > 1 else 0]),
            )
        )


GAUGE = r"(?:线宽|(?:走线|导线|铜线)的?宽度|过孔的?(?:尺寸|规格|内外径|孔径|内径|外径|钻孔直径))"


def _lock_sizes(text, intent):
    """A request about sizes does not lock the path of the named net."""
    if not re.search(GAUGE, text):
        return text
    names = rf"(?P<nets>{NET}(?:\s*(?:、|和|与|以及|及)\s*{NET})*)"
    dims = rf"(?P<dims>{GAUGE}(?:\s*(?:、|和|与|以及|及)\s*{GAUGE})*)"
    what = rf"(?:网络\s*)?{names}\s*(?:网络)?\s*的?\s*(?:原(?:有|来的)?)?{dims}"
    prohibited = rf"(?:{DENY}|不)(?:更换|改动|修改|改变|更改|调整|变更|动|改|变)"
    lock = rf"(?:保持|保留|锁定|固定|保护|{prohibited})"
    same = r"(?:保持原样|保持不变|维持原样|不变|固定|锁定)"
    end = r"\s*(?=[，,。；;！\n]|$)"

    def record(m):
        fields = set()
        for field in re.findall(GAUGE, m["dims"]):
            if not field.startswith("过孔"):
                fields.add("width_mm")
            else:
                if not field.endswith("外径") or field.endswith("内外径"):
                    fields.add("drill_mm")
                if field.endswith(("外径", "尺寸", "规格")):
                    fields.add("diameter_mm")
        for name in re.findall(NET, m["nets"]):
            intent.trace_locks[name] = sorted(fields.union(intent.trace_locks.get(name, ())))
        return "；"

    # Do not harden preferences or mistake "change to 0.5" for a lock.
    start = rf"(?:^|(?<=[，,。；;！\n]))\s*(?:请)?{EMPHASIS}"
    for expr in (
        rf"{start}{lock}\s*{what}(?:\s*{same})?{end}",
        rf"{start}{what}\s*{EMPHASIS}(?:{same}|{prohibited}|保留){end}",
    ):
        text = re.sub(expr, record, text)
    if re.search(GAUGE, text):
        raise ValueError(
            "请逐项写明原板网络与需保留的尺寸，如“GND 线宽不变，保持 RAMP 的过孔尺寸”。"
            "不能按文字指定新线宽或过孔规格。"
        )
    return text


def _protect_copper(text, intent, refs, nets):
    # A lock on a part and a lock on a named net may share one sentence.
    # Split only if the identifiers actually belong to different namespaces.
    parts = {r.upper() for r in refs}
    copper = {n.upper() for n in nets}

    ref_only, net_only = parts - copper, copper - parts
    if not re.search(
        r"网络|所有网|全部网|走线|布线|原线|保护|重布|重走|铜线|导线|改线|过孔|线段|任何(?:一条)?线",
        text,
    ) and not any(n.upper().rstrip(".") in copper for n in re.findall(NET, text)):
        return text

    def boundary(match):
        first, second = match[1].upper(), match[2].upper()
        if first in ref_only and second in net_only:
            return match[1] + "；"
        return match[0]

    text = re.sub(
        rf"({NET})\s*[,，]\s*(?=({NET})\s*(?:的|网络|走线|布线|铜线|导线|原线|过孔|线段|{DENY}))",
        boundary,
        text,
    )
    # Keep a following movement command out of a comma-separated net list.
    text = re.sub(r"(?<=[\d)）])\s*(?:mm|毫米)\s*[,，、]", "；", text, flags=re.IGNORECASE)
    text = re.sub(
        rf"[,，、](?=\s*{ITEM}\s*(?:{NEXT_COMMAND}|{NEXT_LOCK})(?!重布|重新布线|改线|重走))",
        "；",
        text,
    )
    deny = rf"(?:{DENY}|不|禁)"
    action = r"(?:改动|修改|调整|重新布线|重布|改变|变更|更改|重走|重排|改线|触碰|动|改)"
    fixed = rf"{EMPHASIS}(?:{deny}{action}|保持不动|保持不变|不变|保留原样|保持原样|锁定|固定|保留(?=[，,。；;！\n]|$))"
    wiring = r"(?:原线|(?:原始|原有|原来的?|原)?(?:布线|走线|铜线|导线|过孔|线段)|线(?!宽|长|距))"
    # "仅移动 C3，LEDK 走线不变" contains a component and a net,
    # unlike "保护 CC1，CC2 的走线", which names two nets.
    text = re.sub(
        rf"((?:只|仅)(?:允许|能|可)?{MOVE}\s*{ITEMS})[,，](?=\s*{NET}\s*(?:网络|的?{wiring}|{deny}(?:重布|重新布线|重走|改线)))",
        r"\1；",
        text,
    )
    directive = rf"(?:保留|保持|锁定|固定|保护|{deny}{action})"
    conductors = rf"(?:网络?(?:的?{wiring})?|{wiring})"
    other = rf"(?:所有|全部|任何)?(?:其他|无关|不相关|其余)的?{conductors}"
    every = rf"(?:所有|全部|一切|任何(?:一条|一个)?)的?{conductors}"

    def requested(group):
        return bool(re.search(rf"{directive}\s*{group}|{group}\s*{fixed}", text))

    names = rf"(?<![A-Za-z0-9_+./-])({NET}(?:\s*(?:[,，、和与]|以及)\s*{NET})*)"
    target = rf"(?:网络\s*)?{names}\s*(?:(?:(?:两|\d+)个)?网络)?\s*(?:的)?\s*"
    only = r"(?:只|仅)(?:可|允许|能|准|许)?\s*"
    change = r"(?:修改|调整|改变|变更|更改|改动|动|改(?!线))"
    exclusive = rf"{only}(?:重新布线|重布|重走|改线)"
    text = re.sub(
        rf"((?:{exclusive}|{only}{change})\s*(?:网络)?\s*{names})[,，](?=\s*{NET}\s*(?:网络)?\s*(?:的?{wiring})?\s*{fixed})",
        r"\1；",
        text,
    )

    def allow(match):
        selected = list(dict.fromkeys(name.rstrip(".") for name in re.findall(NET, match[1])))
        if intent.only_route and {s.casefold() for s in selected} != {
            s.casefold() for s in intent.only_route
        }:
            raise ValueError("存在不同的仅允许重布范围，请合并成一份网络清单")
        intent.only_route = selected
        return "；"

    def by_namespace(match, bind):
        # When a user omits "走线" or "位置", resolve the identifiers
        # against this project. CC1 can look like a component designator.
        targets = [n.rstrip(".").upper() for n in re.findall(NET, match[1])]
        if not copper.intersection(targets):
            return match[0]
        if ambiguous := parts.intersection(copper, targets):
            raise ValueError(
                "名称同时是位号和网络，请明确写位置或走线 " + "、".join(sorted(ambiguous))
            )
        if not set(targets) <= net_only:
            raise ValueError("请将位号与网络分开填写，核对名称 " + match[1])
        return bind(match)

    # Resolve an explicit preference before scanning for prohibitions. The
    # same wording without "尽量" must still be a hard rule. Do not consume
    # a second instruction, especially an independent lock on that net.
    soft = r"(?:尽量|尽可能|优先|最好)\s*"
    retain = r"(?:保留|保持|保护|避免改动|避免重布|不(?:要)?(?:重布|改动|改变|调整|改线|改|动))"

    def prefer(match):
        intent.preferred_nets.extend(n.rstrip(".") for n in re.findall(NET, match[1]))
        return "；"

    for pattern in (
        rf"{soft}{retain}\s*{target}{wiring}",
        rf"{target}{wiring}\s*{soft}(?:{retain}|不变)",
        rf"{soft}{retain}\s*网络\s*{names}",
    ):
        text = re.sub(pattern, prefer, text)
    for pattern in (
        rf"{soft}{retain}\s*{names}\s*(?=[，,。；;！\n]|$)",
        rf"{names}\s*{soft}(?:{retain}|不变)",
    ):
        text = re.sub(pattern, lambda m: by_namespace(m, prefer), text)
    text, n = re.subn(rf"{soft}{retain}\s*{other}|{other}\s*{soft}(?:{retain}|不变)", "；", text)
    intent.prefer_others = bool(n)
    # An exception is an explicit allowlist, even for a net directly
    # attached to the moved pad. Consume it before the general "other
    # networks" rule, whose scope depends on the original conflict set.
    for pattern in (
        rf"除(?:了)?\s*{target}(?:{wiring})?\s*(?:之外|以外|外)?\s*[,，]?\s*(?:{other}|{every})\s*{fixed}",
        rf"除(?:了)?\s*{target}(?:之外|以外|外)的?\s*{conductors}\s*{fixed}",
        rf"{target}(?:之外|以外)\s*{deny}{action}(?:{every}|{other})",
        rf"{target}(?:{wiring})?\s*(?:之外|以外)的?\s*(?:{other}|{every}|网络|{wiring})\s*{fixed}",
        rf"{only}{change}\s*网络\s*{names}",
        rf"{only}{change}\s*{target}{wiring}",
        rf"{only}{target}{wiring}\s*(?:(?:可以|可|允许|能)?{change}|发生变化)",
    ):
        text = re.sub(pattern, allow, text)
    for pattern in (
        rf"{only}{change}\s*{names}\s*(?:网络)?\s*(?=[，,。；;！\n]|$)",
        rf"{only}{names}\s*(?:可以|可|允许|能){change}(?=[，,。；;！\n]|$)",
    ):
        text = re.sub(pattern, lambda m: by_namespace(m, allow), text)
    text = re.sub(rf"({target})(?:全部|所有)(?={wiring})", r"\1", text)
    intent.protect_others = requested(other)
    intent.protect_all = requested(every) or bool(
        re.search(
            rf"(?:^|[。；;，,！\n])\s*(?:请|并|但|同时)?\s*"
            rf"(?:{deny}(?:重布|重新布线|改线|重走|{action}\s*{wiring})|{wiring}\s*{fixed})"
            rf"\s*(?=$|[。；;，,！\n])",
            text,
        )
    )
    text = re.sub(rf"{exclusive}\s*(?:网络)?\s*[：:]?\s*{names}", allow, text)
    text = re.sub(
        rf"(?:只|仅)(?:有|允许)?\s*{target}(?:可以|可|能|允许)(?:重新布线|重布|重走|改线)",
        allow,
        text,
    )
    if re.search(exclusive, text):
        raise ValueError("请在仅允许重布后列出完整网络名称")

    # CC1 and LED_A1 are valid net names and can also look like component
    # designators. Remove recognised copper phrases from the lock parser.
    def protect(match):
        for name in re.findall(NET, match[1]):
            if name.rstrip(".") not in intent.protected_nets:
                intent.protected_nets.append(name.rstrip("."))
        return "；"

    text = re.sub(
        rf"({directive}\s*{target}{wiring})\s*(?:和|与|以及)\s*(?={target}{wiring})",
        r"\1；保护 ",
        text,
    )
    for pattern in (
        rf"{directive}\s*{target}{wiring}",
        rf"(?:锁定|固定|保护)\s*{names}\s*(?:(?:两|\d+)个)?网络\s*(?=[，,。；;！\n]|$)",
        rf"{directive}\s*网络\s*{names}\s*(?=不变|原样|[，,。；;！\n]|$)",
        rf"网络\s*{names}\s*{fixed}",
        rf"{names}\s*网络\s*{fixed}",
        rf"(?:(?:锁定|固定)网络|保护|保留原布线|{deny}(?:重新布线|重布|重走|改线))\s*(?:网络)?\s*[：:]?\s*{names}",
        rf"{target}{wiring}\s*{fixed}",
        rf"{target}(?:保持|保留){wiring}",
        rf"{deny}\s*(?:对|将)\s*{target}(?:重新布线|重布|改线|重走)",
        rf"{names}\s*(?:网络)?\s*{deny}(?:重新布线|重布|重走|改线)",
    ):
        text = re.sub(pattern, protect, text)

    for pattern in (
        rf"(?:{deny}{action}|锁定|固定)\s*{names}\s*(?=[，,。；;！\n]|$)",
        rf"(?:保持|保留)\s*{names}\s*(?:不变|原样)",
        rf"{names}\s*{fixed}(?!位置|坐标)",
    ):
        text = re.sub(pattern, lambda m: by_namespace(m, protect), text)
    return text


def parse_mock(text, *, refs=(), nets=()):
    intent = Intent()
    if re.search(rf"{ITEM}\s*分别\s*(?:移|平移|设|改|放|向)", text):
        raise ValueError("请逐项填写位号和目标，避免把多个坐标应用到同一个器件")
    if re.search(
        r"(?:旋转|转动|转角|[顺逆]时针|转至|转到|翻转|换层|放到底层|移到底层)\s*(?:为|到|至)?\s*[-+]?\d|(?:翻转|换层|放到底层|移到底层)\s*(?:$|[，,。；;！])",
        text,
    ):
        raise ValueError("当前面板只支持平移，无法按文字旋转器件或切换板面，请核对位姿")
    text = re.sub(rf"[,，、](?=\s*[XY]{RANGE})", "，区域 ", text, flags=re.IGNORECASE)
    if re.search(rf"(?:取消|{DENY}|不)\s*(?:保护|锁定|固定)", text):
        raise ValueError("请直接列出需要锁定的位号或保护的网络，不能用否定句解除原有约束")
    target = rf"(?:{DENY}(?:把|将|让|移动)?\s*{ITEM}|{ITEM}\s*{DENY})"
    if re.search(
        rf"{target}\s*(?:整体|整组)?\s*(?:沿\s*[XYxy]\s*轴?\s*)?"
        rf"(?:(?:向|往)?[上下左右]\s*(?:移动|平移|挪|推|移)?\s*[-+]?\d|平移|移到|移动到|移至|改到|放到|设为|放在|置于|到\s*[（(])",
        text,
    ):
        raise ValueError("检测到禁止移动到某个位置的要求，请明确锁定原位或给出允许的目标位置")
    intent.board_size_mm = board_size(text)
    _motions(text, intent)
    component_text = _protect_copper(_lock_sizes(text, intent), intent, refs, nets)
    prefix = (
        rf"({ITEM})\s*(?:的)?\s*(?:中心点?|位置|坐标)?\s*"
        r"(?:移动到|移动至|移到|移至|放在|放到|置于|改到|设为|设置为|到|=|为)?\s*"
    )
    absolute = re.findall(prefix + XY_PAIR, text, re.IGNORECASE)
    plain = rf"{NUMBER}\s*(?:mm|毫米)?\s*[,，]\s*{NUMBER}(?![\d.])\s*(?:mm|毫米)?"
    absolute.extend(
        re.findall(
            rf"({ITEM})\s*(?:的)?\s*(?:中心点?|位置|坐标)?\s*"
            rf"(?:移动到|移动至|移到|移至|放在|放到|置于|改到|设为|设置为|到|=|为)\s*{plain}",
            text,
            re.IGNORECASE,
        )
    )
    axes = re.findall(
        prefix
        + rf"(?:X|横坐标)\s*[=为:：]?\s*{NUMBER}\s*(?:mm|毫米)?\s*[,，、]?\s*(?:Y|纵坐标)\s*[=为:：]?\s*{NUMBER}(?![.\d])",
        text,
        re.IGNORECASE,
    )
    for ref, x, y in [*absolute, *axes]:
        point = PanelPoint(x=float(x), y=float(y))
        if ref.upper() in intent.positions and intent.positions[ref.upper()] != point:
            raise ValueError(f"{ref} 出现相互矛盾的坐标")
        intent.positions[ref.upper()] = point
    for match in re.finditer(
        rf"({ITEM})\s*(?:的)?\s*(?:中心点?|位置|坐标)?\s*"
        rf"(?:移动到|移动至|移到|移至|改到|放到|置于|放在|平移|设为|设置为|[XxYy]\s*[=:：]|\s*(?:整体|整组)?\s*(?:沿\s*[XYxy]\s*轴?\s*)?(?:向|往)?[上下左右]\s*(?:移动|平移|挪|推|移)?\s*[-+]?\d)",
        text,
    ):
        ref = match[1].upper()
        key = "灯环" if ref in ("八灯环", "整组灯位") else ref
        if ref not in intent.positions and key not in intent.translations:
            raise ValueError(
                f"{ref} 的移动要求不完整，请给出一对坐标 (X,Y) 或方向与毫米数，如右移 1 mm"
            )
    for clause in re.split(r"[；;。！\n]", component_text):
        _scope(clause, intent)
    for clause in re.split(r"[；;。！\n]", text):
        _height_limits(clause, intent)
    return intent


PROMPT = """你是 BoardFit AI 的结构约束提取助手。只提取用户明确提出的要求，输出一个 JSON 对象。
字段 must_do, must_not_change, allowed, pending 均为中文字符串数组。
locks 是必须锁定的位号数组，only_move 仅在明确指定只允许移动若干位号时填写，否则为空数组。
positions 是明确给定绝对坐标的位号到 {"x":数字,"y":数字} 的映射。板框左下原点，单位 mm，Y 向上。
zones 是限高区数组，每项为 {"name":"名称","bbox":{"min_x":数字,"max_x":数字,"min_y":数字,"max_y":数字},"max_height_mm":数字}。
board_size_mm 是板宽、板高组成的数组，未知为 null。不要臆造坐标、位置、开孔或位号。缺失信息列入 pending。不输出额外字段。"""


SEMANTIC_PROMPT = """你是 BoardFit AI 的结构设计助手。用原文编号作键，为每段文字选一个类别，输出 JSON。
“必须完成”包括设计目标、具体移动指令、尺寸及限高。“禁止改动”包括禁止重布、保持不动或保留位置。
“允许调整”指可以改动的范围，例如只让某个器件移动。“待确认”仅限有歧义、需要用户补充的内容。
如有 locks 字段，只填明确要求保持原位的对象。only_move 只填明确限制可移动范围的位号。
protected_nets 只列禁止重布的网名。可选名称不是用户要求，不要全部选中。
本地几何程序将单独解析毫米坐标、灯环中心和限高矩形，不要为它们补齐坐标。"""


def _clauses(text):
    # Coordinates, lists of reference designators and net names must remain
    # intact. Only a new action starts a clause at a comma.
    action = (
        rf"(?:保留|保持|锁定|固定|移动|避开|只|仅|严禁|禁止|不许|不得|不要|不能|"
        rf"请|需要|按|尽量|其他|无关|其余|[Xx]\s*[=为:：\d]|(?:将|把)?\s*{ITEM}\s*(?:{NEXT_LOCK}|{NEXT_COMMAND}))"
    )
    pieces = re.split(rf"[。；;！\n]|[,，](?=\s*{action})", text, maxsplit=47)
    phrases = list(dict.fromkeys(p.strip() for p in pieces if p.strip()))
    if not phrases:
        raise ValueError("请补充具体设计要求")
    return dict(enumerate(phrases, 1))


def _explicit_role(phrase, intent):
    """Guard a label only when its literal meaning has a local counterpart."""
    if re.search(r"待确认|待测量|尚未确定|待复核", phrase):
        return "待确认"
    if intent.trace_locks and re.search(GAUGE, phrase):
        return "禁止改动"
    if (intent.preferred_nets or intent.prefer_others) and re.search(
        r"尽量|尽可能|优先|最好", phrase
    ):
        return "允许调整"
    if intent.only_route and re.search(r"除(?:了)?|以外|之外", phrase):
        return "禁止改动"
    if (intent.only_move or intent.only_route) and re.search(
        r"(?:只|仅)(?:允许|能|可|让|有|准|许|移动|调整|动|重布)", phrase
    ):
        return "允许调整"
    if (
        intent.locks or intent.protected_nets or intent.protect_others or intent.protect_all
    ) and re.search(rf"保留|保持|不变|{DENY}|锁定|固定|不动", phrase):
        return "禁止改动"
    return None


def _ask_model(model, text, refs, groups, nets, intent):
    if not callable(getattr(model, "chat_structured", None)):
        response = model.chat(
            [
                LLMMessage(role="system", content=PROMPT),
                LLMMessage(
                    role="user",
                    content=json.dumps(
                        {"instruction": text, "designators": sorted(refs)}, ensure_ascii=False
                    ),
                ),
            ],
            expect_json=True,
        )
        return response.parsed_json
    # A constrained decoder can enumerate the actual mentioned IDs. Keep
    # coordinate calculation out of token generation, including dummy (0,0)
    # targets for a translation, a group centre or a missing dimension.
    clauses = _clauses(text)
    categories = {
        "必须完成": "must_do",
        "禁止改动": "must_not_change",
        "允许调整": "allowed",
        "待确认": "pending",
    }
    fields = {str(i): {"enum": list(categories)} for i in clauses}
    mentioned = {s.upper() for s in re.findall(REF, text)}
    parts = (mentioned & refs) | {name for name in groups if name in text}
    directed = set(intent.only_move) | intent.positions.keys()
    lock_text = " ".join(
        phrase
        for phrase in clauses.values()
        if re.search(rf"不动|锁定|固定|原位|{DENY}|不变|保留|保持", phrase)
    )
    locks = {
        p for p in parts if p in lock_text.upper() and not directed.intersection(groups.get(p, [p]))
    }
    net_names = {name.casefold() for name in re.findall(NET, text)}
    net_names.difference_update(name.casefold() for name in intent.only_route)
    net_names.difference_update(name.casefold() for name in intent.preferred_nets)
    net_names.difference_update(name.casefold() for name in intent.trace_locks)
    allowed = parts - set(intent.locks) if re.search(r"只|仅|除了?", text) else set()
    if intent.only_route and not intent.only_move:
        allowed.clear()
    options = {
        "locks": sorted(locks),
        "only_move": sorted(allowed),
        "protected_nets": sorted(n for n in nets if n.casefold() in net_names),
    }
    for name, choices in options.items():
        if choices:
            fields[name] = {"type": "array", "items": {"enum": choices}, "maxItems": len(choices)}
    schema = {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }
    response = model.chat_structured(
        [
            LLMMessage(role="system", content=SEMANTIC_PROMPT),
            LLMMessage(
                role="user",
                content=json.dumps({"原文编号": clauses, "可选名称": options}, ensure_ascii=False),
            ),
        ],
        schema,
    )
    raw = response.parsed_json
    if not isinstance(raw, dict) or raw.keys() != fields.keys():
        raise ValueError("模型返回的约束字段与请求不符")
    # Reference the exact input spans. A generated paraphrase could change
    # a measurement even if the solver itself uses the right numbers.
    classified = {name: [] for name in categories.values()}
    checks = []
    for index, phrase in clauses.items():
        category = raw[str(index)]
        if not isinstance(category, str) or category not in categories:
            raise ValueError("模型返回了未知的约束类别")
        explicit = _explicit_role(phrase, intent)
        if explicit and explicit != category:
            checks.append(f"模型将「{phrase}」归为{category}，按原文约束归入{explicit}，请复核")
            category = explicit
        classified[categories[category]].append(phrase)
    classified["classification_checks"] = checks
    for field in options.keys() & raw.keys():
        values = raw[field]
        choices = fields[field]["items"]["enum"]
        if not isinstance(values, list) or any(
            not isinstance(v, str) or v not in choices for v in values
        ):
            raise ValueError("模型选择了不存在的约束对象")
        classified[field] = list(dict.fromkeys(values))
    return classified


def extract(text, refs, model=None, *, groups=None, panel=None, nets=()):
    if not text.strip() or len(text) > 4000:
        raise ValueError("请输入不超过 4000 字的设计要求")
    intent = parse_mock(text, refs=refs, nets=nets)
    groups = groups or {}
    panel = panel or {}

    def expand(entries):
        return sorted({ref for name in entries for ref in groups.get(name, [name])})

    for name in sorted(groups.keys() & intent.positions.keys()):
        members = groups[name]
        if not members or any(ref not in panel for ref in members):
            raise ValueError(f"无法确定{name}的中心，请用具体位号指定坐标")
        if len(members) != 1 and name not in {"灯环", "八灯环", "整组灯位"}:
            raise ValueError(f"{name}对应多个器件，请用具体位号指定坐标")
        point = intent.positions.pop(name)
        # Naive summation introduces a sub-ulp shift in the centroid, enough
        # to change which of two symmetric routing edges is chosen first.
        dx = point.x - fsum(panel[ref]["x"] for ref in members) / len(members)
        dy = point.y - fsum(panel[ref]["y"] for ref in members) / len(members)
        for ref in members:
            target = PanelPoint(x=panel[ref]["x"] + dx, y=panel[ref]["y"] + dy)
            if ref in intent.positions and intent.positions[ref] != target:
                raise ValueError(f"{ref} 的单独坐标与{name}中心要求冲突")
            intent.positions[ref] = target
    for name, (dx, dy) in intent.translations.items():
        for ref in expand([name]):
            if ref not in panel:
                raise ValueError(f"未找到可移动的器件 {ref}")
            row = panel[ref]
            target = PanelPoint(x=row["x"] + dx, y=row["y"] + dy)
            if ref in intent.positions and intent.positions[ref] != target:
                raise ValueError(f"{ref} 的绝对坐标与相对移动要求冲突")
            intent.positions[ref] = target
    if model is not None:
        result = _ask_model(model, text, refs, groups, nets, intent)
        from_model = Intent.model_validate_json(json.dumps(result))
        # A valid reference is not permission to invent a target for it.
        # Resolve relative moves locally, where the actual starting point is known.
        quantities = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}
        mentioned = {name.upper() for name in re.findall(REF, text)}
        for ref, point in from_model.positions.items():
            if ref not in intent.positions and (
                ref not in mentioned or not {point.x, point.y}.issubset(quantities)
            ):
                raise ValueError(f"模型提取了原文未明确提供的 {ref} 目标，请给出坐标后重试")
        if from_model.board_size_mm and not set(from_model.board_size_mm) <= quantities:
            raise ValueError("模型提取的板框尺寸缺少原文依据")
        for z in from_model.zones:
            if not {*z.bbox.model_dump().values(), z.max_height_mm} <= quantities:
                raise ValueError("模型提取的限高几何缺少原文依据")
        if from_model.translations and from_model.translations != intent.translations:
            raise ValueError("模型提取的相对移动缺少原文依据，请用明确的方向与毫米数")
        # Explicit coordinates and exclusions must survive an incomplete model reply.
        if intent.positions and any(
            v != intent.positions[k]
            for k, v in from_model.positions.items()
            if k in intent.positions
        ):
            raise ValueError("模型提取坐标与原文冲突，请核对")
        if (
            intent.only_move
            and from_model.only_move
            and expand(intent.only_move) != expand(from_model.only_move)
        ):
            raise ValueError("模型提取的允许调整范围与原文冲突")
        if (
            intent.board_size_mm
            and from_model.board_size_mm
            and intent.board_size_mm != from_model.board_size_mm
        ):
            raise ValueError("模型提取的板框尺寸与原文冲突")
        if (
            intent.zones
            and from_model.zones
            and any(
                not any(
                    z.bbox == p.bbox and z.max_height_mm == p.max_height_mm for p in intent.zones
                )
                for z in from_model.zones
            )
        ):
            raise ValueError("模型提取的限高与原文冲突")
        from_model.positions.update(intent.positions)
        if from_model.trace_locks and from_model.trace_locks != intent.trace_locks:
            raise ValueError("模型提取的线宽或过孔规格与原文冲突")
        if {n.casefold() for n in from_model.protected_nets}.intersection(
            {n.casefold() for n in intent.trace_locks}
            - {n.casefold() for n in intent.protected_nets}
        ):
            raise ValueError("模型将保留尺寸误设为禁止重布，请核对保护范围")
        from_model.trace_locks = intent.trace_locks
        from_model.translations = intent.translations
        from_model.locks.extend(intent.locks)
        if {n.casefold() for n in from_model.protected_nets}.intersection(
            {n.casefold() for n in intent.preferred_nets}
            - {n.casefold() for n in intent.protected_nets}
        ):
            raise ValueError("模型将尽量保留的网络误设为禁止重布，请核对保护范围")
        from_model.preferred_nets = intent.preferred_nets
        from_model.prefer_others = intent.prefer_others
        from_model.protected_nets.extend(intent.protected_nets)
        from_model.protect_others |= intent.protect_others
        from_model.protect_all |= intent.protect_all
        from_model.pending.extend(intent.pending)
        from_model.missing_ranges.extend(intent.missing_ranges)
        from_model.only_move = intent.only_move or from_model.only_move
        if from_model.only_route and set(intent.only_route) != set(from_model.only_route):
            raise ValueError("模型提取的允许重布范围与原文冲突")
        from_model.only_route = intent.only_route
        from_model.zones = intent.zones or from_model.zones
        from_model.board_size_mm = intent.board_size_mm or from_model.board_size_mm
        intent = from_model

    # Expand only groups whose exact membership is known from this PCB.
    intent.locks = expand(intent.locks)
    intent.only_move = expand(intent.only_move)
    intent.protected_nets = list(dict.fromkeys(intent.protected_nets))
    intent.preferred_nets = list(dict.fromkeys(intent.preferred_nets))
    unknown = (set(intent.positions) | set(intent.locks) | set(intent.only_move)) - refs
    if unknown:
        raise ValueError("未知位号 " + "、".join(sorted(unknown)))
    if set(intent.locks) & set(intent.only_move):
        raise ValueError(
            "锁定与允许移动的位号冲突 "
            + "、".join(sorted(set(intent.locks) & set(intent.only_move)))
        )
    return intent
