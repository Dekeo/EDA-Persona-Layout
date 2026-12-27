"""Callouts compared to generated PADs only. No PDF, receipts or EDA dependencies."""

from copy import deepcopy

import pytest

from eda_persona_layout.boardfit.b5_drawings import (
    BINDINGS,
    DOCUMENTS,
    drawing_for,
    grid_totals,
    supplemental_check,
    usb4125_grid,
)
from eda_persona_layout.core.units import mm_to_pcb_mil


def assigned(code):
    model, manufacturer, label, *_ = BINDINGS[code]
    item = {"code": code, "manufacturer": manufacturer, "model": model}
    return item, {label: DOCUMENTS[label][0]}


def test_title_block_wins_over_ambiguous_filename_and_family_prefix():
    for code in ("C3151650", "C5246813"):
        row, checked = assigned(code)
        found = drawing_for(row, checked)
        assert found["name"] == found["model"] == "USB4125" and found["revision"] == "A6"
        assert found["page"] == 1 and found["match"] == "ordering_grid" and not found["approved"]
        assert found["sha256"].startswith("ea33e0b40545e545")
        assert drawing_for(row, {"GCT": "8da50e96" * 8}) is None
        with pytest.raises(ValueError, match="摘要"):
            drawing_for(row, {"USB4125": "8da50e96" * 8})
        with pytest.raises(ValueError, match="型号"):
            drawing_for({**row, "model": "USB4155"}, checked)
        with pytest.raises(ValueError, match="厂商"):
            drawing_for({**row, "manufacturer": "unknown"}, checked)
    for code in ("C2688790", "C2919646", "C2689836"):
        assert drawing_for({"code": code}, {"KH": DOCUMENTS["KH"][0]}) is None


@pytest.mark.parametrize("code", sorted(BINDINGS))
def test_binding_integrity(code):
    row, checked = assigned(code)
    item = drawing_for(row, checked)
    assert not item["approved"] and len(item["sha256"]) == 64
    assert int(item["sha256"], 16) > 0 and item["page"] >= 1
    if item["match"] == "title":
        assert item["model"] == row["model"]
    if code == "C2686967":
        assert item["match"] == "model_conflict" and item["model"] != row["model"]
    if code == "C2880644":
        assert item["match"] == "description_conflict"
    if code == "C3198015":
        assert item["match"] == "manufacturer_unverified" and item["page"] == 2


def example(*, slotted=False):
    pads = []

    def add(n, x, y, w, h, slot=False):
        r = {
            "padNumber": n,
            "padId": str(len(pads)),
            "shape": "RECT",
            "plated": True,
            "layerIds": [1],
            "rotation": 0,
        }
        for k, v in zip(("x", "y", "width", "height"), (x, y, w, h), strict=True):
            r[k] = mm_to_pcb_mil(v)
        if slot:
            r.update(
                shape="OVAL",
                rotation=90,
                layerIds=[1, 2],
                holeType="SLOT",
                slotSize={"width": mm_to_pcb_mil(0.5), "length": mm_to_pcb_mil(1.2)},
            )
        pads.append(r)

    for side, sign in (("B", -1), ("A", 1)):
        add(side + "12", sign * 2.75, 0, 0.90 if slotted else 0.8, 1.15 if slotted else 1.2)
        add(side + "9", sign * 1.52, 0, 0.80 if slotted else 0.76, 1.15 if slotted else 1.2)
        add(("B" if side == "A" else "A") + "5", sign * 0.5, 0, 0.7, 1.15 if slotted else 1.2)
        if slotted:
            add("7", sign * 4.32, 0, 1.7, 1.0, True)
            add("7", sign * 4.32, -3.8, 1.7, 1.0, True)
        else:
            add("7", sign * 5.125, -0.055, 1.8, 1.35)
            add("7", sign * 5.125, -3.635, 1.8, 1.50)
    return {"pads": pads}


@pytest.mark.parametrize("code,count", [("C3198015", 35), ("C5438410", 29)])
def test_supplemental_land_schedule_and_multiplicity(code, count):
    drawing = drawing_for(*assigned(code))
    geometry = example(slotted=code == "C3198015")
    review = supplemental_check(drawing, geometry)
    assert review["outside_tolerance"] == 0 and review["contact_labels_match"]
    assert review["tabs_checked"] and len(review["dimensions"]) == count
    assert len({r["id"] for r in review["tab_details"]}) == 4
    assert {r["number"] for r in review["tab_details"]} == {"7"}
    assert all(r["assignment"] is r["net"] is None for r in review["tab_details"])
    geometry["pads"].reverse()
    for row in geometry["pads"]:
        row["x"] += 17
        row["y"] -= 142
    other = supplemental_check(drawing, geometry)
    assert not other["outside_tolerance"] and other["contact_labels_match"]
    geometry["pads"][0]["width"] += mm_to_pcb_mil(0.051)
    assert supplemental_check(drawing, geometry)["outside_tolerance"] == 1


def test_kycon_does_not_inherit_another_drawings_tolerance():
    check = supplemental_check(drawing_for(*assigned("C7212849")), example(slotted=True))
    assert check["dimensions"] == [] and check["contact_labels_match"] is None
    assert check["tabs_checked"] and not check["drawing_contacts"]
    assert supplemental_check(None, example()) is None


