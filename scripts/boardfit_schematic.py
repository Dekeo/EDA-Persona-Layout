"""Independent .esch2 controls on disposable copies of the same 555 project."""

from copy import deepcopy
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from eda_persona_layout.boardfit.store import file_hash
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.eda.eprj3 import _parts
from eda_persona_layout.eda.eprj3_stream import (
    _Editor,
    parse_document_blocks,
    serialize_document_blocks,
)

SHEETS = {
    "rotation": ("C3 符号旋转，导线未移动", "C3.1 PCB RAMP"),
    "missing-symbol": ("C3 丢失符号引用，保留模板缓存", "C3 缺少可核对的嵌入符号"),
    "duplicate-pin": ("C3 嵌入引脚标识重复", "C3 符号引脚标识缺失或重复"),
    "duplicate-number": ("C3 同编号引脚位于不同位置", "C3 符号引脚编号缺失或重复"),
    "different-label": ("同一导线出现 GND 和 RAMP 两个名称", "原理图网络名称冲突"),
    "diagonal-break": ("斜线外接矩形覆盖 C3.2，线段未接触", "C3.2 PCB GND"),
    "bridge": ("额外接通 GND 与 RAMP 的原理图支路", "原理图网络名称冲突"),
    "valid-turn": ("符号旋转并补偿库内引脚位置", None),
    "valid-mirror": ("符号镜像旋转并补偿库内引脚位置", None),
    "valid-diagonal": ("对角线真实接回 C3.2", None),
}


def inject(docs, kind):
    sheet = docs[-1]
    uid, b, attrs = next((u, b, a) for u, b, a in _parts(sheet) if a.get("Designator") == "C3")
    symbol = next(d for d in docs if d.uuid == attrs["Symbol"])
    if kind == "rotation":
        b["rotation"] = 90
    elif kind == "missing-symbol":
        next(
            a
            for _, a in sheet.active("ATTR")
            if a.get("key") == "Symbol" and a.get("parentId") == uid
        )["value"] = ""
    elif kind in ("duplicate-pin", "duplicate-number"):
        pin = next(r for r in symbol.records if r.header["type"] == "PIN")
        second = deepcopy(pin)
        second.body["x"] += 1
        symbol.records.insert(2, second)
        if kind == "duplicate-number":
            second.header["id"] = "newPin"
            _Editor(symbol).add(
                "ATTR", {"parentId": "newPin", "key": "Pin Number", "value": "1"}, "newPinNumber"
            )
    elif kind == "different-label":
        attr = next(
            r
            for r in sheet.records
            if r.header["type"] == "ATTR"
            and r.body.get("key") == "NET"
            and r.body.get("value") == "RAMP"
        )
        second = deepcopy(attr)
        second.header["id"] = "newAttr"
        second.body.update(value="GND", valueVisible=False)
        sheet.records.insert(2, second)
    elif kind in ("valid-turn", "valid-mirror"):
        for _, body, data in _parts(sheet):
            if data.get("Symbol") == symbol.uuid:
                body.update(rotation=90, isMirror=kind == "valid-mirror")
        for _, p in symbol.active("PIN"):
            x, y = p["x"], p["y"]
            p.update(x=y, y=x if kind == "valid-mirror" else -x)
    else:
        x = b["x"]
        y = b["y"] + min(p["y"] for _, p in symbol.active("PIN"))
        line = next(
            v for _, v in sheet.active("LINE") if (v.get("startX"), v.get("startY")) == (x, y)
        )
        if kind == "diagonal-break":
            line.update(startX=x - 2, startY=y + 2)
        elif kind == "bridge":
            top = b["y"] + max(p["y"] for _, p in symbol.active("PIN"))
            _Editor(sheet).add(
                "LINE",
                {
                    "lineGroup": line["lineGroup"],
                    "startX": x,
                    "startY": y - 5,
                    "endX": x,
                    "endY": top + 5,
                },
                "testBridge",
            )
        elif kind == "valid-diagonal":
            old = deepcopy(line)
            line.update(endX=x - 3, endY=y - 5)
            _Editor(sheet).add("LINE", dict(old, startX=x - 3, startY=y - 5), "testBend")
        else:
            raise KeyError(kind)


def controls(project, out, add):
    (sheet,) = project.rglob("*.esch2")
    (pcb,) = project.rglob("*.epcb2")
    base = parse_document_blocks(sheet.read_text("utf8"))
    _, baseline = read_verified(project)
    previous = baseline["schematic"]
    with TemporaryDirectory(dir=out) as stage:
        temp = copytree(project, Path(stage) / project.name)
        path = temp / sheet.relative_to(project)
        for key, (title, reason) in SHEETS.items():
            docs = deepcopy(base)
            inject(docs, key)
            path.write_bytes(serialize_document_blocks(docs).encode("utf8"))
            observed = None
            try:
                _, copper = read_verified(temp)
                observed = copper["schematic"]
                message = f"已连接 {observed['connected_pins']} 引脚，{observed['nets']} 网"
                ok = not reason and all(
                    previous[k] == observed[k] for k in ("nets", "connected_pins", "traced_pins")
                )
            except ValueError as exc:
                message = str(exc)
                ok = bool(reason and reason in message and "原理图引脚校验失败" in message)
            current_pcb = file_hash(temp / pcb.relative_to(project))
            ok = ok and current_pcb == file_hash(pcb) and file_hash(path) != file_hash(sheet)
            add(
                "sheet-" + key,
                title,
                "应拦截，定位 " + reason if reason else "应通过，引脚与网络数不变",
                message,
                ok,
                {
                    "expected": reason,
                    "observed": message,
                    "key": key,
                    "pcb": current_pcb,
                    "baseline": previous,
                    "trace": observed,
                    "changed_sheet": file_hash(path),
                },
            )
