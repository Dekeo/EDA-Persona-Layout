"""The original drilling and the enclosure post are two separate constraints."""

import json
from math import dist
from shutil import copytree

import pytest

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.dimensions import dimensions
from eda_persona_layout.boardfit.panel import read_shell, rules_for, template
from eda_persona_layout.boardfit.store import file_hash, project_hash
from eda_persona_layout.boardfit.verification import check_candidate, read_verified, revision
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.units import mm_to_pcb_mil as mil
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import (
    _Editor,
    parse_document_blocks,
    serialize_document_blocks,
)


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    design = template("single")
    assert not route_offline_design(design).unrouted_pairs
    return Eprj3IO.write(design, tmp_path_factory.mktemp("post"))


def with_drill(source, tmp_path, x=39, y=32, **sizes):
    project = copytree(source, tmp_path / source.name)
    (pcb,) = project.rglob("*.epcb2")
    blocks = parse_document_blocks(pcb.read_text("utf8"))
    hole = next(
        pad
        for b in blocks
        if b.doc_type == "FOOTPRINT"
        for _, pad in b.active("PAD")
        if pad.get("plated") is False
    )
    _Editor(blocks[-1]).add("PAD", dict(hole, centerX=mil(x), centerY=mil(y), num="M9"))
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    opening = {"designator": "M9", "x_mm": x, "y_mm": y, **(sizes or {"keepout_radius_mm": 5})}
    shell = tmp_path / "original.json"
    shell.write_text(json.dumps({"openings": [opening]}), "utf8")
    return project, shell


def raw_gaps(design, x, y, radius):
    """Independent projection in the saved PCB's mil space, including via rings."""
    block = design._eprj3_source.main("PCB")
    q = (mil(x), mil(y))
    (hole,) = [row for _, row in block.active("PAD") if row["num"] == "M9"]
    assert (hole["centerX"], hole["centerY"]) == pytest.approx(q)
    assert hole["hole"]["width"] == pytest.approx(mil(3.2))
    gaps = []
    for _, line in block.active("LINE"):
        if line["layerId"] not in (1, 2):
            continue
        ax, ay = line["startX"], line["startY"]
        dx, dy = line["endX"] - ax, line["endY"] - ay
        t = ((q[0] - ax) * dx + (q[1] - ay) * dy) / (dx**2 + dy**2)
        t = max(0, min(1, t))
        gap = dist((ax + t * dx, ay + t * dy), q) - line["width"] / 2
        gaps.append((gap * 0.0254 - radius, line["netName"]))
    for _, via in block.active("VIA"):
        gap = dist((via["centerX"], via["centerY"]), q) - via["viaDiameter"] / 2
        gaps.append((gap * 0.0254 - radius, via["netName"]))
    return sorted(gaps)


@pytest.mark.parametrize(("x", "y", "nets"), [(39, 32, ["LEDK"]), (25, 17, ["BAT", "GND"])])
def test_post_hits_only_traces_and_no_connected_parts(source, tmp_path, x, y, nets):
    # The envelope must also be honoured if it comes solely from the boss OD.
    sizes = {"boss_outer_diameter_mm": 10} if x == 25 else {"keepout_radius_mm": 5}
    project, shell = with_drill(source, tmp_path, x, y, **sizes)
    hashes = project_hash(project), file_hash(shell)
    original, copper = read_verified(project)
    spacing = original.dfm.min_trace_spacing_mm
    gaps = raw_gaps(original, x, y, 5)
    assert sorted({n for gap, n in gaps if gap < spacing}) == nets
    studio = Studio(tmp_path / "review")
    draft = studio.open_project(project, shell)
    assert draft.items()["M9"]["keepout_radius_mm"] == 5
    assert draft.items()["M9"]["fixed"]
    plan = studio.plan(draft, "保留原壳，处理干涉")
    assert sorted(h["net"] for h in plan["mounting_copper"]) == nets
    assert not studio.root.exists()
    if x == 39:
        assert gaps[0][0] == pytest.approx(-0.625)
        # A valid original board without the new clearance cannot be reported
        # as a valid candidate, even when the router is bypassed.
        output = tmp_path / "forged"
        output.mkdir()
        before = revision(1, original, draft.spec, hashes[0], copper)
        with pytest.raises(ValueError, match="安装孔禁区间距"):
            check_candidate(
                "local",
                output,
                project,
                before,
                draft.spec,
                rules_for(original, draft.spec, []),
                {},
                0.1,
            )
        assert not (output / "checks.json").exists()
        assert not (output / "enclosure_spec.json").exists()
    run = studio.confirm(plan["id"])
    local = run["candidates"]["local"]
    assert not local["moved"] and not local["direct_nets"]
    assert local["changed_nets"] == local["other_nets"] == nets
    assert local["routing_impact"]["other_pad_conflicts"] == nets
    for net in nets:
        hit = local["routing_impact"]["changed"][net]["pad_conflict"]
        assert hit["pad"] == "M9" and hit["mount_radius_mm"] == 5
        assert hit["gap_mm"] == pytest.approx(next(v for v, n in gaps if n == net), abs=1e-6)
    for variant in ("local", "full"):
        result = run["candidates"][variant]
        design, route = read_verified(result["project"])
        assert raw_gaps(design, x, y, 5)[0][0] >= spacing - 1e-6
        assert not route["unrouted_pairs"] and not result["checks"]["lock_drift"]
        assert result["checks"]["mounting_keepouts_mm"]["M9"] == 5
    if x == 39:
        studio.review(run["id"], "accept", "local")
        restarted = Studio(studio.root)
        accepted = restarted.open_project(project)
        assert accepted.base_hash == local["hash"]
        follow = restarted.plan(accepted, "原壳不变，禁止重布 LEDK")
        assert not follow["mounting_copper"]
        second = restarted.confirm(follow["id"])
        assert not second["candidates"]["local"]["changed_nets"]
        restarted.review(second["id"], "reject")
        rolled = restarted.review(run["id"], "rollback")
        assert rolled["current_hash"] == run["baseline"]["hash"]
    assert (project_hash(project), file_hash(shell)) == hashes


