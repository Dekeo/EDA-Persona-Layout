"""Disposable PTH stress boards. These synthetic footprints are not parts recommendations."""

from math import dist
from pathlib import Path
from shutil import copytree

from eda_persona_layout.boardfit.store import project_hash, verify_artifact
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.units import mm_to_pcb_mil
from eda_persona_layout.eda.board_copy import copper_records
from eda_persona_layout.eda.eprj3 import Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
from eda_persona_layout.eda.saved_pads import Footprints


def _converted(original, plated):
    source = Eprj3IO.project_root(original)
    (pcb,) = source.rglob("*.epcb2")
    blocks = parse_document_blocks(pcb.read_text("utf8"))
    ref, pin, diameter = plated
    parts = {attrs["Designator"]: attrs["Footprint"] for _, _, attrs in _parts(blocks[-1])}
    if list(parts.values()).count(parts[ref]) != 1:
        raise ValueError("钻孔对照仅修改单实例的封装")
    (fp,) = [b for b in blocks if b.doc_type == "FOOTPRINT" and b.uuid == parts[ref]]
    (land,) = [row for _, row in fp.active("PAD") if str(row["num"]) == pin]
    width = mm_to_pcb_mil(diameter)
    land.update(
        layerId=12, plated=True, hole={"holeType": "ROUND", "width": width, "height": width}
    )
    return pcb.relative_to(source), serialize_document_blocks(blocks).encode("utf8")


def prepare(root, original, plated):
    path, content = _converted(original, plated)
    source = Eprj3IO.project_root(original)
    copy = copytree(source, root / "source" / source.name)
    (copy / path).write_bytes(content)
    read_verified(copy)
    return copy


def audit(root, original, plated, run):
    path, content = _converted(original, plated)
    (index,) = (Path(root) / "source").glob("*/*.eprj3")
    if (index.parent / path).read_bytes() != content:
        raise ValueError("通孔压力样例已被修改")
    ref, pin, diameter = plated
    baseline, original_route = read_verified(index)
    pin_id = f"{ref}.{pin}"
    net = next(
        p.net for p in Footprints.read(baseline)(baseline) if p.ref == ref and p.number == pin
    )
    proof = {
        "synthetic": True,
        "source_hash": project_hash(index),
        "pad": pin_id,
        "net": net,
        "drill_mm": diameter,
    }
    if run is None:
        return proof
    if run["inputs"]["source_hash"] != proof["source_hash"]:
        raise ValueError("求解输入与通孔样例不符")
    keep = next(
        (
            kind
            for kind, option in run["candidates"].items()
            if option.get("routing_trace", {}).get("retired_vias")
        ),
        None,
    )
    if not keep:
        raise ValueError(f"{pin_id} 未生成由通孔焊盘接替过孔的候选")
    option = run["candidates"][keep]
    verify_artifact(option)
    target, routing = read_verified(option["project"])
    diff = compare_copper(original_route, routing)
    if diff["changed_nets"] is None or net not in diff["changes"] or option["other_nets"]:
        raise ValueError("同网钻孔对照出现未预期的改线")
    change = diff["changes"][net]
    if change["removed"]["tracks"] or change["added"]["tracks"] or change["added"]["vias"]:
        raise ValueError(f"{net} 没有保留原线段")
    (old_via,) = change["removed"]["vias"]
    old_via["center"] = list(old_via["center"])
    pad = next(p for p in Footprints.read(target)(target) if p.ref == ref and p.number == pin)
    gap = dist(old_via["center"], pad.center) - (old_via["drill"] + pad.drill_diameter) / 2
    records = copper_records(baseline, target, diff["preserved_nets"])[net]
    (hit,) = option["routing_impact"]["changed"][net]["pad_conflicts"]
    if not (
        gap < 0
        and abs(gap - hit["gap_mm"]) < 1e-6
        and abs(pad.drill_diameter - diameter) < 1e-6
        and hit["pad"] == pin_id
        and records["in_order"]
        and records["before"] - 1 == records["intact"] == records["after"]
        and records == option["routing_impact"]["record_retention"][net]
    ):
        raise ValueError("过孔接替位置、钻孔间距或保线记录与实际 PCB 不一致")
    return {
        **proof,
        "kind": keep,
        "gap_mm": round(gap, 7),
        "records": records,
        "via": old_via,
        "pad_xy_mm": list(pad.center),
    }


if __name__ == "__main__":
    import argparse

    from boardfit_stress import fixture

    from eda_persona_layout.boardfit.store import local_path
    from eda_persona_layout.boardfit.verification import save

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    root = local_path(parser.parse_args().out, must_exist=False)
    root.mkdir(parents=True, exist_ok=False)
    source, shell = fixture(root / "original")
    plated = ("Q1", "3", 0.35)
    folder = prepare(root, source, plated)
    (index,) = folder.glob("*.eprj3")
    save(
        root / "fixture.json",
        {
            "project": index.relative_to(root).as_posix(),
            "shell": shell.relative_to(root).as_posix(),
            "plated": plated,
            "project_hash": project_hash(index),
            "synthetic": True,
        },
    )
