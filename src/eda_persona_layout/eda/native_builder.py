"""Build a linked schematic and PCB in a private folder-project session."""

import csv
import json
import math
import os
import re
import shutil
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile, is_zipfile

from ..core.mcu import pin_matches, pinout
from ..core.models import NetLabel, Point2D, WireSegment
from ..core.revision_meta import read_revision_meta, sha256
from ..core.units import (
    mm_to_pcb_mil,
    mm_to_sch_unit,
    oriented_offset,
    pcb_mil_to_mm,
    sch_unit_to_mm,
)
from ..persona.schematic_restyler import _place
from ..placement.autorouter import Pad, repair_connections, route_board
from ..placement.silkscreen import plan_silkscreen
from ..placement.solver import PhysicsEnclosurePlacer
from .cli_bridge import LcedaCliBridge, discover_lceda_executable
from .eprj3 import EXT, Eprj3IO, _outline_path, publish_files
from .eprj3 import saved_copper as _saved_copper
from .eprj3_stream import parse_document_blocks, serialize_document_blocks
from .lcsc_resolver import resolve_parts


def _script(name):
    return (Path(__file__).with_name("native") / f"{name}.js").read_text(encoding="utf-8")


def _activate(session, index, category, *, need_project_id=False):
    profile = json.loads(index.read_bytes())["profile"]
    (uid,) = profile[category]
    return session.invoke(
        """
        // A fresh headless renderer can accept invoke before the project bus is ready.
        // Requesting the full project tree in that window can hang indefinitely.
        for (let attempt=0; attempt<120; attempt++) {
            if (await eda.dmt_Project.getReadyState() === "ready" &&
                await eda.dmt_Project.waitForReady(undefined,3000)) {
                const tab=await eda.dmt_EditorControl.openDocument(input.uid);
                if (tab && await eda.dmt_EditorControl.activateDocument(tab) &&
                    await eda.dmt_EditorControl.waitForDocumentReady(tab)) {
                    if (!input.needProjectId) return true;
                    const project=await eda.dmt_Project.getCurrentProjectInfo();
                    if (project?.uuid) return project.uuid;
                }
            }
            await new Promise(resolve => setTimeout(resolve,250));
        }
        throw Error('Could not activate document ' + input.uid);
    """,
        {"uid": uid, "needProjectId": need_project_id},
    )


def export_schematic_pins(index: Path, bridge: LcedaCliBridge):
    """Read the editor's derived netlist after both readiness barriers."""
    with bridge.headless(index) as session:
        _activate(session, index, "sheets")
        data = json.loads(
            session.invoke(
                """
            const state=await eda.sch_Document.waitForAllDocsConsistent();
            if (!state.ok) throw Error("Schematic not consistent: "+JSON.stringify(state));
        """
                + session.generate_netlist_export_js()
            )
        )
    result = {}
    for component in data["components"].values():
        ref = component["props"]["Designator"]
        for number, pin in component["pinInfoMap"].items():
            key = (ref, str(number))
            if key in result:
                raise ValueError(f"Duplicate netlist pin {ref}.{number}")
            result[key] = pin["net"] or ""
    if not result:
        raise ValueError("Client returned no schematic pins")
    return result


def _native_stub_units(profile, spacing_factor):
    """Keep wire tips on the schematic grid within the space reserved by the packer."""
    cells = profile.min_pin_stub_mm * spacing_factor / profile.grid_mm
    return mm_to_sch_unit(max(1, math.floor(cells + 1e-9)) * profile.grid_mm)


