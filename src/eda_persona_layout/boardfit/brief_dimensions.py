"""Check a stated dimension against the existing shell, never as a travel limit."""

import re
from decimal import Decimal

from .brief_layout import normalized_chunks

# A declaration must occupy the entire clause. A new requirement, range,
# tolerance or an instruction to enlarge a hole is outside this grammar.
_FIELD = re.compile(
    r"(?:^|(?<=[,;。!?]))"
    r"(?:(?P<ceiling>(?:旧壳|原壳|原外壳)的?(?:元件|器件|零件)?限高)"
    r"|(?:(?:原壳|旧壳|原外壳)的?)?(?:(?P<owner>[A-Z]{1,12}[0-9]{1,8})的?)?"
    r"(?:侧孔|开孔|侧面开孔)的?(?P<axis>宽|高)度?)"
    r"(?:为|是|:|=)?(?P<mm>[0-9]{1,5}(?:\.[0-9]{1,6})?)(?:mm|毫米)(?=$|[,;。!?])",
    re.IGNORECASE,
)
_CEILING = "原壳元件限高"
_APERTURE = {"宽": "原壳侧孔宽度", "高": "原壳侧孔高度"}


def _claims(compact, ref):
    for match in _FIELD.finditer(compact):
        if match["owner"] and match["owner"].casefold() != ref.casefold():
            continue
        field = _CEILING if match["ceiling"] else _APERTURE[match["axis"]]
        yield match, field


def bind_dimensions(spec, ref, text):
    """Add only facts explicitly requested. Existing receipts keep their original schema."""
    if (
        not isinstance(ref, str)
        or not isinstance(text, str)
        or not text
        or len(text) > 4000
        or not re.search(r"高|宽", text)
    ):
        return {}
    compact = "".join(c for part in normalized_chunks(text) for c in part if not c.isspace())
    fields = {key for _, key in _claims(compact, ref)}
    if not fields:
        return {}
    values = dict.fromkeys(fields)
    if spec is not None:
        if _CEILING in fields:
            values[_CEILING] = spec.max_component_height_mm
        if len(spec.side_cutouts) == 1 and spec.side_cutouts[0].designator == ref:
            cut = spec.side_cutouts[0]
            for axis, value in (("宽", cut.width_mm), ("高", cut.height_mm)):
                if _APERTURE[axis] in fields:
                    values[_APERTURE[axis]] = value
    return {"shell_dimensions_v1": values}


def record_dimensions(brief, ref):
    for match, field in _claims(brief.compact, ref):
        brief.record(
            match.span(), field, "measure", "reference", scope="structure", value=float(match["mm"])
        )
        yield match.span()


def dimension_conflicts(facts, scope):
    """Unknown baselines or conflicting readings keep analysis but veto the plan."""
    frozen = facts.get("shell_dimensions_v1", {})
    readings = [row for row in scope["basis"] if row["action"] == "measure"]
    issues = []
    for row in readings:
        field = row["subject"]
        actual = frozen.get(field)
        if actual is None:
            issues.append(f"“{row['text']}”缺少唯一的冻结原壳基准。请核对原壳和侧孔位号。")
        elif Decimal(str(actual)) != Decimal(str(row["value"])):
            issues.append(
                f"“{row['text']}”与冻结原壳不一致。{field}为 {actual} mm。"
                "本次按原壳分析，请核对图纸版次与读数后再比选。"
            )
    if set(frozen) - {row["subject"] for row in readings}:
        issues.append("冻结原壳的尺寸声明缺少原文依据，请核对后重新比选。")
    return issues
