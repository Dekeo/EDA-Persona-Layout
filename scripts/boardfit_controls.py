"""Rebuild a fixture and deliberately edit its temporary PCB evidence offline."""

import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from boardfit_geometry import controls as geometric_controls
from boardfit_schematic import controls as schematic_controls

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.cases import B_ZONE
from eda_persona_layout.boardfit.panel import rules_for, template
from eda_persona_layout.boardfit.store import file_hash, local_path, project_hash, verify_artifact
from eda_persona_layout.boardfit.verification import read_verified, save, snapshot
from eda_persona_layout.core.revision_diff import compare_revisions, load_revision_inputs
from eda_persona_layout.eda.eprj3 import EXT, Eprj3IO
from eda_persona_layout.eda.eprj3_stream import (
    _Editor,
    parse_document_blocks,
    serialize_document_blocks,
)
from eda_persona_layout.mechanical.assembly import check_assembly
from eda_persona_layout.placement.constraints import HeightKeepoutZone
from eda_persona_layout.placement.enclosure_handoff import build_enclosure_spec
from eda_persona_layout.placement.extractor import ConstraintExtractor
from eda_persona_layout.placement.metrics import evaluate_layout


def run(output):
    out = local_path(output, must_exist=False)
    out.mkdir(parents=True, exist_ok=False)
    folder = out / "baseline"
    folder.mkdir()
    design = template("single")
    if route_offline_design(design).unrouted_pairs:
        raise ValueError("对照基准未完全连通")
    project = Eprj3IO.write(design, folder)
    design, copper = read_verified(project)
    rules = ConstraintExtractor.extract(design)
    spec = build_enclosure_spec(design, rules)
    baseline = snapshot(folder, project, design, spec, rules)
    before = load_revision_inputs(folder, 1, direct=True)
    rows = []

    def add(key, title, expected, actual, ok, data):
        save(out / f"{key}.json", data)
        rows.append(
            {
                "key": key,
                "title": title,
                "expected": expected,
                "actual": actual,
                "ok": ok,
                "file": f"{key}.json",
            }
        )
        print("OK" if ok else "FAILED", title, actual, flush=True)

    # Only the test copy loses its index or PCB. Its parent never contains user files.
    with TemporaryDirectory(dir=out) as stage:
        tmp = copytree(folder, Path(stage) / "copy")
        (pcb,) = tmp.rglob("*.epcb2")
        blocks = parse_document_blocks(pcb.read_text("utf8"))
        block = blocks[-1]
        lines = [
            i
            for i, r in enumerate(block.records)
            if r.header["type"] == "LINE" and r.body.get("netName")
        ]
        first, last = lines[0], lines[-1]
        block.records[first], block.records[last] = block.records[last], block.records[first]
        row = block.records[first].body
        for axis in ("X", "Y"):
            start, end = "start" + axis, "end" + axis
            row[start], row[end] = row[end], row[start]

        def record(key, title, wanted, *, write=True, compare_self=False):
            if write:
                pcb.write_text(serialize_document_blocks(blocks), "utf8")
            target = load_revision_inputs(tmp, 2, direct=True)
            diff = compare_revisions(target if compare_self else before, target)
            routing = diff.routing
            net_delta = routing["changed_nets"]
            if wanted is None:
                expected = "证据不足"
                ok = (
                    routing["status"] == "unverified"
                    and net_delta is None
                    and routing["preserved_nets"] is None
                    and not routing["copper_equivalence_verified"]
                )
            else:
                expected = "仅 " + wanted[0] if wanted else "无几何变化"
                ok = (
                    routing["status"] == "compared"
                    and net_delta == wanted
                    and routing["delta"]["track_segments"] == routing["delta"]["via_count"] == 0
                    and routing["copper_equivalence_verified"] == (not wanted)
                )
            actual = (
                "未验证"
                if net_delta is None
                else "、".join(net_delta)
                if net_delta
                else "无几何变化"
            )
            if key in ("via", "legacy_via", "legacy", "both", "truncated", "orphan", "island"):
                expected += "，中心线连通性失败"
                actual += "，中心线连通性失败" if routing["connectivity_failed"] else "，未检出异常"
                ok = ok and routing["connectivity_failed"]
            add(
                key,
                title,
                expected,
                actual,
                ok,
                {
                    "pcb_sha256": file_hash(pcb) if pcb.exists() else None,
                    "original_line_count": len(copper["tracks"]),
                    "original_via_count": len(copper["vias"]),
                    "snapshot_retained": True,
                    "compared_to_same_file": compare_self,
                    "has_indexed_routes": bool(
                        target.saved_pcb and Eprj3IO.has_offline_routing(target.saved_pcb)
                    ),
                    "report": diff.model_dump(),
                },
            )

        record("reorder", "交换走线顺序并对调端点", [])
        previous = row["width"]
        row["width"] += 1
        record("width", "数量不变，线宽增加 1 mil", [row["netName"]])
        row["width"] = previous
        via = next(block.active("VIA"))[1]
        original = via["centerY"]
        via["centerY"] += 0.5
        record("via", "数量不变，过孔上移 0.5 mil", [via["netName"]])
        via["centerY"] = original
        i = next(i for i, r in enumerate(block.records) if r.body is via)
        dropped = block.records.pop(i)
        record("truncated", "保留合法文件流，删除一个过孔", None)
        index = next(tmp.rglob("*.eprj3"))
        manifest = json.loads(index.read_bytes())
        manifest["metadata"][EXT]["metadata"].pop("routing")
        save(index, manifest)
        record("legacy", "无离线布线摘要的旧工程，删除一个过孔", None)
        record("both", "同一份断路的旧工程与自身比较", None, compare_self=True)
        block.records.insert(i, dropped)
        record("restored", "修复过孔后，只从焊盘与铜线复核", [])
        for tag, kind, payload, title in (
            (
                "orphan",
                "LINE",
                dict(row, startX=1300, startY=380, endX=1350, endY=380),
                "旧 PCB 另有一段孤立走线",
            ),
            ("island", "VIA", dict(via, centerX=1400, centerY=390), "旧 PCB 另有一个孤立过孔"),
        ):
            editor = _Editor(block)
            uid = editor.add(kind, payload)
            record(tag, title, None)
            editor.remove(lambda name, k, body, entry=(kind, uid): (name, k) == entry)
        via["centerY"] += 0.5
        record("legacy_via", "旧工程过孔偏移 0.5 mil，定位网络并核对中心线", [via["netName"]])
        via["centerY"] = original
        editor = _Editor(block)
        duplicate = editor.add("VIA", dict(via))
        record("legacy_drill", "同网钻孔完全重叠的旧工程与自身比较", None, compare_self=True)
        editor.remove(lambda kind, uid, b: kind == "VIA" and uid == duplicate)
        row["layerId"] = 99
        record("layer", "改为无法识别的走线层", None)
        pcb.write_text("broken", "utf8")
        record("damaged", "损坏 PCB 文件", None, write=False)
        pcb.unlink()
        record("missing", "移除 PCB，保留索引和快照", None, write=False)
        index.unlink()
        record("snapshot", "移除 PCB 和工程索引，保留快照", None, write=False)

    shifted = Eprj3IO.read(project)
    shifted.get_component("J1").pcb_pos.y += 1
    following = build_enclosure_spec(shifted, ConstraintExtractor.extract(shifted))
    frozen = check_assembly(shifted, spec)
    follow = check_assembly(shifted, following)
    frozen_gap = frozen["interfaces"][0]["min_clearance_mm"]
    follow_gap = follow["interfaces"][0]["min_clearance_mm"]
    add(
        "original",
        "沿左板边移动 J1 1 mm",
        "原孔余量 −0.8 mm，应拦截",
        f"原孔 {frozen_gap:.1f} mm，随动孔 {follow_gap:.1f} mm",
        frozen["status"] == "failed"
        and abs(frozen_gap + 0.8) < 1e-6
        and abs(follow_gap - 0.2) < 1e-6,
        {
            "original_spec_hash": baseline["spec_hash"],
            "frozen": frozen,
            "following_control_only": follow,
        },
    )

    displaced = Eprj3IO.read(project)
    displaced.get_component("C3").pcb_pos.y -= 4.5
    zone = HeightKeepoutZone.model_validate({**B_ZONE, "bbox": {**B_ZONE["bbox"], "min_y": 18}})
    violations = evaluate_layout(displaced, rules_for(displaced, spec, [zone])).violations
    refs = sorted({r for v in violations if v.code == "height_keepout" for r in v.designators})
    add(
        "height",
        "B2 复用历史人工下移 4.5 mm",
        "C3 限高冲突",
        "、".join(refs) + " 超高" if refs else "无冲突",
        "C3" in refs,
        {"zone": zone.model_dump(), "violations": [v.model_dump() for v in violations]},
    )
    geometric_controls(project, out, add)
    schematic_controls(project, out, add)
    verify_artifact(baseline)
    data = {
        "rows": rows,
        "original_hash": baseline["hash"],
        "original_after": project_hash(project),
        "pcb_sha256": file_hash(next(project.rglob("*.epcb2"))),
        "passed": all(r["ok"] for r in rows),
    }
    save(out / "controls.json", data)
    if not data["passed"]:
        raise ValueError(json.dumps([r["title"] for r in rows if not r["ok"]], ensure_ascii=False))
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
