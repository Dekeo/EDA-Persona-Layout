"""Literal restrictions for the B5 teaching board. No inference from model output."""

import re
import unicodedata

from .b5_brief import check_limits, normalize_wording
from .planner import DENY, EMPHASIS, ITEM, MOVE
from .port_brief import component_wording, named_models, preview_only, specified_part

# Each expression describes a restriction. Finding one can never lift another
# restriction. Keep the optional, advisory interpretation out of this module.
_READ_ONLY = re.compile(
    rf"只读|(?:仅|只)(?:想|要|需|能|做|供|作|出|许|允许|在(?:本机|屏幕上|电脑上))?"
    rf"(?:看看?|知道|对比|比较|判断|评审|核算|列出|试算|测算|查看|评估|分析|核对|预览|预演|验证|参考|演示|模拟)"
    rf"|先(?:对比|看看?|核|试算|比较|评估|分析|给(?:我)?(?:方案|建议|结果))"
    rf"|(?:{DENY}|暂不|先不|不|暂缓|不需要)(?:做|去|用户|软件|再|直接|实际)?"
    rf"(?:另存|导出|输出|出图|出文件|落盘|保存|生成|创建|改版|改板(?!框|厚|边)|写盘|提交|落库|产出"
    rf"|出(?:新)?(?:板|文件|副本|工程)|实施|(?:动|改动|修改)(?:任何|实际|磁盘上的)(?:工程|文件|副本)"
    rf"|写(?:入)?(?:任何|新)?(?:文件|磁盘|副本|工程|硬盘)?)"
    rf"|(?:^|[，,。;；!！]|先|暂时|但|请)(?:{DENY}|先不|暂不)(?:真的|真|替我|帮我|实际|直接)?"
    rf"(?:改动?|修改|执行|实施|替换|换型|更换|移动)(?=[，,。;；!！]|$)|(?:PCB|板子)(?:{DENY}|不)动"
    rf"|(?:看看?|预览|评估|分析)(?:就好|即可|就行)|(?:征得|等|等到|等待|经)(?:我|人工|用户)(?:同意|批准|确认|确定)"
    rf"|(?:dry[-_ ]?run|read[-_ ]?only|no[-_ ]?(?:write|save))",
    re.IGNORECASE,
)
_TRANSLATE = r"(?:位移|移动|偏移|挪动?|平移)"
_UPPER_BOUND = r"(?:(?:不得|不能|不可|不许|不)(?:超过|大于)|至多|最多|最大|上限|限于|≤|<=)"
_BUDGET = re.compile(
    rf"(?:{_TRANSLATE}(?:量|距离)?的?[,，]?(?:但)?{_UPPER_BOUND}"
    rf"|(?:最大|最多|至多)(?:允许|可)?(?:{_TRANSLATE}|动)(?:量|距离)?"
    rf"|(?:{DENY}|不){_TRANSLATE}(?:超过|大于))(?:为|是|=|:)?"
)
_MM = re.compile(r"(\d+(?:\.\d{1,6})?)(?:mm|毫米)(?![a-z0-9.]|\d)(?:以内)?", re.IGNORECASE)
_ORIGIN_ONLY = re.compile(
    r"(?:只(?:能|允许|可)?|仅(?:允许|可)?|必须|要求)?在?原(?:位置|位|地)(?:换件|换型|替换|更换|换料|换)"
    rf"|(?:只能|必须|仅能|只可|只允许|保持)在?原(?:位置|位|地)"
    rf"|(?:{DENY}|不)离开(?:现有|现在的|原来?的?|当前)位置"
    r"|(?:位置|坐标)(?:必须|要|须)?(?:保持)?(?:不变|固定|不动)"
)
_UNRESOLVED = re.compile(
    r"(?:\d|[一二三四五六七八九十半两])(?:[.点]\d+)?(?:mm|mil|μm|um|毫米|微米|厘米|公分|英寸|英分|丝(?!毫)|度)"
    r"|(?:[XYZ]|[+-]?[Δδ][XYZ]|[XYZ]方向|偏差|公差|限位|位移|移动|偏移|平移|距离|限高|角度|转角)"
    r"(?:为|是|=|≤|≥|<|>|最多|至多|不得|不能|不超过|限于)?[-+.\d]"
    r"|(?:±|[+][-]|[+]/[-])\d|(?:往|向|朝)(?:内|外|左|右|上|下|前|后)|单向|微移"
    r"|(?:挪动?|平移|移动|偏移|调整|微调)(?:一点|一些|少许|很少|几|小半)"
    r"|(?:必须|务必|一定)要?(?:挪动?|平移|移动|偏移)|只考虑偏移"
    r"|(?:公差|容差|余量)(?:加倍|减半|放宽|增大|缩小|取消|改|调|放大)"
    rf"|(?:改变|放大|放宽|缩小|调整)(?:公差|容差|余量)|(?:焊盘|过孔|线长)(?:位置)?(?:{DENY}|不)(?:变化?|更?改|动)",
    re.IGNORECASE,
)
_CODE = r"[a-zA-Z0-9_+./-]{2,80}"
_SELECT = re.compile(
    rf"(?P<deny>{DENY}|排除|不|禁用|拒绝)?"
    rf"(?:换成|换为|更换成|更换为|改为|改用|替换成|替换为|指定|选用|只接受|仅接受|限定|只用|仅用|选"
    rf"|(?:目标|新|替换件)?(?:型号|料号)(?:必须|只能|限定)(?:用|为|是)?"
    rf"|(?<=(?:排除|禁用|拒绝)))"
    rf"(?:[：:=])?[「“‘]?(?:型号|料号)?(?P<code>{_CODE})",
    re.IGNORECASE,
)


