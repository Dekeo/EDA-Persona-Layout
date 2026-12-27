"""Independently corrupt format-valid fields that change the teaching evidence."""

import json
from shutil import copytree

import pytest

from eda_persona_layout.agents.topologies import rc_low_pass
from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.physical_evidence import inspect_physical
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.teaching_fixture import teaching_board
from eda_persona_layout.boardfit.verification import verify_kit_readback
from eda_persona_layout.eda.anchored_port import read_anchor_pads
from eda_persona_layout.eda.eprj3 import Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import (
    _Editor,
    compact,
    parse_document_blocks,
    serialize_document_blocks,
)
from eda_persona_layout.eda.port_exchange import instance, read_identity
from eda_persona_layout.eda.saved_pads import Footprints


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return Eprj3IO.write(teaching_board(), tmp_path_factory.mktemp("fresh"), create_only=True)


@pytest.fixture
def copy(original, tmp_path):
    return copytree(original, tmp_path / original.name)


def _require_conflict(path, where):
    before = project_hash(path)
    board = Eprj3IO.read(path)
    report = inspect_physical(board)
    assert report["status"] == "conflict" and not report["physical_verified"]
    assert where in str(report["errors"])
    with pytest.raises(ValueError):
        verify_kit_readback(board)
    assert project_hash(path) == before


@pytest.mark.parametrize(
    "field, value",
    [
        ("layerIdReplacements", {"1": 2}),
        ("partitionId", "other-zone"),
        ("angle", None),
    ],
)
def test_reject_an_unmodelled_instance_transform(copy, field, value):
    path = next(copy.rglob("*.epcb2"))
    blocks = parse_document_blocks(path.read_text(encoding="utf8"))
    body = next(b for _, b, a in _parts(blocks[-1]) if a["Designator"] == "X2")
    if value is None:
        body.pop(field)
    else:
        body[field] = value
    path.write_bytes(serialize_document_blocks(blocks).encode())
    _require_conflict(copy, "X2")


@pytest.mark.parametrize(
    "field, value",
    [
        ("unusedInnerLayers", [1]),
        ("refs", ["other-pad"]),
        ("partitionId", "other-zone"),
        ("hole", "remove"),
        ("netName", "remove"),
        ("padOffsetX", "remove"),
        ("relativeAngle", False),
        ("specialPad", "remove"),
        ("topSolderExpansion", -40),
        ("bottomSolderExpansion", "remove"),
        ("topPasteExpansion", 10),
        ("bottomPasteExpansion", -40),
        ("spokeAngle", 45),
        ("spokeWidth", 30),
        ("spokeSpace", 2),
        ("connectMode", 1),
        ("padLen", -1),
        ("padLen", False),
        ("propagationDelay", 5),
    ],
)
def test_same_damaged_pad_in_both_libraries_is_not_a_verified_definition(copy, field, value):
    for pattern in ("*.epcb2", "*.esch2"):
        path = next(copy.rglob(pattern))
        blocks = parse_document_blocks(path.read_text(encoding="utf8"))
        pad = next(
            p
            for b in blocks
            if b.doc_type == "FOOTPRINT"
            for _, p in b.active("PAD")
            if p["num"] == "3"
        )
        if value == "remove":
            pad.pop(field)
        else:
            pad[field] = value
        path.write_bytes(serialize_document_blocks(blocks).encode())
    _require_conflict(copy, "X1.3")


@pytest.mark.parametrize("ref", ["X1", "H1"])
def test_the_saved_body_outline_must_match_the_dimensions(copy, ref):
    for pattern in ("*.epcb2", "*.esch2"):
        path = next(copy.rglob(pattern))
        blocks = parse_document_blocks(path.read_text(encoding="utf8"))
        uid = next(a["Footprint"] for _, _, a in _parts(blocks[-1]) if a["Designator"] == ref)
        lib = next(b for b in blocks if b.uuid == uid)
        outline = next(o for _, o in lib.active("POLY") if o["layerId"] == 48)
        outline["path"][0] += 5
        path.write_bytes(serialize_document_blocks(blocks).encode())
    _require_conflict(copy, ref)


