"""Auditable connector records. A number has meaning only with a disclosed datum and source."""

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..core.revision_meta import sha256
from ..eda.component_dimensions import ComponentMeasurement
from .port_drawing import CALLOUTS
from .store import local_path


class _Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True
    )


class Source(_Strict):
    name: str = Field(max_length=180)
    page: int = Field(ge=1, le=10000)
    sha256: str = ""  # absent for a manual measurement card
    image_sha256: str = ""
    kind: Literal["manual", "drawing", "synthetic", "json", "mock"] = "manual"

    @field_validator("sha256", "image_sha256")
    @classmethod
    def valid_hash(cls, value):
        if value and not re.fullmatch("[a-f0-9]{64}", value):
            raise ValueError("文件摘要必须为 SHA-256")
        return value


class OriginalAssignment(_Strict):
    """Explicitly tie a physically identified legacy part to an unmarked board."""

    ref: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=80)
    base_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence: str = Field(min_length=1, max_length=240)
    confirmed: bool


class PlugEnvelope(_Strict):
    width_mm: float = Field(gt=0, le=500)
    height_mm: float = Field(gt=0, le=500)
    depth_mm: float = Field(gt=0, le=500)


class PortConditions(_Strict):
    """Optional measured limits supplied with the original shell, in millimetres."""

    evidence: str = Field(min_length=1, max_length=240)
    tolerances_mm: dict[
        Literal["wall", "standoff", "board", "edge", "along", "width", "z_bottom", "height"],
        Annotated[float, Field(ge=0, le=500)],
    ] = Field(default_factory=dict)
    projection_limit_mm: float | None = Field(default=None, ge=0, le=500)
    plug: PlugEnvelope | None = None
    min_tip_length_mm: float | None = Field(default=None, gt=0, le=500)


def port_conditions(data):
    values = data.get("connector_checks", {})
    if not isinstance(values, dict):
        raise TypeError("connector_checks 需要按位号提供原壳公差或插头包络")
    return {
        k: PortConditions.model_validate(v).model_dump(exclude_none=True) for k, v in values.items()
    }


class Reading(_Strict):
    raw: str | float | None = None
    unit: str = Field(default="", max_length=20)
    tolerance: str | float | None = None
    corrected: str | float | None = None
    annotation: str = Field(default="", max_length=180)
    region: list[float] | None = None
    confirmed: bool = False
    method: Literal["manual", "json", "local_vision", "cloud_vision", "fixture", "mock"] = "manual"

    @field_validator("region")
    @classmethod
    def valid_region(cls, box):
        if box is not None:
            if len(box) != 4:
                raise ValueError("标注框需提供左、上、宽、高")
            x, y, w, h = box
            if min(x, y) < 0 or min(w, h) <= 0 or x + w > 1.000001 or y + h > 1.000001:
                raise ValueError("标注框应在原图内，使用 0 到 1 的相对坐标")
        return box


class PatternPad(_Strict):
    number: str = Field(min_length=1, max_length=32)
    function: str = Field(min_length=1, max_length=48)
    x: float
    y: float
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    layer: int
    shape: str
    drill_mm: float | None


class LandPattern(_Strict):
    name: str = Field(max_length=80)
    evidence: str = Field(max_length=180)
    mount: str
    datum: str
    face: str
    pads: list[PatternPad] = Field(max_length=128)
    shields: list[str] | None
    locators: list[str] | None
    slots: list[str] | None
    confirmed: bool = False

    def structure_checks(self):
        """Empty means explicitly absent. Unknown mechanical features remain unknown."""
        checks = {}
        for key, label, reason in (
            ("shields", "屏蔽脚", "需新增固定焊盘并核对屏蔽接地与铜线净距"),
            ("locators", "定位孔", "需核对钻孔孔径、孔位及周围禁布区"),
            ("slots", "开槽", "需核对铣槽轮廓、电镀要求和板边净距"),
        ):
            items = getattr(self, key)
            message = None
            if items:
                detail = "、".join(f"{i}. {item or '未标识'}" for i, item in enumerate(items, 1))
                message = f"独立{label} {len(items)} 项（{detail}），{reason}，禁止自动换型"
            checks[key] = {
                "message": message,
                "label": label,
                "count": None if items is None else len(items),
                "items": items,
                "reason": reason if items else None,
            }
        return checks


