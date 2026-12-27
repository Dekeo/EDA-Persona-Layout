"""Keep catalogue PAD readings separate from drawing and operator evidence.

A library export has no authority to assert the actual board net, the purpose
of a tab, absence of independent features, the local datum or insertion depth.
The unclassified schema exists only on the intake side.
"""

from collections import Counter
from typing import Literal

from pydantic import Field

from ..core.revision_meta import digest
from ..core.units import pcb_mil_to_mm
from .port_records import AnchoredPad, AnchoredPattern, LandPattern, PortRecord, _Strict


class UnclassifiedPattern(AnchoredPattern):
    family: Literal["unclassified"]


class IntakeRecord(PortRecord):
    pattern: AnchoredPattern | UnclassifiedPattern | LandPattern


class Receipt(_Strict):
    code: str = Field(pattern=r"^C[0-9]{1,16}$")
    uuid: str = Field(pattern=r"^[a-f0-9]{32}$")
    geometry_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    pad_ids: list[str] = Field(min_length=1, max_length=128)
    mount_text: str | None
    model: str = Field(max_length=80)


class PairReceipts(_Strict):
    original: Receipt
    candidate: Receipt
    catalogue_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def _receipt(item):
    return Receipt(
        code=item["code"],
        model=item["model"],
        uuid=item["uuid"],
        geometry_sha256=item["geometry_sha256"],
        pad_ids=[r["id"] for r in item["pads"]],
        mount_text=item["mount"],
    )


def _geometry(row):
    def convert(key):
        return round(pcb_mil_to_mm(row[key]), 10)

    return AnchoredPad(
        number=row["pin"],
        x=convert("x"),
        y=convert("y"),
        width=convert("w"),
        height=convert("h"),
        rotation_deg=(360 - row["angle"]) % 360,
        layer=1,
        shape=row["shape"],
        plated=row["plated"],
        hole="none",
    )


def _known(item):
    # Use only the fields checked by eligible(). Retain physical multiplicity.
    return [_geometry(r).model_dump() for r in item["pads"]]


def eligible(item):
    return (
        not item["excerpt"]
        and item["top_only"]
        and len(item["pads"]) in (8, 10)
        and len({v["id"] for v in item["pads"]}) == len(item["pads"])
        and all(
            v["top"]
            and v["shape"] == "RECT"
            and v["diameter"] is None
            and v["slot"] is None
            and v["hole"] is None
            and v["pin"]
            and type(v["plated"]) is bool
            for v in item["pads"]
        )
    )


def _pair(survey, original, candidate):
    if not survey or not survey["full"]:
        raise ValueError("未读取完整本机筛查目录，不能预填或复核回执")
    by_code = {r["code"]: r for r in survey["items"]}
    if original not in by_code or candidate not in by_code or original == candidate:
        raise ValueError("请选择目录中两个不同的料号")
    left, right = by_code[original], by_code[candidate]
    if not eligible(left) or not eligible(right):
        raise ValueError("只读预填限已核对八或十枚顶层无钻孔矩形焊盘的几何回执")
    pair = next((r for r in survey["pairs"] if {r["from"], r["to"]} == {original, candidate}), None)
    return (
        PairReceipts(
            original=_receipt(left),
            candidate=_receipt(right),
            catalogue_sha256=survey["summary"]["catalogue_sha256"],
        ),
        {"original": left, "candidate": right},
        pair,
    )


def _fill_record(record, item):
    record["model"] = item["model"]
    record["pattern"].update(
        family="unclassified",
        name=item["uuid"],
        evidence=f"{item['code']} · 封装几何回执 {item['geometry_sha256']}，原局部坐标从 mil 换算",
        pads=_known(item),
    )
    return IntakeRecord.model_validate(record).model_dump()


def sheet_components(survey):
    """Reusable local readings. The display transformation is never exported."""
    from .b5_intake import blank_sheet

    if not survey["full"]:
        return {}
    return {
        item["code"]: {
            "receipt": _receipt(item).model_dump(),
            "record": _fill_record(blank_sheet()["original"], item),
        }
        for item in survey["items"]
        if eligible(item)
    }


def seed_sheet(survey, original, candidate):
    """Start a worksheet. No reading, family, assignment or confirmation is inferred."""
    from .b5_intake import InspectionSheet, blank_sheet

    links, materials, _ = _pair(survey, original, candidate)
    sheet = blank_sheet()
    sheet.update(origin="catalogue", receipts=links.model_dump())
    for side, item in materials.items():
        sheet[side] = _fill_record(sheet[side], item)
    return InspectionSheet.model_validate(sheet).model_dump()


def curated(survey):
    if not survey["full"]:
        return {}
    items = {r["code"]: r for r in survey["items"]}
    return {
        row["from"] + "-" + row["to"]: seed_sheet(survey, row["from"], row["to"])
        for row in survey["pairs"]
        if eligible(items[row["from"]]) and eligible(items[row["to"]])
    }


def _signature(rows):
    # A field operator may add function, role and net independently. These
    # three values were absent in the geometry rows. All other fields,
    # including identical-number pads and drill metadata, are checked.
    return Counter(
        digest({k: v for k, v in row.items() if k not in {"role", "function", "net"}})
        for row in rows
    )


def verify_links(sheet, survey, add):
    binding = sheet.receipts
    if not binding:
        if sheet.origin == "catalogue":
            add("receipts", "库读数缺料号与几何回执绑定")
        return None
    result = {
        "receipts": binding.model_dump(),
        "verified": False,
        "scope": "仅核对目录、型号、原始 PAD 几何和安装字段。不能确认方向基准、插深、实际网络或独立孔槽。",
    }
    if not survey or not survey["full"]:
        add("receipts", "请指定相同的完整本机筛查目录，尚未与原始几何回执复核")
        return result
    try:
        expected, materials, pair = _pair(survey, binding.original.code, binding.candidate.code)
    except ValueError as exc:
        add("receipts", str(exc), blocked=True)
        return result
    if expected != binding:
        add("receipts", "目录、料号、安装字段或几何回执绑定已变更", blocked=True)
        return result
    consistent = True
    for side, item in materials.items():
        record = getattr(sheet, side)
        if record.model != item["model"]:
            add(side + ".model", f"所选型号与 {item['code']} 的目录记录不一致", blocked=True)
            consistent = False
        if _signature(_known(item)) != _signature([r.model_dump() for r in record.pattern.pads]):
            add(
                side + ".pattern.pads",
                f"{item['code']} 原始 PAD 几何、脚号或数量与回执不符",
                blocked=True,
            )
            consistent = False
        for reason in item["conflicts"]:
            add(side + ".receipt", reason, blocked=True)
    # A verified binding can still be an incompatible fit.
    result["verified"] = consistent
    if pair:
        for reason in pair["conflicts"]:
            if not any(reason.endswith(v) for x in materials.values() for v in x["conflicts"]):
                add("receipts.mount_or_fit", reason, blocked=True)
    elif (a := binding.original.mount_text) and (b := binding.candidate.mount_text) and a != b:
        add("receipts.mount", f"目录安装字段不一致 · {a} / {b}", blocked=True)
    if not pair:
        codes = {binding.original.code, binding.candidate.code}
        record = next(
            (r for r in survey.get("aligned", []) if {r["from"], r["to"]} == codes),
            None,
        )
        if record and not record["raw_equal_except_id"]:
            add(
                "receipts.pad_records",
                "原始 PAD 记录不同，不能按完全同焊盘直接替换。配准结果不更改原始量测值。",
                blocked=True,
            )
    return result
