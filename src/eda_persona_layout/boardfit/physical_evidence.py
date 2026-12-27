"""Read-only evidence from the exact generated project consumed by Eprj3IO.

The numeric checks concern the local drawings and copper only. A fully checked
teaching fixture never provides supplier, assembly or manufacturing approval.
"""

from itertools import pairwise

from ..eda.eprj3 import Eprj3IO
from ..eda.saved_pads import Footprints
from ..eda.saved_sheet import verify_saved_sheet
from ..eda.teaching_footprints import teaching_footprint
from ..placement.autorouter import verify_copper_paths
from ..placement.copper_clearance import require_clearance
from .store import verify_saved_sources


def _pending(report, reason):
    report["pending"].append(reason)
    report["counts"]["pending"] = len(report["pending"])
    return report


def _questions(ref, pads, holes):
    if holes:
        return [f"{ref} 需机械图或实测记录确认孔径、位置、公差及安装禁区。"]
    result = []
    # Report gaps in observed numbers only. They do not imply a land exists,
    # nor do they establish the function or location of a missing terminal.
    seen = sorted(
        {
            int(row["number"])
            for row in pads
            if row["number"].isascii() and row["number"].isdigit() and len(row["number"]) <= 3
        }
    )
    for a, b in pairwise(seen):
        if b - a > 1:
            label = f"{ref}.{a + 1}"
            if b - a > 2:
                label += f" 至 {ref}.{b - 1}"
            result.append(f"{label} 在现有编号之间未见实体记录，需查证是否有此脚、功能与位置。")
    for pad in pads:
        key = f"{ref}.{pad['number']}"
        if pad["kind"] == "ep":
            result.append(f"{key} 的 EP 标记来自图纸，需另核裸露焊盘的中心、大小、接网及散热要求。")
        elif pad["net"] is None:
            result.append(f"{key} 盘上未接，尚无依据确定是 NC、机械固定或漏接。")
    result.append(f"{ref} 缺可追溯的实物封装版本及完整脚位、尺寸对照。")
    return result