class AnchoredPad(PatternPad):
    """One physical land. Sharing a pin number never collapses two lands."""

    # A partial drawing remains useful as a read-only inspection. No default
    # geometry, layer, terminal assignment or plating is inferred.
    function: str | None = Field(default=None, max_length=48)
    x: float | None = None
    y: float | None = None
    width: float | None = Field(default=None, gt=0)
    height: float | None = Field(default=None, gt=0)
    layer: int | None = None
    shape: str | None = None
    drill_mm: float | None = Field(default=None, gt=0)
    role: Literal["contact", "anchor"] | None = None
    net: str | None = Field(default=None, max_length=80)
    rotation_deg: float | None = None
    plated: bool | None = None
    hole: Literal["none", "round", "slot"] | None = None


class AnchoredPattern(LandPattern):
    family: Literal["power-6+4-smt", "power-6+2-smt"]
    pads: list[AnchoredPad] = Field(max_length=128)
    shields: list[str] | None = None
    locators: list[str] | None = None
    slots: list[str] | None = None
    edge_cutouts: list[str] | None = None
    insertion_mm: float | None = Field(default=None, gt=0, le=500)
    insertion_tolerance_mm: float | None = Field(default=None, ge=0, le=500)
    insertion_evidence: str = Field(default="", max_length=180)

    def structure_checks(self):
        checks = super().structure_checks()
        # These are enumerated PADs and require separate pin, geometry and
        # net checks. Legacy LandPattern still rejects every extra shield.
        checks["shields"].update(
            message=None, reason="按实体焊盘逐个核对编号、功能、符号和实际网络"
        )
        checks["edge_cutouts"] = {
            "label": "板边切口",
            "items": self.edge_cutouts,
            "count": None if self.edge_cutouts is None else len(self.edge_cutouts),
            "message": "要求板边切口，禁止修改板框" if self.edge_cutouts else None,
            "reason": "仅支持无需切口的完整板边",
        }
        return checks


class PortRecord(_Strict):
    model: str = Field(max_length=80)
    drawing_model: str = Field(max_length=80)
    unit: str = Field(max_length=20)
    source: Source
    pattern: AnchoredPattern | LandPattern
    fields: dict[str, Reading]
    confirmed: bool = False

    @field_validator("fields")
    @classmethod
    def known_fields(cls, values):
        if unknown := set(values) - CALLOUTS.keys():
            raise ValueError("未识别的尺寸字段 " + "、".join(sorted(unknown)))
        return values

    @classmethod
    def load(cls, path):
        path = local_path(path)
        if path.suffix.lower() != ".json" or not path.is_file() or path.stat().st_size > 512 * 1024:
            raise ValueError("请选择 512 KiB 以内的本地尺寸 JSON")
        raw = path.read_bytes()
        return cls.decode(raw), sha256(raw)

    @classmethod
    def decode(cls, raw):
        if not 0 < len(raw) <= 512 * 1024:
            raise ValueError("请选择 512 KiB 以内的本地尺寸 JSON")

        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("核定尺寸 JSON 含重复字段，需核对来源")
            return obj

        try:
            return cls.model_validate(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique))
        except (UnicodeError, RecursionError, json.JSONDecodeError) as exc:
            raise ValueError("尺寸 JSON 格式错误，请选择 UTF-8 编码的单份型号记录") from exc


SCALE = {"mm": Decimal(1), "mil": Decimal("0.0254"), "in": Decimal("25.4")}
ALIASES = {"inch": "in", "inches": "in", "毫米": "mm", "英寸": "in", "mils": "mil", "英丝": "mil"}


