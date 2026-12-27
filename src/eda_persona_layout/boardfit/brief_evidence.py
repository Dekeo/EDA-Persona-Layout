"""Source locations for the small set of supported connector instructions.

Offsets count Unicode code points in the original string, including whitespace.
The evidence can explain a restriction. It cannot authorize an exchange.
"""

import re

from .brief_decisions import UNKNOWN_DECISION
from .brief_layout import normalized_chunks
from .planner import DENY
from .port_brief import (
    _END_ACTION,
    _NO_WRITE_BACK,
    _ORIGINAL_FILE,
    _SOURCE_PURPOSE,
    APPLIED_CHANGES,
    read_only_matches,
)

_ORIGINAL = re.compile(
    rf"{_SOURCE_PURPOSE}{_NO_WRITE_BACK}{_END_ACTION}|"
    rf"(?:(?:不许|不得|不要|不能|禁止|不|别|请勿)(?:修改|改动?|动|覆盖|写入|写回|更改|碰)(?:到|至)?)?"
    rf"{_ORIGINAL_FILE}(?:中的?任何文件)?(?:只读|不变|保持原样|(?:仅|只)(?:供|用于|作为|作)(?:参考|比对|核对|查阅))?",
    re.IGNORECASE,
)
_DRAWING_MENTION = re.compile(r"(?:原(?:有|始|来)?的?|源|旧|老)图纸?(?:文件)?")
_DRAWING_RESTRICTION = re.compile(
    r"(?:请|也|仍|均|一律|都)?(?:不许|不得|不要|不能|禁止|不|别|请勿|勿|只读|仅供|只供)"
)
_COPY = re.compile(
    r"(?:允许|同意|请|可以|只能|仅限|只在)?(?:在|于|另存为?|生成|保存|写入|修改?|改动?)?"
    r"(?:一个|一份)?(?:新建的?|新的?|独立的?|测试)?(?:工程|项目)?副本(?:中|内|里|上)?"
    r"(?:进行|执行|完成|允许|可以)?(?:更换|换型|替换|换料|操作|修改|改动)?"
)
_NEGATIVE = re.compile(r"(?:不许|不得|不要|不能|禁止|不|别|勿|暂缓|暂停)$")


