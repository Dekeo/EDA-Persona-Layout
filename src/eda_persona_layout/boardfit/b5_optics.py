"""Frozen questions and literal labels on two locally archived drawings.

No document is needed to import these records. Only a printed dimension is
scored. The rules do not consume an observed value, even when it agrees.
"""

import json
import math
import re
from collections import Counter
from decimal import Decimal

from ..core.revision_meta import digest
from .b5_drawings import DOCUMENTS

VIEWS = ("page", "crop")
BASE = 1320
SCALE = 4
# Rectangles in the rendered 1320-pixel-wide page. XY from the top left.
CROPS = {
    "USB4135": {
        "front": (48, 389, 331, 182),
        "land": (359, 60, 362, 349),
        "mate": (439, 563, 281, 215),
    },
    "USB4125": {
        "front": (136, 392, 243, 194),
        "land": (388, 46, 324, 362),
        "mate": (459, 591, 267, 214),
    },
}
_COMMON = (
    "Read only the indicated view in this technical drawing. Copy printed values into JSON strings. "
    "Numeric fields contain the decimal number alone, with no unit or multiplier. Use empty string "
    "if the requested annotation is not explicitly shown. Do not calculate or infer missing values. "
)
QUESTIONS = {
    "front": _COMMON
    + "Front elevation looking into the connector. W and H are clear opening width and height, "
    "not the overall metal body. Wplus and Wminus are its signed upper and lower deviations. "
    "Htol is the magnitude of the symmetric height tolerance. Z is a dimension explicitly "
    "drawn from the mounting foot seating plane to the horizontal center line. If missing leave Z blank.",
    "land": _COMMON
    + "Recommended PCB layout, not connector or pin dimensions. Read the X spans between the center "
    "lines of the outermost, middle and innermost pairs in the contact row as outer, middle, inner. "
    "tabX and tabY are the horizontal and vertical distances between centers of the large outer "
    "mounting lands. layoutTol is the PCB layout tolerance magnitude. tabForm is rect for solid "
    "rectangular pads or slot for oblong pads having an internal slot.",
    "mate": _COMMON
    + "Plug and receptacle mating section only. long is the longer axial dimension above the section. "
    "short is the shorter axial dimension with the same origin. minInsertion is a separately printed "
    "minimum insertion depth requirement, if any. Do not subtract or compute.",
}
# Reading labels are independent of model output. Non-numeric states are
# intentionally separate. In particular, outer body height / 2 is never Z.
LABELS = {
    "front": {
        "W": ("插口宽", "8.34", "8.34"),
        "Wplus": ("宽上偏差", "+0.06", "+0.06"),
        "Wminus": ("宽下偏差", "-0.02", "-0.02"),
        "H": ("插口高", "2.56", "2.56"),
        "Htol": ("高公差半幅", "0.04", "0.04"),
        "Z": ("脚底至轴心", "1.68", ""),
    },
    "land": {
        "outer": ("触点外对跨度", "5.50", "5.50"),
        "middle": ("触点中对跨度", "3.04", "3.04"),
        "inner": ("触点内对跨度", "1.00", "1.00"),
        "tabX": ("固定脚横距", "10.25", "8.64"),
        "tabY": ("固定脚排距", "3.58", "3.80"),
        "layoutTol": ("推荐布局公差半幅", "0.05", "0.05"),
        "tabForm": ("图示固定脚形态", "rect", "slot"),
    },
    "mate": {
        "long": ("图示长尺寸", "6.65", "6.65"),
        "short": ("图示短尺寸", "1.85", "1.85"),
        "minInsertion": ("专门注明的最小插深", "", ""),
    },
}


def protocol():
    return {
        "version": "BoardFit-B5/optics-1",
        "documents": {
            key: {
                "sha256": DOCUMENTS[key][0],
                "revision": DOCUMENTS[key][2],
                "page": DOCUMENTS[key][3],
            }
            for key in CROPS
        },
        "questions": QUESTIONS,
        "fields": {
            group: {
                k: {"title": title, "USB4135": a, "USB4125": b}
                for k, (title, a, b) in fields.items()
            }
            for group, fields in LABELS.items()
        },
        "crops": CROPS,
        "base_px": BASE,
        "crop_magnification": SCALE,
        "scope": "两页真实图纸。按图示直接标注预置核对值，非用户确认。空白必须留空，不接受推算。整页与局部为同一页两种视图，不是独立样本。",
        "scoring": "数值按带符号十进制精确比较，忽略首尾空格和末尾小数零。其余仅接受 rect、slot 或题设的空字符串。未返回有效结果计作失败。",
    }


def score_field(value, expected):
    if not isinstance(value, str):
        return "failed"
    value = value.strip()
    if not expected:
        return "absent" if not value else "extra"
    if not value:
        return "missed"
    if expected in ("rect", "slot"):
        return "match" if value == expected else "different"
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)", value):
        return "different"
    return "match" if Decimal(value) == Decimal(expected) else "different"


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("读图回执含重复字段")
    return result


def _is_hash(s):
    return isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)


def _keys():
    for name, regions in CROPS.items():
        for group in regions:
            for view in VIEWS:
                yield name, group, view, f"{name}-{group}-{view}"