def unit_code(unit):
    key = unit.lower().strip()
    return ALIASES.get(key, key)


DUAL_UNIT_TOLERANCE_MM = Decimal("0.05")
_SINGLE_NUM = r"([+-]?(?:\d{1,9}(?:\.\d{0,10})?|\.\d{1,10}))\s*([A-Za-z毫米英寸丝]*)"
_DUAL_UNIT = re.compile(rf"^{_SINGLE_NUM}\s*(?:\[\s*{_SINGLE_NUM}\s*\]|\(\s*{_SINGLE_NUM}\s*\))$")


def millimetres(raw, unit, *, tolerance=False):
    """Reject partial parses, contradictory suffixes, mixed ranges and implied zeroes.

    Also supports real datasheet dual-unit annotations such as ``11.10 [0.437]``
    or ``6.50 mm [0.256 in]`` and rejects mismatched unit conversions (> 0.05 mm).
    """
    if raw is None or raw == "" or isinstance(raw, bool):
        raise ValueError("缺少数值")
    unit = unit_code(unit)
    if unit not in SCALE:
        raise ValueError("单位未确认，仅支持 mm、mil 或 in")
    text = str(raw).replace("−", "-").strip()
    if tolerance:
        text = re.sub(r"^(?:±|\+/-|\+-)\s*", "", text)
    if len(text) > 60:
        raise ValueError("数值多义或格式不明，需复核原标注")
    dual = _DUAL_UNIT.fullmatch(text)
    if dual:
        p_num, p_unit, s_num, s_unit = (
            dual.group(1),
            dual.group(2),
            dual.group(3) or dual.group(5),
            dual.group(4) or dual.group(6),
        )
        if p_unit and unit_code(p_unit) != unit:
            raise ValueError(f"原标注单位 {p_unit} 与 {unit} 矛盾")
        sec_code = unit_code(s_unit) if s_unit else ("in" if unit == "mm" else "mm")
        if sec_code not in SCALE:
            raise ValueError(f"括号内副单位 {s_unit} 不受支持")
        if sec_code == unit:
            raise ValueError("双单位标注主副单位相同，请核对原图")
        try:
            primary_mm = Decimal(p_num) * SCALE[unit]
            secondary_mm = Decimal(s_num) * SCALE[sec_code]
        except InvalidOperation as exc:
            raise ValueError("请填写可核对的十进制尺寸") from exc
        if abs(primary_mm) > 500 or (tolerance and primary_mm < 0):
            raise ValueError("数值超出支持范围或公差为负")
        diff = abs(primary_mm - secondary_mm)
        if diff > DUAL_UNIT_TOLERANCE_MM:
            raise ValueError(
                f"双单位标注不一致：{float(primary_mm):g} mm 与副单位换算 "
                f"{float(secondary_mm):g} mm 相差 {float(diff):.4g} mm，请核对原图"
            )
        return float(primary_mm)
    match = re.fullmatch(_SINGLE_NUM, text)
    if not match:
        raise ValueError("数值多义或格式不明，需复核原标注")
    if match[2] and unit_code(match[2]) != unit:
        raise ValueError(f"原标注单位 {match[2]} 与 {unit} 矛盾")
    try:
        n = Decimal(match[1]) * SCALE[unit]
    except InvalidOperation as exc:
        raise ValueError("请填写可核对的十进制尺寸") from exc
    if abs(n) > 500 or (tolerance and n < 0):
        raise ValueError("数值超出支持范围或公差为负")
    return float(n)


