"""Recover the actual sheet connections from a saved single-sheet project."""

from .eprj3 import _parts, schematic_library_geometry
from .eprj3_stream import Eprj3FormatError
from .sch_connectivity import global_name, trace_sheet


def _sheet_graph(design):
    source = design._eprj3_source
    sheet = source.main("SCH_PAGE")
    symbols = {
        b.uuid: next((body.get("title") for _, body in b.active("META")), None)
        for b in source.docs["SCH_PAGE"]
        if b.doc_type == "SYMBOL"
    }
    for kind in ("COMPONENT", "WIRE", "LINE", "JUNCTION", "ATTR"):
        seen = set()
        for uid, body in sheet.active(kind):
            if not uid or uid in seen:
                raise Eprj3FormatError(f"原理图 {kind} 的标识缺失或重复 {uid}")
            seen.add(uid)
            if (
                kind in ("COMPONENT", "LINE", "JUNCTION")
                and body.get("yAxisDirection", "up") != "up"
            ):
                raise Eprj3FormatError(f"原理图 {kind} {uid} 坐标方向无法确认")
    geometry, _ = schematic_library_geometry(design, strict=True)
    ports = []
    mirrored = set()
    parts = []
    for _, body, attrs in _parts(sheet):
        if name := global_name(attrs, symbols.get(attrs.get("Symbol"))):
            ports.append((body, name))
            continue
        if not (ref := attrs.get("Designator")):
            continue
        part = design.get_component(ref)
        if part is None or ref not in geometry:
            raise Eprj3FormatError(f"{ref} 缺少可核对的嵌入符号")
        if body.get("isMirror"):
            mirrored.add(ref)
        # trace_sheet fills in pin assignments. Never let the PCB assignments
        # influence tracing or replace the original component metadata.
        parts.append(part.model_copy(update={"pins": []}))
    anonymous = set()
    issues = []
    nets, lines, labels = trace_sheet(
        sheet, parts, geometry, ports, anonymous, mirrored=mirrored, issues=issues
    )
    expected = {node: n.net_name for n in design.nets for node in n.nodes}
    found = {node: n.net_name for n in nets for node in n.nodes}
    differences = []
    for ref, number in sorted(expected.keys() | found.keys()):
        node = ref, number
        before = expected.get(node)
        actual = found.get(node)
        if before != actual:
            differences.append(
                f"{ref}.{number} PCB {before or '未连接'}，原理图 {actual or '未连接'}"
            )
    if differences or issues:
        raise Eprj3FormatError(" / ".join([*differences, *issues]))
    return {
        "status": "passed",
        "method": "embedded_symbols_and_sheet_geometry",
        "nets": len(nets),
        "connected_pins": len(found),
        "traced_pins": sum(len(p.pins) for p in parts),
        "lines": len(lines),
        "labels": len(labels),
        "rotated": sorted(p.designator for p in parts if p.sch_rotation % 360),
        "mirrored": sorted(mirrored),
    }


def verify_saved_sheet(design):
    """Verify the embedded symbols without falling back to template pin placement."""
    try:
        return _sheet_graph(design)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"原理图引脚校验失败 {exc}") from exc