def _schematic_input(design, profile, parts, session):
    # Native symbols supply their own body graphics and pin geometry.
    design.metadata.pop("sch_symbols", None)
    symbols = {p.symbol_uuid: p.library_uuid for p in parts.values()}
    symbols = session.invoke(
        """
        const symbols={};
        for (const [uuid, lib] of Object.entries(input.symbols)) {
            const g=await eda.lib_Symbol.getGeometry(uuid,lib);
            if (!g) throw Error('Missing symbol geometry for ' + uuid);
            symbols[uuid]={pins:g.pins, bbox:g.fullBBox};
        }
        return symbols;
    """,
        {"symbols": symbols},
    )
    directions = {"left": (-1, 0), "right": (1, 0), "top": (0, 1), "bottom": (0, -1)}
    geometry, extents = {}, {}
    nets = {(r, n): net.net_name for net in design.nets for r, n in net.nodes}
    for c in design.components:
        ref = c.designator
        pins = geometry[ref] = {}
        if ref not in parts:
            continue
        symbol = symbols[parts[ref].symbol_uuid]
        if c.role == "mcu":
            physical = {str(p["pinNumber"]) for p in symbol["pins"]}
            declared = {p.number for p in c.pins}
            if physical != declared:
                raise ValueError(
                    f"{ref}: MCU library pins differ from plan {sorted(physical ^ declared)}"
                )
            if part := pinout(c):
                for p in symbol["pins"]:
                    number = str(p["pinNumber"])
                    if not pin_matches(part, number, p["pinName"]):
                        raise ValueError(
                            f"{ref}.{number}: expected {part.name(number)}, got {p['pinName']}"
                        )
        for pin in symbol["pins"]:
            number = str(pin["pinNumber"])
            if pin["side"] not in directions:
                if (ref, number) in nets:
                    raise ValueError(f"{ref}.{number}: unknown pin direction")
                continue
            dx, dy = directions[pin["side"]]
            pins[number] = (sch_unit_to_mm(pin["x"]), sch_unit_to_mm(pin["y"]), dx, dy)
            name = pin["pinName"].upper()
            intended = next((p.name.upper() for p in c.pins if p.number == number), "")
            polar = {"A": "K", "K": "A", "+": "-", "-": "+"}
            if intended in polar and name == polar[intended]:
                raise ValueError(
                    f"{ref}.{number}: library polarity {name} conflicts with {intended}"
                )
        box = symbol["bbox"]
        extents[ref] = tuple(
            sch_unit_to_mm(max(abs(box["min" + axis]), abs(box["max" + axis]))) for axis in "XY"
        )
    # Reserve room outside the outermost stubs for power symbols and centred text.
    boxes = _place(
        design, profile, geometry, extents, native_stubs=True, margin_mm=sch_unit_to_mm(30)
    )
    design.metadata["module_boxes"] = (
        {k: v.model_dump() for k, v in boxes.items()} if profile.use_module_boxes else {}
    )
    design.metadata["sch_pin_layout"] = geometry
    rows = []
    for ref, p in parts.items():
        c = design.get_component(ref)
        terminals = {}
        for (r, n), net in nets.items():
            if r != ref:
                continue
            if n not in geometry[ref]:
                raise ValueError(f"{ref}.{n}: pin absent from {p.lcsc_id}")
            dx, dy = geometry[ref][n][2:]
            terminals[n] = {"net": net, "dx": dx, "dy": dy}
        rows.append(
            {
                "ref": ref,
                "name": c.name,
                "value": c.value,
                "lcsc": p.lcsc_id,
                "device": {"uuid": p.device_uuid, "libraryUuid": p.library_uuid},
                "catalogName": p.display_title,
                "catalogProperties": p.catalog_properties,
                "module": c.module,
                "extent": [mm_to_sch_unit(v) for v in extents[ref]],
                "x": mm_to_sch_unit(c.sch_pos.x),
                "y": mm_to_sch_unit(c.sch_pos.y),
                "rotation": c.sch_rotation,
                "stub": _native_stub_units(profile, design.metadata["schematic_spacing_factor"]),
                "terminals": terminals,
            }
        )
    rails = {r.net_name: "Ground" if r.is_ground else "Power" for r in design.power_rails}
    for net in design.nets:
        if net.net_name.upper() in {"VCC", "VBUS", "VBAT", "+3V3", "+5V", "GND"}:
            rails.setdefault(net.net_name, "Ground" if net.net_name.upper() == "GND" else "Power")
    modules = []
    translations = {
        "Charge": "充电与电源管理",
        "Timer": "主控与定时核心",
        "Panel": "驱动与状态指示",
    }
    notes = {
        "输入接口": "引入 USB 供电",
        "电源与接口输入": "连接外部接口与供电端",
        "充电与电源管理": "管理输入供电与电池连接",
        "主控与定时核心": "产生控制或定时信号",
        "驱动与状态指示": "连接驱动与人机接口",
        "机械安装孔": "确定板件安装位置",
    }
    for name, box in boxes.items() if profile.use_module_boxes else ():
        title = translations.get(name, name)
        refs = "、".join(c.designator for c in design.components if c.module == name)
        modules.append(
            {
                "name": f"{len(modules) + 1}. {title}",
                "note": notes.get(title, f"包含 {refs}") if profile.add_module_notes else "",
                "x": mm_to_sch_unit(box.min_x),
                "y": mm_to_sch_unit(box.max_y),
                "w": mm_to_sch_unit(box.width),
                "h": mm_to_sch_unit(box.height),
            }
        )
    mechanical = [
        {
            "x": mm_to_sch_unit(c.sch_pos.x),
            "y": mm_to_sch_unit(c.sch_pos.y),
            "label": f"{c.designator}  {c.package}",
        }
        for c in design.components
        if c.role == "mounting_hole"
    ]
    return {"parts": rows, "rails": rails, "boxes": modules, "mechanical": mechanical}


