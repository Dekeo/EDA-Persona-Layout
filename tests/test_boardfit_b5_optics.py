"""No PDFs, OCR, local model or vendor records. All responses are artificial test doubles."""

import json
import runpy
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.b5_optics import (
    BASE,
    CROPS,
    LABELS,
    QUESTIONS,
    SCALE,
    VIEWS,
    assess,
    protocol,
    score_field,
)
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.llm.port_vision import transcribe_local_fields

script = runpy.run_path(str(Path(__file__).parents[1] / "scripts" / "boardfit_b5_optics.py"))
check, run = script["check"], script["run"]


@pytest.mark.parametrize(
    "got,expected,status",
    [
        ("+0.020", "-0.02", "different"),
        ("+.060", "+0.06", "match"),
        (" 2.56000 ", "2.56", "match"),
        ("3", "3.1", "different"),
        ("NaN", "-0.02", "different"),
        ("0e1", "0.0", "different"),
        ("−0.02", "-0.02", "different"),
        ("not shown", "", "extra"),
        ("1.58", "", "extra"),
        ("", "", "absent"),
        ("", "1.68", "missed"),
        (None, "", "failed"),
        ("slot", "rect", "different"),
        ("8.34±0.05", "8.34", "different"),
    ],
)
def test_literal_scoring(got, expected, status):
    assert score_field(got, expected) == status


def example():
    views = {}
    records = {}
    for index, (name, groups) in enumerate(CROPS.items(), 1):
        for group, crop in groups.items():
            values = {k: val[index] for k, val in LABELS[group].items()}
            for view in VIEWS:
                key = f"{name}-{group}-{view}"
                full = view == "page"
                image = digest(name if full else key)
                views[key] = {
                    "sha256": image,
                    "pixels": [BASE, 934] if full else [SCALE * n for n in crop[2:]],
                }
                obs = {
                    "image_sha256": image,
                    "model": "qwen3-vl:4b",
                    "model_sha256": digest("synthetic weight"),
                    "mode": "llama-server --offline --mmproj (local) --chat-template chatml",
                    "projector_sha256": digest("synthetic projector"),
                    "confirmed": False,
                    "seconds": 0.01,
                    "prompt": QUESTIONS[group],
                    "type": "local_vision",
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {k: {"type": "string", "maxLength": 24} for k in values},
                        "required": list(values),
                    },
                    "values": dict(values),
                    "raw": json.dumps(values),
                }
                records[key] = {"pass": True, "observation": obs}
    return {"protocol": protocol(), "views": views}, records


def test_unanimous_reads_never_authorize_a_real_design():
    declaration, records = example()
    result = assess(declaration, records)
    assert result["agreement"] == 32
    assert result["false_agreement"] == 0
    assert result["summary"]["page"]["correct"] == 32
    assert result["summary"]["page"]["printed"] == 29
    assert result["spacing"]["tabX"] == {
        "nominal_mm": 1.61,
        "half_mm": 0.805,
        "min_pitch_difference_mm": 1.51,
    }
    assert result["spacing"]["tabY"] == {
        "nominal_mm": -0.22,
        "half_mm": -0.11,
        "min_pitch_difference_mm": 0.12,
    }
    assert result["confirmed"] is False and result["write_allowed"] is False


def test_joint_failure_does_not_turn_a_guess_into_evidence():
    declaration, records = example()
    records["USB4135-mate-crop"] = {"pass": False, "error": "artificial fault"}
    for view in VIEWS:
        obs = records[f"USB4125-front-{view}"]["observation"]
        obs["values"].update(Z="1.58", Wminus="0.020" if view == "crop" else ".02", W="")
        obs["raw"] = json.dumps(obs["values"])
    result = assess(declaration, records)
    assert result["agreement"] == 29
    assert result["false_agreement"] == 3
    assert result["summary"]["page"]["correct"] == 29
    assert result["summary"]["crop"] == {
        "total": 32,
        "printed": 29,
        "match": 25,
        "absent": 1,
        "missed": 1,
        "different": 1,
        "extra": 1,
        "failed": 3,
        "correct": 26,
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("raw", '{"W":"1","W":"2"}'),
        ("seconds", float("inf")),
        ("seconds", False),
        ("confirmed", True),
        ("type", "provider"),
        ("prompt", "read anything"),
        ("model", "mock"),
        ("schema", {}),
        ("image_sha256", digest("other")),
        ("projector_sha256", digest("other")),
        ("model_sha256", ""),
    ],
)
def test_substitutions(field, value):
    declaration, records = example()
    records["USB4135-front-crop"]["observation"][field] = value
    with pytest.raises(ValueError):
        assess(declaration, records)


def test_required_inputs_and_view_identity():
    declaration, records = example()
    rec = records.pop("USB4135-front-crop")
    with pytest.raises(ValueError, match="逐一"):
        assess(declaration, records)
    records["USB4135-front-crop"] = rec
    declaration["views"]["USB4135-front-page"]["sha256"] = digest("swapped")
    with pytest.raises(ValueError, match="渲染版本"):
        assess(declaration, records)


def test_read_only_roundtrip_and_tampering(tmp_path):
    plan, records = example()
    for key, value in {**records, "protocol": plan}.items():
        (tmp_path / f"{key}.json").write_text(json.dumps(value), "utf8")
    report = check(tmp_path, plan, verify=False)
    assert check(tmp_path) == report
    with pytest.raises(FileExistsError):
        check(tmp_path, plan, verify=False)
    with pytest.raises(ValueError, match="渲染结果"):
        check(tmp_path, {})
    report["summary"]["page"]["correct"] = 1
    (tmp_path / "summary.json").write_text(json.dumps(report), "utf8")
    with pytest.raises(ValueError, match="汇总"):
        check(tmp_path)


def test_no_provider_no_online_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("EDA_PERSONA_OFFLINE_ONLY", raising=False)
    with pytest.raises(ValueError, match="仅供本地"):
        run(tmp_path, tmp_path / "absent")
    for flag in ("0", "1"):
        monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", flag)
        with pytest.raises(ValueError, match="本机 GGUF"):
            transcribe_local_fields(object(), b"", prompt="read", fields=("W",))
    with pytest.raises(ValueError, match="归档之外"):
        run(tmp_path, tmp_path / "absent")
    assert not list(tmp_path.iterdir())
