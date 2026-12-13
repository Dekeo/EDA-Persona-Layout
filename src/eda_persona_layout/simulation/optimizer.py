"""Bounded standard-value search. Every reported frequency comes from a batch."""

from itertools import product
from math import isclose

from pydantic import Field, model_validator

from ..core.passives import passive_si
from ..core.revision_meta import RevisionError, StrictModel
from .extract import SubcircuitSpec
from .runner import Sweep

E24 = {
    10,
    11,
    12,
    13,
    15,
    16,
    18,
    20,
    22,
    24,
    27,
    30,
    33,
    36,
    39,
    43,
    47,
    51,
    56,
    62,
    68,
    75,
    82,
    91,
}


class SimulationRequest(StrictModel):
    refs: list[str] = Field(min_length=2, max_length=10)
    input_net: str
    output_net: str
    ground_net: str = "GND"
    load_confirmed: bool = False
    load_ohm: float | None = Field(default=None, gt=0, le=1e15)
    target_hz: float | None = Field(default=None, ge=1e-6, le=1e12)
    candidates: list[str] = Field(default_factory=list, max_length=24)
    capacitor_candidates: list[str] = Field(default_factory=list, max_length=24)
    locked_refs: list[str] = Field(default_factory=list, max_length=2)
    r_min_ohm: float = Field(default=0.001, gt=0)
    r_max_ohm: float = Field(default=1e10, gt=0)
    c_min_f: float = Field(default=1e-15, gt=0)
    c_max_f: float = Field(default=1, gt=0)
    nominal_pct: float = Field(default=1, ge=0, le=100)
    r_tol_pct: float = Field(default=1, ge=0, lt=100)
    c_tol_pct: float = Field(default=5, ge=0, lt=100)
    tolerance_pct: float = Field(default=3, ge=0, le=100)
    sweep: Sweep = Field(default_factory=Sweep)

    @model_validator(mode="after")
    def validate_search(self):
        if not set(self.locked_refs) <= set(self.refs):
            raise ValueError("只能锁定所选阻容位号。")
        if (self.candidates or self.capacitor_candidates) and self.target_hz is None:
            raise ValueError("筛选候选值需要目标截止频率。")
        if max(1, len(self.candidates)) * max(1, len(self.capacitor_candidates)) > 24:
            raise ValueError("每次最多 24 个阻容组合。")
        if self.r_min_ohm > self.r_max_ohm or self.c_min_f > self.c_max_f:
            raise ValueError("阻容范围下限不能高于上限。")
        return self

    def selection(self):
        return self.model_dump(
            include={"refs", "input_net", "output_net", "ground_net", "load_confirmed", "load_ohm"}
        )


def _standard(value):
    # Match two significant digits without silently rounding a custom value to E24.
    mantissa, _ = f"{value:.14e}".split("e")
    scaled = float(mantissa) * 10
    return round(scaled) in E24 and isclose(scaled, round(scaled), rel_tol=1e-12)


def choices(spec: SubcircuitSpec, req: SimulationRequest):
    """Keep original labels for the exact value-only change plan."""
    if not req.candidates and not req.capacitor_candidates:
        return
    rs, cs = req.candidates or [None], req.capacitor_candidates or [None]
    for r_label, c_label in product(rs, cs):
        try:
            r = passive_si("resistor", r_label) if r_label is not None else spec.r_ohm
            c = passive_si("capacitor", c_label) if c_label is not None else spec.c_f
        except ValueError as exc:
            raise RevisionError("unparseable_value", "候选值必须为纯阻容数值及单位。") from exc
        changes = {}
        if r != spec.r_ohm:
            changes[spec.r_ref] = r_label.strip()
        if c != spec.c_f:
            changes[spec.c_ref] = c_label.strip()
        reason = ""
        if set(changes).intersection(req.locked_refs):
            reason = "违反器件锁定"
        elif not (req.r_min_ohm <= r <= req.r_max_ohm and req.c_min_f <= c <= req.c_max_f):
            reason = "超出允许取值范围"
        elif (r_label and not _standard(r)) or (c_label and not _standard(c)):
            reason = "不属于 E24 标准系列"
        yield {"r_ohm": r, "c_f": c, "changes": changes, "reason": reason}


def _assess(spec, metrics, req, measure):
    hz = metrics["cutoff_hz"]
    error = abs(hz - req.target_hz)
    pct = 100 * error / req.target_hz
    corners = []
    for dr, dc in product((-1, 1), repeat=2):
        r = spec.r_ohm * (1 + dr * req.r_tol_pct / 100)
        c = spec.c_f * (1 + dc * req.c_tol_pct / 100)
        corner = spec.model_copy(update={"r_ohm": r, "c_f": c})
        cutoff = measure(corner)["cutoff_hz"]
        corners.append({"r_ohm": r, "c_f": c, "cutoff_hz": cutoff, "r_sign": dr, "c_sign": dc})
    values = [v["cutoff_hz"] for v in corners]
    return {
        "cutoff_hz": hz,
        "abs_error_hz": error,
        "rel_error_pct": pct,
        "nominal_pass": pct <= req.nominal_pct,
        "corners": corners,
        "min_hz": min(values),
        "max_hz": max(values),
        "tolerance_pass": all(
            abs(v - req.target_hz) * 100 <= req.target_hz * req.tolerance_pct for v in values
        ),
    }


def evaluate_candidates(
    spec: SubcircuitSpec, req: SimulationRequest, before: dict, measure, *, options=None
) -> dict:
    trials, excluded = [], []
    for choice in choices(spec, req) if options is None else options:
        if choice["reason"]:
            excluded.append(choice)
            continue
        trial = spec.model_copy(update={k: choice[k] for k in ("r_ohm", "c_f")})
        after = measure(trial)
        trials.append(
            {**choice, "before": before, "after": after, **_assess(trial, after, req, measure)}
        )
    trials.sort(key=lambda t: (t["abs_error_hz"], len(t["changes"])))
    message = ""
    for i, row in enumerate(trials):
        row["recommended"] = i == 0 and row["nominal_pass"]
        if not row["nominal_pass"]:
            row["reason"] = "超出标称误差"
        elif i:
            row["reason"] = (
                "标称误差较大"
                if row["abs_error_hz"] > trials[0]["abs_error_hz"]
                else "同误差，优先更少改动或靠前方案"
            )
    if trials:
        best = trials[0]
        if not any(t["nominal_pass"] and t["tolerance_pass"] for t in trials):
            message = (
                f"无同时满足标称和全容差的候选。最接近目标的标称偏差为 "
                f"{best['abs_error_hz']:.3g} Hz（{best['rel_error_pct']:.3g}%）。"
            )
    elif excluded:
        message = "全部候选因锁定、取值范围或标准系列限制被剔除。"
    return {
        "assessment": _assess(spec, before, req, measure),
        "candidates": trials,
        "excluded": excluded,
        "message": message,
    }
