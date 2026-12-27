"""Isolated receipt and rigid registration checks. No archived data or editor needed."""

import csv
import json
from copy import deepcopy
from io import StringIO
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.b5_survey_view import (
    SURVEY_FILES,
    candidate_csv,
    check_counts,
    load_catalogue,
)
from eda_persona_layout.boardfit.port_survey import (
    compare_pair,
    hole_registration,
    pad_inventory,
    pad_signature,
    read_footprint,
)
from eda_persona_layout.core.revision_meta import sha256


def geometry():
    return {
        "uuid": "demo",
        "bodyBBox": {"minX": -30, "maxX": 30, "minY": -10, "maxY": 20},
        "pads": [
            {
                "padNumber": str(i),
                "padId": f"id{i}",
                "x": i * 10,
                "y": 3,
                "shape": "RECT",
                "rotation": 0,
                "width": 2,
                "height": 4,
                "layerIds": [1],
                "plated": False,
                "type": "NORMAL",
            }
            for i in range(6)
        ],
    }


def parts():
    old = {
        "code": "left",
        "mount": "side",
        "geometry": geometry(),
        "missing": ["插深"],
        "circles_mil": {"1": [-1, -7, 3], "2": [61, -7, 3]},
    }
    new = deepcopy(old)
    new["code"] = "right"
    return old, new


def test_compare_does_not_drop_duplicate_numbers_or_hidden_geometry():
    g = geometry()
    g["pads"][4]["padNumber"] = "1"
    g["pads"][4]["bbox"] = {"minX": 1}
    actual = deepcopy(g["pads"])[::-1]
    for i, pad in enumerate(actual):
        pad["padId"] = f"p{i}"
    assert pad_inventory(g)["repeated_numbers"] == {"1": 2}
    assert pad_signature(actual) == pad_signature(g["pads"])
    actual[1]["bbox"]["minX"] = 2
    assert pad_signature(actual) != pad_signature(g["pads"])
    with pytest.raises(ValueError, match="脚号不唯一"):
        hole_registration(g["pads"], {"hole": [0, 0, 1]})


def test_registration_survives_rotation_translation_and_reversal():
    old, new = parts()
    a = hole_registration(old["geometry"]["pads"], old["circles_mil"])
    for p in new["geometry"]["pads"]:
        p["x"], p["y"] = -p["y"] - 12, p["x"] + 123
    circles = {k: [-y - 12, x + 123, r] for k, (x, y, r) in new["circles_mil"].items()}
    b = hole_registration(new["geometry"]["pads"][::-1], circles)
    for x, y in zip(a["holes"], b["holes"], strict=True):
        assert x["distance_mm"] == y["distance_mm"] == pytest.approx(0.254)
        assert x["along_mm"] == y["along_mm"]
    new["geometry"]["pads"][1]["x"] += 0.1
    with pytest.raises(ValueError, match="共线"):
        hole_registration(new["geometry"]["pads"], circles)


@pytest.mark.parametrize("shift", [-2, 0, 0.025, 1, 18])
def test_same_uuid_does_not_authorize_replacement(shift):
    old, new = parts()
    for point in new["circles_mil"].values():
        point[1] += shift
    result = compare_pair(old, new)
    assert result["same_pad_records"] and result["same_uuid"] and not result["write_allowed"]
    assert result["status"] == ("blocked" if shift else "review")
    assert result["holes"][0]["residual_mm"] == pytest.approx(abs(shift) * 0.0254)
    new["mount"] = "vertical"
    assert any("安装" in s for s in compare_pair(old, new)["conflicts"])


def test_top_pad_flag_does_not_hide_extra_features():
    g = geometry()
    docs = [
        ("DOCHEAD", "", {"docType": "FOOTPRINT", "uuid": "demo"}),
        ("FILL", "hole", {"layerId": 12, "path": ["CIRCLE", 0, -7, 3], "fillStyle": "SOLID"}),
        ("POLY", "edge", {"layerId": 11, "polyType": "BOARD_OUTLINE", "path": [0, 0, "L", 10, 0]}),
    ]
    for p in g["pads"]:
        docs.append(
            (
                "PAD",
                p["padId"],
                {
                    "num": p["padNumber"],
                    "centerX": p["x"],
                    "centerY": 3,
                    "layerId": 1,
                    "hole": None,
                    "plated": False,
                    "padType": "NORMAL",
                    "padAngle": 0,
                    "defaultPad": {"padType": "RECT", "width": 2, "height": 4},
                },
            )
        )
    source = "\n".join(
        json.dumps({"type": kind, "id": uid}) + "||" + json.dumps(row) + "|"
        for kind, uid, row in docs
    )
    value = {"source": source + '\n{"type":"FILL","id":"old"}|||', "geometry": g}
    assert pad_inventory(g)["class"] == "top_only_rectangles"
    result = read_footprint(value, g)
    assert [item["id"] for item in result["features"]] == ["hole", "edge"]
    g["pads"][2]["rotation"] = 90
    with pytest.raises(ValueError, match="id2"):
        read_footprint(value, g)


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from boardfit_b5_screen import Archive

    folder = tmp_path / "library"
    folder.mkdir()
    raw = json.dumps({"ok": True, "value": [["demo", geometry()]]}).encode()
    (folder / "geo.json").write_bytes(raw)
    return Archive(tmp_path), {
        "uuid": "demo",
        "geometry_receipt": "geo.json",
        "geometry_sha256": sha256(raw),
        "pad_count": "6",
        "code": "test",
    }