def _placement_input(design, imported, project_id):
    parts, holes = [], []
    for c in design.components:
        px, py = map(mm_to_pcb_mil, (c.pcb_pos.x, c.pcb_pos.y))
        if c.role == "mounting_hole":
            drill = re.search(r"NPTH[- ](\d+(?:\.\d+)?)", c.package, re.IGNORECASE)
            if (
                any(p.net for p in c.pins)
                or any(r == c.designator for net in design.nets for r, _ in net.nodes)
                or re.match(r"^PTH", c.package, re.IGNORECASE)
            ):
                raise ValueError(f"{c.designator}: cannot replace electrical mounting hole by NPTH")
            diameter = mm_to_pcb_mil(
                float(drill[1]) if drill else min(c.width_mm, c.footprint_depth_mm)
            )
            holes.append({"ref": c.designator, "x": px, "y": py, "diameter": diameter})
            continue
        device = imported[c.designator]
        bx = device["bbox"]
        dx, dy = ((bx["min" + a] + bx["max" + a]) / 2 for a in "XY")
        ox, oy = oriented_offset(dx, dy, c.pcb_rotation, c.layer)
        props = {
            "x": px - ox,
            "y": py - oy,
            "rotation": c.pcb_rotation,
            "layer": 1 if c.layer == "top" else 2,
        }
        parts.append(
            {
                "id": device["id"],
                "ref": c.designator,
                "properties": props,
                "center_offset_mil": [dx, dy],
            }
        )
    return {
        "parts": parts,
        "holes": holes,
        "projectId": project_id,
        "outline": _outline_path(design.board, rounded=True),
    }


def _preview(session, folder):
    # The client can return a single SVG or a ZIP even for a one-page project.
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "preview"
        try:
            saved = session.invoke(
                """
                const file=await eda.sch_ManufactureData.getSvgFile();
                return !!file?.size && await eda.sys_FileSystem.saveFileToFileSystem(input.path,file);
            """,
                {"path": path.as_posix()},
            )
            if not saved or not path.is_file():
                return False
            if is_zipfile(path):
                with ZipFile(path) as z:
                    svgs = [name for name in z.namelist() if name.lower().endswith(".svg")]
                    if len(svgs) != 1:
                        return False
                    data = z.read(svgs[0])
            else:
                data = path.read_bytes()
            if b"<svg" not in data[:4096]:
                return False
            (folder / "sch_preview.svg").write_bytes(data)
            return True
        except (ValueError, OSError):
            return False


def _seed_catalog(index, catalog):
    """Copy only library documents from a local catalogue while the new project is closed."""
    blocks = {}
    root = Path(catalog).resolve(strict=True)
    if root.is_file():
        root = root.parent
    for path in sorted(root.rglob("*.esch2")):
        for block in parse_document_blocks(path.read_bytes().decode("utf-8")):
            if block.doc_type in {"SYMBOL", "FOOTPRINT", "DEVICE"}:
                blocks.setdefault((block.doc_type, block.uuid), block)
    devices = []
    flags = {}
    for (kind, uid), block in blocks.items():
        if kind != "DEVICE":
            continue
        for _, meta in block.active("META"):
            meta.setdefault("images", [])
            attrs = meta.get("attributes", {})
            title = meta.get("title", "")
            if attrs.get("Global Net Name") and title.startswith(("Ground-", "Power-")):
                flags[title.split("-")[0]] = title
            symbol = attrs.get("Symbol")
            fp = attrs.get("Footprint")
            if (
                not attrs.get("Supplier Part")
                or ("SYMBOL", symbol) not in blocks
                or ("FOOTPRINT", fp) not in blocks
            ):
                continue
            fp_meta = next(blocks["FOOTPRINT", fp].active("META"))[1]
            devices.append(
                {
                    "uuid": uid,
                    "attributes": attrs,
                    "displayTitle": meta.get("title"),
                    "description": meta.get("description"),
                    "symbol": {"uuid": symbol},
                    "footprint": {"uuid": fp, "title": fp_meta.get("title", "")},
                }
            )
    if not devices:
        raise ValueError("工程库未包含带 Supplier Part 的器件")
    sheet = next(index.parent.rglob("*.esch2"))
    sheet.write_bytes(
        serialize_document_blocks(
            [*blocks.values(), *parse_document_blocks(sheet.read_text("utf8"))]
        ).encode()
    )
    return devices, flags


def _drill_obstacles(component, origin, imported, drill_regions):
    """Project-local footprint IDs can differ from the supplier's after importChanges."""
    for path in drill_regions[imported["footprintUuid"]]:
        if path[:1] == ["CIRCLE"]:
            sx, sy, radius = path[1:4]
            dx, dy = oriented_offset(sx, sy, component.pcb_rotation, component.layer)
            center = (pcb_mil_to_mm(origin["x"] + dx), pcb_mil_to_mm(origin["y"] + dy))
            drill = 2 * pcb_mil_to_mm(radius)
            size = drill + 2 * 0.16
            yield Pad(
                component.designator, "", None, center, size, size, (1, 2), drill_diameter=drill
            )