def _models(text, ref, nets):
    targets = set(named_models(text, ref))
    omitted = set()
    explicit = set()
    for match in _SELECT.finditer(re.sub(r"\s+", "", text)):
        part = match["code"].rstrip(".")
        if (
            not re.search(r"[A-Za-z]", part)
            or not re.search(r"\d", part)
            or re.fullmatch(r"\d+(?:\.\d+)?(?:mm|mil|in)", part, re.IGNORECASE)
            or part.upper() == ref.upper()
            or part.casefold() in {n.casefold() for n in nets}
        ):
            continue
        if match["deny"]:
            omitted.add(part)
        else:
            explicit.add(part)
    if {v.casefold() for v in explicit} & {v.casefold() for v in omitted}:
        raise ValueError("同一型号同时被指定和排除，请明确换型要求")
    return sorted((targets - omitted) | explicit), sorted(omitted)


def _max_shift(text, ref):
    """A cap can only tighten the original constraints. Never infer units."""
    if re.search(r"\d\s+\d", text):
        raise ValueError("数字中含空格，请用一项明确的毫米数指定上限")
    compact = re.sub(r"\s+", "", text)
    caps = []
    start = 0
    remaining = []
    for match in _BUDGET.finditer(compact):
        value = _MM.match(compact, match.end())
        if (
            not value
            or len(value[1]) > 16
            or re.match(r"(?:左右|上下|至|到|[+~～±/-])", compact[value.end() :])
        ):
            raise ValueError("请用非负毫米数给出位移上限，例如“位移不超过 0.30 mm”")
        caps.append(float(value[1]))
        remaining.append(compact[start : match.start()])
        start = value.end()
    # An unconsumed dimension, direction or tolerance is a separate requirement.
    # Never silently treat '<' as '<=', or an explicit translation as a cap.
    if _UNRESOLVED.search("；".join([*remaining, compact[start:]])):
        raise ValueError(
            "未能安全解释尺寸、方向或焊盘约束。目前只接受“位移不超过 0.30 mm”式上限或“原位换型”"
        )
    # Do not bind an immovable switch or a fixed aperture to J1.
    for clause in re.split(r"[,，。;；\n！!]", text):
        s = re.sub(r"\s+", "", clause)
        if re.search(r"开孔|壳体|侧孔|板框|按键|开关|按钮|灯窗|灯位|安装孔|螺丝|支柱|板子", s):
            continue
        found = _ORIGIN_ONLY.search(s)
        if not found:
            continue
        prefix = s[: found.start()]
        if re.search(rf"(?:{DENY}|不必|无需|不需要)$", prefix):
            continue
        if (
            re.search(r"原位|原地|离开", found[0])
            or not prefix
            or prefix.casefold().endswith(
                (ref.casefold(), ref.casefold() + "的", "接口", "接口的", "连接器", "连接器的")
            )
        ):
            caps.append(0.0)
    return min(caps) if caps else None


