"""Change a single GND bend or width on a generated input board, keeping the same shell."""

from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import read_verified
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.models import CircuitDesign
from eda_persona_layout.eda.board_copy import write_board_copy
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.saved_pads import Footprints
from eda_persona_layout.placement.continuity import retained_contacts
from eda_persona_layout.placement.copper_clearance import inspect_copper


def _shape(original, settings):
    """Follow the two 45° approaches to the GND segment meeting the test capacitor."""
    delta, width = settings
    base, _ = read_verified(original)
    design = CircuitDesign.model_validate(base.model_dump())
    pads = Footprints.read(base)(base)
    pad = next(p for p in pads if p.ref == "C3" and p.net == "GND")
    angle = design.get_component(pad.ref).pcb_rotation
    tracks = design.metadata["routing"]["tracks"]
    (target,) = (
        line
        for line in tracks
        if line["net"] == pad.net
        and line["layer"] in pad.layers
        and line["start"][1] == line["end"][1]
        and any(pad.contains(*line[k], angle) for k in ("start", "end"))
    )
    if width:
        target["width"] = width
    if delta:
        ends = {tuple(target[k]) for k in ("start", "end")}
        moved = 0
        for line in tracks:
            if line["net"] != pad.net or line["layer"] != target["layer"]:
                continue
            for key in ("start", "end"):
                x, y = line[key]
                if (x, y) in ends:
                    line[key] = (x + delta, y + delta)
                    moved += 1
        if moved != 4:
            raise ValueError("原板水平线段的两个折点与夹具不符")
    return base, design, target


def prepare(here, original, settings):
    if not any(settings):
        return original
    base, design, _ = _shape(original, settings)
    return write_board_copy(base, design, here / "input-board")


def audit(here, original, settings, run):
    base, expected, line = _shape(original, settings)
    source = original
    if any(settings):
        (source,) = (here / "input-board").glob("*/*.eprj3")
    board = Eprj3IO.read(source)
    copper = Eprj3IO.read_copper(board)
    diff = compare_copper(expected.metadata["routing"], copper)
    change = compare_copper(Eprj3IO.read_copper(base), copper)
    if (
        diff["status"] != "compared"
        or diff["changed_nets"]
        or change["changed_nets"] != (["GND"] if any(settings) else [])
    ):
        raise ValueError("GND 试验输入的折点或线宽不符合设定")
    pads = Footprints.read(board)
    result = {
        "source": project_hash(source),
        "line_y_mm": line["start"][1],
        "width_mm": line["width"],
        "input_changes": change["changed_nets"],
    }
    check = inspect_copper(board, pads(board), copper, corner_radius_mm=pads.corner_radius_mm)
    if run is None:
        if not check["issues"] or not any(
            set(r["nets"]) == {"GND", "RAMP"} for r in check["issues"]
        ):
            raise ValueError("未能从试验输入中复现两网间距问题")
        return {**result, "issues": check["issues"]}
    if check["issues"] or run["baseline"]["hash"] != result["source"]:
        raise ValueError("沿线搜索使用的板有错误或基准不一致")
    candidate = run["candidates"]["local"]
    after, current = read_verified(candidate["project"])
    actual = compare_copper(copper, current)
    hits = retained_contacts(
        after, Footprints.read(after)(after), current["tracks"], {"C3"}, {"GND"}
    )
    pos = after.get_component("C3").pcb_pos
    (guide,) = candidate["contact_searches"]
    if (
        candidate["moved"] != ["C3"]
        or actual["changed_nets"] != ["RAMP"]
        or "GND" not in actual["preserved_nets"]
        or guide["protected_pads"] != {"2": "GND"}
        or not guide["clear"]
        or not hits
        or hits != candidate["routing_impact"]["retained_contacts"]
    ):
        raise ValueError("原线接触位置或保护结果无法独立验证")
    return {
        **result,
        "center_mm": [pos.x - after.board.origin.x, pos.y - after.board.origin.y],
        "guide": guide,
        "contact": hits[0],
        "changed": actual["changed_nets"],
    }