def _connection_targets(report, pads, route):
    """Locate disconnected copper by the official object suffix or endpoint coordinates."""
    by_net = defaultdict(list)
    for pad in pads:
        if pad.net:
            by_net[pad.net].append(pad)
    for i, via in enumerate(route.vias):
        by_net[via.net].append(Pad("via", str(i), via.net, via.center, 0, 0, (1,)))
    targets = {}

    def locate(net, pos, suffix=""):
        candidates = by_net.get(net, [])
        if not candidates:
            return
        for pad in candidates:
            if suffix.endswith(f": {pad.ref}_{pad.number}"):
                break
        else:
            if pos:
                # DRC positions in 4.1.128 use 10-mil coordinates. Ratline endpoints
                # use mil. Snap only to geometry from the reported net.
                points = [
                    (scale(pos["x"]), scale(pos["y"])) for scale in (pcb_mil_to_mm, sch_unit_to_mm)
                ]
                pad = min(candidates, key=lambda p: min(math.dist(p.center, q) for q in points))
            else:
                pad = candidates[0]
        targets[net, pad.ref, pad.number, tuple(pad.center)] = pad

    def visit(rows, connection=False):
        for row in rows:
            data = row.get("explanation", {}).get("errData", {})
            relevant = (
                connection
                or row.get("name") == "Connection Error"
                or row.get("errorType") == "Connection Error"
                or data.get("errorType") == "No Connection"
            )
            children = row.get("list") or row.get("children")
            if children:
                visit(children, relevant)
            elif relevant:
                locate(
                    row.get("net") or data.get("net"),
                    row.get("pos") or data.get("position"),
                    row.get("obj1", {}).get("suffix") or data.get("obj1Suffix", ""),
                )

    visit(report.get("pcb_drc") or [])
    for line in report.get("ratlines", []):
        for end in ("start", "end"):
            locate(line["net"], line[end])
    return list(targets.values())


def _write_routes(session, placement, design, pads, route, on_progress):
    history = []
    replace = None
    for attempt in range(3):
        placement.update(
            tracks=[asdict(t) for t in route.tracks], vias=[asdict(v) for v in route.vias]
        )
        actual = session.invoke(
            _script("place_pcb"), {**placement, "replace": replace}, timeout=300
        )
        targets = _connection_targets(actual, pads, route)
        actual.pop("ratlines", None)
        if not targets or attempt == 2:
            break
        history.append(
            {
                "targets": [asdict(p) for p in targets],
                "pcb_drc": actual["pcb_drc"],
                "ratline_count": actual.get("ratline_count"),
                "warnings": actual["pcb_warnings"],
            }
        )
        on_progress(
            "根据官方连接检查修复网络并重铺铜：" + ", ".join(sorted({p.net for p in targets}))
        )
        candidate = repair_connections(design, pads, route, targets, attempt)
        if candidate.unrouted_pairs and len(candidate.unrouted_pairs) > len(route.unrouted_pairs):
            if attempt:
                break
            candidate = repair_connections(design, pads, route, targets, 1)
            if candidate.unrouted_pairs:
                break
        route = candidate
        replace = {"layers": actual["pour_layers"]}
    actual["connection_repairs"] = history
    placement["silk"] = plan_silkscreen(design, pads, route.vias)
    design.metadata["silkscreen"] = placement["silk"]
    finish = session.invoke(_script("finish_pcb"), placement, timeout=120)
    actual["pcb_warnings"].extend(finish["pcb_warnings"])
    actual["silkscreen"] = finish["silkscreen"]
    return route, actual


