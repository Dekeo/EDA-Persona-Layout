"""Reproduce omitted board cutouts, drill and pad-binding faults in disposable copies."""

import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.store import ReviewStore, file_hash, project_hash, verify_record
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.units import mm_to_pcb_mil as mil
from eda_persona_layout.core.units import oriented_offset
from eda_persona_layout.eda.board_shape import mechanical_pads
from eda_persona_layout.eda.eprj3 import EXT, _parts
from eda_persona_layout.eda.eprj3_stream import (
    _Editor,
    compact,
    parse_document_blocks,
    serialize_document_blocks,
)

# Every negative control changes only one physical feature.
FAULTS = {
    "slot": ("C3 下方增设 4 × 4 mm 内轮廓", "附加板框"),
    "round": ("圆角 R19 切过安装孔", "H1 钻孔超出板框"),
    "radius": ("R30 超过短边的一半", "圆角半径"),
    "drill": ("在 C3 中心新钻独立非金属孔 M9", "C3"),
    "land": ("无器件归属的带电焊盘", "独立焊盘"),
    "pad-id": ("PAD_NET 指向不存在的焊盘编号", "PAD_NET"),
    "oversize": ("通孔钻头大于焊盘短边", "孔环宽度"),
    "ring": ("通孔焊盘仅剩 0.025 mm 孔环", "孔环宽度"),
    "line": ("板框层附加一条切割线", "槽线"),
    "footprint": ("封装内增加槽线", "开槽"),
    "bore": ("安装孔径扩大到 9 mm", "H1 钻孔超出板框"),
}

# Inline physical faults evaluated as a legacy project with no cached route.
# Use deterministic record IDs so the report can reconstruct the changed file.
IMPORT_FAULTS = {
    "via-copy": ("同网复制一个过孔，钻孔完全重合", "钻孔重叠"),
    "via-touch": ("同网过孔中心仅相距 0.08 mm", "钻孔重叠"),
    "via-pad": ("过孔与同网通孔焊盘同心", "钻孔重叠"),
    "via-id": ("两个活动过孔使用相同 ID", "VIA 记录 ID 重复"),
    "via-fp": ("封装内另有未计入 PCB 的过孔", "封装含独立过孔"),
    "bad-layer": ("器件层被错误写成布尔值", "器件层证据"),
    "unit": ("PCB 画布未声明单位", "CANVAS"),
    "silk": ("将丝印文字移动到铜层", "铜层文字"),
}
FAULTS.update(IMPORT_FAULTS)


def injected_id(block, key):
    return sha256((block.uuid + "/" + key).encode("utf8")).hexdigest()[:16]


def modify(blocks, key):
    block = blocks[-1]
    editor = _Editor(block)
    outline = next(block.active("POLY"))[1]
    library = [b for b in blocks if b.doc_type == "FOOTPRINT"]
    hole = next(p for b in library for _, p in b.active("PAD") if p.get("plated") is False)
    first = next(b for b in library if next(b.active("PAD"))[1]["layerId"] == 1)
    land = next(first.active("PAD"))[1]
    if key == "slot":
        editor.add("POLY", dict(outline, path=["R", mil(40), mil(26), mil(4), mil(4), 0, 0]))
    elif key in ("round", "radius"):
        outline["path"][6] = mil(19 if key == "round" else 30)
    elif key in ("drill", "standalone"):
        x, y = (42, 24) if key == "drill" else (37, 11)
        editor.add("PAD", dict(hole, centerX=mil(x), centerY=mil(y), num="M9"))
    elif key == "land":
        editor.add("PAD", dict(land, centerX=mil(42), centerY=mil(24), num="X9", netName="BAT"))
    elif key == "pad-id":
        uid, body = next(block.active("PAD_NET"))
        parts = json.loads(uid)
        parts[3] = "absent"
        editor.remove(lambda k, u, b: k == "PAD_NET" and u == uid)
        editor.add("PAD_NET", body, compact(parts))
    elif key in ("oversize", "ring", "valid-ring"):
        w = min(land["defaultPad"]["width"], land["defaultPad"]["height"])
        drill = 2 * w if key == "oversize" else w - mil(0.05 if key == "ring" else 0.5)
        land.update(
            layerId=12, hole={"holeType": "ROUND", "width": drill, "height": drill}, plated=True
        )
    elif key in ("line", "footprint"):
        cutting = editor if key == "line" else _Editor(first)
        line = next(block.active("LINE"))[1]
        cutting.add(
            "LINE", dict(line, netName="", layerId=11, startX=0, startY=0, endX=mil(3), endY=0)
        )
    elif key == "bore":
        hole["hole"]["width"] = hole["hole"]["height"] = mil(9)
    elif key in ("via-copy", "via-touch", "via-pad", "via-id", "via-fp"):
        via = dict(next(block.active("VIA"))[1])
        if key == "via-id":
            live = [r.header for r in block.records if r.header["type"] == "VIA" and r.body]
            live[1]["id"] = live[0]["id"]
            return
        if key == "via-touch":
            via["centerX"] += mil(0.08)
        elif key == "via-fp":
            editor = _Editor(first)
            via.update(centerX=0, centerY=0)
        elif key == "via-pad":
            # The fixture is generated here, so the footprint origin is its centre.
            part_id, component, _ = next(
                v for v in _parts(block) if v[2]["Footprint"] == first.uuid
            )
            net = next(
                p["padNet"]
                for uid, p in block.active("PAD_NET")
                if json.loads(uid)[1:3] == [part_id, land["num"]]
            )
            dx, dy = oriented_offset(land["centerX"], land["centerY"], component["angle"], "top")
            via.update(netName=net, centerX=component["x"] + dx, centerY=component["y"] + dy)
            land.update(
                layerId=12,
                plated=True,
                hole={"holeType": "ROUND", "width": mil(0.5), "height": mil(0.5)},
            )
        editor.add("VIA", via, injected_id(editor.block, key))
    elif key == "bad-layer":
        next(block.active("COMPONENT"))[1]["layerId"] = True
    elif key == "unit":
        next(block.active("CANVAS"))[1].pop("unit")
    elif key == "silk":
        next(block.active("STRING"))[1]["layerId"] = 1
    else:
        raise KeyError(key)


