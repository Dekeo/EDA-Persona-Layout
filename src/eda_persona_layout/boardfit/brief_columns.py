"""Preserve row and column positions in pasted permission sheets.

A heading such as 允许写入副本 is a question, not a signature. Match the
answer in that column of each record. Do not silently repair a short row.
"""

import re
from dataclasses import dataclass

from .brief_decisions import _CELL_LABEL

_LABEL = re.compile(_CELL_LABEL)
_RULE = re.compile(r":?-{2,}:?")
_YES = re.compile(
    r"(?:是|有|1|√|✓|✔|☑|(?:已|已经)?(?:授权|批准|允许|同意|通过|放行|许可|获批|准许)|(?i:true|yes))"
)
_NO = re.compile(
    r"(?:否|无|0|×|✗|❌|❎|拒绝|禁止|撤回|已撤销|只读|不允许|不许可|未授权|不同意|未批准|不批准|不通过|(?i:no|false))"
)
_NAME = re.compile(
    r"(?:审核人|经办人|申请人|审批人|签字人|姓名|采购|原件|报告|批次|部门|项目|物料|编号|工单|日期|方案|备注)"
)
_ACTION = re.compile(r"(?:操作|动作|事项|申请事项|操作项|项目|变更项|执行项|操作内容)")
_RESULT = re.compile(
    r"(?:(?:审批|审核|签批|批准|处理|许可|授权)?(?:结果|意见|状态|结论|决定)|"
    r"是否(?:同意|授权|批准|允许|通过)|批准|许可|审批|授权|权限)"
)
_OTHER = re.compile(r"(?:采购|投产|生产|报告|原件|原图|原工程)(?:批准|许可|审批|授权|权限|写入)?")
_APPROVER = re.compile(r"(?:审批人|批准人|签批人|审批方|签字人|授权人)")


@dataclass(frozen=True)
class Cell:
    start: int
    end: int
    value: str


@dataclass(frozen=True)
class Vote:
    label: Cell
    answer: Cell | None
    start: int
    end: int
    other: tuple[int, int] | None = None
    signers: tuple[Cell, ...] = ()


def _columns(value, offset, bordered):
    if bordered and value.startswith("|") and value.endswith("|"):
        value, offset = value[1:-1], offset + 1
    cells = []
    for part in value.split("|"):
        cells.append(Cell(offset, offset + len(part), part))
        offset += len(part) + 1
    return cells


def _tables(compact):
    """Contiguous runs only. The header establishes whether outer bars are borders."""
    rows = []
    for line in re.finditer(r"[^;。!?]+", compact):
        raw = line[0]
        if "|" not in raw:
            if rows:
                yield rows
                rows = []
            continue
        if not rows:
            bordered = raw.startswith("|") and raw.endswith("|")
        rows.append(_columns(raw, line.start(), bordered))
    if rows:
        yield rows


def _cross_readings(header, row, signers):
    """Rows listing an operation and a verdict can have intervening columns."""
    for i, field in enumerate(header):
        if not _ACTION.fullmatch(field.value) or i >= len(row):
            continue
        label = row[i]
        for j, result in enumerate(header):
            if not _RESULT.fullmatch(result.value):
                continue
            if len(row) != len(header):
                yield Vote(label, None, row[0].start, row[-1].end)
                continue
            value = row[j]
            other = None
            if i + 1 < len(row) and _OTHER.fullmatch(header[i + 1].value):
                other = (label.start, row[i + 1].end)
            yield Vote(
                label,
                value,
                min(label.start, value.start),
                max(label.end, value.end),
                other,
                signers,
            )


def columns(compact):
    """Keep the operation and its actual answer in either table orientation.

    A two-cell label/value pair is a horizontal form and stays with the
    field reader. A Markdown separator is metadata, never a decision.
    """
    if "|" not in compact:
        return
    for header, *rows in _tables(compact):
        if len(header) < 2 or any(
            _YES.fullmatch(c.value) or _NO.fullmatch(c.value) for c in header
        ):
            continue
        separator = bool(rows) and all(_RULE.fullmatch(c.value) for c in rows[0])
        if separator:
            rows.pop(0)
        elif not any(_NAME.match(c.value) for c in header) and len(rows) < 1:
            continue
        party_slots = [i for i, h in enumerate(header) if _APPROVER.fullmatch(h.value)]
        for row in rows or [[]]:
            signers = tuple(row[i] for i in party_slots if len(row) == len(header) and row[i].value)
            yield from _cross_readings(header, row, signers)
            for i, cell in enumerate(header):
                if cell.value in ("操作", "签字", "权限", "许可", "授权"):
                    continue
                value = row[i] if len(row) == len(header) else None
                end = value.end if value else row[-1].end if row else cell.end
                yield Vote(cell, value, cell.start, end, signers=signers)


_DENY = re.compile(r"(?P<deny>.+)")
_WAIT = re.compile(r"(?P<deferred>.+)")


def decisions(compact):
    """Each result has a label and a contiguous span through its actual value."""
    for vote in columns(compact):
        if not _LABEL.fullmatch(vote.label.value):
            continue
        if re.search(r"原(?:始)?(?:件|工程|文件|项目|图纸)", vote.label.value) and not re.search(
            r"副本|拷贝|另存", vote.label.value
        ):
            continue
        value = vote.answer
        if value and _YES.fullmatch(value.value):
            yield vote, None
            continue
        status = _DENY if value and _NO.fullmatch(value.value) else _WAIT
        yield vote, status.fullmatch(compact, vote.start, vote.end)


def decision_field(word):
    return bool(_LABEL.fullmatch(word) or _ACTION.fullmatch(word))