def _verbs(text, ref):
    """Express common prohibitions in the existing planner's vocabulary."""
    text = re.sub(r"切忌|切勿", "禁止", text)
    text = re.sub(r"锁住", "锁定", text)
    text = re.sub(r"原封不动", "保持不变", text)
    text = re.sub(r"铜线路|线路", "走线", text)
    text = re.sub(r"重拉|重画走线", "重布", text)
    text = re.sub(r"绝(?=不能)|丝毫(?=不能)|千万(?=别)", "", text)
    text = re.sub(rf"({DENY}|不)\s*(?:触碰|碰)", r"\1动", text)
    text = re.sub(rf"({DENY}|不)\s*动线(?!宽|长|距)", r"\1改线", text)
    text = re.sub(rf"(?:^|(?<=[，,。!！;；\n]))\s*(?:绝对|绝)(?={DENY})", "", text)
    noun = rf"(?:{re.escape(ref)}(?![A-Za-z0-9])|接口|接插件|连接器)"
    action = r"(?:移位|挪动?|偏移?|移|调|动)(?!动|整|超过|大于|线)"
    for pattern in (
        rf"({noun})\s*(?:必须|一定|也)?\s*(?:锁定|(?:{DENY}|不){action})(?=\s*[,，。;；!！\n]|$)",
        rf"(?:{DENY}|不){action}\s*({noun})",
    ):
        text = re.sub(pattern, r"禁止移动 \1", text, flags=re.IGNORECASE)
    return text


def _movement_phrases(text, ref):
    """Separate two complete instructions without dropping a second designator."""
    text = re.sub(rf"(?:(?:允许|可以){MOVE}的?只有|(?:移动|改动)范围仅限(?:于)?)", "只能移动", text)
    text = re.sub(r"(安装孔|指示灯|按键)(?:必须|务必|一定)不变", r"\1禁止移动", text)
    target = rf"(?<![A-Za-z0-9_]){re.escape(ref)}(?![A-Za-z0-9_])"
    text = re.sub(
        rf"({target})\s*(?=(?:{DENY}|不)(?:改|调整|动)(?:板框|孔口|板厚|开孔|壳体|外壳))",
        r"\1；",
        text,
        flags=re.IGNORECASE,
    )
    # The shared parser reads comma-separated objects as a single list.
    # Use a hard boundary only when the second list has its own lock verb.
    frozen = rf"{ITEM}(?:\s*(?:以及|和|与|、|,)\s*{ITEM})*\s*{EMPHASIS}(?:{DENY}|不|锁定|固定)"
    return re.sub(
        rf"((?:只|仅)(?:允许|可|能|准|许)?\s*{MOVE}\s*{target})\s*,(?=\s*{frozen})",
        r"\1；",
        text,
        flags=re.IGNORECASE,
    )