def test_inconsistent_physical_receipt_cannot_be_collapsed():
    drawing = drawing_for(*assigned("C5438410"))
    fixture = example()
    for detail in ({"padId": "0"}, {"rotation": 15}):
        edited = deepcopy(fixture)
        edited["pads"][-1].update(detail)
        with pytest.raises(ValueError):
            supplemental_check(drawing, edited)
    fixture["pads"][0]["padNumber"] = "A12"
    assert supplemental_check(drawing, fixture)["contact_labels_match"] is False
    fixture["pads"].pop()
    with pytest.raises(ValueError, match="一一核对"):
        supplemental_check(drawing, fixture)


@pytest.mark.parametrize("deviation,outside", [(0.049, 0), (0.051, 1), (-0.049, 0), (-0.051, 1)])
def test_individual_drawing_tolerance(deviation, outside):
    fixture = example()
    fixture["pads"][0]["width"] += mm_to_pcb_mil(deviation)
    result = supplemental_check(drawing_for(*assigned("C5438410")), fixture)
    assert result["outside_tolerance"] == outside


def test_gct_signal_requirement_does_not_assign_any_shell_pad_net():
    doc = drawing_for(*assigned("C5438410"))
    check = supplemental_check(doc, example())
    signals = check["drawing_signals"]
    assert signals["SHELL"] == "GND" and "SHELL" in doc["note"]
    assert [signals[k] for k in check["drawing_contacts"]] == [
        "GND",
        "VBUS",
        "CC1",
        "CC2",
        "VBUS",
        "GND",
    ]
    assert all(t["net"] is t["assignment"] is None for t in check["tab_details"])
    for code in ("C3198015", "C7212849"):
        other = supplemental_check(drawing_for(*assigned(code)), example(slotted=True))
        assert other["drawing_signals"] is None


def example_a6():
    """Nominal fixture with four distinct slot records sharing a single number."""
    g = example(slotted=True)
    rows = []

    def row(key, n):
        rows.append(
            {
                "dimension": key,
                "drawing_mm": n,
                "library_mm": n,
                "delta_mm": 0,
                "within_tolerance": True,
                "tolerance_mm": 0.05,
            }
        )

    for p in g["pads"]:
        pin = p["padNumber"]
        name = p["padId"]
        if pin == "7":
            p.update(height=mm_to_pcb_mil(1.1), y=p["y"] - mm_to_pcb_mil(0.08))
            p["slotSize"]["width"] = mm_to_pcb_mil(0.60)
            row(name + " 槽长", 1.20)
            row(name + " 槽宽", 0.60)
        else:
            w = {"12": 0.80, "9": 0.76, "5": 0.70}[pin[1:]]
            p.update(height=mm_to_pcb_mil(1.20), width=mm_to_pcb_mil(w))
            row(name + " 焊盘长", 1.20)
            row(name + " 焊盘宽", w)
    labels = ["B12", "B9", "A5", "B5", "A9", "A12"]
    return (
        drawing_for(*assigned("C3151650")),
        g,
        {
            "page": 1,
            "drawing_contacts": labels,
            "library_contacts": list(labels),
            "dimensions": rows,
            "contact_labels_match": True,
            "outside_tolerance": 0,
        },
    )


def test_extended_drawing_callouts_are_independent_of_pad_order():
    doc, geom, base = example_a6()
    result = usb4125_grid(doc, geom, base)
    assert len(result["dimensions"]) == 17 and result["total_count"] == 37
    assert result["total_outside"] == 0 and result["write_allowed"] is False
    assert len({r["pad_ids"][0] for r in result["dimensions"] if "外铜宽" in r["dimension"]}) == 4
    geom["pads"].reverse()
    for p in geom["pads"]:
        p["x"] -= 300
        p["y"] += 140
    shifted = usb4125_grid(doc, geom, base)
    assert shifted["total_outside"] == 0
    assert [r["pad_ids"] for r in result["dimensions"]] == [
        r["pad_ids"] for r in shifted["dimensions"]
    ]
    assert grid_totals([{"code": "fixture", "drawing_check": {"additional_grid": result}}]) == {
        "fixture": {"base_dimensions_rechecked": 20, "total_count": 37, "total_outside": 0},
    }


@pytest.mark.parametrize(
    "delta,failures",
    [
        (0.05, 0),
        (0.0500001, 1),
        (0.0499999, 0),
        (-0.05, 0),
        (-0.0500001, 1),
        (-0.0499999, 0),
    ],
)
def test_extended_callouts_without_rounding_boundaries(delta, failures):
    doc, g, base = example_a6()
    g["pads"][0]["x"] += mm_to_pcb_mil(delta)
    report = usb4125_grid(doc, g, base)
    assert report["outside_tolerance"] == report["total_outside"] == failures
    first = report["dimensions"][0]
    assert first["dimension"] == "触点横距"
    assert first["delta_mm"] == pytest.approx(-delta)


@pytest.mark.parametrize(
    "change",
    [
        "rotate",
        "duplicate",
        "type",
        "missing",
        "changed",
        "nominal",
        "board",
        "unplated",
        "revision",
    ],
)
def test_wrong_base_cannot_be_counted_as_independent_grid_check(change):
    doc, g, base = example_a6()
    pad = g["pads"][3]
    if change == "rotate":
        pad["rotation"] = 45
    elif change == "duplicate":
        pad["padId"] = "1"
    elif change == "type":
        pad["holeType"] = "ROUND"
    elif change == "missing":
        base["dimensions"].pop()
    elif change == "changed":
        g["pads"][1]["width"] *= 1.00001
    elif change == "nominal":
        base["dimensions"][0]["drawing_mm"] += 0.01
    elif change == "board":
        base["outside_tolerance"] = 1
    elif change == "unplated":
        pad["plated"] = False
    else:
        doc["revision"] = "X"
    with pytest.raises(ValueError):
        usb4125_grid(doc, g, base)