class NativeLcedaBuilder:
    def __init__(self, bridge: LcedaCliBridge):
        self.bridge = bridge

    def build(
        self,
        design,
        parent,
        profile,
        enclosure=None,
        allow_dual_side_fallback=False,
        *,
        on_progress=lambda message: None,
        evidence=None,
        locked_poses=None,
    ):
        design.require_integrity()
        design = design.model_copy(deep=True)
        details = evidence if evidence is not None else {}
        index = Eprj3IO.create_empty(design, parent)
        config_dir = Path(os.getenv("EDA_PERSONA_CONFIG_DIR") or Path.home() / ".eda-persona")
        local_catalog = config_dir / "catalog"
        catalog = os.getenv("LCEDA_LIBRARY_PROJECT") or (
            local_catalog if local_catalog.is_dir() else None
        )
        catalog_rows, flag_devices = _seed_catalog(index, catalog) if catalog else ([], {})
        with self.bridge.headless(index) as session:
            project_id = _activate(session, index, "sheets", need_project_id=True)
            on_progress("正在检索立创商城器件库…")
            parts = resolve_parts(design, session, project_devices=catalog_rows)
            details["lcsc_resolution"] = design.metadata["lcsc_resolution"]
            if changes := design.metadata.get("package_changes"):
                details["package_changes"] = changes
                on_progress("已按电容耐压与介质要求调整封装：" + ", ".join(changes))
            expected = {c.designator for c in design.components if c.role != "mounting_hole"}
            on_progress(
                f"已匹配 {len(parts)}/{len(expected)} 个真实器件，其中 {sum(p.is_basic for p in parts.values())} 个基础库器件"
            )
            if missing := expected - parts.keys():
                raise ValueError("LCSC 未找到兼容器件：" + ", ".join(sorted(missing)))
            on_progress("正在原生绘制原理图并运行 ERC 检查…")
            payload = _schematic_input(design, profile, parts, session)
            payload["flagDevices"] = flag_devices
            payload["identity"] = {
                "projectId": project_id,
                "schematicName": design.schematic_title,
                "pageName": design.sheet_title,
            }
            details["module_count"] = len(payload["boxes"])
            sheet = session.invoke(_script("schematic"), payload, timeout=240)
            details["erc"] = sheet["erc"]
            details["direct_links"] = sheet["direct_links"]
            details["nc_pins"] = sheet["nc_pins"]
            design.wires, design.net_labels = [], []
            for wire in sheet["wires"]:
                start = Point2D(x=sch_unit_to_mm(wire["x"]), y=sch_unit_to_mm(wire["y"]))
                end = Point2D(x=sch_unit_to_mm(wire["endX"]), y=sch_unit_to_mm(wire["endY"]))
                design.wires.append(WireSegment(start=start, end=end, net_name=wire["net"]))
                design.net_labels.append(
                    NetLabel(
                        net_name=wire["net"], pos=end, is_global=wire["net"] in payload["rails"]
                    )
                )
            on_progress("正在同步真实封装并按回读尺寸重新求解物理布局…")
            _activate(session, index, "pcbs")
            imported = session.invoke(
                _script("import_pcb"), {"refs": sorted(expected)}, timeout=180
            )
            if set(imported) != expected:
                raise ValueError("importChanges 位号与原理图不一致")
            for ref, dev in imported.items():
                nets = {n: net.net_name for net in design.nets for r, n in net.nodes if r == ref}
                if nets != dev["nets"]:
                    raise ValueError(f"{ref}: PCB 引脚网络与设计不一致 {dev['nets']}")
                c = design.get_component(ref)
                b = dev["bbox"]
                c.width_mm, c.footprint_depth_mm = (
                    pcb_mil_to_mm(b["max" + a] - b["min" + a]) for a in "XY"
                )
                if min(c.width_mm, c.footprint_depth_mm) <= 0:
                    raise ValueError(f"{ref}: invalid footprint geometry")
                pads = {pad["number"]: pad for pad in dev["pads"]}
                for pin in c.pins:
                    if pad := pads.get(pin.number):
                        pin.offset = Point2D(
                            x=pcb_mil_to_mm(pad["x"] - (b["minX"] + b["maxX"]) / 2),
                            y=pcb_mil_to_mm(pad["y"] - (b["minY"] + b["maxY"]) / 2),
                        )
                c.package = dev["footprint"]
            fit = PhysicsEnclosurePlacer.solve(
                design,
                enclosure=enclosure,
                allow_dual_side_fallback=allow_dual_side_fallback,
                locked_poses=locked_poses,
            )
            if not fit.feasible:
                raise ValueError("真实封装布局失败：" + ", ".join(fit.infeasibility_reasons))
            placement = _placement_input(fit.design, imported, project_id)
            pads = []
            sheet_blocks = parse_document_blocks(
                next(index.parent.rglob("*.esch2")).read_text("utf8")
            )
            drill_regions = {
                b.uuid: [
                    contour
                    for _, fill in b.active("FILL")
                    if fill["layerId"] == 12
                    for contour in (
                        fill["path"]
                        if fill["path"] and isinstance(fill["path"][0], list)
                        else [fill["path"]]
                    )
                ]
                for b in sheet_blocks
                if b.doc_type == "FOOTPRINT"
            }
            for part in placement["parts"]:
                c = fit.design.get_component(part["ref"])
                origin = part["properties"]
                for pad in imported[c.designator]["pads"]:
                    dx, dy = oriented_offset(pad["x"], pad["y"], c.pcb_rotation, c.layer)
                    box = pad["bbox"]
                    w, h = box["maxX"] - box["minX"], box["maxY"] - box["minY"]
                    layers = set(pad["layerIds"])
                    sides = (
                        (1, 2)
                        if 12 in layers or pad.get("holeDiameter", 0) > 0 or layers >= {1, 2}
                        else (3 - origin["layer"] if 2 in layers else origin["layer"],)
                    )
                    pads.append(
                        Pad.from_footprint(
                            c.designator,
                            pad["number"],
                            imported[c.designator]["nets"].get(pad["number"]),
                            (pcb_mil_to_mm(origin["x"] + dx), pcb_mil_to_mm(origin["y"] + dy)),
                            pcb_mil_to_mm(w),
                            pcb_mil_to_mm(h),
                            sides,
                            c.pcb_rotation,
                        )
                    )
                pads.extend(_drill_obstacles(c, origin, imported[c.designator], drill_regions))
            on_progress("正在按真实焊盘进行双层网格布线并重建 GND 铺铜…")
            fit.design.metadata["routing_pads"] = [asdict(pad) for pad in pads]
            route = route_board(fit.design, pads)
            placement.update(
                ground=next(
                    (r.net_name for r in design.power_rails if r.is_ground),
                    "GND" if any(n.net_name == "GND" for n in design.nets) else None,
                ),
            )
            route, actual = _write_routes(session, placement, fit.design, pads, route, on_progress)
            details.update(actual)
            failed_nets = {
                t.net for i, t in enumerate(route.tracks) if i not in actual["written_tracks"]
            } | {v.net for i, v in enumerate(route.vias) if i not in actual["written_vias"]}
            fit.design.metadata["routing"] = {
                "routed_nets": [n for n in route.routed_nets if n not in failed_nets],
                "unrouted_pairs": route.unrouted_pairs,
            }

        _complete_client_streams(index.parent)
        with self.bridge.headless(index) as review:
            _activate(review, index, "sheets")
            details["erc"] = review.invoke("""
                if (!(await eda.sch_Document.waitForAllDocsConsistent()).ok) throw Error("Sheet not ready");
                const erc=await eda.sch_Drc.check(true,false,true);
                if (!Array.isArray(erc)) throw Error("Missing persisted ERC");
                return erc;
            """)
            details["official_svg"] = _preview(review, parent)
            _activate(review, index, "pcbs")
            verification = review.invoke(
                """
                const report = {pcb_drc:null, ratline_count:null, warnings:[]};
                try {
                    const errors=await eda.pcb_Drc.check(true,false,true);
                    if (!Array.isArray(errors)) throw Error("Missing persisted DRC report");
                    report.pcb_drc=errors;
                } catch (error) { report.warnings.push('PCB DRC: '+String(error)); }
                try {
                    report.ratline_count=(await eda.pcb_Document.getRatlines({limit:1})).total;
                } catch (error) { report.warnings.push('Ratlines: '+String(error)); }
                return report;
                """,
                timeout=120,
            )
            details["pcb_warnings"].extend(verification.pop("warnings"))
            details.update(verification)
        fit.design.metadata["routing"]["ratline_count"] = details["ratline_count"]
        reports = self.bridge.validate_project_official(index.parent)
        for path, report in reports:
            if not report.ok:
                details = report.format_problems[:4] or report.stderr or report.stdout
                raise ValueError(f"format validate {path.name}: {str(details)[:1200]}")
        _verify_saved(index, fit.design, placement, parts)
        routed = fit.design.metadata["routing"]
        details.update(
            track_segments=len(routed["tracks"]),
            total_track_length_mm=sum(math.dist(t["start"], t["end"]) for t in routed["tracks"]),
            via_count=len(routed["vias"]),
            unrouted_pairs=routed["unrouted_pairs"],
        )
        written = Eprj3IO.read(index.parent)
        if errors := written._eprj3_source.errors + written.validate_integrity():
            raise ValueError("Native project readback: " + "; ".join(errors))
        if written.find_pcb_overlaps():
            raise ValueError("Persisted PCB has overlapping components")
        for part in fit.design.components:
            saved = written.get_component(part.designator)
            if saved is None:
                raise ValueError(f"Native project readback: missing {part.designator}")
            part.pcb_pos, part.pcb_rotation, part.layer = (
                saved.pcb_pos,
                saved.pcb_rotation,
                saved.layer,
            )
        details.update(
            # Bind the desktop's DRC/airwire results to the exact persisted
            # index, libraries and streams, including the rebuilt ground fills.
            native_project_sha256={
                p.as_posix(): sha for p, sha in written._eprj3_source.read_hashes.items()
            },
            footprint_count=len(imported),
            model3d_count=sum(bool(d["model3d"]) for d in imported.values()),
            format_errors=0,
            overlaps=len(written.find_pcb_overlaps()),
        )
        return index.parent, fit


