"""Read the actual pad geometry bound to each PCB instance, in millimetres.

Only the straight, two-layer subset supported by the offline router is editable.
Footprint and component origins are distinct for native exports.
"""

from collections import defaultdict
from dataclasses import dataclass
from math import isclose, isfinite

from ..core.units import oriented_offset, pcb_mil_to_mm
from ..placement.autorouter import Pad
from ..placement.copper_clearance import edge_distance
from .board_shape import copper_text, corner_radius, mechanical_pads, require_unique_records
from .eprj3 import _compound_id, _parts
from .generated_links import GeneratedLink, generated_links
from .record_defaults import check_fixture_pad_values
from .teaching_footprints import TEACHING_KEY, check_teaching_fixture, teaching_instances


@dataclass(frozen=True)
class Land:
    ref: str
    number: str
    dx: float
    dy: float
    width: float
    height: float
    layer: int
    net: str | None
    shape: str
    drill_diameter: float | None = None

    def placed(self, component):
        side = 1 if component.layer == "top" else 2
        if self.layer == 2:
            side = 3 - side
        dx, dy = oriented_offset(self.dx, self.dy, component.pcb_rotation, component.layer)
        return Pad.from_footprint(
            self.ref,
            self.number,
            self.net,
            (component.pcb_pos.x + dx, component.pcb_pos.y + dy),
            self.width,
            self.height,
            (1, 2) if self.layer == 12 else (side,),
            component.pcb_rotation,
            drill_diameter=self.drill_diameter,
            shape=self.shape,
        )


def _number(row, key):
    value = row.get(key)
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"焊盘字段 {key} 缺失或无效")
    return value


def _land(ref, row, offset, net, rules):
    pad = row.get("defaultPad")
    number = str(row.get("num", ""))
    layer = row.get("layerId")
    angle = _number(row, "padAngle") % 360 if "padAngle" in row else 0
    if (
        not number
        or type(layer) is not int
        or layer not in (1, 2, 12)
        or not isinstance(pad, dict)
        or pad.get("padType") not in ("RECT", "OVAL", "ELLIPSE")
        or (pad.get("padType") == "RECT" and pad.get("radius"))
        or row.get("specialPad")
        or row.get("padOffsetX", 0)
        or row.get("padOffsetY", 0)
        or angle % 90
        or (layer == 12 and (row.get("plated") is not True or not row.get("hole")))
        or (layer != 12 and row.get("hole"))
    ):
        raise ValueError(f"{ref}.{number} 焊盘形状、孔型、偏移或层超出离线验证范围")
    width, height = _number(pad, "width"), _number(pad, "height")
    if min(width, height) <= 0:
        raise ValueError(f"{ref}.{number} 焊盘尺寸无效")
    drill = None
    if layer == 12:
        drill = _round_hole(f"{ref}.{number}", row)
        ring = (pcb_mil_to_mm(min(width, height)) - drill) / 2
        if ring + 1e-6 < rules.min_annular_ring_mm:
            raise ValueError(
                f"{ref}.{number} 通孔焊盘孔环宽度 {ring:g} mm，要求至少 {rules.min_annular_ring_mm:g} mm"
            )
    if angle % 180:
        width, height = height, width
    dx = _number(row, "centerX") - offset[0]
    dy = _number(row, "centerY") - offset[1]
    return Land(
        ref,
        number,
        *(pcb_mil_to_mm(v) for v in (dx, dy, width, height)),
        layer,
        net,
        pad["padType"],
        drill,
    )


def _round_hole(ref, row):
    hole = row.get("hole")
    if (
        row.get("layerId") != 12
        or not isinstance(hole, dict)
        or hole.get("holeType") != "ROUND"
        or row.get("padOffsetX")
        or row.get("padOffsetY")
    ):
        raise ValueError(f"{ref} 不是可离线复核的圆形通孔")
    width, height = (_number(hole, k) for k in ("width", "height"))
    if width <= 0 or abs(width - height) > 1e-4:
        raise ValueError(f"{ref} 钻孔孔径无效")
    return pcb_mil_to_mm(width)