def pad_gaps(pattern):
    """Keep the row index as well as the displayed pin for repeated physical lands."""
    for index, pad in enumerate(pattern.pads):
        for key, name in (
            ("function", "引脚功能"),
            ("x", "中心 X"),
            ("y", "中心 Y"),
            ("width", "宽度"),
            ("height", "高度"),
            ("layer", "层"),
            ("shape", "形状"),
            ("role", "触点或固定脚用途"),
            ("net", "实际网络"),
            ("rotation_deg", "旋转角度"),
            ("hole", "钻孔类型"),
            ("plated", "镀层标记"),
        ):
            if getattr(pad, key) in (None, "", "?"):
                yield index, pad, key, name
        if pad.hole in ("slot", "round") and pad.drill_mm is None:
            yield index, pad, "drill_mm", "钻孔尺寸"


def inspect_record(record):
    """Per-field evidence. Keep incomplete rows for the UI instead of inventing dimensions."""
    errors = []
    source = record.source

    def issue(field, message):
        errors.append(
            {"field": field, "message": message, "source": source.name, "page": source.page}
        )

    if source.kind == "mock":
        issue("source", "需要可核对的来源，Mock 结果不能授权换型")
    elif not source.name:
        issue("source", "缺少图纸或量测来源")
    if source.kind == "drawing" and not (source.sha256 and source.image_sha256):
        issue("source", "图纸缺少原件或所选页的摘要")
    if not record.model or not record.drawing_model:
        issue("model", "请分别填写选用型号与图纸型号")
    elif record.model != record.drawing_model:
        issue("model", f"所选型号 {record.model} 与图纸 {record.drawing_model} 不符")
    elif any(c in record.model for c in "\n\r\t|~<>") or not record.model.isprintable():
        issue("model", "型号包含不可写入的标记")
    if not record.confirmed:
        issue("model", "型号、基准与来源尚未确认")
    if not record.pattern.confirmed or not record.pattern.evidence:
        issue("pattern", "请核对焊盘表、屏蔽脚、定位孔与安装方式的依据")
    structures = record.pattern.structure_checks()
    for feature in structures.values():
        if feature["count"] is None:
            issue("pattern", feature["label"] + "资料缺失，不能按无此结构处理")
    anchored = isinstance(record.pattern, AnchoredPattern)
    if anchored:
        pattern = record.pattern
        for _, pad, key, name in pad_gaps(pattern):
            issue(
                "pattern", f"焊盘 {pad.number} 缺少{name}" + ("" if key == "drill_mm" else "依据")
            )
        if (
            pattern.insertion_mm is None
            or pattern.insertion_tolerance_mm is None
            or not pattern.insertion_evidence
        ):
            issue("pattern", "缺少有效插深、插深公差或止挡依据")
        elif pattern.insertion_mm <= pattern.insertion_tolerance_mm:
            issue("pattern", "有效插深下限必须为正")
    values = {}
    tol = {}
    rows = []
    for name, item in CALLOUTS.items():
        value = record.fields.get(name, Reading())
        raw = value.raw if value.corrected is None else value.corrected
        problems = []
        try:
            if unit_code(value.unit) != unit_code(record.unit):
                raise ValueError(f"字段单位 {value.unit or '空'} 与图纸 {record.unit or '空'} 矛盾")
            n = millimetres(raw, value.unit)
            if n <= 0 and name not in ("offset", "projection"):
                raise ValueError("必须为正值")
            values[name] = n
            if value.tolerance not in (None, ""):
                t = millimetres(value.tolerance, value.unit, tolerance=True)
                if name not in ("offset", "projection") and t >= n:
                    raise ValueError("公差不应超过标称尺寸")
                tol[name] = t
            elif anchored:
                problems.append("固定脚接口缺少制造公差")
        except ValueError as exc:
            problems.append(str(exc))
        if not value.confirmed:
            problems.append("待逐项确认")
        if not value.annotation and not value.region:
            problems.append("未标出来源位置")
        if value.method == "mock":
            problems.append("Mock 读数不能作为工程依据")
        if value.method in ("local_vision", "cloud_vision") and not source.image_sha256:
            problems.append("缺少模型实际输入图片")
        for problem in problems:
            issue(name, item.title + " · " + problem)
        rows.append(
            {
                **value.model_dump(),
                "key": name,
                "label": item.title,
                "code": item.code,
                "source": source.name,
                "page": source.page,
                "mm": values.get(name),
                "tolerance_mm": tol.get(name),
                "problems": problems,
            }
        )

    def inconsistent(field, reason):
        issue(field, reason)
        next(row for row in rows if row["key"] == field)["problems"].append(reason)

    # Each relation stands on its own. Missing lateral offset must not conceal
    # a transposed Z/T pair, and vice versa.
    if {"center_z", "mouth_height"} <= values.keys():
        z, h = values["center_z"], values["mouth_height"]
        if z < h / 2 - 1e-7:
            inconsistent(
                "center_z",
                f"Z {z:g} mm 减去 H 的一半低于安装面 {h / 2 - z:g} mm，请核对中心高度和开槽",
            )
        if "body_z" in values and z + h / 2 > values["body_z"] + 1e-7:
            height = values["body_z"]
            hint = "（疑似 Z 与 T 对调）" if z > height + 1e-7 and height >= h / 2 - 1e-7 else ""
            inconsistent(
                "center_z",
                f"插口上沿 Z + H/2 为 {z + h / 2:g} mm，超过本体高度 T {height:g} mm，请核对 Z、H、T 与安装面{hint}",
            )
    if {"mouth_width", "offset", "body_y"} <= values.keys() and values["mouth_width"] + 2 * abs(
        values["offset"]
    ) > values["body_y"] + 1e-7:
        inconsistent("offset", "插口超出标注本体宽度，请核对 W、D、Y 和封装基准")
    if len(values) == len(CALLOUTS) and source.name:
        ComponentMeasurement(
            source=source.name,
            height_mm=values["body_z"],
            width_mm=values["body_x"],
            footprint_depth_mm=values["body_y"],
        )
    return {
        "record": record.model_dump(mode="json"),
        "structure_checks": structures,
        "rows": rows,
        "mm": values,
        "tolerances_mm": tol,
        "missing_tolerances": sorted(CALLOUTS.keys() - tol.keys()),
        "issues": errors,
    }