def _position_wire_names(sheet, *, a4=False):
    lines = defaultdict(list)
    for _, line in sheet.active("LINE"):
        lines[line["lineGroup"]].append(line)
    positions = {uid: (b["x"], b["y"]) for uid, b in sheet.active("COMPONENT")}
    flags = {
        positions[a["parentId"]]
        for _, a in sheet.active("ATTR")
        if a.get("key") == "Global Net Name" and a.get("value") and a.get("parentId") in positions
    }
    occupied = [(x, y, 15, 14) for x, y in flags]
    visible = set()
    for _, attr in sheet.active("ATTR"):
        group = attr.get("parentId")
        if attr.get("key") != "NET" or group not in lines:
            continue
        segments = lines[group]
        flagged = any(
            (line[p + "X"], line[p + "Y"]) in flags for line in segments for p in ("start", "end")
        )
        attr["valueVisible"] = bool(attr.get("value")) and group not in visible and not flagged
        if not attr["valueVisible"]:
            continue
        visible.add(group)
        horizontal = [line for line in segments if line["startY"] == line["endY"]]
        if horizontal:
            best = max(horizontal, key=lambda line: abs(line["startX"] - line["endX"]))
            y = best["startY"]
            left, right = sorted((best["startX"], best["endX"]))
            half = max(6, 3 * len(attr["value"]))
            choices = []
            # Keep the anchor on the actual wire, alternating sides at close pitch.
            for ratio in (0.5, 0.25, 0.75):
                x = left + ratio * (right - left)
                for align, center in (("CENTER_BOTTOM", y + 6), ("CENTER_TOP", y - 6)):
                    if a4 and not (10 + half <= x <= 1160 - half and 16 <= center <= 809):
                        continue
                    if a4 and x + half >= 465 and center <= 200:
                        continue
                    conflicts = sum(
                        abs(x - px) < half + w + 2 and abs(center - py) < 7 + h
                        for px, py, w, h in occupied
                    )
                    choices.append((conflicts, x, center, align))
            if choices:
                _, x, center, align = min(choices, key=lambda row: row[0])
                occupied.append((x, center, half, 6))
                attr.update(x=x, y=y, rotation=0, align=align)


