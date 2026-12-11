"""Build a linked schematic and PCB in a private folder-project session."""

import csv
import json
import math
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, is_zipfile

from ..core.models import NetLabel, Point2D, WireSegment
from ..core.units import (
    mm_to_pcb_mil,
    mm_to_sch_unit,
    oriented_offset,
    pcb_mil_to_mm,
    sch_unit_to_mm,
)
from ..persona.schematic_restyler import _place
from ..placement.solver import PhysicsEnclosurePlacer
from .cli_bridge import LcedaCliBridge, discover_lceda_executable
from .eprj3 import EXT, Eprj3IO, publish_files
from .eprj3_stream import parse_document_blocks, serialize_document_blocks
from .lcsc_resolver import resolve_parts


def _script(name):
    return (Path(__file__).with_name("native") / f"{name}.js").read_text(encoding="utf-8")


def _activate(session, index, category):
    profile = json.loads(index.read_bytes())["profile"]
    (uid,) = profile[category]
    return session.invoke(
        """
        for (let attempt=0; attempt<80; attempt++) {
            const project=await eda.dmt_Project.getCurrentProjectInfo();
            if (project && await eda.dmt_Project.waitForReady(project.uuid)) {
                const tab=await eda.dmt_EditorControl.openDocument(input.uid);
                if (tab && await eda.dmt_EditorControl.activateDocument(tab) &&
                    await eda.dmt_EditorControl.waitForDocumentReady(tab)) return project.uuid;
            }
            await new Promise(resolve => setTimeout(resolve,250));
        }
        throw Error('Could not activate document ' + input.uid);
    """,
        {"uid": uid},
    )


def _schematic_input(design, profile, parts, session):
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
        for pin in symbol["pins"]:
            number = pin["pinNumber"]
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
    boxes = _place(design, profile, geometry, extents)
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
                "x": mm_to_sch_unit(c.sch_pos.x),
                "y": mm_to_sch_unit(c.sch_pos.y),
                "rotation": c.sch_rotation,
                "stub": mm_to_sch_unit(profile.min_pin_stub_mm),
                "terminals": terminals,
            }
        )
    rails = {r.net_name: "Ground" if r.is_ground else "Power" for r in design.power_rails}
    for net in design.nets:
        if net.net_name.upper() in {"VCC", "VBUS", "VBAT", "+3V3", "+5V", "GND"}:
            rails.setdefault(net.net_name, "Ground" if net.net_name.upper() == "GND" else "Power")
    modules = []
    translations = {"Charge": "充电", "Timer": "定时", "Panel": "面板"}
    for name, box in boxes.items() if profile.use_module_boxes else ():
        modules.append(
            {
                "name": translations.get(name, name),
                "note": design.metadata.get("module_notes", {}).get(name, ""),
                "x": mm_to_sch_unit(box.min_x),
                "y": mm_to_sch_unit(box.max_y),
                "w": mm_to_sch_unit(box.width),
                "h": mm_to_sch_unit(box.height),
            }
        )
    return {"parts": rows, "rails": rails, "boxes": modules}


