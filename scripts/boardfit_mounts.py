"""Make a standalone drill, freeze the supplied post, audit raw LINE/VIA radii in mil."""

import argparse
import json
import os
from math import dist
from pathlib import Path
from shutil import copytree

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.store import file_hash, local_path, project_hash, verify_record
from eda_persona_layout.boardfit.verification import read_verified, save
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.units import mm_to_pcb_mil as mil
from eda_persona_layout.eda.board_shape import mechanical_pads
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import (
    _Editor,
    parse_document_blocks,
    serialize_document_blocks,
)


def dimensions(mount):
    x, y, radius = mount
    return {"openings": [{"designator": "M9", "x_mm": x, "y_mm": y, "keepout_radius_mm": radius}]}


def prepare(folder, original, mount):
    x, y, _ = mount
    project = copytree(original, folder / "source" / original.name)
    (pcb,) = project.rglob("*.epcb2")
    blocks = parse_document_blocks(pcb.read_text("utf8"))
    hole = next(
        p
        for b in blocks
        if b.doc_type == "FOOTPRINT"
        for _, p in b.active("PAD")
        if p.get("plated") is False
    )
    _Editor(blocks[-1]).add("PAD", dict(hole, centerX=mil(x), centerY=mil(y), num="M9"))
    pcb.write_text(serialize_document_blocks(blocks), "utf8")
    shell = folder / "measurement.json"
    save(shell, dimensions(mount))
    (index,) = project.glob("*.eprj3")
    save(
        folder / "fixture.json",
        {
            "project": index.relative_to(folder).as_posix(),
            "shell": shell.name,
            "project_hash": project_hash(project),
            "shell_hash": file_hash(shell),
            "original_hash": project_hash(original),
        },
    )
    return project, shell


def distances(design, mount):
    """Use physical records, independent of the router and its cached summary."""
    x, y, radius = mount
    pcb = design._eprj3_source.main("PCB")
    (item,) = [p for ref, p in mechanical_pads(pcb) if ref == "M9"]
    center = item["centerX"], item["centerY"]
    if dist(center, (mil(x), mil(y))) > 1e-5 or abs(item["hole"]["width"] - mil(3.2)) > 1e-5:
        raise ValueError("M9 孔位或直径与输入不同")
    nearest = {}

    def record(key, kind, gap):
        value = round(gap * 0.0254 - radius, 6)
        if key not in nearest or value < nearest[key]["gap_mm"]:
            nearest[key] = {"kind": kind, "gap_mm": value}

    for _, row in pcb.active("LINE"):
        if row["layerId"] not in (1, 2):
            continue
        x0, y0 = row["startX"], row["startY"]
        dx, dy = row["endX"] - x0, row["endY"] - y0
        k = ((center[0] - x0) * dx + (center[1] - y0) * dy) / (dx**2 + dy**2)
        k = min(1, max(0, k))
        gap = dist((x0 + k * dx, y0 + k * dy), center) - row["width"] / 2
        record(row["netName"], "track", gap)
    for _, row in pcb.active("VIA"):
        gap = dist((row["centerX"], row["centerY"]), center) - row["viaDiameter"] / 2
        record(row["netName"], "via", gap)
    if not nearest:
        raise ValueError("缺少铜线与过孔间距证据")
    return nearest


def audit(folder, original, mount, run=None):
    (source,) = local_path(folder / "source").glob("*/*.eprj3")
    shell = local_path(folder / "measurement.json")
    meta = json.loads(local_path(folder / "fixture.json").read_bytes())
    if (
        meta["project"] != source.relative_to(folder).as_posix()
        or meta["shell"] != shell.name
        or meta["project_hash"] != project_hash(source)
        or meta["shell_hash"] != file_hash(shell)
        or meta["original_hash"] != project_hash(original)
        or json.loads(shell.read_bytes()) != dimensions(mount)
    ):
        raise ValueError("安装孔夹具来源或输入发生变化")
    board, before = read_verified(source)
    old, reference = read_verified(original)
    if (
        compare_copper(reference, before)["changed_nets"] != []
        or len(board.components) != len(old.components) + 1
        or any(c.pcb_pos != board.get_component(c.designator).pcb_pos for c in old.components)
    ):
        raise ValueError("添加独立孔时基准位姿或布线改变")
    original_gaps = distances(board, mount)
    required = board.dfm.min_trace_spacing_mm
    affected = sorted(n for n, g in original_gaps.items() if g["gap_mm"] < required - 1e-6)
    evidence = {
        **meta,
        "mount": list(mount),
        "required_mm": required,
        "before": original_gaps,
        "affected": affected,
        "after": {},
    }
    if run is None:
        return evidence
    verify_record(run)
    if (
        run["inputs"]["source_hash"] != meta["project_hash"]
        or run["inputs"]["shell_hash"] != meta["shell_hash"]
        or run["baseline"]["hash"] != meta["project_hash"]
        or "M9" not in run["plan"]["locks"]
        or sorted(h["net"] for h in run["plan"]["mounting_copper"]) != affected
    ):
        raise ValueError("原壳和孔柱计划与独立回读不一致")
    for key, result in run["candidates"].items():
        design, copper = read_verified(result["project"])
        gaps = distances(design, mount)
        impact = result["routing_impact"]
        if (
            min(g["gap_mm"] for g in gaps.values()) < required - 1e-6
            or result["checks"]["mounting_keepouts_mm"]["M9"] != mount[2]
            or "M9" in result["moved"]
            or copper["unrouted_pairs"]
        ):
            raise ValueError(f"{key} 未避开 M9 安装禁区或丢失连通性")
        if key == "local" and not result["moved"]:
            if (
                compare_copper(before, copper)["changed_nets"] != affected
                or result["other_nets"] != affected
                or result["direct_nets"]
            ):
                raise ValueError("未移动器件时，重布范围应仅包含实际干涉的原网络")
            for net in affected:
                hit = impact["changed"][net]["pad_conflict"]
                if (
                    not hit
                    or hit["pad"] != "M9"
                    or abs(hit["gap_mm"] - original_gaps[net]["gap_mm"]) > 1e-6
                ):
                    raise ValueError(f"{net} 旧线干涉距离与原始记录不符")
        evidence["after"][key] = gaps
    return evidence


def main(folder):
    root = local_path(folder, must_exist=False)
    root.mkdir(parents=True, exist_ok=False)
    design = template("single")
    if route_offline_design(design).unrouted_pairs:
        raise ValueError("试验模板未布通")
    original = Eprj3IO.write(design, root / "original")
    mount = (39, 32, 5)
    prepare(root, original, mount)
    save(root / "before.json", audit(root, original, mount))


if __name__ == "__main__":
    os.environ["EDA_PERSONA_OFFLINE_ONLY"] = "1"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    main(parser.parse_args().out)
