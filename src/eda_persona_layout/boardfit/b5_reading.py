"""Link the seven advisory fields back to the verbatim brief. No permissions here."""

import math
import re

from ..core.revision_meta import digest
from .b5_brief import (
    _ALIASES,
    FIXTURES,
    compare_advice,
    decode_observation,
    literal_identifiers,
    read_advice,
)
from .b5_constraints import _position_terms
from .brief_layout import normalized_chunks
from .port_brief import read_only_matches

# A literal mention is evidence for the reviewer, not a proof of its semantics.
_LABELS = {
    "ref": ("位号", None),
    "replacement_reason": ("换型原因", None),
    "keep": ("结构提及", "keep_quote"),
    "movement": ("移动范围", "movement_quote"),
    "traces": ("改线范围", "traces_quote"),
    "protect_nets": ("点名保护", "traces_quote"),
    "preview_only": ("只读要求", "preview_quote"),
}


def _word(token):
    return rf"(?<![A-Za-z0-9_]){re.escape(token)}(?![A-Za-z0-9_])"


def _normalized(text):
    """NFKC can change length. Return a map to original Python/JS code points."""
    normalized = []
    index = []
    for i, chunk in enumerate(normalized_chunks(text)):
        for char in chunk:
            normalized.append(char)
            index.append(i)
    return "".join(normalized), index


def _literal(text, index, found):
    start = index[found.start()]
    end = index[found.end() - 1] + 1
    return {"start": start, "end": end, "text": text[start:end]}


def _anchors(text, ref, names):
    normalized, index = _normalized(text)

    def find(pattern):
        return [_literal(text, index, m) for m in re.finditer(pattern, normalized, re.IGNORECASE)]

    keep = {FIXTURES[key]: find(pattern) for key, pattern in _ALIASES.items()}
    terms = [item for hits in keep.values() for item in hits]
    named = [span for name in names for span in find(_word(name))]
    moves = find(r"移动|挪动?|平移|位移|偏移|只(?:允许|能|可)?(?:调整|动)|不许动|不动|锁定|别碰")
    # Match across spaces without highlighting a reformatted copy of the text.
    sparse = [i for i, char in enumerate(normalized) if not char.isspace()]
    compact = "".join(normalized[i] for i in sparse)
    compact_index = [index[i] for i in sparse]
    moves += [_literal(text, compact_index, m) for m in _position_terms(compact, ref)]
    preview = [
        _literal(text, compact_index, m)
        for m in read_only_matches(compact, preliminary=True, operation="replace")
    ]
    anchors = {
        "ref": find(_word(ref)),
        "replacement_reason": find(r"(?<![未不没非])(?<!没有)(?<!并非)停产|备选"),
        "keep": terms,
        "movement": moves,
        "traces": named + find(r"必要的?走线|布线|走线|改线|重布|网络|铜线|过孔"),
        "protect_nets": named,
        "preview_only": preview,
    }
    return anchors, [key for key, values in keep.items() if values]


def _signals(scope):
    intent = scope["intent"]
    protected = intent["protected_nets"]
    names = list(dict.fromkeys([*protected, *intent["only_route"]]))
    anchors, structures = _anchors(scope["text"], scope["ref"], names)
    # Cite the whole bound predicate (including a numeric unit) instead of
    # highlighting every occurrence of a verb, e.g. one about a fixed button.
    # V1 receipts have no basis and retain their original literal anchors.
    for key, rows in (
        ("ref", [x for x in scope.get("basis", ()) if x["action"] == "target"]),
        (
            "movement",
            [
                x
                for x in scope.get("basis", ())
                if x["subject"] == scope["ref"] and x["effect"] in {"part_lock", "limit"}
            ],
        ),
        ("preview_only", [x for x in scope.get("basis", ()) if x["effect"] == "analysis_only"]),
    ):
        if rows:
            anchors[key] = [{k: row[k] for k in ("start", "end", "text")} for row in rows]
    if intent["only_route"]:
        anchors["protect_nets"] = [
            s
            for s in anchors["protect_nets"]
            if s["text"].casefold() in {name.casefold() for name in protected}
        ]
    reasons = {s["text"] for s in anchors["replacement_reason"]}
    movement = "未说明"
    if scope["locked"] or scope["max_shift_mm"] == 0:
        movement = "禁止移动"
    elif intent["only_move"]:
        movement = "仅接口"
    traces = "未说明"
    if intent["protect_all"]:
        traces = "禁止改线"
    elif names:
        traces = "限定网络"
    elif re.search(r"必要的?(?:走线|布线|重布)", re.sub(r"\s+", "", scope["text"])):
        traces = "必要走线"
    values = {
        "ref": scope["ref"],
        "replacement_reason": next((v for v in ("停产", "备选") if v in reasons), "未说明"),
        "keep": structures,
        "movement": movement,
        "traces": traces,
        "protect_nets": protected,
        "preview_only": scope["preview_only"],
    }
    return values, anchors


