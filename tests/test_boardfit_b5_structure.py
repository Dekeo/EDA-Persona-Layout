"""Source features and symbol evidence, with no supplier material on disk."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from eda_persona_layout.boardfit.b5_catalogue_evidence import (
    group_terminals,
    outline_segments,
    structure_observations,
    structure_summary,
)
from eda_persona_layout.boardfit.port_survey import read_footprint


def _row(hole=None, **options):
    raw = {
        "type": "NORMAL",
        "plated": True,
        "padId": "pad",
        "padNumber": "7",
        "width": 36,
        "height": 58,
        "x": 20,
        "y": -10,
        "shape": "RECT",
        "layerIds": [1],
        "rotation": 90,
    }
    record = {
        "num": "7",
        "layerId": 1,
        "centerX": 20,
        "centerY": -10,
        "hole": hole,
        "plated": True,
        "padType": "NORMAL",
        "padAngle": 90,
        "relativeAngle": 90,
        "padOffsetX": -0.003,
        "padOffsetY": 0.002,
        "defaultPad": {"padType": "RECT", "width": 36, "height": 58},
    }
    if hole and hole.get("width") and hole["height"] and hole["holeType"] == "SLOT":
        raw.update(
            holeType="SLOT",
            slotSize={"length": hole["width"], "width": hole["height"]},
            layerIds=[1, 2],
        )
        record["layerId"] = 12
    record.update(options)
    records = [
        ("DOCHEAD", "", {"docType": "FOOTPRINT", "uuid": "abc"}),
        ("CANVAS", "canv", {"unit": "mm"}),
        ("PAD", "pad", record),
        ("FILL", "loc", {"layerId": 12, "fillStyle": "SOLID", "path": ["CIRCLE", -25, 0, 8]}),
        ("POLY", "board", {"layerId": 11, "polyType": "BOARD_OUTLINE", "path": [0, 0, "L", 20, 3]}),
        ("POLY", "shape", {"layerId": 48, "path": [-25, 0, "L", 10, 0, 0, 15]}),
        ("FILL", "mask", {"layerId": 7, "path": [[10, 0, "L", 20, 0]]}),
        ("POLY", "inner", {"layerId": 16, "path": ["CIRCLE", 10, 10, 5]}),
        ("POLY", "doc", {"layerId": 13, "path": ["CIRCLE", 10, 10, 5]}),
    ]
    geometry = {"uuid": "abc", "pads": [raw]}
    value = {
        "geometry": geometry,
        "source": "\n".join(
            json.dumps({"type": k, "id": uid}) + "||" + json.dumps(v) + "|" for k, uid, v in records
        )
        + '\n{"type":"POLY","id":"deleted"}|||',
    }
    return {
        "uuid": "abc",
        "code": "test",
        "geometry": geometry,
        "source_stream": read_footprint(value, geometry),
        "symbol_pins": None,
        "features_verified": False,
        "circles_mil": None,
        "edge_mil": None,
    }


@pytest.mark.parametrize(
    "hole,form", [(None, "null"), ({"holeType": "ROUND", "width": 0, "height": 0}, "zero_size")]
)
def test_no_hole_despite_nonzero_offset_and_plated_flag(hole, form):
    row = _row(hole)
    source = row["source_stream"]
    assert source["verified_pad_count"] == 1
    assert len(source["source_sha256"]) == 64
    assert source["hole_records"]["pad"]["drilled"] is False
    result = structure_observations(row)
    assert result["hole_forms"] == {form: 1, "offset_without_hole": 1}
    assert result["multilayer_circles"] == result["board_paths"] == result["component_shapes"] == 1
    assert not result["verified_as_locators"] and not result["allows_exclusion_of_other_features"]
    assert result["other_conductive_or_drill"] == [{"id": "inner", "type": "POLY", "layer": 16}]
    assert "POLY/13" in source["graphic_counts"]
    assert "FILL/7" in source["graphic_counts"]
    assert structure_summary([row])["pads"] == 1
    with pytest.raises(ValueError, match="结构核对"):
        structure_observations(dict(row, features_verified=True))
    row.update(
        features_verified=True,
        circles_mil={"loc": [-25, 0, 8]},
        edge_mil={"board": [0, 0, "L", 20, 3]},
    )
    assert structure_observations(row)["verified_as_locators"]


def test_slot_geometry_is_bound_to_the_assembly_pad_and_width_is_the_long_axis():
    row = _row({"holeType": "SLOT", "width": 45, "height": 26})
    result = structure_observations(row)
    assert result["hole_forms"] == {"SLOT": 1}
    rec = row["source_stream"]["hole_records"]["pad"]
    assert rec["offset_mil"] == [-0.003, 0.002] and rec["layer"] == 12
    assert rec["relative_angle_deg"] == 90 and rec["drilled"]
    assert structure_observations(dict(row, source_stream=None)) is None
    rec["drilled"] = False
    with pytest.raises(ValueError, match="孔或镀层"):
        structure_observations(row)
    with pytest.raises(ValueError, match="实体"):
        structure_observations(dict(row, uuid="wrong"))


@pytest.mark.parametrize(
    "hole",
    [
        {"holeType": "SLOT", "width": 15, "height": 45},
        {"holeType": "SLOT", "width": 0, "height": 45},
        {"holeType": "ROUND", "width": -1, "height": -1},
        {"holeType": "ROUND", "width": False, "height": False},
        {"holeType": "BAD", "width": 0, "height": 0},
    ],
)
def test_inconsistent_source_hole_never_passes(hole):
    with pytest.raises(ValueError, match="孔"):
        _row(hole)


def test_component_outline_never_shortcuts_an_arc_or_joins_partial_paths():
    source = _row()["source_stream"]
    view = outline_segments(source)
    assert view == {"paths_mil": [[-25, 0, 10, 0, 0, 15]], "not_drawn": []}
    assert outline_segments(None) is None
    source["component_shapes"][0]["path_mil"] = [[0, 0, "L", 5, 0], [0, 2, "ARC", 90, 2, 2]]
    assert outline_segments(source) == {"paths_mil": [], "not_drawn": ["shape"]}


def test_independent_physical_and_symbol_repetitions_do_not_default_to_ground():
    row = _row()
    row["geometry"]["pads"].append(deepcopy(row["geometry"]["pads"][0]) | {"padId": "second"})
    assert group_terminals(row) == [
        {
            "number": "7",
            "physical_ids": ["pad", "second"],
            "symbol_entries": None,
            "board_net": None,
        }
    ]
    row["symbol_pins"] = [
        ["pin-1", "7", "SHELL"],
        ["pin-2", "7", "SHELL"],
        ["pin-3", "8", "UNUSED"],
    ]
    match, missing = group_terminals(row)
    assert [e["id"] for e in match["symbol_entries"]] == ["pin-1", "pin-2"]
    assert missing["number"] == "8" and not missing["physical_ids"]
    assert match["board_net"] is missing["board_net"] is None


def test_offline_cross_index_rejects_conflicting_sidecar(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from boardfit_b5_screen import Archive, check_link

    lib = tmp_path / "library"
    lib.mkdir()
    row = _row()
    doc = row["geometry"] | {"bodyBBox": {}}
    code = "C1000"
    models = {code: dict(row, geometry=doc)}
    file = lib / "copy.json"
    file.write_text(json.dumps(doc), encoding="utf8")
    (lib / "error.json").write_text(json.dumps({"ok": False}), encoding="utf8")
    summary = Archive(tmp_path).cross_index(models)
    assert summary["catalogue_geometry_matches"] == 1
    assert summary["types"]["old_request_unsuccessful"] == 1
    content = deepcopy(doc)
    content["pads"][0]["padNumber"] = "8"
    file.write_text(json.dumps(content), encoding="utf8")
    with pytest.raises(ValueError, match="缓存与几何"):
        Archive(tmp_path).cross_index(models)
    record = {
        "symbolUuid": "a",
        "symbol": {"uuid": "a"},
        "footprintUuid": "b",
        "footprint": {"uuid": "b"},
        "otherProperty": {"Supplier": "LCSC", "Symbol": "a", "Footprint": "b"},
    }
    check_link(record, code)
    record["footprint"]["uuid"] = "other"
    with pytest.raises(ValueError, match="关联"):
        check_link(record, code)
