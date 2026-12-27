"""Locate worksheet evidence gaps without inferring measurements from a drawing or receipt."""

from .port_fit import TOLERANCES
from .port_records import SCALE, AnchoredPattern, pad_gaps, unit_code

# Project integrity, fitting in an assembly, and plate-to-pad contact are separate
# checks. A geometry study must not imply they were verified.
UNVERIFIED = (
    "真实器件身份、厂商图纸与旧壳实测",
    "移动后的焊盘接触、铜线、布线净距与邻件",
    "插拔扫掠、线缆包胶、原生 ERC / DRC 和实物装配",
)


def _reading_gaps(side, record, row):
    """Preserve the actual edit target, including a bad correction of a valid number."""
    field = side + ".fields." + row["key"]
    if not row["confirmed"]:
        yield field + ".confirmed", "请对照原始标注，逐项确认读数"
    if not row["annotation"] and not row["region"]:
        yield field + ".annotation", "补标注或图纸位置"
    if row["method"] == "mock":
        yield field + ".method", "用实测或可追溯的图纸替换模拟读数"
    number = "corrected" if row["corrected"] is not None else "raw"
    unit = unit_code(row["unit"])
    if unit not in SCALE or unit != unit_code(record.unit):
        yield field + ".unit", "核对图纸和读数的单位，支持 mm、mil 或 in"
    elif row["mm"] is None:
        yield field + "." + number, "、".join(row["problems"]) or "补原始尺寸"
    if row["tolerance_mm"] is None:
        yield field + ".tolerance", "补制造公差，不能以标称值替代"


def _specific_fields(sheet, profiles):
    cond = sheet.conditions
    if not cond or not cond.evidence:
        yield "conditions.evidence", "补原壳公差与插头包络的来源"
    for key in sorted(TOLERANCES):
        if not cond or cond.tolerances_mm.get(key) is None:
            yield "conditions.tolerances_mm." + key, "补原壳对应的制造公差"
    if not cond or cond.projection_limit_mm is None:
        yield "conditions.projection_limit_mm", "补允许伸出和内缩的限值"
    if not cond or cond.min_tip_length_mm is None:
        yield "conditions.min_tip_length_mm", "补金属端最短长度"
    for key, label in (("width_mm", "宽"), ("height_mm", "高"), ("depth_mm", "长")):
        if not cond or not cond.plug or getattr(cond.plug, key) is None:
            yield "conditions.plug." + key, "补插头金属端最大" + label + "度"
    for side, profile in profiles.items():
        record = getattr(sheet, side)
        if not record.model:
            yield side + ".model", "填写选用型号"
        if not record.source.name:
            yield side + ".source.name", "补厂商图纸或人工量测记录的名称"
        if not record.confirmed:
            yield side + ".confirmed", "确认型号、量测基准和来源"
        if not record.drawing_model:
            yield side + ".drawing_model", "对照图签填写图纸型号"
        pat = record.pattern
        prefix = side + ".pattern."
        for key, label in (
            ("insertion_mm", "有效插深"),
            ("insertion_tolerance_mm", "插深公差"),
            ("insertion_evidence", "插深与止挡依据"),
            ("evidence", "封装与固定脚证据"),
        ):
            if getattr(pat, key, None) in (None, "", "?"):
                yield prefix + key, "补" + label
        if not pat.confirmed:
            yield prefix + "confirmed", "核对封装基准与实体焊盘"
        if isinstance(pat, AnchoredPattern):
            for index, pad, key, name in pad_gaps(pat):
                yield (
                    f"{prefix}pads.{index}.{key}",
                    f"第 {index + 1} 枚焊盘 · 脚号 {pad.number}，补{name}依据",
                )
        for key, check in profile["structure_checks"].items():
            if check["count"] is None:
                yield prefix + key, "核对" + check["label"] + "，未知不能按无此结构处理"
        for row in profile["rows"]:
            if row["problems"]:
                yield from _reading_gaps(side, record, row)


def evidence(sheet, profiles, findings):
    """Keep known conflicts even if another independent quantity is missing."""
    missing = dict(_specific_fields(sheet, profiles))
    blocked = {}
    for side in profiles:
        pat = getattr(sheet, side).pattern
        if (
            isinstance(pat, AnchoredPattern)
            and pat.insertion_mm is not None
            and pat.insertion_tolerance_mm is not None
            and pat.insertion_tolerance_mm >= pat.insertion_mm
        ):
            blocked[side + ".pattern.insertion_tolerance_mm"] = "有效插深扣除公差后必须大于 0 mm"
    for problem in findings:
        field = problem["field"]
        # The independent two-axis pose may move toward or away from the
        # board edge. Re-evaluate its constraints at the actual fixed depth.
        if problem.get("pose") == "aligned":
            continue
        if problem["kind"] == "blocked":
            blocked.setdefault(field, problem["message"])
            continue
        if field in {"project", "identity", "copy_binding", "conditions"}:
            # These general reminders do not locate an adjustable measurement.
            continue
        side, _, key = field.partition(".")
        if side in profiles:
            record = getattr(sheet, side)
            if (
                key == "pattern"
                and isinstance(record.pattern, AnchoredPattern)
                and (
                    any(name.startswith(field + ".") for name in missing)
                    or any(name.startswith(field + ".") for name in blocked)
                )
            ):
                continue
            if key == "model" and (
                not record.confirmed
                or not record.drawing_model
                or record.drawing_model != record.model
            ):
                continue
            if key == "source" and not record.source.name:
                continue
        if side in profiles and key in getattr(sheet, side).fields:
            field = f"{side}.fields.{key}"
            if any(k.startswith(field + ".") for k in missing):
                continue
        missing.setdefault(field, problem["message"])
    return missing, blocked


def field_group(field):
    if ".pattern.pads" in field:
        return "引脚与网络"
    if ".pattern" in field:
        return "封装与插深"
    if ".fields." in field:
        return "图纸与读数"
    if field.startswith("conditions.") or ".limits.plug" in field:
        return "插头与公差"
    if field.split(".")[0] in ("board", "opening", "housing") or ".limits." in field:
        return "原板与原壳"
    return "身份与来源"