def apply_vision(blank, result):
    """Never mix missing readings with preset numbers. Keep the response for correction."""
    kind = result.get("type")
    if (
        kind not in ("local_vision", "cloud_vision")
        or result.get("image_sha256") != blank.source.image_sha256
    ):
        raise ValueError("视觉结果与当前图纸不匹配")
    record = blank.model_copy(deep=True)
    result = result["values"]
    record.drawing_model = result["model"]
    record.unit = result["unit"]
    record.confirmed = False
    record.pattern.confirmed = False
    for key, definition in CALLOUTS.items():
        prior = record.fields.get(key, Reading())
        record.fields[key] = Reading(
            raw=result[definition.code],
            unit=result["unit"],
            tolerance=result["tolerance"],
            region=prior.region,
            annotation=prior.annotation,
            method=kind,
            confirmed=False,
        )
    return record


def verify_transcription(record, result):
    """An imported image and its raw model observations must remain a single pair."""
    readings = {
        k: r for k, r in record.fields.items() if r.method in ("local_vision", "cloud_vision")
    }
    if not readings and not result:
        return
    methods = {r.method for r in readings.values()}
    if not (
        readings.keys() == CALLOUTS.keys()
        and len(methods) == 1
        and isinstance(result, dict)
        and result.get("type") in ("local_vision", "cloud_vision")
        and result.get("type") == next(iter(methods))
        and isinstance(result.get("values"), dict)
        and record.source.image_sha256
        and record.source.image_sha256 == result.get("image_sha256")
        and all(
            isinstance(value := result["values"].get(CALLOUTS[k].code), str)
            and value.strip() == r.raw
            for k, r in readings.items()
        )
    ):
        raise ValueError("视觉原文、图片或原始尺寸不一致，请保留原读数并使用校正栏")