def _bore(ref, row, offset):
    diameter = _round_hole(ref, row)
    if row.get("netName") or row.get("plated") is not False:
        raise ValueError(f"{ref} 安装孔不能带铜或连接网络")
    if any(
        abs(_number(row, k) - n) > 1e-4 for k, n in zip(("centerX", "centerY"), offset, strict=True)
    ):
        raise ValueError(f"{ref} 安装孔中心与封装中心不一致")
    return diameter


def _bindings(pcb, refs, strict, teaching):
    """Retain the native land ID *and* assigned net, including secondary lands."""
    bindings = {}
    declarations = set()
    if strict:
        for uid, _ in pcb.active("NET"):
            key = _compound_id(uid)
            if (
                len(key) != 2
                or key[0] != "NET"
                or not isinstance(key[1], str)
                or key[1] in declarations
            ):
                raise ValueError(f"生成板的 NET 标识不完整或重复 {uid}")
            declarations.add(key[1])
    for uid, body in pcb.active("PAD_NET"):
        fields = _compound_id(uid)
        net = body.get("padNet")
        if strict and (
            len(fields) != 4
            or fields[0] != "PAD_NET"
            or not all(isinstance(v, str) and v.strip() == v and v for v in fields[1:])
            or not isinstance(net, str)
            or net not in declarations
            or body.get("partitionId") is not None
            or type(body.get("padLen")) not in (int, float)
            or not isfinite(body["padLen"])
        ):
            raise ValueError(f"生成板的 PAD_NET 标识、网络声明、长度或分区无效 {uid}")
        if len(fields) < 4 or not fields[3] or (not strict and not net):
            continue
        key = fields[1], str(fields[2])
        if strict:
            if fields[1] not in refs:
                raise ValueError(f"PAD_NET 引用了未知器件 {uid}")
            if key in bindings:
                raise ValueError(f"{refs[key[0]]}.{key[1]} PAD_NET 绑定重复")
            if refs[key[0]] in teaching:
                check_fixture_pad_values(body, f"{refs[key[0]]}.{key[1]}", binding=True)
        bindings[key] = (str(fields[3]), net or None, body.get("attrsMap"))
    return bindings


def _check_teaching_footprint(ref, spec, fp, canvases, offset):
    meta = list(fp.active("META"))
    if len(meta) != 1 or meta[0][1].get("description") != spec.description:
        raise ValueError(f"{ref} 教学封装版本或定义摘要不一致")
    if (
        len(canvases) != 1
        or any(_number(canvases[0][1], key) != 0 for key in ("originX", "originY"))
        or any(offset)
    ):
        raise ValueError(f"{ref} 教学封装的局部原点与定义不一致")
    expected = {p.number: p for p in spec.pads}
    for _, row in fp.active("PAD"):
        number = row.get("num")
        if not isinstance(number, str) or (pad := expected.pop(number, None)) is None:
            raise ValueError(f"{ref}.{number} 教学封装存在未知或重复焊盘")
        check_fixture_pad_values(row, f"{ref}.{number}", binding=False)
        default = row.get("defaultPad")
        hole = pad.kind == "hole"
        if (
            type(row.get("layerId")) is not int
            or row.get("layerId") != pad.layer
            or row.get("plated") is not pad.plated
            or row.get("padType") != "NORMAL"
            or row.get("netName") != ""
            or row.get("unusedInnerLayers", []) != []
            or row.get("refs", []) != []
            or "hole" not in row
            or (not hole and row["hole"] is not None)
            or any(
                type(row.get(k)) not in (int, float) or row[k] != 0
                for k in ("padAngle", "relativeAngle", "padOffsetX", "padOffsetY")
            )
            or not isinstance(default, dict)
            or default.get("padType") != pad.shape
            or row.get("specialPad") != []
        ):
            raise ValueError(f"{ref}.{number} 层、角度、接网、孔或形状与教学定义不一致")
        for data, key, value in (
            (row, "centerX", pad.x),
            (row, "centerY", pad.y),
            (default, "width", pad.width),
            (default, "height", pad.height),
        ):
            if not isclose(pcb_mil_to_mm(_number(data, key)), value, abs_tol=1e-7):
                raise ValueError(f"{ref}.{number} 焊盘 {key} 与教学定义不一致")
        if hole and not isclose(_round_hole(ref, row), pad.drill, abs_tol=1e-7):
            raise ValueError(f"{ref} 钻孔孔径与教学定义不一致")
    if expected:
        raise ValueError(f"{ref} 教学封装缺少实体焊盘 " + "、".join(sorted(expected)))


