"""A syntactically valid page may point at a different schematic or board."""

import json
from copy import deepcopy
from shutil import copytree

import pytest

from eda_persona_layout.boardfit.b5_examples import B5_TEXT, demo_record, make_original
from eda_persona_layout.boardfit.b5_intake import blank_sheet, inspect_sheet
from eda_persona_layout.boardfit.replacement import verify_exchange
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.anchored_port import read_anchor_pads
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import _Editor, serialize_document_blocks
from eda_persona_layout.eda.port_exchange import read_identity


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("original"))


def _edit(source, action):
    other = "different-parent"
    profile = source.index["profile"]
    if action in ("SCH", "PCB", "SCH_PAGE", "title"):
        key = "SCH_PAGE" if action == "title" else action
        attr = {"SCH_PAGE": "schematic", "title": "title"}.get(action, "board")
        next(source.main(key).active("META"))[1][attr] = other
    elif action == "extra_board":
        profile["boards"][other] = {"uuid": other, "title": "Alternate"}
    elif action == "board_uuid":
        next(iter(profile["boards"].values()))["uuid"] = other
    elif action == "default_sheet":
        source.index["default_sheet"] = other
    elif action == "sheet_uuid_missing":
        del next(iter(profile["sheets"].values()))["uuid"]
    elif action == "missing_parent":
        del next(iter(profile["sheets"].values()))["schematic_uuid"]
    elif action == "no_schematic_board":
        del next(iter(profile["schematics"].values()))["board"]
    elif action == "pcb_board":
        next(iter(profile["pcbs"].values()))["board"] = other
    elif action == "alias":
        target = source.main("PCB").uuid
        profile["boards"] = {target: {"uuid": target}}
        for kind, table in (("PCB", "pcbs"), ("SCH", "schematics")):
            next(iter(profile[table].values()))["board"] = target
            next(source.main(kind).active("META"))[1]["board"] = target
    elif action == "extra_page":
        other_page = deepcopy(source.main("SCH_PAGE"))
        other_page.uuid = other
        other_page.records[0].body["uuid"] = other
        source.docs["SCH_PAGE"].insert(0, other_page)
    elif action == "extra_meta":
        meta = next(source.main("SCH").active("META"))[1]
        _Editor(source.main("SCH")).add("META", deepcopy(meta))
    elif action == "missing_origin":
        del next(source.main("PCB").active("CANVAS"))[1]["originX"]
    elif action == "bool_origin":
        next(source.main("PCB").active("CANVAS"))[1]["originY"] = False
    elif action == "axis_down":
        next(source.main("SCH_PAGE").active("CANVAS"))[1]["yAxisDirection"] = "down"
    else:
        raise AssertionError(action)


def _plan(studio, draft):
    return studio.plan_replacement(
        draft,
        B5_TEXT,
        ref="J1",
        approve_scope=True,
        old=demo_record("original", reviewed=True),
        new=demo_record("shift", reviewed=True),
    )


@pytest.mark.parametrize(
    "action",
    [
        "SCH",
        "PCB",
        "SCH_PAGE",
        "title",
        "extra_board",
        "board_uuid",
        "default_sheet",
        "missing_parent",
        "sheet_uuid_missing",
        "no_schematic_board",
        "pcb_board",
        "alias",
        "extra_page",
        "extra_meta",
        "missing_origin",
        "bool_origin",
        "axis_down",
    ],
)
def test_cross_document_evidence_is_checked_even_when_labels_and_geometry_match(original, action):
    board = Eprj3IO.read(original[0])
    _edit(board._eprj3_source, action)
    with pytest.raises(ValueError, match="工程引用|画布"):
        read_anchor_pads(board, "J1", read_identity(board, "J1"))


def _write(project, source):
    next(project.glob("*.eprj3")).write_text(
        json.dumps(source.index, ensure_ascii=False), encoding="utf8"
    )
    for key, suffix in (("SCH", "ecfg"), ("SCH_PAGE", "esch2"), ("PCB", "epcb2")):
        next(project.rglob("*." + suffix)).write_bytes(
            serialize_document_blocks(source.docs[key]).encode()
        )


@pytest.mark.parametrize(
    "action", ["SCH", "PCB", "SCH_PAGE", "default_sheet", "extra_meta", "pcb_board"]
)
def test_unresolved_folder_links_block_both_offer_and_empty_form_diagnostics(
    original, tmp_path, action
):
    project = copytree(original[0], tmp_path / original[0].name)
    source = Eprj3IO.read(project)._eprj3_source
    _edit(source, action)
    _write(project, source)
    before = project_hash(project)
    studio = Studio(tmp_path / "no-review")
    plan = _plan(studio, studio.open_project(project, original[1]))
    assert plan["id"] is None and not studio._plans and not studio.root.exists()
    assert any("工程引用" in item["message"] for item in plan["replacement"]["issues"])
    report = inspect_sheet(json.dumps(blank_sheet()).encode(), project=project, shell=original[1])
    assert not report["writable"]
    assert any(
        item["field"] == "project.links" and "工程引用" in item["message"]
        for item in report["findings"]
    )
    assert report["copy"]["before"] == report["copy"]["after"] == before == project_hash(project)


def test_forward_readback_revalidates_parent_without_relying_on_a_project_hash(original, tmp_path):
    studio = Studio(tmp_path / "workspace")
    draft = studio.open_project(*original)
    plan = _plan(studio, draft)
    with format_edition(None):
        run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
    candidate = Eprj3IO.read(run["candidates"]["local"]["project"])
    _edit(candidate._eprj3_source, "SCH")
    with pytest.raises(ValueError, match="工程引用.*SCH"):
        verify_exchange(draft.design, candidate, draft.spec, plan["replacement"])


def test_canvas_display_origin_does_not_translate_pads_or_get_discarded(original, tmp_path):
    project = copytree(original[0], tmp_path / original[0].name)
    source = Eprj3IO.read(project)._eprj3_source
    mark = {"originX": 10, "originY": -2.5}
    next(source.main("PCB").active("CANVAS"))[1].update(mark)
    _write(project, source)
    studio = Studio(tmp_path / "workspace")
    draft = studio.open_project(project, original[1])
    plan = _plan(studio, draft)
    assert plan["replacement"]["delta_mm"] == [0, -0.35]
    with format_edition(None):
        run = studio.confirm(plan["id"], approval_digest=plan["approval_digest"])
    candidate = Eprj3IO.read(run["candidates"]["local"]["project"])
    canvas = next(candidate._eprj3_source.main("PCB").active("CANVAS"))[1]
    assert {k: canvas[k] for k in mark} == mark
    assert candidate.get_component("J1").pcb_pos.y == pytest.approx(26.65)