def _network_phrases(text, nets):
    # Only resolve separators for complete identifiers known on the board.
    names = {n.casefold(): n for n in nets}
    token = re.compile(r"[A-Za-z0-9_+./-]+")

    def split_group(found):
        value = found[0].rstrip(".")
        if value.casefold() in names:
            return found[0]
        pieces = re.split(r"[/+]", value)
        if len(pieces) > 1 and any(p.casefold() in names for p in pieces):
            unknown = [p for p in pieces if p.casefold() not in names]
            if unknown:
                raise ValueError("未能确定网络名称 " + "、".join(unknown))
            return "和".join(pieces)
        return found[0]

    text = token.sub(split_group, text)
    name = (
        r"(?<![A-Za-z0-9_+./-])(?:"
        + "|".join(re.escape(n) for n in sorted(nets, key=lambda n: (-len(n), n)))
        + r")(?![A-Za-z0-9_+./-])"
    )
    if re.search(rf"(只|仅)[^,，。;；\n]*{name}\s*或\s*{name}", text, re.IGNORECASE):
        raise ValueError("限定重布范围不能包含未决选项，请列明可以改动的完整网名")
    text = re.sub(rf"({name})\s*或\s*(?={name})", r"\1和", text, flags=re.IGNORECASE)
    # Reject unsupported exceptions and open-ended enumerations before an
    # ordinary two-name prefix could be consumed as a complete declaration.
    if re.search(
        rf"{name}\s*(?:和|或|及|与|以及|、|还有)\s*(?:其[他它余]|未知|未命名|未定义|不存在|外部)"
        rf"|(?:只|仅)(?:许|能|可|允许)?(?:改动?|重布|动)除"
        rf"|(?:不|{DENY})移动和重布|未定义网|未命名网|(?:器件|元件)和线"
        rf"|(?:不|{DENY})(?:剪|切)断|(?:不|{DENY})移动任何支线",
        text,
        re.IGNORECASE,
    ):
        raise ValueError("无法确定走线保护范围，请用板上完整网名或明确说明禁止改线")
    # Separate a second prohibition after an allowlist first. Otherwise
    # “只改 VBUS，CC1 禁止动” could be misinterpreted as permission for CC1.
    text = re.sub(
        rf"((?:仅|只)(?:允许|能|许|准)?(?:重布|动|调整|改动?|修改|改变)\s*{name}"
        rf"(?:\s*(?:和|及|与|、|[,，])\s*{name})*?)\s*[,，](?=\s*{name}\s*(?:{DENY}|不动|保护|必须))",
        r"\1；",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"({name})(?:\s*[/+、&及,，]\s*|\s+)(?={name})", r"\1和", text, flags=re.IGNORECASE
    )
    text = re.sub(
        rf"({name}(?:\s*(?:和|与|以及)\s*{name})*)\s*(?:都|必须)?保护(?=\s*[,，。;；\n！!]|$)",
        r"保护 \1",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"保留\s*(?={name}(?:\s*(?:和|与|以及)\s*{name})*\s*[,，。;；\n！!]|{name}(?:\s*(?:和|与|以及)\s*{name})*\s*$)",
        "保护 ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"(?:不|{DENY})(?:修改|改动?|重布|动)\s*除(?:了)?\s*"
        rf"({name}(?:\s*(?:和|与|以及)\s*{name})*)\s*(?:之|以)?外的?(?:任何|其他|其余)?(?:走线|网络|铜线)",
        r"除了\1外其他走线不变",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"(?:[一二两三四五六七八九十]|\d+)\s*个\s*网络", "网络", text)
    # An unrelated noun may not be mapped to GND or VBUS by convention.
    if re.search(
        rf"(?:电源|信号|接地|地|屏蔽)(?:线路|走线|线|网(?:络)?)?\s*(?:必须|都|一律)?\s*(?:保持|保护|{DENY}|不动)"
        rf"|(?:(?:{DENY}|不)?(?:动|修改|改|重布)|保护|锁定)\s*(?:全部|所有)?(?:电源|信号|接地|地|屏蔽)(?:线路|走线|线|网(?:络)?|(?=[，,。;；\n！!]|$))",
        text,
    ):
        raise ValueError("请用原板上的具体网名列出需保留的铜线，不能猜测电源、地线或屏蔽网络")
    text = re.sub(rf"(?:坚决|绝对|一定要)(?=\s*{DENY})", "", text)
    text = re.sub(r"(?<=走线)照旧", "保持不变", text)
    text = re.sub(
        rf"(?:保持(?:铜线|布线|走线)不动|(?:走线|铜线|布线){DENY}变|(?:{DENY}|不)对(?:走线|布线|铜线)做任何改动)",
        "所有走线保持不变",
        text,
    )
    text = re.sub(r"必须保护(?=\s*[,，。;；\n！!]|$)", "保持不变", text)
    text = re.sub(
        rf"除(?:了)?\s*({name}(?:\s*(?:和|与|以及)\s*{name})*)\s*(?:之|以)?外\s*[,，]?\s*"
        rf"(?:不|{DENY})(?:改动?|动|重布)(?:任何|其他|其它|其余)(?:走线|网络|铜线)",
        r"除了\1外其他走线不变",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<=\w)[，,](?=\s*[A-Za-z0-9_+./-]+\s*(?:不可以|不准|严禁|必须|禁止))", "；", text
    )
    return text