@dataclass(frozen=True)
class Footprints:
    pads: tuple[Land, ...]
    holes: tuple[tuple[str, float], ...] = ()
    corner_radius_mm: float = 0
    links: tuple[GeneratedLink, ...] = ()

    def __call__(self, design):
        parts = {c.designator: c for c in design.components}
        return [pad.placed(parts[pad.ref]) for pad in self.pads]

    @classmethod
    def read(cls, design, *, require_bindings=False):
        source = design._eprj3_source
        pcb = source.main("PCB")
        teaching = teaching_instances(design)
        strict = require_bindings or bool(teaching)
        radius = corner_radius(pcb)
        library = {}
        for block in source.docs["PCB"]:
            if block.doc_type != "FOOTPRINT":
                continue
            if block.uuid in library:
                raise ValueError("PCB 封装 UUID 重复，不能确定焊盘来源")
            library[block.uuid] = block
        nets = defaultdict(dict)
        for net in design.nets:
            for ref, number in net.nodes:
                if number in nets[ref]:
                    raise ValueError(f"{ref}.{number} 重复分配网络")
                nets[ref][number] = net.net_name
        land_list = []
        holes = []
        standalone = dict(mechanical_pads(pcb))
        if len(standalone) != sum(1 for _ in pcb.active("PAD")):
            raise ValueError("存在独立焊盘、未命名孔或重复孔号，无法核对网络与实际钻孔")
        for ref, pad in standalone.items():
            part = design.get_component(ref)
            if not part or part.role != "mounting_hole" or nets[ref]:
                raise ValueError(f"{ref} 无法对应固定安装孔")
            x, y = (_number(pad, key) for key in ("centerX", "centerY"))
            holes.append((ref, _bore(ref, pad, (x, y))))
        parts = list(_parts(pcb))
        refs = {uid: attrs.get("Designator") for uid, _, attrs in parts}
        bindings = _bindings(pcb, refs, strict, teaching)
        offsets = source.index.get("metadata", {}).get("nativeCenterOffsetsMil", {})
        native = source.index.get("metadata", {}).get("nativeParts", {})
        for component_id, body, attrs in parts:
            ref = attrs.get("Designator")
            part = design.get_component(ref)
            if part is None:
                raise ValueError("PCB 封装缺少位号")
            fp = library.get(attrs.get("Footprint"))
            if fp is None or type(body.get("layerId")) is not int or body["layerId"] not in (1, 2):
                raise ValueError(f"{ref} 缺少 PCB 封装或器件层证据")
            if any(
                type(body.get(k)) not in (int, float) or not isfinite(body[k])
                for k in ("x", "y", "angle")
                if k != "angle" or k in body
            ):
                raise ValueError(f"{ref} 器件坐标或角度无效")
            require_unique_records(fp, {"PAD"})
            canvases = list(fp.active("CANVAS"))
            if len(canvases) > 1 or any(c.get("unit") != "mil" for _, c in canvases):
                raise ValueError(f"{ref} 封装单位不是 mil")
            spec = teaching.get(ref)
            if spec:
                if ref in native:
                    raise ValueError(f"{ref} 原生器件不能用教学封装证明")
                _check_teaching_footprint(ref, spec, fp, canvases, offsets.get(ref, (0, 0)))
            if next(fp.active("VIA"), None) is not None:
                raise ValueError(f"{ref} 封装含独立过孔，需原生复核")
            if copper_text(fp) or any(
                b.get("layerId") in (1, 2, 11, 12)
                for k in ("LINE", "ARC", "POUR", "POLY", "FILL")
                for _, b in fp.active(k)
            ):
                raise ValueError(f"{ref} 含特殊铜皮或开槽，需原生复核")
            rows = []
            for pad_id, row in fp.active("PAD"):
                number = str(row.get("num", ""))
                tied = bindings.pop((component_id, number), None)
                if tied and tied[0] != pad_id:
                    raise ValueError(f"{ref}.{number} PAD_NET 引用的焊盘编号与实际封装不符")
                if spec and (
                    not tied
                    or not isinstance(tied[2], dict)
                    or tied[2].get(TEACHING_KEY) != spec.assignment(number)
                ):
                    raise ValueError(f"{ref}.{number} PAD_NET 缺少教学版端子对照或角色与定义不符")
                if strict:
                    if row.get("netName"):
                        raise ValueError(f"{ref}.{number} 库焊盘不应预接网络 {row['netName']}")
                    logical = spec.pad(number).pin if spec else number
                    expected = nets[ref].get(logical)
                    actual = tied[1] if tied else None
                    if actual != expected:
                        raise ValueError(
                            f"{ref}.{number} PAD_NET 需要 {expected or '未连接'}，实际 {actual or '未连接'}"
                        )
                rows.append(row)
            if not rows:
                raise ValueError(f"{ref} 缺少有效焊盘")
            if part.role == "mounting_hole":
                if (
                    len(rows) != 1
                    or rows[0].get("plated") is not False
                    or not rows[0].get("hole")
                    or nets[ref]
                ):
                    raise ValueError(f"{ref} 安装孔记录无效")
                holes.append((ref, _bore(ref, rows[0], offsets.get(ref, (0, 0)))))
                continue
            numbers = set()
            for row in rows:
                number = str(row.get("num", ""))
                if number in numbers and (strict or number in nets[ref]):
                    raise ValueError(f"{ref}.{number} 有多个焊盘，需逐个复核")
                numbers.add(number)
                logical = spec.pad(number).pin if spec else number
                land_list.append(
                    _land(ref, row, offsets.get(ref, (0, 0)), nets[ref].get(logical), design.dfm)
                )
            if missing := nets[ref].keys() - numbers:
                raise ValueError(f"{ref} 封装缺少网表焊盘 " + "、".join(sorted(missing)))
        if strict and bindings:
            uid, number = next(iter(bindings))
            raise ValueError(f"{refs[uid]}.{number} PAD_NET 没有对应实体焊盘")
        by_ref = {p.ref for p in land_list}
        if (
            missing := {c.designator for c in design.components if c.role != "mounting_hole"}
            - by_ref
        ):
            raise ValueError("缺少焊盘几何 " + "、".join(sorted(missing)))
        bounds = design.board.bbox()
        for ref, diameter in holes:
            part = design.get_component(ref)
            p = part.pcb_pos
            gap = edge_distance(bounds, p.x, p.y, radius) - diameter / 2
            if gap < -1e-6:
                raise ValueError(f"{ref} 钻孔超出板框，实际到板边间距 {gap:g} mm")
            if (
                diameter / 2
                > max(part.width_mm / 2, part.footprint_depth_mm / 2, part.keepout_radius_mm) + 1e-6
            ):
                raise ValueError(f"{ref} 钻孔直径超过安装禁区，请复核机械孔实测值")
        links = generated_links(design) if strict else ()
        return cls(tuple(land_list), tuple(holes), radius, links)

    def check_generated_kit(self, design):
        """Compare the specific offline kit to its saved lands, including unconnected pads.

        The generated kit and teaching definitions have unique physical numbers.
        Imported libraries may use different numbering conventions.
        """
        from .library_synth import _pad_geometry, offline_routing_pads

        check_teaching_fixture(design)
        desired = {(p.ref, p.number): p for p in offline_routing_pads(design, include_drills=True)}
        actual = self(design)
        if len(actual) != len(desired):
            raise ValueError("保存的焊盘数与生成方案不一致")
        for pad in actual:
            if desired.pop((pad.ref, pad.number), None) != pad:
                raise ValueError(f"{pad.ref}.{pad.number} 封装焊盘与生成方案不一致")
        holes = dict(self.holes)
        for part in design.components:
            if part.role == "mounting_hole":
                (row,) = _pad_geometry(part, [], design.dfm.min_copper_to_edge_mm)
                if not isclose(
                    holes.pop(part.designator, -1), pcb_mil_to_mm(row[-1]), abs_tol=1e-6
                ):
                    raise ValueError(f"{part.designator} 安装钻孔与生成方案不一致")
        if holes:
            raise ValueError("封装存在额外安装孔")
