"""Read-only matching preserves occurrences of repeated mechanical pad numbers."""

import json
from itertools import permutations

import pytest

from eda_persona_layout.boardfit.b5_intake import (
    compare_tables,
    decode_sheet,
    inspect_sheet,
    intro_sheet,
)


def fixture_pair():
    item = intro_sheet()
    for key in ("original", "candidate"):
        pattern = item[key]["pattern"]
        for pad in pattern["pads"][-4:]:
            pad["number"] = "7"
        pattern["shields"] = ["7"] * 4
    return decode_sheet(json.dumps(item).encode())


def assess(sheet):
    result = inspect_sheet(sheet.model_dump_json().encode())
    assert not result["writable"] and result["mode"] == "read_only"
    rows = [r for r in result["pads"] if r["pin"] == "7"]
    assert len(rows) == 4 and {r["occurrence"] for r in rows} == {1, 2, 3, 4}
    return result, rows


@pytest.mark.parametrize("i", range(4))
@pytest.mark.parametrize("attribute", ["x", "y", "width", "rotation_deg", "net", "plated"])
def test_unknown_cell_does_not_shuffle_known_rows(attribute, i):
    sheet = fixture_pair()
    tab = sheet.candidate.pattern.pads[-4 + i]
    setattr(tab, attribute, None)
    sheet.candidate.pattern.pads.reverse()
    result, rows = assess(sheet)
    assert result["status"] == "review"
    assert not any(r["differences"] for r in rows)
    assert [r["missing"] for r in rows if r["missing"]] == [[attribute]]


def test_incomplete_but_solvable_requires_reassigning_the_first_match():
    sheet = fixture_pair()
    original, new = sheet.original.pattern, sheet.candidate.pattern
    # The first unknown can be either left land. The second one can only take
    # the lower-left land once the two right-hand lands are matched.
    original.pads[-4].y = None
    new.pads[-1].x = None
    original.pads[-1].height = 1.13
    new.pads[-1].height = 1.13
    original.pads[-4].height = None
    sheet.candidate.pattern.pads.reverse()
    result, rows = assess(sheet)
    assert result["status"] == "review"
    assert not any(r["differences"] for r in rows)
    assert sum(r["candidate"]["height"] == 1.13 for r in rows) == 1


def test_indistinguishable_same_number_contacts_require_a_physical_map():
    sheet = fixture_pair()
    for pad in sheet.candidate.pattern.pads[-4:]:
        pad.x = pad.y = None
    result, rows = assess(sheet)
    assert result["status"] == "review"
    assert all("association" in r["missing"] for r in rows)
    assert any("逐枚" in r["message"] for r in result["findings"])
    assert len({(r["original"]["x"], r["original"]["y"]) for r in rows}) == 4


def test_known_mismatch_is_not_hidden_by_unknown_cells_on_other_lands():
    sheet = fixture_pair()
    a, b = sheet.original.pattern, sheet.candidate.pattern
    b.pads[-1].x = None
    b.pads[-2].net = "GND"
    result, rows = assess(sheet)
    assert result["status"] == "blocked"
    assert sum(bool(r["differences"]) for r in rows) == 1
    bad = next(r for r in rows if r["differences"])
    assert bad["differences"] == ["net"]
    assert bad["original"]["x"] == bad["candidate"]["x"] == 1.5
    assert bad["original"]["y"] == bad["candidate"]["y"] == -4.45
    # All 24 x 24 orderings must give the same explanation.
    a.pads, b.pads = a.pads[-4:], b.pads[-4:]
    for left in permutations(list(a.pads)):
        a.pads = list(left)
        for right in permutations(list(b.pads)):
            b.pads = list(right)
            assert compare_tables(a, b) == rows


@pytest.mark.parametrize("confirmed", [True, False])
def test_absence_is_a_claim_only_on_two_reviewed_schedules(confirmed):
    sheet = fixture_pair()
    sheet.candidate.pattern.pads.pop(-1)
    sheet.candidate.pattern.confirmed = confirmed
    result, rows = assess(sheet)
    assert result["status"] == ("blocked" if confirmed else "review")
    assert [row["differences"] for row in rows if row["differences"]] == (
        [["count"]] if confirmed else []
    )
    assert sum("count" in row["missing"] for row in rows) == int(not confirmed)
    assert sum(r["candidate"] is None for r in rows) == 1


def test_unknown_axes_do_not_establish_a_physical_correspondence():
    sheet = fixture_pair()
    sheet.candidate.pattern.datum = ""
    for pad in sheet.candidate.pattern.pads[-4:]:
        pad.x += 6
    result, rows = assess(sheet)
    assert result["status"] == "review"
    assert all(
        "association" in r["missing"] and "x" in r["missing"] and not r["differences"] for r in rows
    )


def test_large_unclassified_schedule_does_not_expand_permutations():
    sheet = fixture_pair()
    a, b = sheet.original.pattern, sheet.candidate.pattern
    a.pads = [a.pads[-1].model_copy(update={"x": None}) for _ in range(128)]
    b.pads = [b.pads[-1].model_copy(update={"x": i / 10}) for i in range(128)]
    rows = compare_tables(a, b)
    assert len(rows) == 128 and all("association" in r["missing"] for r in rows)
    assert len({r["candidate"]["x"] for r in rows}) == 128
