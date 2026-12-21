"""Physical evidence from real generated files, without external libraries."""

import json
from pathlib import Path
from shutil import copytree

import pytest

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_diff import compare_revisions, load_revision_inputs
from eda_persona_layout.core.units import mm_to_pcb_mil
from eda_persona_layout.eda.board_shape import mechanical_pads
from eda_persona_layout.eda.eprj3 import EXT, Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import (
    StreamRecord,
    _Editor,
    parse_document_blocks,
    serialize_document_blocks,
)
from eda_persona_layout.eda.saved_pads import Footprints
from eda_persona_layout.placement.copper_clearance import (
    drill_overlaps,
    edge_distance,
    require_clearance,
)
from eda_persona_layout.web.boardfit import board_view


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    design = template("single")
    assert not route_offline_design(design).unrouted_pairs
    return Eprj3IO.write(design, tmp_path_factory.mktemp("input"))


@pytest.fixture
def mutate(source, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import boardfit_geometry

    def edit(key, extra=None):
        project = copytree(source, tmp_path / source.name)
        if key in boardfit_geometry.IMPORT_FAULTS:
            (index,) = project.glob("*.eprj3")
            body = json.loads(index.read_bytes())
            body["metadata"][EXT]["metadata"].pop("routing")
            index.write_text(json.dumps(body, ensure_ascii=False), encoding="utf8")
        (file,) = project.rglob("*.epcb2")
        blocks = parse_document_blocks(file.read_text(encoding="utf8"))
        boardfit_geometry.modify(blocks, key)
        if extra:
            extra(blocks[-1])
        file.write_text(serialize_document_blocks(blocks), encoding="utf8")
        return project

    return edit


@pytest.mark.parametrize(
    "key,reason",
    [
        ("slot", "板框"),
        ("round", "H1.*板框"),
        ("radius", "圆角半径"),
        ("line", "槽线"),
        ("drill", "C3.*M9|M9.*C3"),
        ("land", "独立焊盘"),
        ("pad-id", "PAD_NET"),
        ("oversize", "孔环宽度"),
        ("ring", "0.025 mm"),
        ("footprint", "开槽"),
        ("bore", "H1.*板框"),
    ],
)
def test_invalid_board_evidence_never_reaches_a_candidate(mutate, tmp_path, key, reason):
    project = mutate(key)
    digest = project_hash(project)
    with pytest.raises(ValueError, match=reason):
        read_verified(project)
    studio = Studio(tmp_path / "review")
    with pytest.raises(ValueError):
        studio.plan(studio.open_project(project), "保留原壳，避让新增限高。")
    assert project_hash(project) == digest
    assert not studio.root.exists()


def test_rounding_uses_real_contour_for_traces_and_holes(source):
    design, copper = read_verified(source)
    board = design.board.bbox()
    assert copper["clearance"]["corner_radius_mm"] == pytest.approx(1)
    assert board_view(design, copper=True)["corner_radius_mm"] == pytest.approx(1)
    assert edge_distance(board, 2, 4, 4) == 2
    assert edge_distance(board, board.max_x - 0.5, board.max_y - 0.5, 4) < 0
    line = {"net": "BAT", "start": (0.50, 0.50), "end": (1.25, 0.50), "layer": 1, "width": 0.25}
    design.components = []
    route = {"tracks": [line], "vias": []}
    require_clearance(design, [], route)
    with pytest.raises(ValueError, match="BAT.*板边"):
        require_clearance(design, [], route, corner_radius_mm=1)


def test_independent_drill_is_mechanical_and_survives_a_roundtrip(mutate, tmp_path):
    project = mutate("standalone")
    original = project_hash(project)
    studio = Studio(tmp_path / "review")
    draft = studio.open_project(project)
    assert draft.items()["M9"]["fixed"]
    assert any("M9" in note and "独立非金属化圆孔" in note for note in draft.notes)
    plan = studio.plan(draft, "保留原壳，限高 2 mm，X=40–44，Y=22–26")
    assert "M9" in plan["locks"]
    run = studio.confirm(plan["id"])
    assert {"local", "full"} <= run["candidates"].keys()
    src = draft.design._eprj3_source.main("PCB")
    for info in run["candidates"].values():
        saved, route = read_verified(info["project"])
        assert route["mounting_drills_mm"]["M9"] == pytest.approx(3.2)
        pcb = saved._eprj3_source.main("PCB")
        assert list(mechanical_pads(pcb)) == list(mechanical_pads(src))
        assert all(attrs["Designator"] != "M9" for _, _, attrs in _parts(pcb))
        assert not any("M9" in {r for r, _ in n.nodes} for n in saved.nets)
    assert project_hash(project) == original


@pytest.mark.parametrize("name", ["", "M9", "J1"])
def test_anonymous_or_duplicate_standalone_drills_are_not_inferred(mutate, name):
    def append(block):
        _, pad = next(mechanical_pads(block))
        _Editor(block).add("PAD", dict(pad, num=name, centerX=mm_to_pcb_mil(50)))

    with pytest.raises(ValueError, match="独立|重复|重名"):
        read_verified(mutate("standalone", append))


def test_round_through_hole_with_sufficient_annulus_can_be_read(mutate):
    saved, copper = read_verified(mutate("valid-ring"))
    assert copper["saved_pad_count"] == 56
    assert copper["clearance"]["status"] == "passed"
    assert board_view(saved, copper=True)["pads"]["J1"][0]["layers"] == (1, 2)


@pytest.mark.parametrize(
    "key,reason",
    [
        ("via-copy", "VIA.*钻孔重叠.*-0.32 mm"),
        ("via-touch", "VIA.*钻孔重叠.*-0.24 mm"),
        ("via-pad", "J1.A5.*CC1.*VIA.*-0.41 mm"),
        ("via-id", "VIA 记录 ID 重复"),
        ("via-fp", "封装含独立过孔"),
        ("bad-layer", "器件层证据"),
        ("unit", "CANVAS"),
        ("silk", "铜层文字"),
    ],
)
def test_legacy_corruption_is_not_an_unchanged_board(mutate, tmp_path, key, reason):
    project = mutate(key)
    digest = project_hash(project)
    with pytest.raises(ValueError, match=reason):
        read_verified(project)
    bad = load_revision_inputs(tmp_path, 2, direct=True)
    report = compare_revisions(bad, bad)
    assert report.routing["status"] == "unverified"
    assert report.routing["preserved_nets"] is None
    assert report.routing["changed_nets"] is None
    assert not report.routing["copper_equivalence_verified"]
    if key in {"via-copy", "via-touch", "via-pad"}:
        assert any("钻孔重叠" in line for line in bad.integrity_warnings)
    studio = Studio(tmp_path / "no-review")
    with pytest.raises(ValueError):
        studio.plan(studio.open_project(project), "保留原壳，新增限高")
    assert not studio.root.exists()
    assert project_hash(project) == digest


def test_same_net_web_and_plated_hole_use_drill_not_copper_diameter(mutate):
    design, copper = read_verified(mutate("valid-ring"))
    pad = Footprints.read(design)(design)[0]
    assert pad.drill_diameter == pytest.approx(min(pad.width, pad.height) - 0.5)
    v = dict(copper["vias"][0], net=pad.net)
    x, y = pad.center
    tangent = x + (v["drill"] + pad.drill_diameter) / 2
    v["center"] = (tangent, y)
    assert list(drill_overlaps([pad], {"vias": [v]})) == []
    v["center"] = (tangent - 0.01, y)
    (issue,) = drill_overlaps([pad], {"vias": [v]})
    assert issue["objects"] == [f"{pad.ref}.{pad.number}", "VIA 0"]
    assert issue["nets"] == [pad.net, pad.net]
    assert issue["actual_mm"] == pytest.approx(-0.01)
    assert issue["diameters_mm"] == [pad.drill_diameter, v["drill"]]


def test_only_live_duplicate_ids_are_ambiguous(mutate):
    def add_tombstone(block):
        via = next(r for r in block.records if r.header["type"] == "VIA")
        block.records.append(StreamRecord(dict(via.header), None, True))

    saved, route = read_verified(mutate("valid-ring", add_tombstone))
    assert len(route["vias"]) == len(saved.metadata["routing"]["vias"])


@pytest.mark.parametrize(
    ("number", "name", "target"),
    [
        ("2", "EMIT", (30.75, 23.75)),
        ("3", "LEDK", (33.25, 24.5)),
    ],
)
def test_moved_plated_hole_preserves_identifiers_and_cannot_remove_locked_via(
    source, tmp_path, monkeypatch, number, name, target
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import boardfit_drills

    plated = ("Q1", number, 0.35)
    original = project_hash(source)
    path = boardfit_drills.prepare(tmp_path, source, plated)
    digest = project_hash(path)
    wish = f"仅允许移动 Q1，Q1 移到 ({target[0]},{target[1]})"
    studio = Studio(tmp_path / "review")
    draft = studio.open_project(path)
    locked = studio.plan(draft, wish, protected=[name])
    with pytest.raises(ValueError, match=rf"保护网络 {name} 原过孔与 Q1\.{number} 钻孔重叠") as exc:
        studio.confirm(locked["id"])
    assert str(exc.value).count("钻孔重叠") == 1
    assert not studio.store.history()
    run = studio.confirm(studio.plan(draft, wish)["id"])
    proof = boardfit_drills.audit(tmp_path, source, plated, run)
    assert proof["net"] == name and proof["gap_mm"] < 0
    assert proof["records"]["intact"] == proof["records"]["before"] - 1
    kept = run["candidates"][proof["kind"]]
    assert kept["moved"] == ["Q1"]
    assert not kept["other_nets"]
    assert kept["checks"]["unrouted_pairs"] == 0
    assert kept["routing_impact"]["changed"][name]["segments_removed"] == 0
    saved, copper = read_verified(kept["project"])
    assert copper["clearance"]["status"] == "passed"
    pad = next(p for p in board_view(saved, copper=True)["pads"]["Q1"] if p["number"] == number)
    assert pad["drill"] == pytest.approx(0.35)
    assert project_hash(source) == original and project_hash(path) == digest


def test_changed_net_preserves_individual_original_stream_records(source):
    from copy import deepcopy

    from eda_persona_layout.eda.board_copy import _edit_copper, copper_records

    before, route = read_verified(source)
    after = Eprj3IO.read(source)
    block = after._eprj3_source.main("PCB")
    editor = _Editor(block)
    # Two records carrying the same geometry are still two records.
    item = next(r for r in block.records if r.header["type"] == "LINE" and r.body.get("netName"))
    net = item.body["netName"]
    item.body["groupId"] = 71
    for axis in ("X", "Y"):
        a, b = "start" + axis, "end" + axis
        item.body[a], item.body[b] = item.body[b], item.body[a]
    editor.add("LINE", dict(item.body, groupId=72))
    block.records.append(StreamRecord(dict(item.header), None, True))
    keep = deepcopy(item)
    # Width-only edits elsewhere must not regenerate this reversed record.
    other = next(t for t in route["tracks"][1:] if t["net"] == net)
    other["width"] += 0.01
    _edit_copper(editor, route, {net})
    assert keep in block.records
    assert any(r.is_tombstone and r.header == keep.header for r in block.records)
    assert not any(r.body and r.body.get("groupId") == 72 for r in block.records)
    assert len(Eprj3IO.read_copper(after)["tracks"]) == len(route["tracks"])
    with pytest.raises(ValueError, match=f"{net} 几何未变"):
        copper_records(before, after, {net})
