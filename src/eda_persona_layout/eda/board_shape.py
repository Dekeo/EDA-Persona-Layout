"""Physical limits of the one rectangular PCB outline BoardFit can edit."""

from math import isfinite

from ..core.models import ComponentSpec, Point2D
from ..core.units import pcb_mil_to_mm
from .eprj3_stream import Eprj3FormatError


def require_unique_records(block, kinds):
    """Only active objects participate. A tombstone may legitimately reuse an ID."""
    seen = set()
    for rec in block.records:
        kind = rec.header["type"]
        if kind not in kinds or rec.is_tombstone or rec.body is None:
            continue
        uid = rec.header.get("id")
        if type(uid) not in (str, int) or not str(uid).strip():
            raise Eprj3FormatError(f"{block.doc_type} {kind} 记录缺少有效 ID")
        key = (kind, str(uid))
        if key in seen:
            raise Eprj3FormatError(f"{block.doc_type} {kind} 记录 ID 重复，无法确定活动图元")
        seen.add(key)


def copper_text(block):
    for _, row in block.active("STRING"):
        if row.get("layerId") in (1, 2, 12) and row.get("text"):
            return True
    return any(
        row.get("layerId") in (1, 2, 12) and (row.get("keyVisible") or row.get("valueVisible"))
        for _, row in block.active("ATTR")
    )


def corner_radius(block):
    """An extra contour or a router slot changes which copper has support."""
    outlines = [body for _, body in block.active("POLY") if body.get("layerId") == 11]
    if len(outlines) != 1 or any(
        row.get("layerId") == 11
        for kind in ("LINE", "ARC", "FILL")
        for _, row in block.active(kind)
    ):
        raise ValueError("存在附加板框或槽线，仅支持一个矩形或圆角矩形板框，请在原生编辑器复核")
    path = outlines[0].get("path")
    if (
        not isinstance(path, list)
        or len(path) not in (5, 6, 7)
        or path[0] != "R"
        or any(type(n) not in (int, float) or not isfinite(n) for n in path[1:])
        or min(path[3:5]) <= 0
        or (len(path) > 5 and path[5] % 360)
    ):
        raise ValueError("板框尺寸、类型或旋转不支持离线复验")
    radius = path[6] if len(path) == 7 else 0
    if not 0 <= radius <= min(path[3:5]) / 2:
        raise ValueError("板框圆角半径超出宽高允许范围")
    return pcb_mil_to_mm(radius)


def mechanical_pads(block):
    """Standalone round, named NPTHs have no schematic symbol or footprint.

    Never invent a designator for an anonymous hole. Footprints.read verifies
    all board-level PADs before BoardFit can route or accept a project.
    """
    for _, pad in block.active("PAD"):
        ref = pad.get("num")
        hole = pad.get("hole")
        if (
            not isinstance(ref, str)
            or not ref.strip()
            or pad.get("plated") is not False
            or pad.get("layerId") != 12
            or pad.get("netName")
            or not isinstance(hole, dict)
            or hole.get("holeType") != "ROUND"
            or any(
                type(v) not in (int, float) or not isfinite(v)
                for v in (
                    pad.get("centerX"),
                    pad.get("centerY"),
                    hole.get("width"),
                    hole.get("height"),
                )
            )
            or hole["width"] <= 0
            or abs(hole["width"] - hole["height"]) > 1e-4
        ):
            continue
        yield ref, pad


def mechanical_part(ref, pad):
    diameter = pcb_mil_to_mm(pad["hole"]["width"])
    return ComponentSpec(
        designator=ref,
        name="NPTH",
        package=f"NPTH-{diameter:g}",
        role="mounting_hole",
        sch_pos=Point2D(x=0, y=0),
        height_mm=0,
        width_mm=diameter,
        footprint_depth_mm=diameter,
        pcb_pos=Point2D(x=pcb_mil_to_mm(pad["centerX"]), y=pcb_mil_to_mm(pad["centerY"])),
    )


def outline_radius(design):
    source = getattr(design, "_eprj3_source", None)
    if source:
        try:
            return corner_radius(source.main("PCB"))
        except ValueError:
            # Preview the bounding box only. Footprints.read checks the actual
            # contour without this fallback before any candidate can be made.
            return None
    if design.metadata.get("reference_layout") in ("breath555", "breath555_ring"):
        return min(1, design.board.width_mm / 4, design.board.height_mm / 4)
    return 0
