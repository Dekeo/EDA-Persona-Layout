"""Map light document formatting to text while preserving every source offset.

This layer knows nothing about grants or interpretations. Both readers use
the same source coordinates, including NFKC expansions such as ㎜ → mm.
"""

import re
import unicodedata

# Only remove paired inline decoration around ordinary words or a complete
# reading. Bare arithmetic, identifier punctuation and unmatched marks stay.
_PAIR = {
    "【": "】",
    "「": "」",
    "“": "”",
    "（": "）",
    "(": ")",
    "**": "**",
    "__": "__",
    "`": "`",
}
_INLINE = re.compile(
    r"(?P<open>【|「|“|（|\(|\*\*|__|`)"
    r"(?P<body>[\w\u3400-\u9fff .．㎜]{1,80}?)"
    r"(?P<close>】|」|”|）|\)|\*\*|__|`)"
)
_WORD = re.compile(
    r"(?:[\u3400-\u9fff][\u3400-\u9fffA-Za-z ]*|[0-9]+(?:\.[0-9]+)? *(?:mm|毫米))", re.IGNORECASE
)
# Quotation marks around a complete request can delimit reported speech.
# Formatting around a single field, role, unit or constraint still compacts.
_UTTERANCE = re.compile(
    r"(?:同意|允许|授权|批准|准许|许[可准]|可[以否]|获批|获准|放行|请)"
    r".*(?:换[型件料]|更换|替换|改[版动板]|修改|写入|写盘|保存|另存|副本|拷贝)"
)
# A bullet must introduce prose, never a number or a signed offset.
_BULLET = re.compile(
    r"(?m)^[ \t]*(?P<mark>[-•·#]|[①-⑳]|[（(]\d{1,2}[）)]|\d{1,2}[.、])"
    # Reference-led work orders also start a new predicate. Do not turn a
    # numeric continuation, a unit or a sign into a separate sentence.
    r"[ \t]+(?=[\u3400-\u9fff]|[a-zA-Z]{1,12}[0-9]{1,8}(?![a-zA-Z0-9_.]))"
)
# A line-breaking hint pasted from a document is invisible in both Chinese
# words and net names. Remove only known join/format characters. Never
# concatenate numerical fragments separated by an invisible mark.
_JOINERS = re.compile("[\u00ad\u200b\u200c\u200d\u2060\ufeff]+")


def normalized_chunks(text):
    """One possibly empty normalized chunk per original code point."""
    chunks = [unicodedata.normalize("NFKC", ch) for ch in text]
    for run in _JOINERS.finditer(text):
        left, right = run.span()
        for i in range(left, right):
            chunks[i] = ""
        if left and right < len(text) and text[left - 1].isdigit() and text[right].isdigit():
            chunks[left] = " "
    for item in _INLINE.finditer(text):
        if _PAIR[item["open"]] != item["close"]:
            continue
        body = unicodedata.normalize("NFKC", item["body"]).strip()
        if item["open"] in ("“", "「") and _UTTERANCE.search(re.sub(r"\s+", "", body)):
            continue
        if not _WORD.fullmatch(body) or body in ("毫米", "厘米", "公厘", "英寸", "微米"):
            continue
        for key in ("open", "close"):
            start, end = item.span(key)
            for i in range(start, end):
                chunks[i] = ""
    for bullet in _BULLET.finditer(text):
        start, end = bullet.span("mark")
        chunks[start] = ";"
        for i in range(start + 1, end):
            chunks[i] = ""
    return chunks
