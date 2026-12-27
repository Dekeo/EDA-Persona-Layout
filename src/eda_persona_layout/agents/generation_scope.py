"""Limits on local generation are checked before inference and before expansion."""

import re
import unicodedata


def require_generation_request(brief):
    # Share the instruction reader used by the workbench. It can veto a write,
    # never grant access to an existing project or to a protected output path.
    from ..boardfit.port_brief import preview_only

    if preview_only(brief.wish_text, preliminary=True):
        raise ValueError("这段需求仅供分析或仍在等待批准。未调用生成模型，未创建工程。")


# A module has one exact value, never a range that the program can round to
# the nearest available option. Unbound measurements remain for manual review.
_PARAMETER = re.compile(
    r"(?P<role>定时电阻|定时电容|充电设定电阻|充电编程电阻|发射极电阻)"
    r"(?:选用|选|用|取值|设定|设置|设|指定|采用|要求)?(?:为|是|=|:)?"
    r"(?P<value>[0-9]+(?:k(?:ω|欧姆?)?|ω|欧姆?|uf|微法)?)"
    r"(?=$|[,。;!、]|和|并|且|以及|与)"
)
_FIELDS = {
    "定时电阻": "timing_r",
    "定时电容": "timing_c",
    "充电设定电阻": "program",
    "充电编程电阻": "program",
    "发射极电阻": "emitter",
}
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
    r"灯位|灯窗|旧窗|对位|长宽|宽度|长度|pcb[长宽厚]|拼接|"
    r"限高|接口位置|位置固定|开孔|尺寸|坐标|只报告|只读|只分析|仅分析|仅报告|只要报告|待批|"
    r"蓝牙|遥控|调光|无线|蜂鸣|声音|温度|传感器|屏幕|显示屏|太阳能|光敏|升压|降压|稳压|"
    r"断电记忆|调节|流水|交替|分组|双路驱动|数据[线传]|[二两三四五六七八九十多\d]档|"
    r"电流|周期|频率|定时电[阻容]|设定电阻|编程电阻|发射极电阻|亮度|可调|"
    r"指示(?:灯|支路)?(?:接|连接|位于|次序|顺序|先|从|串联|并联|支路|改|应)|"
    r"限流电阻|led_r|r_led|r4|d2|vbus|chrg|"
    r"rgb|[蓝白绿紫黄橙青粉](?:[色灯光]|led)|[暖冷]白|彩灯|多色|三色|双色|"
    r"bluetooth|wi[-_]?fi|(?:usb|type)[-_]?c?[-_]?pd|pd快充|快充|mcu|ws28|ne555|lm555|"
    r"(?:电池|电芯).{0,5}并联|串联锂电|并联锂电|[一二两三四五六七八九十百千万](?:秒|毫米|厘米|欧姆|伏|安)|"
    r"(?:无|没|不)用?保护|磷酸铁|镍氢|干电池|串联电池|"
    r"[二两三四五六七八九十多](?:节|串|组)|(?<![a-z0-9])(?:[2-9]|\d{2,})[sp](?![a-z])|"
    r"[0-9](?:mm|毫米|mil|[x×*]|厘米|秒|hz|v|伏|ma|a|安|毫安|mah|毫安时|k|ω|uf|nf|欧|微法))"
)
_NUMBER = r"(?:[0-9]+|[一二两三四五六七八九十百千万多单双]+)"
_PIECES = r"(?:颗|顆|路|个|只|盏|组|枚)"
_COUNT = re.compile(
    rf"(?<![a-z0-9])({_NUMBER})({_PIECES})?"
    r"(?:红色?|红光)?(?:呼吸|发光)?(?:leds?|灯|发光二极管)"
)
_TRAILING_COUNT = re.compile(
    rf"(?:leds?灯?|灯[环珠]?|发光二极管)(?:数量|一共|共计|共|需用|用|做|采用|要)?(?:为|是|:)?"
    rf"(?:(?P<value>{_NUMBER}){_PIECES}|[x*×](?P<product>\d+))"
)
_CELLS = re.compile(
    rf"({_NUMBER})(?:颗|枚|块|个|只|节|串)(?:串联|并联)?(?:[0-9]{{4,5}})?(?:锂电|电池|电芯)"
)
# Reject other named ICs before asking the model to choose from a closed kit.
# A specified substitute is never an implicit request for its nearest match.
_PART_NUMBER = re.compile(r"(?<![a-z])[a-z]{2,}[-_]?\d{2,}[a-z0-9]*")
_KNOWN_PARTS = {"tp4056", "tlc555", "bcv47"}


def _compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold().replace("μ", "u")


def requested_light(text):
    """Use one count interpretation in both admission and verification."""
    compact = _compact(text)
    # "555 呼吸灯" names the timer. A classifier ("555 个灯") still
    # means a count. Also handle the noun-first forms used in short BOMs.
    counts = {m[1] for m in _COUNT.finditer(compact) if m[1] != "555" or m[2]}
    counts.update(m["value"] or m["product"] for m in _TRAILING_COUNT.finditer(compact))
    if re.search(
        r"(?:[2-9]|[二两三四五六七八九十多])组(?:[0-9一二三四五六七八九十]+)?灯环", compact
    ):
        raise ValueError("当前只支持一组主灯。")
    single = bool({"1", "一", "单"} & counts)
    ring = bool({"8", "八"} & counts) or "灯环" in compact or "ledring" in compact
    if counts - {"单", "1", "一", "8", "八"} or (single and ring):
        raise ValueError("灯组要求冲突或不受支持。当前可核对单灯或八灯环，另含一颗充电状态指示灯。")
    return "ring8_red" if ring else "single_red"


def module_requirements(brief, options):
    """Return only literal, supported settings supplied by the user."""
    require_generation_request(brief)
    text = _compact(brief.wish_text)
    required = {}

    def bind(match):
        key = _FIELDS[match["role"]]
        value = re.sub(r"(?:欧姆?|ω)$", "", match["value"])
        value = re.sub(r"(?:uf|微法)$", "uF", value)
        if key == "emitter" and value == match["value"]:
            raise ValueError("发射极电阻请标明 Ω 或欧姆。")
        if value not in options[key] or required.get(key, value) != value:
            raise ValueError(f"{match['role']}超出可核对范围或存在冲突，请确认数值和单位。")
        required[key] = value
        return ","

    def series(match):
        order = "R_LED" if match["limiter"] else "LED_R"
        if required.setdefault("indicator_series", order) != order:
            raise ValueError("充电指示灯的串联顺序冲突。请从电源端开始指定一种。")
        return ","

    rest = _PARAMETER.sub(bind, _ORDER.sub(series, text))
    requested_light(rest)
    if (
        _UNSUPPORTED.search(rest)
        or any(m[1] not in {"单", "一", "1"} for m in _CELLS.finditer(rest))
        or set(_PART_NUMBER.findall(rest)) - _KNOWN_PARTS
    ):
        raise ValueError("含当前功能库尚不能核对的器件、数值、灯组或外壳要求，停止自动组合。")
    return required