def validate_standalone(folder, rid):
    state = ReviewStore(folder / "review").get(rid)
    verify_record(state)
    (index,) = (folder / "source").glob("*/*.eprj3")
    if project_hash(index) != state["inputs"]["source_hash"] or state["status"] != "pending":
        raise ValueError("独立孔源板或待审状态发生变化")
    original, _ = read_verified(index)
    pads = list(mechanical_pads(original._eprj3_source.main("PCB")))
    observations = {}
    for kind in ("local", "full"):
        candidate = state["candidates"][kind]
        saved, copper = read_verified(candidate["project"])
        board = saved._eprj3_source.main("PCB")
        new = list(mechanical_pads(board))
        center = saved.get_component("M9").pcb_pos
        if (
            new != pads
            or any(attrs.get("Designator") == "M9" for _, _, attrs in _parts(board))
            or len(new) != 1
            or "M9" not in state["plan"]["locks"]
            or "M9" in candidate["moved"]
            or abs(copper["mounting_drills_mm"]["M9"] - 3.2) > 1e-6
            or abs(center.x - 37) > 1e-6
            or abs(center.y - 11) > 1e-6
        ):
            raise ValueError("独立孔移动、丢失或被错误转换成电气器件")
        observations[kind] = {
            "xy_mm": [center.x, center.y],
            "diameter_mm": copper["mounting_drills_mm"]["M9"],
            "project": Path(candidate["project"]).relative_to(folder).as_posix(),
        }
    return {"id": rid, "observations": observations, "source_hash": state["inputs"]["source_hash"]}


def controls(project, out, add):
    (pcb,) = project.rglob("*.epcb2")
    base = parse_document_blocks(pcb.read_text("utf8"))
    with TemporaryDirectory(dir=out) as stage:
        temp = copytree(project, Path(stage) / project.name)
        path = temp / pcb.relative_to(project)
        (index,) = temp.glob("*.eprj3")
        original = index.read_bytes()
        manifest = json.loads(original)
        manifest["metadata"][EXT]["metadata"].pop("routing")
        for key, (title, reason) in FAULTS.items():
            blocks = deepcopy(base)
            modify(blocks, key)
            index.write_bytes(
                json.dumps(manifest, ensure_ascii=False).encode()
                if key in IMPORT_FAULTS
                else original
            )
            path.write_bytes(serialize_document_blocks(blocks).encode("utf8"))
            result = "未拦截"
            try:
                read_verified(temp)
            except ValueError as exc:
                result = str(exc)
            ok = reason in result and (key != "drill" or "M9" in result)
            add(
                "shape-" + key,
                title,
                "应拦截，定位 " + reason,
                result,
                ok,
                {
                    "key": key,
                    "expected": reason,
                    "observed": result,
                    "changed_pcb": file_hash(path),
                    "index_sha256": file_hash(index),
                    "cached_route": key not in IMPORT_FAULTS,
                },
            )
    folder = out / "standalone"
    source = copytree(project, folder / "source" / project.name)
    modify(base, "standalone")
    (source / pcb.relative_to(project)).write_text(serialize_document_blocks(base), "utf8")
    studio = Studio(folder / "review")
    draft = studio.open_project(source)
    plan = studio.plan(draft, "保留原壳，避开横梁", zones=[B_ZONE])
    run = studio.confirm(plan["id"])
    evidence = validate_standalone(folder, run["id"])
    add(
        "standalone",
        "增加独立非金属化钻孔 M9",
        "只读识别，改版后原样保留",
        "局部、整体均保留 (37,11) mm，直径 3.2 mm",
        True,
        evidence,
    )