def _complete_client_streams(project):
    """4.1.128 omits required visibility/text defaults from its own saved documents."""
    for pattern, domain, kind, key, default in (
        ("*.esch2", "SCH_PAGE", "TEXT", "strikeout", False),
        ("*.epcb2", "PCB", "PRIMITIVE", "display", True),
    ):
        for path in project.rglob(pattern):
            blocks = parse_document_blocks(path.read_bytes().decode("utf-8"))
            changed = False
            for block in blocks:
                if block.doc_type != domain:
                    continue
                for _, body in block.active(kind):
                    if key not in body:
                        body[key] = default
                        changed = True
                if domain == "SCH_PAGE":
                    _position_wire_names(block, a4=True)
                    changed = True
                if domain == "PCB":
                    for _, poly in block.active("POLY"):
                        if (
                            poly.get("layerId") == 11
                            and poly.get("path", [])[:1] == ["R"]
                            and poly.get("polyType") == "NORMAL"
                        ):
                            poly["polyType"] = "BOARD_OUTLINE"
                            changed = True
            if changed:
                path.write_bytes(serialize_document_blocks(blocks).encode("utf-8"))


def _verify_saved(index, design, placement, parts):
    from .eprj3 import _load, _parts, _read_nets

    source, _ = _load(index.parent)
    pcb = source.main("PCB")
    rows = {attrs.get("Designator"): (uid, body, attrs) for uid, body, attrs in _parts(pcb)}
    sheet_refs = {
        a.get("Designator")
        for _, _, a in _parts(source.main("SCH_PAGE"))
        if a.get("Designator") and not a.get("Global Net Name")
    }
    if sheet_refs != set(parts) or set(rows) != set(parts):
        raise ValueError("Saved schematic/PCB designator mismatch")
    footprints = {
        b.uuid for b in source.docs["PCB"] if b.doc_type == "FOOTPRINT" and any(b.active("PAD"))
    }
    for p in placement["parts"]:
        _, b, attrs = rows[p["ref"]]
        if attrs.get("Footprint") not in footprints:
            raise ValueError(f"{p['ref']}: saved library footprint missing")
        if (
            any(abs(b[a] - p["properties"][a]) > 0.01 for a in ("x", "y"))
            or b["angle"] % 360 != p["properties"]["rotation"] % 360
            or b["layerId"] != p["properties"]["layer"]
        ):
            raise ValueError(f"{p['ref']}: PCB placement did not persist")
    actual = _read_nets(pcb, {uid: r for r, (uid, _, _) in rows.items()}, source)

    def nodes(nets):
        return {(r, p, n.net_name) for n in nets for r, p in n.nodes}

    if nodes(design.nets) != nodes(actual):
        raise ValueError("Saved PCB netlist differs from design")
    pads = {b["num"]: b for _, b in pcb.active("PAD")}
    for h in placement["holes"]:
        b = pads.get(h["ref"], {})
        if (
            b.get("plated") is not False
            or b.get("netName")
            or abs(b.get("centerX", math.inf) - h["x"]) > 0.01
            or abs(b.get("centerY", math.inf) - h["y"]) > 0.01
            or abs((b.get("hole") or {}).get("width", 0) - h["diameter"]) > 0.01
        ):
            raise ValueError(f"{h['ref']}: NPTH did not persist")
    design.metadata["routing"].update(_saved_copper(pcb))
    # Retain domain-only properties alongside the client's original library streams.
    manifest = json.loads(index.read_bytes())
    manifest.setdefault("metadata", {})[EXT] = design.model_dump(
        include={"metadata", "power_rails", "dfm"}
    )
    manifest["metadata"]["nativeParts"] = {c.designator: c.model_dump() for c in design.components}
    manifest["metadata"]["nativeCenterOffsetsMil"] = {
        p["ref"]: p["center_offset_mil"] for p in placement["parts"]
    }
    index.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def export_mfg(index: Path, executable=None) -> Path:
    from ..manufacturing.placement import parse_bom
    from ..manufacturing.validate import project_hash

    index = index.resolve(strict=True)
    executable = executable or discover_lceda_executable()
    if not executable:
        raise ValueError("制造文件导出需要本机嘉立创EDA客户端")
    manifest = json.loads(index.read_bytes())
    resolved = manifest.get("metadata", {}).get(EXT, {}).get("metadata", {}).get("lcsc_resolution")
    if not resolved or not manifest.get("metadata", {}).get("nativeParts"):
        raise ValueError("该工程缺少已验证的原生 LCSC 封装")
    bridge = LcedaCliBridge(executable, dry_run=False)
    revision = read_revision_meta(index.parent.parent)
    with TemporaryDirectory() as tmp:
        # Read a private snapshot, including when the user has the delivered board open.
        # Windows TEMP can use an 8.3 alias. Canonicalise the private root before
        # checking each file for junctions and symlinks.
        snapshot = Path(tmp).resolve(strict=True) / "project" / index.parent.name
        shutil.copytree(index.parent, snapshot)
        source_hash = project_hash(snapshot)
        with bridge.headless(snapshot / index.name) as session:
            _activate(session, snapshot / index.name, "pcbs")
            outcome = session.invoke(
                """
                const m=eda.pcb_ManufactureData;
                const fields=['Designator','Name','Supplier Part'];
                const columns=fields.map((property,i)=>({property,title:property,sort:null,
                    group:property==='Supplier Part'?'Yes':'No',orderWeight:10-i}));
                let scope='assembly';
                let stepError=null;
                const files = [
                    ['bom.csv',()=>m.getBomFile('bom','csv',undefined,undefined,undefined,
                        fields,columns)],
                    ['gerber.zip',()=>m.getGerberFile('gerber')],
                    ['pnp.csv',()=>m.getPickAndPlaceFile('pnp','csv','mm')],
                    ['board.step',async ()=>{
                        const assembly=await m.get3DFile('board','step',['Component Model'],'Outfit',false)
                            .catch(err=>{stepError=String(err); return null;});
                        if (assembly?.size) return assembly;
                        stepError ||= 'No assembly STEP returned';
                        scope='board_only';
                        return await m.get3DFile('board','step',[],'Outfit',false);
                    }]
                ];
                const errors={};
                for (const [name, get] of files) {
                    try {
                        const f=await get();
                        if (!f?.size || !await eda.sys_FileSystem.saveFileToFileSystem(input.dir+'/'+name,f))
                            throw Error('Export failed: ' + name);
                    } catch (err) { errors[name]=String(err); }
                }
                return {scope,errors,stepError};
            """,
                {"dir": Path(tmp).as_posix()},
                timeout=300,
            )
        files = ("bom.csv", "gerber.zip", "pnp.csv", "board.step")
        errors = outcome["errors"]
        data = {}
        for name in files:
            if name in errors:
                continue
            path = Path(tmp) / name
            try:
                blob = path.read_bytes()
                if not blob:
                    raise ValueError("Empty export")
                if name == "bom.csv":
                    rows = parse_bom(blob)
                    bom = {row["ref"]: row["lcsc_part"] for row in rows}
                    if len(rows) != len(bom):
                        raise ValueError("导出 BOM 包含重复位号")
                    if any(bom.get(ref) != p["lcsc_id"] for ref, p in resolved.items()):
                        raise ValueError("导出 BOM 位号与已选 LCSC 料号不一致")
                if name == "gerber.zip" and not is_zipfile(path):
                    raise ValueError("Invalid Gerber archive")
                if name == "board.step" and not blob.lstrip().startswith(b"ISO-10303-21"):
                    raise ValueError("Invalid STEP model")
                data[Path(name)] = blob
            except (OSError, ValueError, KeyError, csv.Error) as exc:
                errors[name] = str(exc)
        if not data:
            raise ValueError("制造文件全部导出失败：" + str(errors))
        data[Path("export.json")] = json.dumps(
            {
                "source_rev": revision.rev if revision else None,
                "project_hash": source_hash,
                "sha256": {p.name: sha256(blob) for p, blob in data.items()},
                "step_scope": outcome["scope"] if Path("board.step") in data else None,
                "assembly_step_error": outcome.get("stepError"),
                "files": [p.name for p in data],
                "errors": errors,
            },
            ensure_ascii=False,
            indent=2,
        ).encode()
        folder = index.parent.parent / "mfg" / uuid4().hex
        publish_files(folder, data)
        return folder
