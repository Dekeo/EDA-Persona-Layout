"""Regression for the three visibility settings created by desktop 4.1.128."""

import json

from eda_persona_layout.agents.topologies import breathing_light
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import (
    StreamRecord,
    _Editor,
    compact,
    parse_document_blocks,
    serialize_document_blocks,
)


def _pcb(project):
    (file,) = project.rglob("*.epcb2")
    return file, parse_document_blocks(file.read_text(encoding="utf8"))


def test_fresh_pcb_supplies_display_defaults_before_first_desktop_save(tmp_path):
    project = Eprj3IO.write(breathing_light("Fresh").to_design(), tmp_path)
    _, docs = _pcb(project)
    assert docs[-1].doc_type == "PCB"
    rows = list(docs[-1].active("PRIMITIVE"))
    assert len(rows) == 3
    for uid, record in rows:
        assert record["display"] is True
        assert "layerId" not in record
        assert json.loads(uid)[2] == 0
    assert {tuple(json.loads(uid)): row["color"] for uid, row in rows} == {
        ("PRIMITIVE", "DRC", 0): "#FFCC00",
        ("PRIMITIVE", "PROHIBITEDREGION", 0): "#9966FF",
        ("PRIMITIVE", "PARTITION", 0): "#C0C0C0",
    }


def test_copy_preserves_custom_visibility_tombstone_and_missing_keys(tmp_path):
    original = Eprj3IO.write(breathing_light("Old").to_design(), tmp_path)
    path, blocks = _pcb(original)
    pcb = blocks[-1]
    editor = _Editor(pcb)
    editor.remove(lambda kind, *_: kind == "PRIMITIVE")
    custom = compact(["PRIMITIVE", "DRC", 0])
    deleted = compact(["PRIMITIVE", "PARTITION", 0])
    editor.add("PRIMITIVE", {"display": False, "color": "#113355"}, custom)
    pcb.records.append(
        StreamRecord({"type": "PRIMITIVE", "ticket": editor.ticket + 1, "id": deleted}, None, True)
    )
    path.write_bytes(serialize_document_blocks(blocks).encode())
    incoming = path.read_bytes()
    loaded = Eprj3IO.read(original)
    copied = Eprj3IO.write(loaded, tmp_path / "edit")
    _, result = _pcb(copied)
    assert incoming == path.read_bytes()
    assert [r for r in result[-1].records if r.header["type"] == "PRIMITIVE"] == [
        r for r in pcb.records if r.header["type"] == "PRIMITIVE"
    ]
