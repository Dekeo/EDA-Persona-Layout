"""Corrupt only throwaway synthetic copies, including self-consistent old outputs."""

import csv
import json
import shutil

import pytest
from test_boardfit_b7_generation_check import encode, payloads, rebuild_index
from test_boardfit_b7_modules import WISH
from test_boardfit_b8_generation import generate

from eda_persona_layout.boardfit.generation_check import check_generation
from eda_persona_layout.core.revision_meta import digest, sha256


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    out = tmp_path_factory.mktemp("initial") / "new"
    result, _ = generate(out, WISH, "modules")
    assert result.ok, result.critic_report
    return out


def _read(root, name):
    return json.loads((root / name).read_bytes())


def _bom_damage(path, ref, column, value):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    row = next(r for r in rows if r[0] == ref)
    assert row[column] != value
    row[column] = value
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        csv.writer(stream).writerows(rows)


@pytest.mark.parametrize(
    "fault,ref",
    [
        ("role", "D1"),
        ("supply", "J2"),
        ("unit", "R1"),
        ("wiring", "D2"),
        ("quantity", "主灯"),
        ("record", "需求"),
        ("missing", "需求"),
        ("summary", "复验"),
        ("attachment", "摘要"),
    ],
)
def test_evidence_cannot_be_repaired_by_only_reindexing(base, tmp_path, fault, ref):
    root = shutil.copytree(base, tmp_path / "copy")
    path = root / "module_bom.csv"
    if fault == "role":
        _bom_damage(path, "D1", 1, "Charge LED (red)")
    elif fault == "supply":
        _bom_damage(path, "J2", 1, "Protected 2S battery")
    elif fault == "unit":
        _bom_damage(path, "R1", 2, "5.1kΩΩ")
    elif fault == "wiring":
        _bom_damage(path, "D2", 5, "2=VIN 1=LEDK")
    elif fault in {"quantity", "record", "missing"}:
        contract = root / "generation_requirements.json"
        if fault == "missing":
            contract.unlink()
        else:
            row = json.loads(contract.read_bytes())
            if fault == "quantity":
                row["items"]["main_count"]["expected"] = 8
            else:
                row["text"] += "。电池使用两块串联"
            row["revision"] = digest({k: v for k, v in row.items() if k != "revision"})
            encode(contract, row)
    elif fault == "summary":
        report = _read(root, "generation_review.json")
        report["rows"][0]["actual"] = 8
        encode(root / "generation_review.json", report)
        trace = _read(root, "workflow_trace.json")
        trace["delivery"]["requirement_check"]["digest"] = digest(report)
        encode(root / "workflow_trace.json", trace)
    else:
        with path.open("ab") as f:
            f.write(b"!")
    if fault != "attachment":
        rebuild_index(root)
    before = payloads(root)
    result = check_generation(root, WISH)
    assert not result["passed"] and ref in result["error"], result
    assert result["stage"] and payloads(root) == before
    if fault == "unit":
        assert "5.1kΩΩ" in result["error"]


@pytest.mark.parametrize(
    "extra,key,actual",
    [
        ("供电采用两块串联的锂电池", "battery", "1S"),
        ("呼吸灯需要8颗", "main_count", 1),
    ],
)
def test_consistent_legacy_native_files_cannot_override_original_wish(
    base, tmp_path, extra, key, actual
):
    root = shutil.copytree(base, tmp_path / "legacy")
    trace = _read(root, "workflow_trace.json")
    origin = _read(root, "module_origin.json")
    # Simulate a pre-contract project. All native bytes and the reported adoption
    # agree about a single lamp and cell. Only the original request contradicts it.
    for name in ("generation_review.json", "generation_requirements.json"):
        (root / name).unlink()
    for k in ("requirement_check", "requirements_revision", "evidence_files", "proposal_check"):
        trace["delivery"].pop(k, None)
    origin.pop("requirements_revision", None)
    text = WISH + "。" + extra
    trace["provider_info"]["generation"]["wish_sha256"] = origin["input_sha256"] = sha256(
        text.encode()
    )
    encode(root / "module_origin.json", origin)
    encode(root / "workflow_trace.json", trace)
    rebuild_index(root)
    before = payloads(root)
    report = check_generation(root, text)
    assert not report["passed"] and extra in report["error"]
    assert report["checks"]["manifest"]
    row = next(r for r in report["requirement_check"]["rows"] if r["key"] == key)
    assert row["actual"] == actual and row["status"] == "conflict"
    assert payloads(root) == before


def test_existing_copy_cannot_be_replaced_by_another_wish(base, tmp_path):
    root = shutil.copytree(base, tmp_path / "owned")
    before = payloads(root)
    result, calls = generate(root, WISH, "modules")
    assert not result.ok and not calls and payloads(root) == before