@pytest.mark.parametrize("field,value", [("padLen", 4), ("propagationDelay", 3)])
@pytest.mark.parametrize("number", ["3", "EP", "5", "6"])
def test_teaching_binding_does_not_invent_lead_length_or_delay(copy, number, field, value):
    path = next(copy.rglob("*.epcb2"))
    docs = parse_document_blocks(path.read_text(encoding="utf8"))
    pcb = docs[-1]
    component = next(uid for uid, _, a in _parts(pcb) if a["Designator"] == "X1")
    binding = next(
        b for uid, b in pcb.active("PAD_NET") if json.loads(uid)[1:3] == [component, number]
    )
    binding[field] = value
    path.write_bytes(serialize_document_blocks(docs).encode())
    _require_conflict(copy, "X1." + number)


@pytest.fixture(scope="module")
def connector(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("anchored"))[0]


@pytest.mark.parametrize(
    "field,value",
    [("padLen", 4), ("padLen", False), ("propagationDelay", 3), ("partitionId", "partition")],
)
def test_connector_and_tab_bindings_must_belong_to_the_authored_fixture(connector, field, value):
    board = Eprj3IO.read(connector)
    identity = read_identity(board, "J1")
    assert len(read_anchor_pads(board, "J1", identity)) == 10
    pcb = board._eprj3_source.main("PCB")
    component = instance(pcb, "J1")[0]
    binding = next(
        b for uid, b in pcb.active("PAD_NET") if json.loads(uid)[1:3] == [component, "7"]
    )
    binding[field] = value
    with pytest.raises(ValueError, match="J1"):
        read_anchor_pads(board, "J1", identity)


@pytest.mark.parametrize("fault", ["wrong-key", "extra", "missing-empty", "pad-partition"])
def test_net_declarations_are_resolved_before_binding_contacts(copy, fault):
    path = next(copy.rglob("*.epcb2"))
    blocks = parse_document_blocks(path.read_text(encoding="utf8"))
    pcb = blocks[-1]
    if fault == "wrong-key":
        row = next(r for r in pcb.records if r.header.get("id") == compact(["NET", "RETURN"]))
        row.header["id"] = compact(["OTHER", "RETURN"])
    elif fault == "extra":
        _Editor(pcb).add("NET", {}, compact(["NET", "EXTRA"]))
    elif fault == "missing-empty":
        _Editor(pcb).remove(lambda kind, uid, _: kind == "NET" and json.loads(uid)[1] == "")
    else:
        next(pcb.active("PAD_NET"))[1]["partitionId"] = "other-zone"
    path.write_bytes(serialize_document_blocks(blocks).encode())
    _require_conflict(copy, "NET")


def test_index_cannot_reduce_the_minimum_spacing_of_the_teaching_case(copy):
    path = next(copy.glob("*.eprj3"))
    index = json.loads(path.read_bytes())
    index["metadata"]["edaPersonaLayout"]["dfm"]["min_trace_spacing_mm"] = 0
    path.write_bytes(compact(index).encode())
    _require_conflict(copy, "min_trace_spacing_mm")


def test_a_missing_mount_is_detected_even_when_both_drawings_match(tmp_path):
    board = teaching_board()
    board.components = [p for p in board.components if p.role != "mounting_hole"]
    path = Eprj3IO.write(board, tmp_path, create_only=True)
    _require_conflict(path, "安装孔")


def test_a_round_header_is_checked_against_the_declared_bore_not_just_its_rectangle(tmp_path):
    path = Eprj3IO.write(rc_low_pass("header").to_design(), tmp_path)
    board = Eprj3IO.read(path)
    kit = Footprints.read(board, require_bindings=True)
    contacts = [p for p in kit.pads if p.ref == "J1"]
    assert len(contacts) == 2 and all(p.shape == "ELLIPSE" and p.drill_diameter for p in contacts)
    kit.check_generated_kit(board)
    for pattern in ("*.epcb2", "*.esch2"):
        file = next(path.rglob(pattern))
        blocks = parse_document_blocks(file.read_text(encoding="utf8"))
        hole = next(
            p["hole"]
            for b in blocks
            if b.doc_type == "FOOTPRINT"
            for _, p in b.active("PAD")
            if p.get("hole")
        )
        hole["width"] -= 1
        hole["height"] -= 1
        file.write_bytes(serialize_document_blocks(blocks).encode())
    changed = Eprj3IO.read(path)
    with pytest.raises(ValueError, match="J1"):
        Footprints.read(changed, require_bindings=True).check_generated_kit(changed)
