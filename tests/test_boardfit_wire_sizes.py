"""Copper readback on an old board without template attributes or rule summaries."""

import json
from pathlib import Path

import pytest

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.models import DfmBaseline
from eda_persona_layout.eda.eprj3 import EXT, Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
from eda_persona_layout.placement.wire_sizes import WireSizes


def wire(w, length):
    return {"net": "AC", "start": [0, 0], "end": [0, length], "width": w}


def via(net, hole, outer):
    return {"net": net, "drill": hole, "diameter": outer}


def test_weight_by_length_and_per_net_via_ties_not_record_count_or_order():
    prior = [
        wire(0.6, 16),
        wire(0.4, 10),
        wire(0.25, 1),
        wire(0.25, 2),
        wire(0.25, 1),
        wire(0.18, 0),
    ]
    holes = [via("A", 0.3, 0.65), via("A", 0.32, 0.68), via("B", 0.25, 0.6), via("B", 0.25, 0.6)]
    a = WireSizes.read({"tracks": prior, "vias": holes})
    b = WireSizes.read({"tracks": prior[::-1], "vias": holes[::-1]})
    assert a == b
    assert a.main_width("AC") == 0.6
    assert a.report("AC")["minimum_mm"] == 0.25
    assert a.report("AC")["by_width"][0] == {"width_mm": 0.25, "length_mm": 4}
    assert a.preferred_via("A") == (0.32, 0.68)
    assert b.preferred_via("AC") == (0.25, 0.6)
    assert not a.compare("A", b)["needs_review"]
    assert not a.compare("AC", b)["needs_review"]
    assert (
        WireSizes.read({"tracks": [wire(0.4, 10), wire(0.5, 10)], "vias": []}).main_width("AC")
        == 0.5
    )


def test_neck_length_and_new_via_types_require_review():
    old = WireSizes.read({"tracks": [wire(0.6, 20)], "vias": [via("AC", 0.32, 0.68)]})
    now = WireSizes.read(
        {
            "tracks": [wire(0.25, 0.8), wire(0.6, 23), wire(0.25, 0.2)],
            "vias": [via("AC", 0.30, 0.65), via("AC", 0.32, 0.680001)],
        }
    )
    diff = old.compare("AC", now)
    assert diff["new_narrow_length_mm"] == 1
    assert diff["needs_review"] and not diff["main_reduced"]
    assert diff["new_via_types"] == [{"diameter_mm": 0.65, "drill_mm": 0.3, "count": 1}]
    smaller = WireSizes.read({"tracks": [wire(0.25, 15), wire(0.6, 5)], "vias": []})
    assert now.compare("AC", smaller)["main_reduced"]
    assert now.compare("AC", smaller)["new_narrow_length_mm"] == 0


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    board = template("single")
    assert not route_offline_design(board).unrouted_pairs
    root = Eprj3IO.write(board, tmp_path_factory.mktemp("plain"))
    (index,) = root.glob("*.eprj3")
    (pcb,) = root.rglob("*.epcb2")
    manifest = json.loads(index.read_bytes())
    manifest["metadata"].pop(EXT)
    index.write_text(json.dumps(manifest), encoding="utf8")
    blocks = parse_document_blocks(pcb.read_text("utf8"))
    rows = {}
    for _, body, attrs in _parts(blocks[-1]):
        ref = attrs["Designator"]
        original = board.get_component(ref)
        body.pop("metadata")
        record = {
            "source": "测试板封装标称数据",
            "height_mm": original.height_mm,
            "width_mm": body["attrs"].pop("WidthMm"),
            "footprint_depth_mm": body["attrs"].pop("HeightMm"),
        }
        if original.role in ("led", "mounting_hole", "button", "connector"):
            record["role"] = original.role
        if original.role == "connector":
            record["edge"] = "interior" if original.edge_preference == "interior" else "left"
        rows[ref] = record
    pcb.write_text(serialize_document_blocks(blocks), encoding="utf8")
    shell = root.parent / "shell.json"
    shell.write_text(json.dumps({"component_measurements": rows}), encoding="utf8")
    return index, shell, rows


def test_detached_solver_keeps_only_verified_pad_assignments(plain):
    index, _, rows = plain
    original, _ = read_verified(index, measurements=rows)
    copy = original.layout_copy()
    assert not copy.validate_integrity()
    assert not getattr(copy, "_eprj3_source", None)
    assert not copy.get_component("J1").pins
    assert copy.model_dump() == original.model_dump()
    net = next(n for n in copy.nets if n.net_name == "CC1")
    net.nodes.append(("J1", "X900"))
    assert any("J1.X900" in e for e in copy.validate_integrity())
    net.nodes[-1] = ("J1", "B5")
    assert any("J1.B5" in e for e in copy.validate_integrity())
    assert not original.validate_integrity()
    assert type(copy).model_validate(original.model_dump()).validate_integrity()


def test_plain_project_asks_for_body_sizes_before_assuming_pad_roles(plain, tmp_path):
    project, _, rows = plain
    studio = Studio(tmp_path / "state")
    draft = studio.open_project(project)
    with pytest.raises(ValueError, match="缺少可靠封装尺寸.*C3"):
        studio.plan(draft, "避开横梁", zones=[B_ZONE])
    assert not studio.root.exists()
    with pytest.raises(ValueError, match="J1.*实际贴合"):
        Eprj3IO.read(project, measurements={**rows, "J1": {**rows["J1"], "edge": "interior"}})


def test_plain_copy_recovers_gauges_and_remembers_default_rules_after_accept(plain, tmp_path):
    index, shell, rows = plain
    original_hash = project_hash(index)
    _, original = read_verified(index, measurements=rows)
    gauges = WireSizes.read(original)
    studio = Studio(tmp_path)
    draft = studio.open_project(index, shell)
    plan = studio.plan(draft, "保留原壳，自动避开横梁", zones=[B_ZONE])
    assert plan["locks"] == ["D1", "D2", "H1", "H2", "H3", "H4", "J1", "S1"]
    assert plan["routing_rules"]["using_defaults"] == sorted(DfmBaseline.model_fields)
    assert any("制造规则" in n and "铜间距" in n for n in plan["pending"])
    assert any("电源网络分类" in n for n in plan["pending"])
    run = studio.confirm(plan["id"])
    assert {"local", "full"} <= run["candidates"].keys()
    for r in run["candidates"].values():
        design, copper = read_verified(r["project"])
        assert not design.power_rails
        assert design.get_component("J2").edge_preference == "interior"
        actual = WireSizes.read(copper)
        assert actual.main_width("GND") == gauges.main_width("GND") == 0.5
        assert all(
            (v["drill_mm"], v["diameter_mm"]) == gauges.common_via
            for v in actual.report("GND")["vias"]
        )
        assert r["checks"]["netlist_equal"] and not r["checks"]["lock_drift"]
        saved = json.loads((Path(r["project"]).parent / "routing-impact.json").read_bytes())
        assert saved["size_review"] == r["checks"]["size_review"]
        for name in r["changed_nets"]:
            assert saved["changed"][name]["sizes"] == gauges.compare(name, actual)
        assert not saved["changed"]["GND"]["sizes"]["new_narrow_length_mm"]
        assert not saved["changed"]["GND"]["sizes"]["main_reduced"]
    accepted = studio.review(run["id"], "accept", "local", generation=run["generation"])
    restored = Studio(tmp_path).open_project(index)
    assert project_hash(restored.base) == accepted["current_hash"]
    assert any("制造规则" in n for n in restored.notes)
    assert project_hash(index) == original_hash
