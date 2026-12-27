"""Rigid alignment is a coordinate diagnostic and never grants a real write."""

import csv
from copy import deepcopy
from io import StringIO

import pytest

from eda_persona_layout.boardfit.b5_shortlist import shortlist, shortlist_csv
from eda_persona_layout.boardfit.port_alignment import SIGNALS, register, survey_alignment


def _geometry(q=0, offset=(0, 0)):
    pads = []
    for idx, n in enumerate([*SIGNALS, "7", "7", "7", "7"]):
        x, y = (idx * 10 - 25, 0) if idx < 6 else ((-1) ** idx * 42, -15 if idx <= 7 else -47)
        for _ in range(q):
            x, y = -y, x
        x += offset[0]
        y += offset[1]
        w, h = (2, 5) if q % 2 == 0 else (5, 2)
        pads.append(
            {
                "padNumber": n,
                "padId": f"pin-{q}-{idx}",
                "type": "NORMAL",
                "x": x,
                "y": y,
                "rotation": (-q * 90) % 360,
                "plated": True,
                "shape": "RECT",
                "layerIds": [1],
                "width": 4,
                "height": 10,
                "bbox": {"minX": x - w, "maxX": x + w, "minY": y - h, "maxY": y + h},
            }
        )
    return {"pads": pads}


@pytest.mark.parametrize("q", range(4))
def test_reversed_repeated_tab_order_translation_and_quarter_turns(q):
    old, new = _geometry(), _geometry(q, (-157, 94.5))
    new["pads"].reverse()
    out = register(old, new)
    assert not out["raw_equal_except_id"]
    assert out["all_rectangles_registered"] and not out["write_allowed"]
    assert out["quarter_turn_deg"] == (-q * 90) % 360
    assert out["contact_center_max_mm"] == out["extra_center_max_mm"] == 0
    assert len({p["before_id"] for p in out["other"]}) == 4
    assert len({p["after_id"] for p in out["other"]}) == 4
    new["pads"][0]["x"] += 0.001
    out = register(old, new)
    assert out["extra_center_max_mm"] == pytest.approx(0.0000254)
    assert not out["all_rectangles_registered"]


@pytest.mark.parametrize(
    "changes",
    [
        {"width": 4.1},
        {"plated": False},
        {"rotation": 180},
        {"shape": "POLYGON"},
        {"padNumber": "8"},
        {"bbox": {"minX": 0, "minY": 0, "maxX": 1, "maxY": 1}},
    ],
)
def test_centers_or_bboxes_do_not_prove_pad_equivalence(changes):
    new = _geometry()
    new["pads"][-1].update(changes)
    out = register(_geometry(), new)
    assert not out["all_rectangles_registered"] and not out["write_allowed"]
    assert out["contact_center_max_mm"] == out["extra_center_max_mm"] == 0


def test_missing_or_drilled_pads_are_never_filled_or_ignored():
    new = _geometry()
    del new["pads"][-2:]
    out = register(_geometry(), new)
    assert out["other"] is None and out["extra_center_max_mm"] is None
    assert not out["all_rectangles_registered"]
    new["pads"][-1].update(holeType="SLOT")
    with pytest.raises(ValueError, match="钻孔"):
        register(_geometry(), new)


def test_shared_uuid_is_counted_without_merging_installation_direction():
    a = {
        "geometry": _geometry(),
        "code": "localA",
        "model": "one",
        "mount": "angle",
        "uuid": "shared",
        "class": "top_only_rectangles",
    }
    b = deepcopy(a) | {"code": "localB", "model": "two", "mount": "vertical"}
    c = deepcopy(a) | {
        "code": "localC",
        "model": "three",
        "mount": "",
        "uuid": "other",
        "geometry": _geometry(1),
    }
    out = survey_alignment([a, b, c])
    assert out["summary"]["pairs"] == 3 and out["summary"]["exact_raw_pairs"] == 1
    assert out["summary"]["registered_rectangles"] == 3
    assert out["summary"]["shared_uuid_mount_disagreements"] == 1
    assert len(out["summary"]["additional_after_registration"]) == 2
    assert all(not r["write_allowed"] for r in out["pairs"])
    assert out["pairs"][-1]["same_mount"] is None


@pytest.mark.parametrize("q", range(4))
def test_identical_shapes_with_opposite_labels_expose_both_assignments(q):
    old, new = _geometry(), _geometry(q, (245.25, -190))
    for i in range(6, 10):
        old["pads"][i]["padNumber"] = str(i + 1)
        new["pads"][i]["padNumber"] = str((i ^ 1) + 1)
    new["pads"].reverse()
    result = register(old, new)
    assert result["different_assignment"]
    assert result["same_number_multiset"]
    assert not result["all_rectangles_registered"]
    assert result["contact_center_max_mm"] == 0
    assert result["extra_center_max_mm"] == pytest.approx(84 * 0.0254)
    assert result["spatial_center_max_mm"] == 0
    assert result["spatial_mismatched_labels"] == 4
    for same, nearest in zip(result["other"], result["spatial_other"], strict=True):
        assert same["before_id"] == nearest["before_id"]
        assert same["after_id"] != nearest["after_id"]
        assert same["pin"] == same["candidate_pin"]
        assert nearest["pin"] != nearest["candidate_pin"]
        assert nearest["edge_error_mm"] == nearest["center_error_mm"] == 0
    assert result["write_allowed"] is False


