"""Literal constraints specific to changing a single part.

The selected board instance and checked records are authoritative. Wording
can narrow the permitted work, never grant write access or choose a part.
"""

import re

from .planner import DENY

_BOUNDARY = r"(?<![a-zA-Z0-9_+./-])"
_END = r"(?![a-zA-Z0-9_+/-]|\.[a-zA-Z0-9])"
_REPLACE = r"(?:更换|替换|换型|换料|换掉|改换|换)"
_DENY = rf"(?:{DENY}|不|禁)"
_PART = r"(?:原板(?:上)?的?)?(?:连接器|接插件|接口|元件|器件|位号)?"
_REF = rf"{_BOUNDARY}([a-zA-Z]{{1,12}}\d{{1,8}}){_END}"
_MODEL = r"([a-zA-Z0-9_+./-]{2,80})"


def component_wording(text, ref):
    """The frozen cutout is a shell object, even when named after the part."""
    name = rf"(?:{_BOUNDARY}{re.escape(ref)}{_END}|接口|接插件|连接器)"
    hole = rf"{name}\s*(?:的)?\s*(?:外壳|原壳|面板|壳体)?(?:开孔|侧孔|窗口|孔口)"
    fixed = rf"(?:(?:{_DENY})\s*(?:移动|改动|修改|调整|挪动|改变|动|改)|锁定|固定|保留|保持|冻结)"
    text = re.sub(rf"({fixed}\s*){hole}", r"\1侧孔", text, flags=re.IGNORECASE)
    return re.sub(rf"{hole}(?=\s*(?:{fixed}|保持原位|不变))", "侧孔", text, flags=re.IGNORECASE)


def specified_part(text, ref, refs):
    known = {r.casefold() for r in refs}
    for pattern in (
        rf"{_REPLACE}\s*{_PART}\s*{_REF}",
        rf"{_REF}\s*(?:已|已经|要|需要|必须|将|需|即将|请)?\s*(?:停产|换型|换料|换成|换为|改为|更换|替换)",
    ):
        for match in re.finditer(pattern, text):
            name = match[1]
            if re.search(rf"{_DENY}\s*$", text[: match.start()]):
                continue
            if name.casefold() != ref.casefold() and (
                name.casefold() in known or re.fullmatch(r"[Jj]\d+", name)
            ):
                raise ValueError(f"文字指定 {name}，当前选中 {ref}，请先统一换型位号。")


def named_models(text, ref):
    """Extract explicit targets only. A drawing or a previous model alone is not a request."""
    part = re.escape(ref)
    prefix = rf"(?:更换为|替换为|更换成|替换成|换成|换为|改用|改为|{_BOUNDARY}{part}{_END}\s*换|(?:指定|目标|新|替换件)(?:型号|料号)(?:为|是)?)"
    found = set()
    for match in re.finditer(
        rf"{prefix}\s*[：:=]?\s*[「“‘]?(?:型号\s*)?{_MODEL}", text, re.IGNORECASE
    ):
        code = match[1].rstrip(".")
        if (
            re.search(r"[a-z]", code, re.IGNORECASE)
            and re.search(r"\d", code)
            and not re.fullmatch(r"\d+(?:\.\d+)?(?:mm|mil|in)", code, re.IGNORECASE)
        ):
            found.add(code)
    return sorted(found)


def explicit_lock(text, ref):
    noun = rf"(?:{_BOUNDARY}{re.escape(ref)}{_END}|连接器|接插件|接口)"
    action = rf"(?:{_REPLACE}|移动|改动|挪动|调整)"
    return bool(
        re.search(
            rf"{_DENY}\s*(?:把|将)?\s*(?:{action}\s*{noun}|{noun}\s*{action})|{noun}\s*{_DENY}\s*{action}",
            text,
            re.IGNORECASE,
        )
    )


def preview_only(text):
    return bool(
        re.search(
            rf"(?:只|仅)(?:需|做|要|作)?\s*(?:评估|预览|预演|查看|看方案|分析|比较|核对|检查)"
            rf"|(?:暂不|先不|{_DENY})\s*(?:改板子?|出板|写盘|(?:生成|创建|输出|写入|保存|另存)(?:任何|新|换型)?(?:工程副本|副本|工程|文件|候选|板|结果|改版)?)(?=$|[，。；,;！\s])",
            text,
        )
    )