def _quote(text, quote):
    if not quote:
        return None
    i = text.find(quote)
    if i < 0:
        return {"text": quote, "start": None, "end": None, "count": 0}
    return {"text": quote, "start": i, "end": i + len(quote), "count": text.count(quote)}


def _same(left, right):
    if isinstance(left, list):
        return sorted(left) == sorted(right)
    return left == right


def explain(scope, observation):
    """Produce display-only comparisons from the frozen scope and raw reading."""
    text = scope["text"]
    values, anchors = _signals(scope)
    item = observation.get("values")
    fields = []
    for key, (title, source) in _LABELS.items():
        evidence = sorted(anchors[key], key=lambda s: (s["start"], s["end"]))
        value = item[key] if item else None
        fields.append(
            {
                "key": key,
                "title": title,
                "rule": values[key],
                "model": value,
                "same": _same(value, values[key]) if item else None,
                "literals": evidence[:24],
                "literal_count": len(evidence),
                "quote": _quote(text, observation.get("quotes", {}).get(source)),
            }
        )
    differences = compare_advice(observation, text, scope, scope["ref"])
    disagreed = [field["title"] for field in fields if field["same"] is False]
    if disagreed:
        differences.insert(0, "逐项读数不同，需核对" + "、".join(disagreed))
    return {**observation, "fields": fields, "differences": differences}


def validate_observation(text, item):
    """Check transcript consistency, not the authenticity of the local model."""
    expected = read_advice(text)
    if item.get("status") == "observed":
        seconds = item.get("seconds")
        if (
            not isinstance(item.get("model"), str)
            or not item["model"].strip()
            or not isinstance(item.get("sha256"), str)
            or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
            or type(seconds) not in (float, int)
            or not math.isfinite(seconds)
            or seconds < 0
        ):
            raise ValueError("本机模型回执不完整")
        expected.update(
            kind="local_gguf",
            status="observed",
            literal_identifiers=literal_identifiers(text),
            **{k: item.get(k) for k in ("model", "sha256", "seconds", "raw")},
            **decode_observation(text, item.get("raw")),
        )
    elif item.get("status") == "failed":
        # Even malformed responses remain visible, never as valid observations.
        expected.update(
            kind="local_gguf",
            status="failed",
            literal_identifiers=literal_identifiers(text),
            reason="本机模型未返回符合字段约定的读数，继续按确定性规则复核",
        )
        if item.get("raw") is not None:
            try:
                decode_observation(text, item["raw"])
            except (ValueError, RecursionError):
                expected.update({k: item.get(k) for k in ("model", "sha256", "seconds", "raw")})
            else:
                raise ValueError("有效的本机模型回执被标为失败")
    if digest(expected) != digest(item):
        raise ValueError("本机需求原文、模型原始值或字段解码不一致")
    return expected


def verify_explanation(scope, advice):
    """Reconstruct annotations independently when publishing an offline report."""
    if not isinstance(advice, dict) or not advice:
        raise ValueError("缺少需求回读")
    raw = {k: v for k, v in advice.items() if k not in {"fields", "differences"}}
    rebuilt = explain(scope, validate_observation(scope["text"], raw))
    if digest(rebuilt) != digest(advice):
        raise ValueError("需求原文定位或分歧已改变，请重新比选")
    return rebuilt


def frozen_reading(text, info, advice):
    """Rebind an archived explanation to the sealed, actual plan restrictions."""
    original = info["scope"]
    scope = {
        "text": text,
        "ref": info["ref"],
        **({"basis": original["basis"]} if "basis" in original else {}),
        "intent": original["intent"],
        "locked": original["user_locked"] or original["file_locked"],
        "preview_only": original["preview_only"],
        "max_shift_mm": original["max_shift_mm"],
        "allowed_nets": original["allowed"],
        "protected_nets": original["protected"],
    }
    reviewed = verify_explanation(scope, advice)
    return {"scope": scope, "advice": reviewed, "archived_model": info["new"]["record"]["model"]}
