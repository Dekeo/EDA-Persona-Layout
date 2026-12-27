"""Build a read-only work list from an already assessed sheet, without inferring any values."""

from collections import Counter, defaultdict
from decimal import Decimal

from .b6_evidence import field_group

_PARTS = ("original", "candidate")


def _needed(field):
    if ".pattern.pads." in field:
        if field.endswith(".net"):
            return "原板网表与实体焊盘对应关系，逐枚核实实际网络"
        if field.endswith((".function", ".role")):
            return "厂商图纸的引脚定义、固定脚用途及原理图符号"
        return "厂商推荐焊盘图和板厂孔表，核对局部原点、旋转与孔型"
    if field.endswith(".pattern.pads"):
        return "逐枚核对厂商焊盘图、引脚定义和原板网表，保留同号实体行"
    if ".pattern.insertion" in field or ".limits.plug_shoulder" in field:
        return "厂商配合剖面与插头止挡位置，核对有效插深和公差"
    if ".pattern" in field:
        return "厂商封装图、安装面与机械固定结构，核对图纸基准"
    if ".fields." in field:
        return "尺寸图的标注、单位与公差，或有基准的实测记录"
    if field.startswith("conditions.tolerances_mm"):
        return "板厂或结构图给出的制造公差"
    if field.startswith("conditions.") or ".limits.plug" in field:
        return "配套插头包络图、金属端极限尺寸和原壳公差"
    if field.startswith("board.") or field in ("board", "copy_binding", "project"):
        return "已关闭的独立工程副本、板框和元件贴装基准"
    if field.startswith(("housing.", "opening.")) or ".limits." in field or field == "opening":
        return "原壳图或实测记录，核对开孔、板边和高度基准"
    if field.startswith("receipts") or field.endswith(".receipt"):
        return "与所选料号对应的本机库几何回执"
    return "厂商图签、订货型号与原始记录的名称和页码"


def _pad_rows(data):
    # Occurrence counts *all* physical rows, including rows with no gaps.
    rows = {}
    for side in _PARTS:
        seen = Counter()
        for index, pad in enumerate(data[side]["pattern"]["pads"]):
            number = pad["number"]
            seen[number] += 1
            rows[f"{side}.pattern.pads.{index}"] = {
                "row": index + 1,
                "number": number,
                "occurrence": seen[number],
            }
    return rows


def _pad_changes(pairs, data):
    """Relate sorted comparisons to the actual input order, never guessing by pin number."""
    for pair in pairs:
        if not pair["differences"]:
            continue
        rows = {}
        for side in _PARTS:
            lands = data[side]["pattern"]["pads"]
            found = [i for i, land in enumerate(lands, 1) if land == pair[side]]
            certain = len(found) == 1 and "association" not in pair["missing"]
            rows[side + "_row"] = found[0] if certain else None
        for key in pair["differences"]:
            change = {"pin": pair["pin"], "key": key, **rows}
            for side in _PARTS:
                land = pair[side]
                change[side] = land is not None if key == "count" else (land or {}).get(key)
            if key in {"x", "y", "width", "height", "drill_mm"}:
                change["unit"] = "mm"
                if all(change[side] is not None for side in _PARTS):
                    a, b = (Decimal(str(change[side])) for side in _PARTS)
                    change["delta"] = str(b - a)
            elif key == "rotation_deg":
                change["unit"] = "°"
            yield change


def _item(kind, issue, data, pads):
    field = issue["field"]
    path = field.split(".")
    value = data
    for part in path:
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            value = None
            break
    side = path[0] if path[0] in _PARTS else "assembly"
    item = {
        "kind": kind,
        "field": field,
        "side": side,
        "group": field_group(field),
        "message": issue["message"],
        "needed_source": _needed(field),
    }
    # Never attach an entire table to an aggregate issue. Calculated limits
    # have no input cell. Keep zero, False and null distinct for actual cells.
    if not isinstance(value, (dict, list)) and ".limits." not in field:
        item["current"] = value
    if side in _PARTS and len(path) >= 3 and path[1] == "fields":
        item["reading"] = data[side]["fields"].get(path[2])
    pad = pads.get(field.rpartition(".")[0])
    if pad:
        item["pad"] = pad
    return item


def evidence_checklist(report, data):
    """Preserve both conflicts and missing evidence for each distinct physical row."""
    travel = report["travel"]
    pads = _pad_rows(data)
    items = [
        _item(kind, issue, data, pads)
        for kind, key in (("blocked", "blockers"), ("missing", "missing"))
        for issue in travel[key]
    ]
    # The interval assessment has one row per (kind, field). A second
    # incompatible pin can refer to that same table. Do not drop its reason.
    notes = defaultdict(dict)
    for finding in report["findings"]:
        if finding.get("pose") == "aligned":
            continue
        kind = "blocked" if finding["kind"] == "blocked" else "missing"
        notes[kind, finding["field"]][finding["message"]] = None
    for item in items:
        group = notes.get((item["kind"], item["field"]), {})
        if extra := [message for message in group if message != item["message"]]:
            item["additional"] = extra
        if (
            item["kind"] == "blocked"
            and item["field"] == "candidate.pattern.pads"
            and (changes := list(_pad_changes(report["pads"], data)))
        ):
            item["pad_changes"] = changes
    catalogue = report["catalogue"] or {}
    return {
        "version": "BoardFit-B6/checklist/1",
        "writable": False,
        **{k: report[k] for k in ("ref", "origin", "models", "sources", "input_sha256")},
        **{k: travel[k] for k in ("status", "unit", "limit_mm", "shortfall_mm", "unverified")},
        "catalogue_verified": catalogue.get("verified"),
        "catalogue_scope": catalogue.get("scope"),
        "part_codes": {side: data["receipts"][side]["code"] for side in _PARTS if data["receipts"]},
        "counts": {
            "blocked": len(travel["blockers"]),
            "missing": len(travel["missing"]),
            "sides": dict(Counter(item["side"] for item in items)),
            "groups": dict(Counter(item["group"] for item in items)),
        },
        "items": items,
    }
