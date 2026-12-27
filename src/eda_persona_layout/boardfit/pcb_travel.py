"""Exact on-disk PCB travel for the isolated connector exchange.

The existing reader keeps the bytes which were checked against the manifest.
Use their JSON decimal tokens here, not converted points, optional millimetre
metadata, a rounded translation or the layout diff's movement threshold.
"""

from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from math import nextafter

from ..core.units import PCB_MIL_MM, mm_to_pcb_mil, pcb_mil_to_mm
from ..eda.eprj3 import _parts
from ..eda.eprj3_stream import DocumentBlock, parse_stream_line

_MM = Decimal(str(PCB_MIL_MM))
_AXES = ("x", "y")


def _number(value):
    if type(value) not in (Decimal, int):
        raise ValueError("PCB 坐标必须是文件中的数值。")
    n = Decimal(value)
    # Reject pathological tokens rather than silently rounding a bound.
    if not n.is_finite() or abs(n.as_tuple().exponent) > 128 or len(n.as_tuple().digits) > 128:
        raise ValueError("PCB 坐标的精度或范围无效。")
    return n


def _placements(design):
    source = design._eprj3_source
    if not source or not source.read_hashes:
        raise ValueError("缺少冻结 PCB 文件，无法核对原始位移。")
    main = source.main("PCB")
    records = [
        row
        for i, line in enumerate(main._original.split("\n"), 1)
        if (row := parse_stream_line(line, i, exact_numbers=True))
    ]
    block = DocumentBlock("PCB", main.uuid, records)
    if [b.get("unit") for _, b in block.active("CANVAS")] != ["mil"]:
        raise ValueError("需唯一的 PCB 画布且单位为 mil。")
    result = {}
    for uid, part, attrs in _parts(block):
        ref = attrs.get("Designator")
        if not ref or ref in result:
            raise ValueError("PCB 器件缺失位号或位号重复。")
        result[ref] = {
            "id": uid,
            "x": _number(part.get("x")),
            "y": _number(part.get("y")),
            "angle": _number(part.get("angle", 0)),
            "layer": _number(part.get("layerId")),
        }
    if set(result) != {c.designator for c in design.components}:
        raise ValueError("PCB 位号与冻结合成原板不一致。")
    return result


def _xy(part):
    return {key: str(part[key]) for key in _AXES}


def _measure(origin, destination):
    with localcontext() as ctx:
        ctx.prec = 800
        ctx.traps[Inexact] = True
        dx, dy = ((destination[k] - origin[k]) * _MM for k in _AXES)
        return {
            "unit": "mil",
            "mm_per_mil": str(_MM),
            "origin": _xy(origin),
            "destination": _xy(destination),
            "dx_mm": str(dx),
            "dy_mm": str(dy),
            "squared_mm2": str(dx * dx + dy * dy),
        }


def disk_displacement(original, actual, ref):
    left, right = _placements(original), _placements(actual)
    if left.keys() != right.keys() or ref not in left:
        raise ValueError("PCB 器件与冻结基准不一致。")
    for name, before in left.items():
        if name != ref and before != right[name]:
            raise ValueError(f"其他器件 {name} 的 PCB 位置、板面、朝向或实例发生变化。")
    if any(left[ref][k] != right[ref][k] for k in ("id", "angle", "layer")):
        raise ValueError(f"{ref} 的 PCB 实例、板面或朝向发生变化。")
    return {**_measure(left[ref], right[ref]), "unchanged_other_components": len(left) - 1}


def _within(measured, cap):
    return cap is None or Fraction(measured["squared_mm2"]) <= Fraction(str(cap)) ** 2


def check_disk_travel(ref, measured, cap, *, sealed=None):
    if not _within(measured, cap):
        raise ValueError(
            f"{ref} 原始 PCB 位移超出位移上限 {cap:g} mm。"
            f"ΔX {measured['dx_mm']} mm，ΔY {measured['dy_mm']} mm。"
        )
    if sealed is not None and any(measured[k] != sealed[k] for k in ("origin", "destination")):
        raise ValueError(f"{ref} 回读的原始 PCB 坐标与确认位置不一致。")


def native_plan(ref, initial, target, cap, *, original=None, origin_mil=None):
    """Choose the file representation *before* signing and writing a bounded pose.

    Nearest binary division may encode the final decimal just outside the
    user's limit. Step inward on the moved axis only, and require both the
    exact inequality and identical domain coordinates on re-import.
    """
    if original is not None:
        raw = _placements(original)[ref]
    else:
        raw = {k: _number(Decimal(origin_mil[k])) for k in _AXES}
    if any(pcb_mil_to_mm(float(raw[k])) != initial[k] for k in _AXES):
        raise ValueError("原板坐标与原始 PCB 读数不符。")
    moving = [k for k in _AXES if initial[k] != target[k]]
    native = {k: mm_to_pcb_mil(target[k]) if k in moving else float(raw[k]) for k in _AXES}
    for _ in range(4):
        if any(pcb_mil_to_mm(native[k]) != target[k] for k in _AXES):
            break
        encoded = {k: Decimal(str(n)) for k, n in native.items()}
        if any(raw[k] != encoded[k] for k in _AXES if k not in moving):
            break
        measured = _measure(raw, encoded)
        if _within(measured, cap):
            return {k: measured[k] for k in ("unit", "mm_per_mil", "origin", "destination")}
        if len(moving) != 1:
            break
        axis = moving[0]
        native[axis] = nextafter(native[axis], float(raw[axis]))
    raise ValueError(f"{ref} 无法在位移上限内精确回读此 PCB 位置，请更换候选或重新比选。")
