"""Create an incomplete 555 demonstration project and local measurement sheet from scratch."""

import argparse
import json
from pathlib import Path

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.store import file_hash, output_path, project_hash
from eda_persona_layout.boardfit.verification import read_verified, save, verify_saved_design
from eda_persona_layout.eda.eprj3 import EXT, Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks
from eda_persona_layout.placement.enclosure_handoff import build_enclosure_spec
from eda_persona_layout.placement.extractor import ConstraintExtractor


def _strip_extensions(block, source, spec):
    """Keep embedded libraries, physical copper and pad assignments intact."""
    side = {c.designator: c.edge for c in spec.side_cutouts}
    measurements = {}
    for _, body, attrs in _parts(block):
        ref = attrs["Designator"]
        part = source.get_component(ref)
        body.pop("metadata", None)
        data = {
            "source": "本机 555 单灯模板原始记录，实物待复核",
            "height_mm": part.height_mm,
            "width_mm": body["attrs"].pop("WidthMm"),
            "footprint_depth_mm": body["attrs"].pop("HeightMm"),
        }
        if part.role in ("led", "button", "mounting_hole", "connector"):
            data["role"] = part.role
        if part.role == "connector":
            data["edge"] = side.get(ref, part.edge_preference)
        measurements[ref] = data
    return measurements


def create(folder, *, plain=False):
    folder = output_path(folder)
    folder.mkdir(exist_ok=False, parents=True)
    source = template("single")
    if route_offline_design(source).unrouted_pairs:
        raise ValueError("原始模板尚未布通")
    spec = build_enclosure_spec(source, ConstraintExtractor.extract(source))
    project = Eprj3IO.write(source, folder, create_only=True)
    read_verified(project)
    (pcb,) = project.rglob("*.epcb2")
    blocks = parse_document_blocks(pcb.read_text("utf8"))
    part = next(row for _, row, attrs in _parts(blocks[-1]) if attrs["Designator"] == "C3")
    measurements = (
        _strip_extensions(blocks[-1], source, spec)
        if plain
        else {
            "C3": {
                "source": "本机 555 单灯模板原始记录，实物待复核",
                "height_mm": part["metadata"][EXT].pop("height_mm"),
                "width_mm": part["attrs"].pop("WidthMm"),
                "footprint_depth_mm": part["attrs"]["HeightMm"],
            }
        }
    )
    # Only strip data from this freshly generated fixture. This utility never
    # accepts a source project or an existing destination.
    pcb.write_text(serialize_document_blocks(blocks), encoding="utf8")
    (index,) = project.glob("*.eprj3")
    manifest = json.loads(index.read_bytes())
    if plain:
        manifest["metadata"].pop(EXT)
    else:
        manifest["metadata"][EXT]["metadata"].pop("routing")
    save(index, manifest)
    incomplete = folder / "shell.json"
    completed = folder / "measured-shell.json"
    unmeasured = spec.model_dump()
    if plain:
        unmeasured["component_measurements"] = {k: v for k, v in measurements.items() if k != "C3"}
    save(incomplete, unmeasured)
    save(completed, {**spec.model_dump(), "component_measurements": measurements})
    before = project_hash(index)
    try:
        verify_saved_design(
            Eprj3IO.read(index, measurements=unmeasured.get("component_measurements"))
        )
    except ValueError as exc:
        if "C3" not in str(exc):
            raise
        missing = str(exc)
    else:
        raise ValueError("缺少原板尺寸时未拦截")
    restored, copper = read_verified(index, measurements=measurements)
    if (
        restored.get_component("C3").height_mm != source.get_component("C3").height_mm
        or project_hash(index) != before
    ):
        raise ValueError("补录的高度或源工程摘要不符")
    save(
        folder / "fixture.json",
        {
            "project": index.relative_to(folder).as_posix(),
            "plain": plain,
            "incomplete": incomplete.name,
            "shell": completed.name,
            "measurements": measurements,
            "project_hash": before,
            "shell_hash": file_hash(completed),
            "warning": missing,
            "pads": copper["saved_pad_count"],
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--plain", action="store_true", help="去除索引和 PCB 器件扩展信息，另附原模板的全套尺寸"
    )
    args = parser.parse_args()
    create(args.out, plain=args.plain)