def _part_evidence(design, link, footprints, assignments, files):
    ref = link.ref
    part = design.get_component(ref)
    spec = teaching_footprint(part)
    sch, pcb = files
    origin = [part.pcb_pos.x, part.pcb_pos.y]
    source = f"{pcb} COMPONENT {link.component_id} → FOOTPRINT {link.footprint_id}"
    names = {number: name for _, number, name in link.pins}
    pad_ids = {number: uid for uid, number in link.pads}
    pads = []
    for land in footprints.pads:
        if land.ref != ref:
            continue
        number = land.number
        logical = number if number in names else None
        if spec:
            definition = spec.pad(number)
            logical, kind = definition.pin, definition.kind
        elif names.get(number, "").strip().upper() == "EP":
            kind = "ep"
        else:
            kind = "signal" if land.net else "unassigned"
        instance = land.placed(part)
        pid = pad_ids[number]
        assignment = f"PAD_NET {link.component_id}/{number}/{pid}"
        if not land.net:
            assignment = f"{assignment} 明确空网" if spec else "未见带网的 PAD_NET"
        pads.append(
            {
                "number": number,
                "id": pid,
                "pin": logical,
                "kind": kind,
                "net": land.net,
                "local_mm": [land.dx, land.dy],
                "center_mm": list(instance.center),
                "size_mm": [land.width, land.height],
                "shape": land.shape,
                "layers": list(instance.layers),
                "drill_mm": land.drill_diameter,
                "source": f"{source} PAD {pid}，{assignment}",
            }
        )
    holes = []
    for hole_ref, drill in footprints.holes:
        if hole_ref != ref:
            continue
        ((pid, number),) = link.pads
        holes.append(
            {
                "id": pid,
                "number": number,
                "kind": "npth",
                "net": None,
                "drill_mm": drill,
                "keepout_radius_mm": part.keepout_radius_mm,
                "local_mm": [0.0, 0.0],
                "center_mm": origin,
                "source": f"{source} PAD {pid}，非金属化圆孔",
            }
        )
    logical = [
        {
            "number": number,
            "name": name,
            "id": uid,
            "net": assignments.get((ref, number)),
            "pads": [p["number"] for p in pads if p["pin"] == number],
            "source": (
                f"{sch} COMPONENT {link.sheet_id} → SYMBOL {link.symbol_id} PIN {uid}，"
                "由符号端点与原理图导线追踪，已对照 PCB"
            ),
        }
        for uid, number, name in link.pins
    ]
    pending = [] if spec else _questions(ref, pads, holes)
    if spec:
        evidence = f"BoardFit 教学定义 eda/teaching_footprints.py v{spec.version}，{source}"
        next_step = "仅供核验教学算法。实物选型需另取准确料号对应的图纸和版本。"
    else:
        evidence = f"本地合成示例 eda/library_synth.py，{source}"
        next_step = (
            "以机械图或实测孔位表核对孔径、孔中心及禁区。"
            if holes
            else "取得准确料号、版本、完整引脚表及推荐焊盘图，核对方向、尺寸和每脚接法。"
        )
    return {
        "status": "pending",
        "physical_verified": False,
        "name": part.name,
        "package": part.package,
        "source": evidence,
        "version": spec.version if spec else None,
        "definition_sha256": spec.digest if spec else None,
        "generation_signature": link.signature,
        "component_id": link.component_id,
        "footprint_uuid": link.footprint_id,
        "symbol_uuid": link.symbol_id,
        "device_uuid": link.device_id,
        "unit": "mm",
        "native_unit": "mil",
        "origin_mm": origin,
        "local_origin_mm": [0.0, 0.0],
        "rotation_deg": part.pcb_rotation,
        "layer": part.layer,
        "installed_height_mm": part.height_mm if "height_mm" in part.model_fields_set else None,
        "logical": logical,
        "pads": pads,
        "holes": holes,
        "pending": pending,
        "next_step": next_step,
    }