def test_conflicting_post_and_protected_original_copper_block_preview(source, tmp_path):
    project, shell = with_drill(source, tmp_path)
    studio = Studio(tmp_path / "review")
    draft = studio.open_project(project, shell)
    for instruction, protect in (("禁止重布 LEDK", False), ("原壳保持不变", True)):
        with pytest.raises(ValueError, match=r"M9.*保护网络 LEDK.*-0\.625.*0\.26"):
            studio.plan(draft, instruction, protect_others=protect)
    assert not studio.root.exists()


def test_post_hits_only_a_pad_and_respects_locks(source, tmp_path):
    project, shell = with_drill(source, tmp_path, 31, 14)
    studio = Studio(tmp_path / "review")
    draft = studio.open_project(project, shell)
    with pytest.raises(ValueError, match=r"M9.*R7\.1.*锁定"):
        studio.plan(draft, "锁定 R7")
    plan = studio.plan(draft, "保留原壳")
    assert not studio.root.exists()
    assert plan["conflicts"][0]["designators"] == ["M9", "R7"]
    assert not plan["mounting_copper"]
    local = studio.confirm(plan["id"])["candidates"]["local"]
    assert local["moved"] == ["R7"] and 0 < local["displacement_mm"] < 0.02
    assert not local["changed_nets"]
    assert local["checks"]["offline_clearance"]["status"] == "passed"


def test_provenance_distinguishes_measured_inferred_and_derived(source, tmp_path):
    studio = Studio(tmp_path / "review")
    shell = tmp_path / "measured.json"
    zone = {
        "name": "原壳梁",
        "bbox": {"min_x": 40, "max_x": 44, "min_y": 22, "max_y": 26},
        "max_height_mm": 2,
    }
    given = {
        "outer_size_mm": [76, 54, 15],
        "wall_thickness_mm": 2.5,
        "openings": [
            {"designator": "J1", "x_mm": 0, "y_mm": 27, "edge": "left", "width_mm": 7.8},
            {"designator": "H1", "x_mm": 3.2, "y_mm": 3.2, "width_mm": 3.2},
        ],
        "height_keepout_zones": [zone],
    }
    shell.write_text(json.dumps(given), "utf8")
    draft = studio.open_project(source, shell)
    rows = {(item["field"], item["ref"]): item for item in dimensions(draft)}
    assert rows["inner_size_mm", ""]["value"] == [71, 49, 10]
    assert rows["inner_size_mm", ""]["source"] == "外形减双侧壁厚"
    assert not rows["inner_size_mm", ""]["review"]
    assert rows["available_height_mm", ""]["review"]
    assert rows["width_mm", "J1"]["source"] == "开孔清单"
    assert rows["height_mm", "J1"]["review"] and rows["z_bottom_mm", "J1"]["review"]
    assert rows["edge", "J1"]["value"] == "左侧"
    assert rows["hole_diameter_mm", "H1"]["source"] == "开孔清单"
    assert rows["hole_diameter_mm", "H2"]["source"] == "PCB 钻孔代用"
    assert rows["center_mm", "D2"]["review"]
    assert rows["height_zone", ""]["source"] == "原壳限高清单"
    # Existing full specifications must not be reported as guessed values.
    shell.write_text(draft.spec.model_dump_json(), "utf8")
    full = studio.open_project(source, shell)
    assert not any(r["review"] for r in dimensions(full))
    assert not studio.root.exists()


