"""A narrow, same-land exchange on two verified linked instances.

Library documents remain opaque. Replace instance value and manufacturer
part number on *both* sheets, not a shared library definition or a BOM hint.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from math import isclose

from ..core.models import CircuitDesign
from ..core.units import pcb_mil_to_mm
from .eprj3 import EXT, _parts
from .saved_pads import Footprints

MPN = "Manufacturer Part"


def _one(items, reason):
    rows = list(items)
    if len(rows) != 1:
        raise ValueError(reason)
    return rows[0]


def instance(block, ref):
    uid, body, attrs = _one(
        ((u, b, a) for u, b, a in _parts(block) if a.get("Designator") == ref),
        f"{ref} 在 {block.doc_type} 中缺失或不唯一",
    )
    own = [a for _, a in block.active("ATTR") if a.get("parentId") == uid]
    for key in ("Designator", "Value", MPN, "Device", "Footprint", "Symbol", "Unique ID"):
        raw = [a.get("value") for a in own if a.get("key") == key]
        if len(raw) > 1 or (key in (body.get("attrs") or {}) and body["attrs"][key] != attrs[key]):
            raise ValueError(f"{ref} 在 {block.doc_type} 中的 {key} 重复或矛盾")
    return uid, body, attrs, own


def read_identity(design, ref):
    source = design._eprj3_source
    if not source:
        raise ValueError("请先从工程磁盘副本读取接口")
    result = {}
    for kind in ("SCH_PAGE", "PCB"):
        _, body, attrs, owned = instance(source.main(kind), ref)
        result[kind] = {
            "value": attrs.get("Value") or "",
            "manufacturer_part": attrs.get(MPN) or "",
            "device": attrs.get("Device"),
            "footprint": attrs.get("Footprint"),
            "unique_id": attrs.get("Unique ID"),
            "symbol": attrs.get("Symbol"),
            "locked": bool(body.get("locked"))
            or any(a.get("locked") for a in owned if a.get("key") in (MPN, "Value", "Designator")),
        }
        if any(attrs.get(k) for k in ("Supplier Part", "LCSC", "Manufacturer", "3D Model")):
            raise ValueError(f"{ref} 绑定供应商、制造商或 3D 模型，需先核对换料关联")
    for attr in ("value", "manufacturer_part", "device", "footprint", "unique_id"):
        a, b = (result[k][attr] for k in ("SCH_PAGE", "PCB"))
        if a != b or (not a and attr in ("device", "footprint", "unique_id")):
            raise ValueError(f"{ref} 原理图与 PCB 的 {attr} 不完整或不一致")
    active = result["PCB"]
    if (
        active["manufacturer_part"]
        and active["value"]
        and active["manufacturer_part"] != active["value"]
    ):
        raise ValueError(f"{ref} 的型号与 Value 不一致，需要确认器件关联")
    return result


def _symbol_pins(design, ref, symbol):
    lib = _one(
        (
            b
            for b in design._eprj3_source.docs["SCH_PAGE"]
            if b.doc_type == "SYMBOL" and b.uuid == symbol
        ),
        f"{ref} 缺少唯一的嵌入符号",
    )
    result = {}
    for uid, _ in lib.active("PIN"):
        attrs = [a for _, a in lib.active("ATTR") if a.get("parentId") == uid]

        def attr(key, attrs=attrs):
            return _one(
                (str(a["value"]) for a in attrs if a.get("key") == key),
                f"{ref} 符号缺少唯一的 {key}",
            )

        number = attr("Pin Number")
        if number in result:
            raise ValueError(f"{ref}.{number} 符号脚号重复")
        result[number] = attr("Pin Name")
    return result


def _land_label(side):
    if side is None:
        return "无此焊盘"
    drill = "无" if side["drill_mm"] is None else f"{side['drill_mm']:g} mm"
    return (
        f"中心 ({side['x']:.8g}, {side['y']:.8g}) mm，"
        f"尺寸 {side['width']:.8g} × {side['height']:.8g} mm，"
        f"{side['shape']}，层 {side['layer']}，钻孔 {drill}"
    )


def compare_pattern(design, ref, pattern, identity):
    """Compare the replacement schedule with the *placed* package and sheet pins."""
    part = design.get_component(ref)
    problems = []
    if part.role != "connector" or part.layer != "top" or pattern.mount != "top-smt":
        problems.append(f"{ref} 安装方式 {pattern.mount} 与已支持的顶面表贴侧插接口不符")
    if pattern.datum != "land-center" or pattern.face != "-X":
        problems.append(f"{ref} 基准或插接方向不支持 {pattern.datum} / {pattern.face}")
    for feature in pattern.structure_checks().values():
        if feature["message"]:
            problems.append(f"{ref} {feature['message']}")
    source = design._eprj3_source
    offset = source.index.get("metadata", {}).get("nativeCenterOffsetsMil", {}).get(ref)
    if offset and any(abs(v) > 1e-8 for v in offset):
        problems.append(f"{ref} 原生封装原点与本体中心不重合，需核对局部坐标")
    if part.lcsc_part or ref in source.index.get("metadata", {}).get("nativeParts", {}):
        problems.append(f"{ref} 原生供应商器件需重新核对器件库，已停止自动换料")
    if getattr(pattern, "family", None):
        from .anchored_port import compare_anchors

        checks, defects = compare_anchors(design, ref, pattern, identity)
        return checks, problems + defects
    symbols = _symbol_pins(design, ref, identity["SCH_PAGE"]["symbol"])
    net_map = {
        pin: n.net_name for n in design.nets for designator, pin in n.nodes if designator == ref
    }
    metadata = {p.number: p.name for p in part.pins}
    numbers = Counter(p.number for p in pattern.pads)
    pads = [pad for pad in Footprints.read(design).pads if pad.ref == ref]
    lands = {p.number: p for p in pads}
    if (
        len(lands) != len(pads)
        or len(lands) != 6
        or not all(p.layer == 1 and p.shape == "RECT" and p.drill_diameter is None for p in pads)
    ):
        problems.append(f"{ref} 仅支持已核对的六枚顶层矩形焊盘，无独立屏蔽脚、定位孔和开槽")
    required = Counter(["CC1", "CC2", "GND", "GND", "VBUS", "VBUS"])
    if (
        Counter(symbols.values()) != required
        or metadata != symbols
        or lands.keys() != symbols.keys()
        or net_map.keys() != lands.keys()
    ):
        problems.append(f"{ref} 供电型 USB-C 的脚号、功能、网表端点或符号与焊盘不匹配")
    if len(pattern.pads) != len(pads):
        problems.append(f"{ref} 焊盘数量不符，期望 {len(pads)} 枚，实际 {len(pattern.pads)} 枚")
    comparisons = []
    # Never collapse a repeated number (common for shield pads). Preserve every
    # row from the proposed drawing, including missing and unexpected pins.
    numbered = [(p.number, p) for p in pattern.pads]
    numbered.extend((number, None) for number in sorted(lands.keys() - numbers.keys()))
    for number, p in numbered:
        pad = lands.get(number)
        pin = f"{ref}.{number}"
        expected = symbols.get(number)
        board = (
            None
            if pad is None
            else {
                "x": pad.dx,
                "y": pad.dy,
                "width": pad.width,
                "height": pad.height,
                "shape": pad.shape,
                "layer": pad.layer,
                "drill_mm": pad.drill_diameter,
            }
        )
        actual = p.model_dump() if p else None
        differences = []
        if numbers[number] != 1 or pad is None:
            differences.append("count")
        if board and actual:
            if p.function != expected:
                differences.append("function")
                problems.append(f"{pin} 引脚功能冲突，期望 {expected}，实际 {p.function}")
            for key, value in board.items():
                if key in ("x", "y", "width", "height"):
                    equal = isclose(value, actual[key], rel_tol=0, abs_tol=1e-5)
                else:
                    equal = value == actual[key]
                if not equal:
                    differences.append(key)
        if differences:
            names = {"layer": "层", "shape": "形状", "drill_mm": "钻孔", "function": "引脚功能"}
            count = numbers[number]
            names["count"] = (
                "缺失"
                if count == 0
                else f"多出 {count} 枚"
                if pad is None
                else f"编号重复 {count} 枚"
            )
            mismatch = "、".join(names.get(k, k) for k in differences)
            problems.append(
                f"{pin} 焊盘 {mismatch}，期望{_land_label(board)}，实际{_land_label(actual)}"
            )
        comparisons.append(
            {
                "pin": number,
                "net": net_map.get(number),
                "function": expected,
                "layer": pad.layer if pad else None,
                "shape": pad.shape if pad else None,
                "drill_mm": pad.drill_diameter if pad else None,
                "board_mm": {k: board[k] for k in ("x", "y", "width", "height")} if board else None,
                "record": actual,
                "differences": differences,
            }
        )
    return comparisons, problems


@dataclass(frozen=True)
class Exchange:
    ref: str
    prior_model: str
    model: str
    height_mm: float
    unmarked: bool = False
    anchored_pattern: object | None = None
    target_mil: tuple[float, float] | None = None
    permitted_nets: frozenset[str] | None = None
    write_guard: Callable[["Exchange", CircuitDesign, CircuitDesign], None] | None = field(
        default=None, compare=False, repr=False
    )

    def check_write(self, original, new):
        if self.anchored_pattern is not None:
            if self.write_guard is None:
                raise ValueError("合成换型缺少本次确认的一次性写入授权。")
            self.write_guard(self, original, new)
        self.check_source(original)

    def apply_position(self, block):
        """Apply the preflight's exact file encoding without changing the mm pose."""
        if self.target_mil is None:
            return
        _, body, _, _ = instance(block, self.ref)
        for axis, mil in zip(("x", "y"), self.target_mil, strict=True):
            if pcb_mil_to_mm(body[axis]) != pcb_mil_to_mm(mil):
                raise ValueError(f"{self.ref} 写入位置与已确认的位移约束不一致。")
            body[axis] = mil

    def check_source(self, design):
        from .anchored_port import PACKAGE

        info = read_identity(design, self.ref)
        part = design.get_component(self.ref)
        native = design._eprj3_source.index.get("metadata", {}).get("nativeParts", {})
        if part.lcsc_part or self.ref in native:
            raise ValueError(f"{self.ref} 原生供应商器件不能使用合成换料")
        if part.package == PACKAGE or self.anchored_pattern is not None:
            if not self.anchored_pattern or part.package != PACKAGE:
                raise ValueError(f"{self.ref} 固定脚封装缺少独立的合成夹具复核")
            _, problems = compare_pattern(design, self.ref, self.anchored_pattern, info)
            if problems:
                raise ValueError(" / ".join(problems))
        if any(row["locked"] for row in info.values()):
            raise ValueError(f"{self.ref} 工程硬锁，禁止换型或移动")
        v = info["PCB"]
        if (
            (v["manufacturer_part"] or v["value"]) != ("" if self.unmarked else self.prior_model)
            or not self.prior_model
            or not self.model
            or self.model == self.prior_model
        ):
            raise ValueError(f"{self.ref} 原型号与换型记录不符")
        return info

    def apply(self, editor):
        uid, body, attrs, owned = instance(editor.block, self.ref)
        if body.get("locked"):
            raise ValueError(f"{self.ref} 受工程锁定")
        for key in ("Value", MPN):
            if key in (body.get("attrs") or {}):
                body["attrs"][key] = self.model
            for a in owned:
                if a.get("key") == key:
                    a["value"] = self.model
            if key not in attrs:
                editor.add(
                    "ATTR",
                    {"key": key, "parentId": uid, "value": self.model, "valueVisible": False},
                )
        if editor.block.doc_type == "PCB":
            recorded = body.get("metadata", {}).get(EXT)
            if isinstance(recorded, dict):
                recorded["height_mm"] = self.height_mm
            elif self.height_mm != attrs.get("height_mm"):
                raise ValueError(f"{self.ref} 原封装无可独立回读的高度记录")

    def check_saved(self, design):
        info = read_identity(design, self.ref)
        for kind, row in info.items():
            if row["value"] != self.model or row["manufacturer_part"] != self.model:
                raise ValueError(f"{self.ref} 的 {kind} 未回读到完整新型号 {self.model}")
        p = design.get_component(self.ref)
        if p.value != self.model or abs(p.height_mm - self.height_mm) > 1e-6:
            raise ValueError(f"{self.ref} 回读值或高度与新型号不符")
        return info
