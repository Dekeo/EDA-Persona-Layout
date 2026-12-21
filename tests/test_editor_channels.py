"""A generated schematic ID can be interpreted as a sheet channel by desktop 4.1.128."""

from itertools import count

import pytest

from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda import eprj3_stream
from eda_persona_layout.eda.eprj3 import Eprj3IO, _parts


@pytest.mark.parametrize("template", ["single", "ring"])
def test_new_instances_have_unambiguous_sheet_ids(tmp_path, monkeypatch, template):
    # A random 16-hex ID may consist entirely of lower-case letters followed
    # by digits. Client 4.1.128 derives a non-default Channel ID from this.
    serial = count()
    monkeypatch.setattr(eprj3_stream, "_new_id", lambda: f"f{next(serial):015}")
    design = Studio(tmp_path / "jobs").open_template(template).design
    source = Eprj3IO.write(design, tmp_path / "files")
    actual = Eprj3IO.read(source)._eprj3_source
    ids = {
        a["Designator"]: (uid, a["Unique ID"])
        for uid, _, a in _parts(actual.main("SCH_PAGE"))
        if a.get("Designator")
    }
    assert len(ids) == len(design.components) == len({t[0] for t in ids.values()})
    for _, _, attrs in _parts(actual.main("PCB")):
        if not attrs.get("Designator"):
            continue
        uid, unique = ids[attrs["Designator"]]
        assert unique == attrs["Unique ID"]
        assert uid == "I" + unique.removeprefix("gge")
        assert attrs["Channel ID"] == "$1" + uid


def test_edited_import_keeps_native_instance_and_attribute_ids(tmp_path):
    design = Studio(tmp_path / "jobs").open_template("single").design
    source = Eprj3IO.write(design, tmp_path / "in")
    (file,) = source.rglob("*.esch2")
    project = Eprj3IO.read(source)._eprj3_source
    (original,) = (
        uid for uid, _, attrs in _parts(project.main("SCH_PAGE")) if attrs.get("Designator") == "H3"
    )
    token = "f096117809754141"
    file.write_bytes(file.read_bytes().replace(f'"{original}"'.encode(), f'"{token}"'.encode()))
    before = file.read_bytes()
    loaded = Eprj3IO.read(source)
    loaded.get_component("S1").pcb_pos.x += 1
    copy = Eprj3IO.write(loaded, tmp_path / "out")
    (new,) = copy.rglob("*.esch2")
    assert file.read_bytes() == new.read_bytes() == before
    assert any(
        uid == token and attrs.get("Designator") == "H3"
        for uid, _, attrs in _parts(Eprj3IO.read(copy)._eprj3_source.main("SCH_PAGE"))
    )