def _placement_input(design, imported, project_id):
    board = design.board.bbox()
    x, y, w, h = map(mm_to_pcb_mil, (board.min_x, board.max_y, board.width, board.height))
    parts, holes = [], []
    for c in design.components:
        px, py = map(mm_to_pcb_mil, (c.pcb_pos.x, c.pcb_pos.y))
        if c.role == "mounting_hole":
            drill = re.search(r"NPTH[- ](\d+(?:\.\d+)?)", c.package, re.IGNORECASE)
            if not drill and c.pins:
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
        "outline": ["R", x, y, w, h, 0, min(mm_to_pcb_mil(1), w / 4, h / 4)],
        "title": design.project_name,
        "titleX": x + 40,
        "titleY": y - 70,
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
    ):
        design = design.model_copy(deep=True)
        details = evidence if evidence is not None else {}
        index = Eprj3IO.create_empty(design, parent)
        with self.bridge.headless(index) as session:
            project_id = _activate(session, index, "sheets")
            on_progress("正在检索立创商城器件库…")
            parts = resolve_parts(design, session)
            details["lcsc_resolution"] = design.metadata["lcsc_resolution"]
            expected = {c.designator for c in design.components if c.role != "mounting_hole"}
            on_progress(
                f"已匹配 {len(parts)}/{len(expected)} 个真实器件，其中 {sum(p.is_basic for p in parts.values())} 个基础库器件"
            )
            if missing := expected - parts.keys():
                raise ValueError("LCSC 未找到兼容器件：" + ", ".join(sorted(missing)))
            on_progress("正在原生绘制原理图并运行 ERC 检查…")
            payload = _schematic_input(design, profile, parts, session)
            sheet = session.invoke(_script("schematic"), payload, timeout=240)
            details["erc"] = sheet["erc"]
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
            details["official_svg"] = _preview(session, parent)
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
                design, enclosure=enclosure, allow_dual_side_fallback=allow_dual_side_fallback
            )
            if not fit.feasible:
                raise ValueError("真实封装布局失败：" + ", ".join(fit.infeasibility_reasons))
            placement = _placement_input(fit.design, imported, project_id)
            session.invoke(_script("place_pcb"), placement)
        _complete_client_streams(index.parent)
        reports = self.bridge.validate_project_official(index.parent)
        for path, report in reports:
            if not report.ok:
                problems = (report.parsed_json or {}).get("value", {}).get("problems", [])
                raise ValueError(f"format validate {path.name}: {problems[:4] or report.stderr}")
        _verify_saved(index, fit.design, placement, parts)
        written = Eprj3IO.read(index.parent)
        if errors := written._eprj3_source.errors + written.validate_integrity():
            raise ValueError("Native project readback: " + "; ".join(errors))
        if written.find_pcb_overlaps():
            raise ValueError("Persisted PCB has overlapping components")
        details.update(
            footprint_count=len(imported),
            model3d_count=sum(bool(d["model3d"]) for d in imported.values()),
            format_errors=0,
            overlaps=len(written.find_pcb_overlaps()),
        )
        return index.parent, fit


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
        a.get("Designator") for _, _, a in _parts(source.main("SCH_PAGE")) if a.get("Designator")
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
            or abs(b.get("centerX", math.inf) - h["x"]) > 0.01
            or abs(b.get("centerY", math.inf) - h["y"]) > 0.01
            or abs((b.get("hole") or {}).get("width", 0) - h["diameter"]) > 0.01
        ):
            raise ValueError(f"{h['ref']}: NPTH did not persist")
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
    index = index.resolve(strict=True)
    executable = executable or discover_lceda_executable()
    if not executable:
        raise ValueError("制造文件导出需要本机嘉立创EDA客户端")
    manifest = json.loads(index.read_bytes())
    resolved = manifest.get("metadata", {}).get(EXT, {}).get("metadata", {}).get("lcsc_resolution")
    if not resolved or not manifest.get("metadata", {}).get("nativeParts"):
        raise ValueError("该工程缺少已验证的原生 LCSC 封装")
    bridge = LcedaCliBridge(executable, dry_run=False)
    with TemporaryDirectory() as tmp:
        # Read a private snapshot, including when the user has the delivered board open.
        snapshot = Path(tmp) / "project" / index.parent.name
        shutil.copytree(index.parent, snapshot)
        with bridge.headless(snapshot / index.name) as session:
            _activate(session, snapshot / index.name, "pcbs")
            scope = session.invoke(
                """
                const m=eda.pcb_ManufactureData;
                const fields=['Designator','Name','Supplier Part'];
                const columns=fields.map((property,i)=>({property,title:property,sort:null,
                    group:property==='Supplier Part'?'Yes':'No',orderWeight:10-i}));
                let scope='assembly';
                const files = [
                    ['bom.csv',()=>m.getBomFile('bom','csv',undefined,undefined,undefined,
                        fields,columns)],
                    ['gerber.zip',()=>m.getGerberFile('gerber')],
                    ['pnp.csv',()=>m.getPickAndPlaceFile('pnp','csv','mm')],
                    ['board.step',async ()=>{
                        const assembly=await m.get3DFile('board','step',['Component Model'],'Outfit',false);
                        if (assembly?.size) return assembly;
                        scope='board_only';
                        return await m.get3DFile('board','step',[],'Outfit',false);
                    }]
                ];
                for (const [name, get] of files) {
                    const f=await get();
                    if (!f?.size || !await eda.sys_FileSystem.saveFileToFileSystem(input.dir+'/'+name,f))
                        throw Error('Export failed: ' + name);
                }
                return scope;
            """,
                {"dir": Path(tmp).as_posix()},
                timeout=300,
            )
        files = ("bom.csv", "gerber.zip", "pnp.csv", "board.step")
        data = {Path(name): (Path(tmp) / name).read_bytes() for name in files}
        with (Path(tmp) / "bom.csv").open(encoding="utf-16", newline="") as file:
            bom = {
                ref.strip(): row["Supplier Part"].strip()
                for row in csv.DictReader(file, delimiter="\t")
                for ref in row["Designator"].split(",")
            }
        if any(bom.get(ref) != p["lcsc_id"] for ref, p in resolved.items()):
            raise ValueError("导出 BOM 位号与已选 LCSC 料号不一致")
        if not is_zipfile(Path(tmp) / "gerber.zip") or not data[
            Path("board.step")
        ].lstrip().startswith(b"ISO-10303-21"):
            raise ValueError("制造文件格式不完整")
        data[Path("export.json")] = json.dumps(
            {"step_scope": scope, "files": files}, indent=2
        ).encode()
        folder = index.parent.parent / "mfg"
        publish_files(folder, data)
        return folder
