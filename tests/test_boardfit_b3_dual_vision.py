"""Offline tests for BF-837 misread gating, dual-unit mm [inch] checks, and dual-vision compare."""

import base64
import json
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.b3_examples import demo_record
from eda_persona_layout.boardfit.port_records import (
    LandPattern,
    PortRecord,
    Source,
    apply_vision,
    inspect_record,
    millimetres,
    verify_transcription,
)
from eda_persona_layout.core.revision_meta import sha256
from eda_persona_layout.llm import port_vision
from eda_persona_layout.llm.provider import ProviderConfig

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@pytest.mark.parametrize(
    "raw,unit,expected",
    [
        ("11.10 [0.437]", "mm", 11.10),
        ("6.50 mm [0.256 in]", "mm", 6.50),
        ("1.50 [0.059]", "mm", 1.50),
        ("+0.35 [+0.014]", "mm", 0.35),
        ("-0.25 (-0.010)", "mm", -0.25),
        ("0.256 [6.50 mm]", "in", 6.5024),
    ],
)
def test_dual_unit_consistent_pairs_parse_cleanly(raw, unit, expected):
    assert millimetres(raw, unit) == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize(
    "raw,unit",
    [
        ("11.10 [0.500]", "mm"),
        ("6.50 [0.100]", "mm"),
        ("1.64 [0.129]", "mm"),
        ("6.50 mm [6.50 mm]", "mm"),
        ("6.50 [0.256 km]", "mm"),
        ("+0.35 [-0.014]", "mm"),
    ],
)
def test_dual_unit_mismatched_pairs_are_rejected(raw, unit):
    with pytest.raises(ValueError, match="双单位|副单位|矛盾"):
        millimetres(raw, unit)


def test_bf837_transposed_zt_detected_and_corrected_still_blocked_without_offset_or_pads():
    blank = PortRecord(
        model="BF-837",
        drawing_model="",
        unit="",
        source=Source(
            name="2.jpg",
            page=1,
            sha256="a" * 64,
            image_sha256=sha256(PNG),
            kind="drawing",
        ),
        pattern=LandPattern(
            name="",
            evidence="",
            mount="",
            datum="",
            face="",
            pads=[],
            shields=None,
            locators=None,
            slots=None,
            confirmed=False,
        ),
        fields={},
        confirmed=False,
    )
    raw_vision = {
        "type": "local_vision",
        "model": "qwen3-vl:4b",
        "image_sha256": sha256(PNG),
        "prompt": port_vision.PROMPT,
        "values": {
            "model": "BF-837",
            "unit": "mm",
            "tolerance": "+/- 0.03 mm",
            "W": "6.57",
            "H": "2.52",
            "D": "",
            "Z": "3.28",
            "L": "4.46",
            "P": "+0.08",
            "X": "8.92",
            "Y": "7.54",
            "T": "1.64",
        },
    }
    rec = apply_vision(blank, raw_vision)
    before = inspect_record(rec)
    msgs = [it["message"] for it in before["issues"]]
    assert any("Z + H/2" in m and "疑似 Z 与 T 对调" in m for m in msgs)

    # Human corrects Z=1.64 and T=3.28 and confirms every printed value,
    # yet D is unprinted and land pattern evidence is absent -> must remain blocked.
    rec.confirmed = True
    rec.fields["center_z"].corrected = "1.64"
    rec.fields["body_z"].corrected = "3.28"
    for k, fld in rec.fields.items():
        if k != "offset":
            fld.confirmed = True
            fld.annotation = f"BF-837 {k}"
    after = inspect_record(rec)
    assert not any("Z + H/2" in it["message"] for it in after["issues"])
    assert any(it["field"] == "offset" and "缺少数值" in it["message"] for it in after["issues"])
    assert any(it["field"] == "pattern" for it in after["issues"])
    verify_transcription(rec, raw_vision)


