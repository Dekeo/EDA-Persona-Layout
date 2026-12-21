"""Mutate the real .esch2 while preserving the index, template and all PCB evidence."""

from copy import deepcopy
from shutil import copytree

import pytest

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.models import Point2D
from eda_persona_layout.core.units import sch_unit_to_mm
from eda_persona_layout.eda.eprj3 import Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import (
    _document,
    _Editor,
    parse_document_blocks,
    serialize_document_blocks,
)
from eda_persona_layout.eda.sch_connectivity import trace_sheet


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    board = template("single")
    assert not route_offline_design(board).unrouted_pairs
    return Eprj3IO.write(board, tmp_path_factory.mktemp("sheet"))


@pytest.fixture
def sample(original, tmp_path):
    root = copytree(original, tmp_path / "source" / original.name)
    (sheet,) = root.rglob("*.esch2")
    docs = parse_document_blocks(sheet.read_text("utf8"))
    return root, sheet, docs


def part(docs, ref):
    uid, body, attrs = next(r for r in _parts(docs[-1]) if r[2].get("Designator") == ref)
    return uid, body, next(d for d in docs if d.uuid == attrs["Symbol"])


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("rotation", "C3.1 PCB RAMP"),
        ("diagonal", "C3.2 PCB GND"),
        ("symbol", "C3 缺少可核对的嵌入符号"),
        ("duplicate-id", "C3 符号引脚标识"),
        ("duplicate-number", "C3 符号引脚编号"),
        ("duplicate-attr", "C3 符号引脚 .*编号属性重复"),
        ("conflict", "GND.*RAMP"),
        ("misplaced", "偏离原导线"),
        ("hidden", "缺少可见网络标注"),
        ("unknown-axis", "坐标方向"),
    ],
)
def test_source_defects_never_reach_writable_run(sample, tmp_path, fault, reason):
    root, sheet, docs = sample
    uid, c, symbol = part(docs, "C3")
    page = docs[-1]
    if fault == "rotation":
        c["rotation"] = 90
    elif fault == "diagonal":
        tip = c["y"] + min(p["y"] for _, p in symbol.active("PIN"))
        wire = next(
            b for _, b in page.active("LINE") if (b["startX"], b["startY"]) == (c["x"], tip)
        )
        wire.update(startX=c["x"] - 1, startY=tip + 1)
    elif fault == "symbol":
        attr = next(
            b for _, b in page.active("ATTR") if b["parentId"] == uid and b["key"] == "Symbol"
        )
        attr["value"] = ""
    elif fault == "unknown-axis":
        c["yAxisDirection"] = "down"
    elif fault.startswith("duplicate-"):
        rec = deepcopy(next(r for r in symbol.records if r.header["type"] == "PIN"))
        if fault == "duplicate-attr":
            _Editor(symbol).add(
                "ATTR", {"key": "Pin Number", "value": "2", "parentId": rec.header["id"]}
            )
        else:
            if fault == "duplicate-number":
                rec.header["id"] = "dupe"
                _Editor(symbol).add("ATTR", {"key": "Pin Number", "value": "1", "parentId": "dupe"})
            rec.body["x"] += 3
            symbol.records.insert(2, rec)
    else:
        label = next(
            b
            for _, b in page.active("ATTR")
            if b.get("key") == "NET" and b.get("value") == "GND" and b.get("valueVisible")
        )
        if fault == "misplaced":
            label["x"] += 12.75
            label["y"] += 10.25
        elif fault == "hidden":
            label["valueVisible"] = False
        else:
            _Editor(page).add("ATTR", {**label, "value": "RAMP", "valueVisible": False})
    sheet.write_bytes(serialize_document_blocks(docs).encode())
    before = project_hash(root)
    studio = Studio(tmp_path / "review")
    draft = studio.open_project(root)
    assert any("仅预览" in note for note in draft.notes)
    with pytest.raises(ValueError, match=reason):
        studio.plan(draft, "原壳不动，仅调整开关附近的电路")
    assert not studio.root.exists()
    assert project_hash(root) == before


@pytest.mark.parametrize("mirror", [True, False])
def test_valid_rotated_symbol_is_traced_from_library_and_copied_verbatim(sample, tmp_path, mirror):
    root, sheet, docs = sample
    _, body, symbol = part(docs, "J1")
    body.update(rotation=90, isMirror=mirror)
    for _, p in symbol.active("PIN"):
        x, y = p["x"], p["y"]
        p.update(x=y, y=x if mirror else -x)
    raw = serialize_document_blocks(docs).encode()
    sheet.write_bytes(raw)
    _, copper = read_verified(root)
    actual = copper["schematic"]
    assert actual["rotated"] == ["J1"]
    assert actual["mirrored"] == (["J1"] if mirror else [])
    assert actual["connected_pins"] == 56 and actual["nets"] == 14
    studio = Studio(tmp_path / "studio")
    plan = studio.plan(studio.open_project(root), "只允许移动 C3，C3 移到 (42.25,24)")
    result = studio.confirm(plan["id"])["candidates"]["local"]
    saved = Eprj3IO.project_root(result["project"])
    assert next(saved.rglob("*.esch2")).read_bytes() == raw
    assert result["checks"]["offline_schematic"] == actual
    assert result["checks"]["native_erc"] == "not_run"


def test_label_over_crossing_does_not_form_a_junction(original):
    c = Eprj3IO.read(original).get_component("J1")
    c.sch_pos = Point2D(x=0, y=0)
    c.sch_rotation = 0
    geometry = {"J1": {"1": (sch_unit_to_mm(-10), 0, 1, 0), "2": (0, sch_unit_to_mm(-10), 0, 1)}}
    page = _document("SCH_PAGE")
    edit = _Editor(page)
    for name, x, y in [("AC", 10, 0), ("DC", 0, 10)]:
        uid = edit.add("WIRE", {})
        edit.add("LINE", {"lineGroup": uid, "startX": -x, "startY": -y, "endX": x, "endY": y})
        edit.add(
            "ATTR",
            {"parentId": uid, "key": "NET", "value": name, "x": 0, "y": 0, "valueVisible": True},
        )
    issues = []
    nets = trace_sheet(page, [c], geometry, [], set(), issues=issues)[0]
    assert not issues
    assert {n.net_name: n.nodes for n in nets} == {"AC": [("J1", "1")], "DC": [("J1", "2")]}
    edit.add("JUNCTION", {"x": 0, "y": 0})
    with pytest.raises(ValueError, match="AC.*DC"):
        trace_sheet(page, [c], geometry, [], set(), issues=[])
