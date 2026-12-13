"""A local CNY estimate. Keep Decimal through aggregation, round invoiced lines to fen."""

from collections import defaultdict
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, localcontext
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..core.models import CircuitDesign
from ..core.revision_meta import assembly_status

Amount = Annotated[Decimal, Field(ge=0, max_digits=22, decimal_places=12, allow_inf_nan=False)]
Quantity = Annotated[int, Field(strict=True, gt=0, le=10**12)]
CENT = Decimal("0.01")


class PriceQuote(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    lcsc_part: str = Field(min_length=1)
    source: str = Field(min_length=1)
    currency: Literal["CNY"]
    valid_until: date
    tiers: list[tuple[Quantity, Amount]] = Field(min_length=1)
    moq: Quantity
    pack_multiple: Quantity

    @model_validator(mode="after")
    def distinct_tiers(self):
        if len({qty for qty, _ in self.tiers}) != len(self.tiers):
            raise ValueError("同一料号的阶梯起量不能重复")
        self.tiers.sort()
        return self


class CostInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    board_count: Quantity = 10
    spare_ratio: Amount = Decimal(0)
    price_table: list[PriceQuote] = Field(default_factory=list)
    dnp_refs: list[str] = Field(default_factory=list)
    pcb_unit_cost: Amount | None = None
    setup_cost: Amount | None = None
    smt_point_cost: Amount | None = None
    as_of_date: date = Field(default_factory=date.today)


def population(design: CircuitDesign, dnp_refs=()) -> dict[str, str]:
    """One fitted/DNP policy shared by assembly, pricing, BOM and pick-and-place."""
    statuses = {}
    manual = set(design.metadata.get("manual_refs", []))
    for part in design.components:
        ref = part.designator
        if ref in statuses or not ref.strip():
            raise ValueError(f"位号重复或为空 {ref}")
        status = assembly_status(part, design.metadata)
        extra = part.model_extra or {}
        if status != "mounting_hole" and ref in dnp_refs:
            status = "dnp"
        if status == "fitted" and (
            ref in manual
            or extra.get("assembly") in ("manual", "tht", "hand_insert")
            or extra.get("assembly_status") in ("manual", "tht", "hand_insert")
            or part.package.upper().startswith(("TH_", "TH-", "THT", "DIP-", "HDR-TH", "CONN-TH"))
        ):
            status = "manual"
        statuses[ref] = status
    if set(dnp_refs) - statuses.keys():
        raise ValueError("DNP 包含本版不存在的位号")
    return statuses


def part_number(design, part):
    resolved = design.metadata.get("lcsc_resolution", {}).get(part.designator, {})
    return resolved.get("lcsc_id") or part.lcsc_part or ""


def _money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def calculate_cost(design: CircuitDesign, **kwargs) -> dict:
    """Return Decimal amounts. JSON callers serialize these as decimal strings."""
    options = CostInputs.model_validate(kwargs)
    with localcontext() as ctx:
        ctx.prec = 64
        return _estimate(design, options)


def _estimate(design, options):
    quotes = {q.lcsc_part: q for q in options.price_table}
    if len(quotes) != len(options.price_table):
        raise ValueError("同一料号只能选择一份有效报价")
    count = options.board_count
    statuses = population(design, options.dnp_refs)
    groups = defaultdict(list)
    for part in design.components:
        ref = part.designator
        status = statuses[ref]
        if status != "mounting_hole":
            number = part_number(design, part)
            groups[number or f"未指定料号/{ref}", status == "dnp"].append(ref)
    lines, missing = [], []
    subtotal = Decimal("0.00")
    for (number, dnp), refs in sorted(groups.items()):
        need = 0 if dnp else len(refs) * count
        spare = int((need * (1 + options.spare_ratio)).to_integral_value(rounding=ROUND_CEILING))
        quote = quotes.get(number)
        line = {
            "lcsc_part": number,
            "refs": sorted(refs),
            "status": "dnp" if dnp else "fitted",
            "qty_per_board": 0 if dnp else len(refs),
            "raw_need": need,
            "with_spare": spare,
            "smt_points": sum(statuses[r] == "fitted" for r in refs) * count,
            "purchase_qty": 0 if dnp else None,
            "unit_price": None,
            "subtotal": Decimal("0.00") if dnp else None,
        }
        lines.append(line)
        if dnp:
            continue
        if quote:
            multiple = quote.pack_multiple
            quantity = (max(spare, quote.moq) + multiple - 1) // multiple * multiple
            line.update(quote.model_dump(mode="json", exclude={"tiers"}), purchase_qty=quantity)
            tier = next((t for t in reversed(quote.tiers) if quantity >= t[0]), None)
            if quote.valid_until < options.as_of_date:
                line.update(price_status="expired", action="报价已过期，请更新")
            elif tier:
                minimum, price = tier
                amount = _money(quantity * price)
                line.update(
                    price_status="valid", tier_min_qty=minimum, unit_price=price, subtotal=amount
                )
                subtotal += amount
                continue
        if "price_status" not in line:
            line.update(price_status="missing", action="请补充料号及适用的阶梯价")
        missing.append(number)

    points = sum(row["smt_points"] for row in lines)
    fees = {}
    for key, qty in (("pcb_unit_cost", count), ("setup_cost", 1), ("smt_point_cost", points)):
        price = getattr(options, key)
        amount = None if price is None and qty else _money((price or Decimal(0)) * qty)
        fees[key] = {"quantity": qty, "unit_price": price, "subtotal": amount}
        if amount is not None:
            subtotal += amount
    missing_fees = [key for key, fee in fees.items() if fee["subtotal"] is None]
    complete = not missing and not missing_fees and bool(design.components)
    return {
        "currency": "CNY",
        "as_of_date": options.as_of_date.isoformat(),
        "board_count": count,
        "spare_ratio": options.spare_ratio,
        "population": statuses,
        "lines": lines,
        "smt_points": points,
        "fees": fees,
        "missing_fees": missing_fees,
        "missing_or_expired_parts": missing,
        "known_subtotal": subtotal,
        "complete": complete,
        "grand_total": subtotal if complete else None,
        "per_board": _money(subtotal / count) if complete else None,
        "note": "仅供估算，不含税费、运费、手插工费与外壳。仅导出，不自动下单。替代料须另行确认改板。",
    }