def _inspect_protocol(declaration, records):
    if not isinstance(declaration, dict) or digest(declaration.get("protocol")) != digest(
        protocol()
    ):
        raise ValueError("读图问题、预置值或文档版本有变")
    views = declaration.get("views")
    keys = {k for *_, k in _keys()}
    if not isinstance(views, dict) or set(views) != keys or set(records) != keys:
        raise ValueError("整页与局部必须逐一留存回执，失败也要保留")
    full = {}
    for name, group, view, key in _keys():
        details = views[key]
        size = [BASE, 934] if view == "page" else [n * SCALE for n in CROPS[name][group][2:]]
        if (
            not isinstance(details, dict)
            or not _is_hash(details.get("sha256"))
            or details.get("pixels") != size
            or (view == "page" and full.setdefault(name, details) != details)
        ):
            raise ValueError("同一文档的渲染版本或局部尺寸不符 · " + key)
    if len({v["sha256"] for v in views.values()}) != len(CROPS) * (len(LABELS) + 1):
        raise ValueError("不同文档或不同视区的图像被重复使用")
    return views


def _observation(group, item, image_hash):
    if not isinstance(item, dict):
        raise TypeError("读图回执错位")
    if item.get("pass") is False:
        if (
            set(item) != {"pass", "error"}
            or not isinstance(item["error"], str)
            or not item["error"]
        ):
            raise ValueError("未保存读图失败原因")
        return None
    obs = item.get("observation")
    fields = list(LABELS[group])
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {k: {"type": "string", "maxLength": 24} for k in fields},
        "required": fields,
    }
    if (
        item.get("pass") is not True
        or not isinstance(obs, dict)
        or (
            obs.get("type") != "local_vision"
            or obs.get("mode") != "llama-server --offline --mmproj (local) --chat-template chatml"
            or obs.get("model") != "qwen3-vl:4b"
            or obs.get("confirmed") is not False
            or obs.get("prompt") != QUESTIONS[group]
            or obs.get("schema") != schema
            or obs.get("image_sha256") != image_hash
            or not all(_is_hash(obs.get(k)) for k in ("model_sha256", "projector_sha256"))
            or type(obs.get("seconds")) not in (int, float)
            or not math.isfinite(obs["seconds"])
            or obs["seconds"] < 0
            or not isinstance(obs.get("raw"), str)
        )
    ):
        raise ValueError("本机视觉回执、输入或未确认状态不符")
    values = json.loads(obs["raw"], object_pairs_hook=unique)
    if (
        not isinstance(values, dict)
        or set(values) != set(fields)
        or any(not isinstance(v, str) or len(v) > 24 for v in values.values())
        or values != obs.get("values")
    ):
        raise ValueError("原始读数与结构化值不符")
    return obs


def _summary(rows, view):
    counts = Counter(row[view]["status"] for row in rows)
    return {
        "total": len(rows),
        "printed": sum(bool(row["expected"]) for row in rows),
        **{k: counts[k] for k in ("match", "absent", "missed", "different", "extra", "failed")},
        "correct": counts["match"] + counts["absent"],
    }


def _spacing():
    def value(k, index):
        return Decimal(LABELS["land"][k][index])

    # Assume the drawing's ±layout tolerance applies independently to
    # each printed span. Report a pitch separation, not an assembly gap.
    delta = {k: value(k, 1) - value(k, 2) for k in ("tabX", "tabY")}
    band = value("layoutTol", 1) + value("layoutTol", 2)
    return {
        k: {
            "nominal_mm": float(d),
            "half_mm": float(d / 2),
            "min_pitch_difference_mm": float(max(Decimal(0), abs(d) - band)),
        }
        for k, d in delta.items()
    }


def assess(declaration, records):
    """Grade all views, including failures. Observations cannot flow into CAD."""
    images = _inspect_protocol(declaration, records)
    rows = {}
    readings = {}
    model = {}
    for name, group, view, key in _keys():
        obs = _observation(group, records[key], images[key]["sha256"])
        if obs:
            identity = {k: obs[k] for k in ("model", "mode", "model_sha256", "projector_sha256")}
            if model and model != identity:
                raise ValueError("整页与局部调用的模型或投影文件不一致")
            model = identity
        readings[key] = {
            "ok": obs is not None,
            "record_sha256": digest(records[key]),
            "raw": obs["raw"] if obs else None,
            "seconds": obs["seconds"] if obs else None,
            **images[key],
        }
        for field, labels in LABELS[group].items():
            expected = labels[1 if name == "USB4135" else 2]
            row = rows.setdefault(
                (name, group, field),
                {
                    "name": name,
                    "group": group,
                    "field": field,
                    "title": labels[0],
                    "expected": expected,
                },
            )
            value = obs["values"][field] if obs else None
            row[view] = {"value": value, "status": score_field(value, expected)}
    results = list(rows.values())
    for row in results:
        a, b = (row[v] for v in VIEWS)
        # Equality between reads alone is no evidence of correctness.
        row["agree"] = (
            a["status"] == b["status"]
            and a["status"] != "failed"
            and (
                a["value"].strip() == b["value"].strip()
                or score_field(a["value"], b["value"].strip()) == "match"
            )
        )
    return {
        "protocol_sha256": digest(declaration),
        "documents": protocol()["documents"],
        "scope": protocol()["scope"],
        "scoring": protocol()["scoring"],
        "model": model,
        "observations": readings,
        "rows": results,
        "summary": {view: _summary(results, view) for view in VIEWS},
        "agreement": sum(row["agree"] for row in results),
        "false_agreement": sum(
            row["agree"] and row["page"]["status"] not in ("match", "absent") for row in results
        ),
        "spacing": _spacing(),
        "confirmed": False,
        "write_allowed": False,
    }