class Brief:
    """Map each compact match back independently, even for repeated wording."""

    def __init__(self, text):
        self.text = text
        expanded = normalized_chunks(text)
        self.normalized = "".join(expanded)
        self.index = [i for i, chunk in enumerate(expanded) for ch in chunk if not ch.isspace()]
        self.compact = re.sub(r"\s+", "", self.normalized)
        self.offsets = [0]
        for char in self.normalized:
            self.offsets.append(self.offsets[-1] + int(not char.isspace()))
        self.basis = []
        self.file_actions = []

    def symbols(self, name, *, spaced=False):
        """Resolve identifiers before compacting. Space can separate CC1 and CC2."""
        token = r"\s*".join(map(re.escape, name)) if spaced else re.escape(name)
        for m in re.finditer(
            rf"(?<![A-Z0-9_]){token}(?![A-Z0-9_])", self.normalized, re.IGNORECASE
        ):
            yield self.offsets[m.start()], self.offsets[m.end()]

    def record(
        self,
        span,
        subject,
        action,
        effect,
        *,
        scope="copy",
        prohibited=False,
        explicit=True,
        when="now",
        value=None,
    ):
        left, right = span
        start, end = self.index[left], self.index[right - 1] + 1
        # Decoration around a field value can disappear during compaction.
        # Include the closing quote if its opening quote is inside this veto.
        if effect == "analysis_only" and end < len(self.text):
            mark = self.text[end]
            opening = {"”": "“", "」": "「", "】": "【"}.get(mark)
            if opening and self.text.count(opening, start, end) > self.text.count(mark, start, end):
                end += 1
        self.basis.append(
            {
                "start": start,
                "end": end,
                "text": self.text[start:end],
                "subject": subject,
                "action": action,
                "effect": effect,
                "scope": scope,
                "when": when,
                "prohibited": prohibited,
                "explicit": explicit,
                "value": value,
                "unit": "mm" if value is not None else None,
            }
        )

    def permissions(self, ref, refs):
        """The original stays protected even when the user asks for a copy."""
        text = self.compact
        target = rf"(?<![A-Z0-9_]){re.escape(ref)}(?![A-Z0-9_])"
        spans = list(self.symbols(ref, spaced=True))
        for span in spans:
            self.record(span, ref, "target", "mention")
        alias = r"(?:接口|连接器|插座|接插件|端口|USB-?C)"
        if not spans:
            for m in re.finditer(alias, text, re.IGNORECASE):
                self.record(m.span(), ref, "target", "mention", explicit=False)
        vetoes = list(read_only_matches(text, preliminary=True, operation="replace"))
        # In “禁止把 J1 换型写回原工程” the negation governs the write.
        # Keep the source and the destination together. A separate “禁止
        # 更换 J1” remains visible to both lock detectors and the planner.
        parts = list(text)
        for m in APPLIED_CHANGES.finditer(text):
            if m["original"]:
                self.record(
                    m.span(), "原件", "write", "preserve", scope="original", prohibited=True
                )
            elif not any(v.start() <= m.start() and v.end() >= m.end() for v in vetoes):
                continue
            self.file_actions.append(m.span())
            parts[m.start() : m.end()] = ";" * len(m[0])
        part_text = "".join(parts)
        part = rf"(?:原(?:有|来|先)?的?)?(?:{target}|{alias})"
        exchange = r"(?:更换|替换|换料|换型|换掉|换件|换)(?!成|为|用|(?:安装)?(?:位置|落点|坐标))"
        block = rf"(?:{DENY}|不)(?:直接|擅自|自行|实际|立刻|立即|马上|自动|私自){{0,2}}"
        other = r"(?:更换|替换|换)(?:成|为|用)(?:其[他它]|别的?|不同|另外)的?(?:型号|料号)"
        lock = (
            rf"{block}(?:(?:把|将)?{part})?{other}"
            rf"|{block}(?:再)?(?:对|把|将|给)?(?:{part}(?:进行|做|被)?{exchange}|{exchange}{part})"
            rf"|{part}(?:现在|暂时|先|请|一律|绝对|都)?{block}被?{exchange}"
            rf"|{part}的?(?:型号|料号)(?:也|一律|绝对|都)?"
            rf"(?:{block}(?:做|有|发生)?(?:任何)?(?:改动?|变化?|调整|更改|改变|{exchange})|保持(?:不变|原样))"
            rf"|{block}(?:更改|调整|修改|改变|{exchange}){part}的?(?:型号|料号)"
        )
        for m in re.finditer(lock, part_text, re.IGNORECASE):
            self.record(m.span(), ref, "replace", "part_lock", prohibited=True)
        # Compound objects can precede or follow their shared verb. An
        # explicit prohibition on a different, fixed reference never locks J1.
        obj = rf"(?:[A-Z]+\d+|{alias}|按键|开关|指示灯|灯窗)"
        objects = rf"{obj}(?:(?:和|与|及|以及|、|,){obj})*"
        groups = (
            rf"{block}(?:{exchange}(?P<after>{objects})|(?:对|将|把)?(?P<inside>{objects})(?:进行|做)?{exchange})"
            rf"|(?P<before>{objects})(?:都|均|也|绝对|一律)?{block}被?{exchange}"
        )
        index = {r.casefold(): r for r in refs}
        # A comma can introduce another predicate instead of another member.
        # Keep compact offsets by substituting only the boundary itself.
        separated = re.sub(
            rf",(?={obj}(?:仍|可|允许|需要|要|请|改为|换成|换为|已|停产|换型|换料|的位置))",
            ";",
            part_text,
            flags=re.IGNORECASE,
        )
        for m in re.finditer(groups, separated, re.IGNORECASE):
            for token in re.findall(obj, m[m.lastgroup], re.IGNORECASE):
                subject = (
                    ref
                    if re.fullmatch(alias, token, re.IGNORECASE)
                    else index.get(token.casefold())
                )
                if not subject or any(
                    row["action"] == "replace"
                    and row["subject"] == subject
                    and row["start"] <= self.index[m.start()]
                    and row["end"] > self.index[m.end() - 1]
                    for row in self.basis
                ):
                    continue
                self.record(
                    m.span(),
                    subject,
                    "replace",
                    "part_lock" if subject == ref else "preserve",
                    prohibited=True,
                )
        for m in _ORIGINAL.finditer(part_text):
            # A drawing may simply be the dimensional reference. Do not add
            # a prohibition to an old receipt when no restriction was stated.
            if _DRAWING_MENTION.fullmatch(m[0]) and not _DRAWING_RESTRICTION.match(
                part_text, m.end()
            ):
                continue
            self.record(m.span(), "原件", "write", "preserve", scope="original", prohibited=True)
        for m in _COPY.finditer(text):
            if not _NEGATIVE.search(text[: m.start()]) and not any(
                v.start() <= m.start() and m.end() <= v.end() for v in vetoes
            ):
                request = bool(
                    re.search(r"允许|同意|请|在|更换|换型|替换|换料|另存|保存|写入|改动|修改", m[0])
                )
                self.record(
                    m.span(),
                    "副本",
                    "write",
                    "copy_request" if request else "mention",
                    explicit=request,
                )
        for m in vetoes:
            self.record_veto(m)
            if m.lastgroup == "deferred" and UNKNOWN_DECISION.fullmatch(m[0]):
                # This is an unresolved permission and an immediate write veto.
                # Keep its question separate from any geometric uncertainty.
                self.record(
                    m.span(),
                    "写入许可",
                    "write",
                    "pending",
                    scope="all",
                    explicit=False,
                    when="after_confirmation",
                )
        return bool(vetoes)

    def record_veto(self, match):
        """The same literal veto binds new projects, revisions and exchanges."""
        self.record(
            match.span(),
            "授权对象不符" if match.lastgroup == "wrong_operation" else "本次操作",
            "report" if match.lastgroup in ("exclusive", None) else "write",
            "analysis_only",
            prohibited=True,
            scope="all",
            when="after_confirmation" if match.lastgroup == "deferred" else "now",
        )

    def circuits(self, intent):
        """Point only to named nets. Implicit protection comes from board facts."""
        for effect, names in (
            ("preserve", intent.protected_nets),
            ("route_only", intent.only_route),
        ):
            for name in sorted(set(names)):
                for span in self.symbols(name):
                    self.record(span, name, "route", effect, prohibited=effect == "preserve")
        if intent.protect_all:
            for m in re.finditer(r"走线|铜线|布线|改线|动线|拉线|重布|网络|线路", self.compact):
                self.record(m.span(), "全部网络", "route", "preserve", prohibited=True)

    def ordered(self):
        return sorted(self.basis, key=lambda item: (item["start"], item["end"]))