def constraints(text, ref, refs, nets):
    """Keep the original instruction for display and identify explicit exclusions."""
    if not isinstance(text, str) or len(text) > 4000:
        raise ValueError("请输入不超过 4000 字的设计要求")
    text = unicodedata.normalize("NFKC", text)
    specified_part(text, ref, refs)
    check_limits(text, ref, refs)
    targets, omitted = _models(text, ref, nets)
    wording = normalize_wording(component_wording(_verbs(text, ref), ref), ref)
    wording = _movement_phrases(wording, ref)
    wording = _network_phrases(wording, nets)
    return wording, {
        "requested_models": targets,
        "excluded_models": omitted,
        "preview_only": preview_only(text) or bool(_READ_ONLY.search(re.sub(r"\s+", "", text))),
        "max_shift_mm": _max_shift(text, ref),
    }


def check_trace_scope(wording, intent, nets):
    """A partly parsed list is not a permission. Check coverage after extraction."""
    known = {n.casefold(): n for n in nets}
    classified = {
        n.casefold() for n in [*intent.protected_nets, *intent.only_route, *intent.preferred_nets]
    }
    for clause in re.split(r"[，,;；。!！\n]", wording):
        names = {
            word.rstrip(".").casefold()
            for word in re.findall(_CODE, clause)
            if word.rstrip(".").casefold() in known
        }
        unresolved = names - classified
        if unresolved and not intent.protect_all:
            # A neighbouring sentence such as “CC1 保留，VBUS 可以改” is
            # redundant permission, except when an allowlist excludes it.
            if not intent.only_route and re.fullmatch(
                rf"\s*{_CODE}\s*(?:可以|可|允许)(?:动|改动?|重布)?\s*", clause
            ):
                continue
            raise ValueError(
                "无法确认要求涉及的网络 "
                + "、".join(sorted(known[n] for n in unresolved))
                + "。请用“保护 VBUS”或“只改 CC1 和 CC2”明确范围"
            )
        if names or intent.protect_all:
            continue
        label = re.sub(r"\s+", "", clause)
        if not re.search(r"网络|走线|铜线|布线|改线|重布|线段|过孔", label):
            continue
        if re.search(r"不相关|无关", label):
            continue  # Always protected by the project, with or without prose.
        if intent.only_route and re.search(r"其[它他余]", label):
            continue
        if re.search(rf"(?:{DENY}|不|锁定|保护|保持|保留|禁止|冻结|固定)", label):
            raise ValueError("走线限制不明确。请写明“禁止改线”或列出原板上允许改动的网名")


def check_mandatory_traces(text, protected, allowed):
    """A positive command cannot undo a lock or authorize an unrelated trace."""
    for m in re.finditer(
        rf"(?:必须|务必|需要|要求|一定要)(?:重布|改动|重走|重画|重新布线)\s*(?:网络)?\s*({_CODE})",
        text,
        re.IGNORECASE,
    ):
        net = m[1].rstrip(".")
        if net.casefold() in {n.casefold() for n in protected} or net.casefold() not in {
            n.casefold() for n in allowed
        }:
            raise ValueError(f"要求重画 {net} 与铜线保护或允许范围冲突")
        raise ValueError(f"当前仅重画确有必要的走线，不能指定必须重布 {net}")