def test_cached_receipt_hash_checked_again_for_every_row(archive, tmp_path):
    reader, row = archive
    assert reader.geometry(row) == geometry()
    with pytest.raises(ValueError, match="摘要"):
        reader.geometry(dict(row, geometry_sha256="1" * 64))
    with pytest.raises(ValueError, match="数量"):
        reader.geometry(dict(row, pad_count="10"))
    with pytest.raises(ValueError, match="文件名"):
        reader.geometry(dict(row, geometry_receipt="../geo.json"))
    (tmp_path / "library/geo.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="变化"):
        reader.verify_unchanged()


def two_codes():
    g = dict(geometry(), uuid="1" * 32)
    return [
        {
            "code": code,
            "uuid": g["uuid"],
            "manufacturer": "local test",
            "geometry": g,
            "search_receipts": ["search-a.json"],
            "geometry_receipt": "geo.json",
            "geometry_sha256": "b" * 64,
            "source_stream": None,
            "drawing": None,
            "mount": "side",
            "name_discrepancies": [],
            "model": "text",
            "conflicts": [],
            "missing": ["readback"],
            **pad_inventory(g),
        }
        for code in ("C10", "C11")
    ]


@pytest.mark.parametrize(
    "key,wrong",
    [
        ("by_pad_count", {"6": 2}),
        ("top_by_pad_count", {"6": 2}),
        ("top_only_footprints", 2),
        ("top_only_codes", 1),
        ("top_pad_equivalence_classes", []),
        ("source_footprints", 1),
        ("verified_drawing_files", 1),
        ("search_receipts", 2),
        ("search_hits_checked", 1),
        ("route", "A"),
    ],
)
def test_uuid_and_material_totals_are_not_interchangeable(key, wrong):
    codes = two_codes()
    summary = {
        "by_pad_count": {"6": 1},
        "top_by_pad_count": {"6": 1},
        "top_only_footprints": 1,
        "top_only_codes": 2,
        "top_pad_equivalence_classes": [["C10", "C11"]],
        "name_discrepancies": [],
        "source_footprints": 0,
        "search_hits_checked": 2,
        "search_receipts": 1,
        "verified_drawing_files": 0,
        "route": "B",
        "drawing_links": {"codes": 0, "documents": 0, "basis": {}},
    }
    hashes = {"library/search-a.json": "a" * 64}
    check_counts(summary, codes, hashes, {})
    with pytest.raises(ValueError, match="统计"):
        check_counts({**summary, key: wrong}, codes, hashes, {})
    with pytest.raises(ValueError, match="统计"):
        check_counts(summary, codes, {}, {})


def test_shared_uuid_requires_identical_geometry_and_preserves_codes():
    a, b = two_codes()
    b["geometry"] = deepcopy(a["geometry"])
    b["geometry"]["pads"][0]["x"] += 0.01
    with pytest.raises(ValueError, match="同一 UUID"):
        check_counts({}, [a, b], {}, {})


@pytest.mark.parametrize("trigger", ["=", "+", "-", "@", "  =", "\t@"])
def test_companion_csv_keeps_models_literal_and_cells_separate(trigger):
    rows = two_codes()
    model = trigger + '12,"local"\nonly'
    rows[1]["model"] = model
    doc = candidate_csv(rows).decode("utf-8-sig")
    with StringIO(doc, newline="") as src:
        data = list(csv.DictReader(src))
    assert [v["料号"] for v in data] == ["C10", "C11"]
    assert data[1]["型号"] == "'" + model
    assert data[1]["结论"] == "证据不足"
    assert rows[1]["model"] == model


def test_reader_compares_the_csv_after_file_hashes_and_rejects_duplicate_json_fields(tmp_path):
    (tmp_path / "目录清单.json").write_bytes(b'{"a":1,"a":2}')
    with pytest.raises(ValueError, match="重名"):
        load_catalogue(tmp_path)
    packets = {name: b"{}" for name in SURVEY_FILES}
    rows = two_codes()
    packets["候选明细.json"] = json.dumps(rows).encode()
    rows[0]["model"] = "different"
    packets["候选表.csv"] = candidate_csv(rows)
    for name, data in packets.items():
        (tmp_path / name).write_bytes(data)
    (tmp_path / "目录清单.json").write_text(
        json.dumps({name: sha256(raw) for name, raw in packets.items()}), encoding="utf8"
    )
    with pytest.raises(ValueError, match="候选表"):
        load_catalogue(tmp_path)