def _measure(report, design):
    source = design._eprj3_source
    checks = report["checks"]
    before = source.baseline
    if before is None or not source.read_hashes:
        return _pending(report, "未取得保存文件的独立回读摘要，请重新读取工程。")
    report["file_sha256"] = {p.as_posix(): h for p, h in source.read_hashes.items()}
    checks["saved_sources"] = "failed"
    verify_saved_sources(design)
    checks["saved_sources"] = "passed"
    if source.errors:
        raise ValueError(" / ".join(source.errors))
    for part in before.components:
        if part != design.get_component(part.designator):
            raise ValueError(f"{part.designator} 内存器件与读盘时不一致，请保存副本后重读")
    if (
        len(before.components) != len(design.components)
        or before.nets != design.nets
        or before.board != design.board
        or before.dfm != design.dfm
    ):
        raise ValueError("内存网表、器件、板框或净距规则与读盘时不一致，请重读")
    if (
        source.index.get("metadata", {}).get("nativeParts")
        or source.main("PCB").records[0].body.get("client") != "eda-persona-layout"
        or not any(b.doc_type == "FOOTPRINT" for b in source.docs["PCB"])
    ):
        if claimed := [p.designator for p in design.components if teaching_footprint(p)]:
            raise ValueError("、".join(claimed) + " 缺少匹配的本地教学封装来源")
        return _pending(report, "缺少适用的本地生成库对照。请按原生库版本和实物资料独立复核。")

    checks["footprints"] = "failed"
    design.require_integrity()
    footprints = Footprints.read(design, require_bindings=True)
    footprints.check_generated_kit(design)
    checks["footprints"] = "passed"
    checks["schematic"] = "failed"
    sheet = verify_saved_sheet(design)
    checks["schematic"] = "passed"
    files = tuple(
        next(p.as_posix() for p in source.read_hashes if p.suffix.lower() == suffix)
        for suffix in (".esch2", ".epcb2")
    )
    nets = {node: net.net_name for net in design.nets for node in net.nodes}
    parts = report["parts"]
    for link in footprints.links:
        item = _part_evidence(design, link, footprints, nets, files)
        parts[link.ref] = item
        report["pending"].extend(item["pending"])
    pads = [row for item in parts.values() for row in item["pads"]]
    report["counts"].update(
        logical=sheet["connected_pins"],
        pads=len(pads),
        unconnected=sum(p["net"] is None and p["kind"] != "mechanical" for p in pads),
        mechanical=len(footprints.holes) + sum(p["kind"] == "mechanical" for p in pads),
        holes=len(footprints.holes),
        nc=sum(p["kind"] == "nc" for p in pads),
        ep=sum(p["kind"] == "ep" for p in pads),
        pending=len(report["pending"]),
    )
    checks["copper"] = "failed"
    copper = Eprj3IO.read_copper(design)
    Eprj3IO.verify_offline_routing(design, geometry_only=True)
    if not copper["tracks"]:
        checks["copper"] = "not_run"
        return _pending(report, "未见可核验的实际铜线，布线后重读并校验连通和净距。")
    if before.metadata.get("routing", {}).get("unrouted_pairs"):
        raise ValueError("工程索引仍有未完成连接")
    known = {net.net_name for net in design.nets}
    if any(t["net"] not in known for t in [*copper["tracks"], *copper["vias"]]):
        raise ValueError("铜线或过孔不属于可核实的网络")
    actual = footprints(design)
    verify_copper_paths(design, actual, copper)
    checks["copper"] = "passed"
    checks["clearance"] = "failed"
    report["clearance"] = require_clearance(
        design, actual, copper, corner_radius_mm=footprints.corner_radius_mm
    )
    checks["clearance"] = "passed"
    checks["saved_sources"] = "failed"
    verify_saved_sources(design)
    checks["saved_sources"] = "passed"
    for item in parts.values():
        if not item["pending"]:
            item["status"] = "verified_fixture"
    if parts and not report["pending"]:
        report["status"] = "verified_fixture"
    return report


def inspect_physical(pcb):
    """Compare a saved generated board with its two embedded library copies.

    Use only with a fresh Eprj3IO.read result. Missing evidence stays unknown.
    The only possible success here is restricted to fictional teaching fixtures.
    """
    report = {
        "status": "pending",
        "physical_verified": False,
        "scope": ("核对本机保存图纸、教学定义与双层线段。实物封装、原生 DRC、装配和安全未验。"),
        "coordinates": (
            "局部原点为封装实例原点，X 向右、Y 向上。底层先镜像局部 X，再逆时针旋转。"
            "PCB 每 mil 为 0.0254 mm，原理图每单位为 0.254 mm。"
        ),
        "count_basis": (
            "逻辑数为接网的原理图端点。实体数含未接金属焊盘和金属固定片，排除非金属化孔。"
            "未接数排除机械件。机械数含固定片和非金属化孔。待核按问题逐项计。"
        ),
        "counts": dict.fromkeys(
            ("logical", "pads", "unconnected", "mechanical", "holes", "nc", "ep", "pending")
        ),
        "checks": dict.fromkeys(
            ("saved_sources", "footprints", "schematic", "copper", "clearance", "real_package"),
            "not_run",
        ),
        "errors": [],
        "pending": [],
        "parts": {},
        "file_sha256": {},
    }
    source = getattr(pcb, "_eprj3_source", None)
    if source is None or not source.docs.get("PCB"):
        return _pending(report, "未读到盘上 PCB，请从独立保存的工程副本重新读取。")
    try:
        return _measure(report, pcb)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, IndexError) as exc:
        report["status"] = "conflict"
        report["errors"].append(str(exc))
        for item in report["parts"].values():
            item["status"] = "conflict"
        return report