@pytest.mark.parametrize(("a", "b"), [(0, 0), (0, 4), (4, 2), (2, 4), (2, 0)])
def test_no_fictitious_residual_for_unpaired_or_absent_hardware(a, b):
    old, new = _geometry(), _geometry()
    del old["pads"][6 + a :]
    del new["pads"][6 + b :]
    result = register(old, new)
    assert result["spatial_center_max_mm"] is result["extra_center_max_mm"] is None
    assert result["spatial_other"] is None and not result["different_assignment"]
    assert result["spatial_mismatched_labels"] is None
    assert result["all_rectangles_registered"] == (a == b)
    assert result["write_allowed"] is False


def test_multiple_equal_numbers_still_retain_separate_entity_ids_and_minimum_error():
    old, new = _geometry(), _geometry()
    new["pads"][-1]["x"] -= 0.5
    new["pads"].reverse()
    for i, pad in enumerate(new["pads"]):
        pad["padId"] = f"unordered-{i:02d}"
    result = register(old, new)
    assert not result["different_assignment"]
    assert result["extra_center_max_mm"] == result["spatial_center_max_mm"] == 0.0127
    assert result["spatial_mismatched_labels"] == 0
    assert len({r["after_id"] for r in result["other"]}) == 4


def pool():
    specs = []
    for i in range(10):
        code = f"P{i}"
        g = _geometry(1 if i == 7 else 0)
        if i == 2:
            del g["pads"][-2:]
        if i == 3:
            g["pads"][-1]["padNumber"] = "8"
        if i == 4:
            g["pads"][0]["x"] -= 0.00001
        if i == 5:
            g["pads"][6]["height"] += 0.01
        if i == 1:
            g["pads"].reverse()
            for j, p in enumerate(g["pads"]):
                p["padId"] = f"distinct{j}"
        specs.append(
            {
                "code": code,
                "geometry": g,
                "class": "top_only_rectangles",
                "top_only": True,
                "model": " =formula" if i == 0 else "x",
                "pad_count": len(g["pads"]),
                "geometry_sha256": "a" * 64,
                "mount": {6: "vertical", 8: "", 9: "side"}.get(i, "side"),
                "status": "blocked" if i == 9 else "review",
                "write_allowed": False,
                "uuid": "same" if i in (0, 6, 9) else code,
                "missing": ["@net" if i == 0 else "missing", code],
                "conflicts": ["-block"] if i == 9 else [],
            }
        )
    return specs, survey_alignment(specs)["pairs"]


def test_direct_reuse_cascade_counts_entities_and_only_first_mismatch():
    items, relations = pool()
    result = shortlist(items, relations)
    assert result["observations"] == 81 and not result["write_allowed"]
    assert result["vetoed"] == ["P9"]
    old = result["bases"]["P0"]
    assert old["counts"] == {"blocked": 1, "topology": 3, "contacts": 1, "other": 2, "review": 2}
    assert {k: v[1] for k, v in old["first"].items()} == {
        "P1": "same",
        "P2": "count",
        "P3": "pin",
        "P4": "shape",
        "P5": "tab",
        "P6": "mount",
        "P7": "record",
        "P8": "same",
    }
    assert ["P0", "P6"] not in result["pairs"]
    for before, entry in result["bases"].items():
        assert sum(entry["counts"].values()) == len(items) - 1
        assert before not in entry["first"]
        for after, status in entry["first"].items():
            assert result["bases"][after]["first"][before] == status
    assert shortlist(items[::-1], relations[::-1]) == result


@pytest.mark.parametrize(
    "mode",
    ["unknown", "repeat", "unsafe", "missing", "direction", "identity", "contacts", "candidate"],
)
def test_unreconciled_archive_cannot_form_a_shortlist(mode):
    items, relations = pool()
    link = relations[0]
    if mode == "unknown":
        items[0]["status"] = "eligible"
    elif mode == "repeat":
        items.append(items[0])
    elif mode == "unsafe":
        link["write_allowed"] = True
    elif mode == "missing":
        del relations[0]
    elif mode == "direction":
        link["same_mount"] = False
    elif mode == "identity":
        link["same_uuid"] = not link["same_uuid"]
    elif mode == "contacts":
        link["contacts"].pop()
    else:
        items[0]["write_allowed"] = True
    with pytest.raises(ValueError):
        shortlist(items, relations)


def test_review_csv_has_no_diagonal_or_interpreted_cells():
    items, relations = pool()
    view = shortlist(items, relations)
    state = {"items": items, "aligned": relations, "shortlist": view}
    raw = shortlist_csv(state)
    rows = list(csv.DictReader(StringIO(raw.decode("utf-8-sig"))))
    assert len(rows) == 81
    assert len({(r["假定基准"], r["其余料号"]) for r in rows}) == 81
    assert all(r["假定基准"] != r["其余料号"] and r["可写"] == "否" for r in rows)
    assert rows[0]["基准型号"].startswith("'")
    assert all(r["单件冲突"] == "'-block" for r in rows if r["其余料号"] == "P9")
    assert all(r["比较安装方式"] == "待核" for r in rows if r["其余料号"] == "P8")
    view["observations"] += 1
    with pytest.raises(ValueError, match="内容有变"):
        shortlist_csv(state)