def test_provenance_follows_the_planned_window_and_requested_zones(tmp_path):
    studio = Studio(tmp_path / "review")
    draft = studio.open_template("single")
    zone = {
        "name": "横梁",
        "bbox": {"min_x": 40, "max_x": 44, "min_y": 22, "max_y": 26},
        "max_height_mm": 2,
    }
    plan = studio.plan(draft, "S1 移到 (31,45)", zones=[zone])
    rows = {(x["field"], x["ref"]): x for x in plan["dimensions"]}
    assert rows["center_mm", "S1"]["value"] == [31, 45]
    assert rows["center_mm", "S1"]["source"] == "本次面板定位"
    assert rows["center_mm", "D1"]["source"] == "示例模板推算"
    assert rows["height_zone", ""]["source"] == "本次新增要求"
    assert rows["height_zone", ""]["value"] == [40, 22, 44, 26, 2]
    assert draft.items()["S1"]["x"] == 30
    assert not studio.root.exists()


@pytest.mark.parametrize(("x", "y", "ref", "nets"), [(56, 16, "C4", ["RAMP"]), (44, 32, "C5", [])])
def test_radial_projection_follows_pad_corner_instead_of_full_diagonal(
    source, tmp_path, x, y, ref, nets
):
    project, shell = with_drill(source, tmp_path, x, y)
    studio = Studio(tmp_path / "review")
    draft = studio.open_project(project, shell)
    plan = studio.plan(draft, "保留原壳，处理安装干涉")
    contact = next(v for v in plan["conflicts"] if v["code"] == "mounting_pad")
    missing = contact["limit_value"] - contact["measured_value"]
    assert min(map(abs, contact["normal"])) > 0.1
    candidates = studio.confirm(plan["id"])["candidates"]
    local, full = candidates["local"], candidates["full"]
    assert local["moved"] == [ref]
    assert local["changed_nets"] == nets
    assert missing <= local["displacement_mm"] <= missing + 0.0015
    passes = full["routing_trace"]["passes"]
    (chosen,) = [p for p in passes if p.get("selected")]
    assert chosen["distance_mask"] and not chosen["unrouted_pairs"]
    assert chosen["track_length_mm"] == pytest.approx(full["track_length_mm"], abs=1e-5)
    assert chosen["via_count"] == full["via_count"]
    for variant in (local, full):
        result, copper = read_verified(variant["project"])
        assert raw_gaps(result, x, y, 5)[0][0] >= 0.26 - 1e-6
        assert not copper["unrouted_pairs"]


def test_small_request_cannot_shrink_the_original_keepout(source, tmp_path):
    project, shell = with_drill(source, tmp_path, keepout_radius_mm=2, boss_outer_diameter_mm=4)
    studio = Studio(tmp_path / "review")
    draft = studio.open_project(project, shell)
    plan = studio.plan(draft, "保留原壳")
    assert draft.items()["M9"]["keepout_radius_mm"] == plan["mounting_keepouts_mm"]["M9"] == 3.2
    assert not plan["mounting_copper"]


@pytest.mark.parametrize(
    ("rows", "field", "value", "error"),
    [
        ("mounting_bosses", "boss_outer_diameter_mm", 3.2, "孔柱外径"),
        ("side_cutouts", "height_mm", 12, "J1.*超出侧壁"),
        ("side_cutouts", "z_bottom_mm", 0, "J1.*超出侧壁"),
        ("side_cutouts", "width_mm", 7.2, "J1.*最小余量"),
        ("top_windows", "kind", "button", "D1.*顶窗角色"),
        ("", "max_component_height_mm", -1, "最大器件高度"),
        ("", "max_bottom_height_mm", 100, "板底器件高度"),
        ("supplement", "designator", "R3", "结构角色.*R3"),
    ],
)
def test_invalid_shell_is_blocked_before_a_review(source, tmp_path, rows, field, value, error):
    studio = Studio(tmp_path / "review")
    spec = read_shell(Eprj3IO.read(source))[0].model_dump()
    if rows == "supplement":
        spec["top_windows"].append({**spec["top_windows"][0], field: value})
    elif rows:
        spec[rows][0][field] = value
    else:
        spec[field] = value
    shell = tmp_path / "shell.json"
    shell.write_text(json.dumps(spec), "utf8")
    with pytest.raises(ValueError, match=error):
        studio.plan(studio.open_project(source, shell), "原壳保持不变")
    assert not studio.root.exists()