def test_cloud_vision_requires_opt_in_and_sends_pixels_only(monkeypatch):
    cfg = ProviderConfig(
        name="demo",
        vendor="openai",
        api_style="openai_compatible",
        base_url="https://example.invalid/v1",
        api_key="sk-secret-token",
        model="gpt-4o-mini",
    )
    with pytest.raises(ValueError, match="未授权"):
        port_vision.transcribe_provider(cfg, PNG, allow_cloud=False)

    mock_cfg = cfg.model_copy(update={"api_style": "mock"})
    with pytest.raises(ValueError, match="Mock"):
        port_vision.transcribe_provider(mock_cfg, PNG, allow_cloud=True)

    captured = []
    values = {
        "model": "BF-901",
        "unit": "mm",
        "tolerance": "+/- 0.04 mm",
        "W": "6.48 [0.255]",
        "H": "2.56 [0.101]",
        "D": "+0.38 [+0.015]",
        "Z": "1.62 [0.064]",
        "L": "4.44 [0.175]",
        "P": "+0.14 [+0.006]",
        "X": "8.88 [0.350]",
        "Y": "7.46 [0.294]",
        "T": "3.24 [0.128]",
    }

    def fake_http(self, path, payload, attempts, *, timeout_sec=None, original_tokens=None):
        captured.append((path, payload))
        body = {
            "choices": [{"message": {"content": json.dumps(values)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 40},
        }
        return SimpleNamespace(is_success=True, status_code=200, json=lambda: body)

    monkeypatch.setattr("eda_persona_layout.llm.provider.UnifiedLLMClient._http", fake_http)
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    with pytest.raises(ValueError, match="离线"):
        port_vision.transcribe_provider(cfg, PNG, allow_cloud=True)
    assert not captured
    monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY")
    res = port_vision.transcribe_provider(cfg, PNG, allow_cloud=True)
    assert res["type"] == "cloud_vision"
    assert res["confirmed"] is False
    assert res["image_sha256"] == sha256(PNG)
    assert captured[0][0] == "/chat/completions"
    parts = captured[0][1]["messages"][0]["content"]
    assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert parts[1] == {"type": "text", "text": port_vision.PROMPT}

    # Verify cloud_vision integrates cleanly with apply_vision & verify_transcription
    base = demo_record("direct")
    base.source = Source(
        name="1.png", page=1, sha256="b" * 64, image_sha256=sha256(PNG), kind="drawing"
    )
    applied = apply_vision(base, res)
    assert applied.fields["mouth_width"].method == "cloud_vision"
    verify_transcription(applied, res)


def test_cross_model_comparison_flags_zt_swap_and_accepts_dual_unit_equivalence():
    img_hash = sha256(PNG)
    m1 = {
        "model": "qwen3-vl:4b",
        "image_sha256": img_hash,
        "prompt": port_vision.PROMPT,
        "values": {
            "model": "BF-902",
            "unit": "mm",
            "tolerance": "+/- 0.03 mm",
            "W": "6.36",
            "H": "2.44",
            "D": "",
            "Z": "3.42",
            "L": "4.52",
            "P": "-0.06",
            "X": "8.96",
            "Y": "7.58",
            "T": "1.58",
        },
    }
    m2 = {
        "model": "second-vl",
        "image_sha256": img_hash,
        "prompt": port_vision.PROMPT,
        "values": {
            "model": "BF-902",
            "unit": "mm",
            "tolerance": "+/- 0.03 mm",
            "W": "6.36 [0.250]",
            "H": "2.44 [0.096]",
            "D": "",
            "Z": "1.58 [0.062]",
            "L": "4.52 [0.178]",
            "P": "-0.06 [-0.002]",
            "X": "8.96 [0.353]",
            "Y": "7.58 [0.298]",
            "T": "3.42 [0.135]",
        },
    }
    diff = port_vision.compare_transcriptions(m1, m2)
    disagreed = {d["field"] for d in diff["disagreements"]}
    assert disagreed == {"Z", "T"}
    assert "W" in diff["agreed_fields"] and "D" in diff["agreed_fields"]
    assert diff["agreement_rate"] == pytest.approx(10 / 12, abs=1e-4)
