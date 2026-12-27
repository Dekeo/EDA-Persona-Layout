import json
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from typer.testing import CliRunner

from eda_persona_layout.cli import app, demo_design
from eda_persona_layout.core.models import BBox, CircuitDesign, NetLabel, Point2D
from eda_persona_layout.core.units import (
    api_angle_to_file_angle,
    mm_to_pcb_mil,
    mm_to_sch_unit,
    normalize_angle_deg,
    pcb_mil_to_mm,
    sch_unit_to_mm,
)
from eda_persona_layout.eda.cli_bridge import CliExecResult, LcedaCliBridge
from eda_persona_layout.eda.eprj3 import Eprj3IO, _encode, _fresh
from eda_persona_layout.eda.eprj3_stream import (
    Eprj3FormatError,
    parse_document_blocks,
    parse_stream_line,
    serialize_document_blocks,
    serialize_stream_record,
)
from eda_persona_layout.eda.svg_preview import render_pcb_svg, render_schematic_svg


@pytest.fixture
def design() -> CircuitDesign:
    return demo_design()


@pytest.fixture
def project(tmp_path: Path, design: CircuitDesign) -> Path:
    return Eprj3IO.write(design, tmp_path)


@pytest.mark.parametrize("mm", [-10.3, 0, 0.0254, 25.4, 100])
def test_units(mm: float) -> None:
    assert sch_unit_to_mm(mm_to_sch_unit(mm)) == pytest.approx(mm)
    assert pcb_mil_to_mm(mm_to_pcb_mil(mm)) == pytest.approx(mm)
    assert mm_to_pcb_mil(mm) == pytest.approx(10 * mm_to_sch_unit(mm))
    assert mm_to_sch_unit(25.4) == pytest.approx(100)
    assert mm_to_pcb_mil(100) == pytest.approx(3937.007874)


@pytest.mark.parametrize(("angle", "swap"), [(0, False), (90, True), (180, False), (270, True)])
def test_geometry(design: CircuitDesign, angle: int, swap: bool) -> None:
    c = design.components[0]
    c.pcb_rotation = angle - 360
    box = c.pcb_bbox()
    assert c.pcb_rotation == angle
    assert box.width == (c.height_mm if swap else c.width_mm)
    assert box.height == (c.width_mm if swap else c.height_mm)
    assert box.area == c.width_mm * c.height_mm
    assert box.center == c.pcb_pos
    assert normalize_angle_deg(451) == 90
    assert api_angle_to_file_angle(30) == 330
    adjacent = BBox(min_x=box.max_x, max_x=box.max_x + 1, min_y=box.min_y, max_y=box.max_y)
    assert not box.intersects(adjacent)
    assert box.intersects(adjacent, 0.01)
    assert box.contains_box(box)
    assert not box.contains_box(box, 0.1)


def head(kind: str) -> str:
    return '{"type":"DOCHEAD","ticket":1}||' + json.dumps({"docType": kind, "uuid": kind}) + "|"


def test_stream_exact_preservation() -> None:
    prefix = "\ufeff" + head("SYMBOL") + "\r\n\r\n" + head("FOOTPRINT") + "\r\n"
    text = prefix + head("PCB") + '\n{"type":"ATTR","id":"x||y"}||{"value":"||a|b\u2028"}'
    blocks = parse_document_blocks(text)
    assert [b.doc_type for b in blocks] == ["SYMBOL", "FOOTPRINT", "PCB"]
    assert serialize_document_blocks(blocks) == text
    rec = blocks[-1].records[-1]
    assert rec.header["id"] == "x||y" and rec.body == {"value": "||a|b\u2028"}
    rec.body["value"] = "edited"
    assert serialize_document_blocks(blocks).startswith(prefix)
    assert serialize_stream_record(rec).endswith('{"value":"edited"}|')
    assert parse_stream_line("  ") is None


@pytest.mark.parametrize("suffix", ["|||", "||"])
def test_tombstones(suffix: str) -> None:
    line = '{"type":"COMPONENT","id":"gone"}'
    rec = parse_stream_line(line + suffix)
    assert rec and rec.is_tombstone and rec.body is None
    assert serialize_stream_record(rec) == line + "|||"
    assert not list(
        parse_document_blocks(head("PCB") + "\n" + line + suffix)[0].active("COMPONENT")
    )


@pytest.mark.parametrize(
    "bad",
    [
        '{"type":"X"}||{]',
        '{"type":"X"}|{}|',
        "{}||{}|",
        '{"type":"X"}||null|',
        "[]||{}|",
        '{"type":"DOCHEAD"}||{}|',
    ],
)
def test_corrupt_line_number(bad: str) -> None:
    with pytest.raises(Eprj3FormatError, match="line 3"):
        parse_document_blocks(head("FONT") + "\n\n" + bad)
    with pytest.raises(Eprj3FormatError, match="DOCHEAD"):
        parse_document_blocks('{"type":"CANVAS"}||{}|')


def test_round_trip(design: CircuitDesign, tmp_path: Path) -> None:
    design.components[1].sch_rotation = 270
    design.components[2].pcb_rotation = 90
    design.components[2].layer = "bottom"
    design.net_labels.append(NetLabel(net_name="GND", pos=Point2D(x=20, y=10), is_global=True))
    design.metadata = {"notes": ["a||b", "电源"]}
    design.board.origin = Point2D(x=-0.5, y=-1.25)
    project = Eprj3IO.write(design, tmp_path)
    assert Eprj3IO.read(project) == design
    report = Eprj3IO.validate(project)
    assert report.is_valid, report.errors
    assert report.stats == {"componentCount": 6, "netCount": 4, "overlapCount": 0}
    sch = parse_document_blocks(next(project.rglob("*.esch2")).read_text(encoding="utf-8"))[-1]
    pcb = parse_document_blocks(next(project.rglob("*.epcb2")).read_text(encoding="utf-8"))[-1]
    assert next(sch.active("COMPONENT"))[1]["x"] == mm_to_sch_unit(design.components[0].sch_pos.x)
    assert next(pcb.active("COMPONENT"))[1]["x"] == mm_to_pcb_mil(design.components[0].pcb_pos.x)
    assert list(sch.active("COMPONENT"))[1][1]["rotation"] == 90
    assert list(pcb.active("COMPONENT"))[2][1]["angle"] == 90
    assert any(a["key"] == "Global Net Name" for _, a in sch.active("ATTR"))
    assert len(list(sch.active("LINE"))) == len(design.wires)
    assert len(list(pcb.active("PAD_NET"))) == sum(len(n.nodes) for n in design.nets)


def test_native_export_attributes_and_library_blocks(project: Path, tmp_path: Path) -> None:
    index = project / f"{project.name}.eprj3"
    data = json.loads(index.read_text("utf-8"))
    del data["metadata"]
    index.write_text(json.dumps(data), "utf-8")
    path = next(project.rglob("*.epcb2"))
    blocks = parse_document_blocks(path.read_text(encoding="utf-8"))
    rec = next(r for r in blocks[-1].records if r.header["type"] == "COMPONENT")
    uid = rec.header["id"]
    rec.body["attrs"] = {"vendorField": 42}
    suffix = (
        '{"type":"ATTR","ticket":512}||'
        + json.dumps({"parentId": uid, "key": "Designator", "value": "J1"})
        + '|\n{"type":"COMPONENT"}|||'
    )
    prefix = (
        head("SYMBOL")
        + "\r\n"
        + head("FOOTPRINT")
        + "\r\n"
        + '{"type":"PAD","id":"1"}||{"custom":" || "}\r\n'
        + head("DEVICE")
        + "\n"
    )
    path.write_bytes((prefix + serialize_document_blocks(blocks) + suffix).encode())
    loaded = Eprj3IO.read(project)
    assert len(loaded.components) == 6 and loaded.components[0].width_mm == 1
    assert loaded.nets[0].nodes[0] == ("J1", "A4")
    loaded.components[0].pcb_pos.x = 9
    copy = Eprj3IO.write(loaded, tmp_path / "copy")
    assert Eprj3IO.read(copy).components[0].pcb_pos.x == 9
    content = next(copy.rglob("*.epcb2")).read_bytes()
    assert content.startswith(prefix.encode())
    assert b'"vendorField":42' in content
    assert next(project.rglob("*.epcb2")).read_bytes() != content


@pytest.mark.parametrize("suffix", [".esch2", ".epcb2", ".ecfg"])
def test_stream_validation(project: Path, suffix: str) -> None:
    file = next(project.rglob("*" + suffix))
    with file.open("a", encoding="utf-8") as stream:
        stream.write('\n{"type":"ATTR"}||broken|')
    report = Eprj3IO.validate(project)
    assert not report.is_valid and file.name in report.errors[0] and "line " in report.errors[0]


@pytest.mark.parametrize("problem", ["missing", "json", "format", "profile", "uuid", "traversal"])
def test_index_validation(project: Path, problem: str) -> None:
    index = project / f"{project.name}.eprj3"
    data = json.loads(index.read_text("utf-8"))
    if problem == "missing":
        next(project.rglob("*.ecfg")).unlink()
    elif problem == "json":
        index.write_text("[]", "utf-8")
    else:
        if problem == "format":
            data["format"] = "zip"
        elif problem == "profile":
            del data["profile"]
        elif problem == "uuid":
            data["profile"]["pcbs"] = {"wrong": {"title": "PCB1"}}
        else:
            next(iter(data["profile"]["schematics"].values()))["name"] = "../oops"
        index.write_text(json.dumps(data), "utf-8")
    assert not Eprj3IO.validate(project).is_valid


@pytest.mark.parametrize(
    ("problem", "expected"),
    [
        ("overlap", "overlap"),
        ("short", "short"),
        ("pin_short", "short"),
        ("edge", "board edge"),
        ("unknown", "unknown designator"),
        ("duplicate", "duplicate designator"),
        ("empty", "Empty board"),
        ("size", "dimensions"),
        ("pin", "unknown pin"),
    ],
)
def test_detects_invalid_design(
    design: CircuitDesign, tmp_path: Path, problem: str, expected: str
) -> None:
    r = design.get_component("R1")
    assert r is not None
    if problem == "overlap":
        r.pcb_pos = design.components[0].pcb_pos
    elif problem == "short":
        design.nets[2].nodes.extend([("R1", "1"), ("R1", "2")])
    elif problem == "pin_short":
        r.pins[1].net = r.pins[0].net
    elif problem == "edge":
        r.pcb_pos.x = -1
    elif problem == "unknown":
        design.nets[0].nodes.append(("GHOST", "1"))
    elif problem == "duplicate":
        r.designator = "D1"
    elif problem == "empty":
        design.components.clear()
    elif problem == "pin":
        design.nets[0].nodes.append(("J1", "unknown"))
    else:
        design.board.height_mm = -1
    if problem in {"overlap", "edge"}:
        project = Eprj3IO.write(design, tmp_path)
    else:
        with pytest.raises(ValueError, match=expected):
            Eprj3IO.write(design, tmp_path)
        assert not list(tmp_path.iterdir())
        # Still exercise the independent reader on deliberately corrupt
        # streams. There is no unchecked mode on the production writer.
        project = tmp_path / design.project_name
        for relative, data in _encode(design, _fresh(design)).items():
            path = project / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    report = Eprj3IO.validate(project)
    assert not report.is_valid and expected in " ".join(report.errors)


def test_cross_layer_and_board_clearance(design: CircuitDesign) -> None:
    design.components[1].pcb_pos = design.components[0].pcb_pos
    assert design.find_pcb_overlaps() == [("J1", "U1")]
    design.components[1].layer = "bottom"
    assert not design.find_pcb_overlaps()


def test_bridge(design: CircuitDesign, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("dry run invoked a process")

    monkeypatch.setattr(subprocess, "run", unexpected)
    bridge = LcedaCliBridge(session_id="test")
    assert bridge.build_doctor_cmd() == ["lceda-pro", "doctor"]
    assert bridge.build_session_list_cmd() == ["lceda-pro", "session", "list"]
    path = Path("with space/demo.eprj3")
    assert bridge.build_format_validate_cmd(path) == ["lceda-pro", "format", "validate", str(path)]
    js = bridge.generate_pcb_place_js(design)
    cmds = bridge.build_invoke_cmd(js, {"name": "a b"}, "test-ext")
    assert cmds == [
        "lceda-pro",
        "invoke",
        "--session",
        "test",
        "--ext-uuid",
        "test-ext",
        "--args",
        '{"name": "a b"}',
        "--code",
        js,
    ]
    assert LcedaCliBridge().build_invoke_cmd("return 1") == [
        "lceda-pro",
        "invoke",
        "--ext-uuid",
        "eda",
        "--code",
        "return 1",
    ]
    assert all(
        name in js
        for name in (
            "beginCommandGroup",
            "commitCommandGroup",
            "rollbackCommandGroup",
            "pcb_PrimitiveComponent.modify",
        )
    )
    design.components[0].pcb_rotation = 90
    placement = json.loads(bridge.generate_pcb_place_js(design).splitlines()[0][19:-1])[0]
    assert placement["rotation"] == 270 and placement["x"] == mm_to_pcb_mil(5)
    assert "pcb_Drc.check(true, false, true)" in bridge.generate_health_probe_js()
    assert "componentCount > 0 && netCount > 0" in bridge.generate_health_probe_js()
    assert "eda.sch_Netlist.getNetlist('JLCEDA')" in bridge.generate_netlist_export_js()
    result = bridge.run_command(cmds)
    assert result.ok and result.dry_run and result.parsed_json["ok"]
    assert bridge.command_log == [cmds]


def test_live_command_with_stand_in() -> None:
    bridge = LcedaCliBridge(dry_run=False)
    result = bridge.run_command([sys.executable, "-c", """print('log');print('{"ok":false}')"""])
    assert not result.ok and result.parsed_json == {"ok": False}
    result = bridge.run_command([sys.executable, "-c", "print('plain text')"])
    assert result.ok and result.parsed_json is None
    assert not bridge.run_command(["missing-eda-cli-for-test"]).ok
    assert (
        bridge.run_command(
            [sys.executable, "-c", "import time;time.sleep(3)"], timeout=1
        ).returncode
        == 124
    )


def test_svg(design: CircuitDesign, tmp_path: Path) -> None:
    design.project_name = "Power & <signal>"
    design.components[0].pcb_pos = design.components[1].pcb_pos
    design.components[0].sch_pos = Point2D(x=sch_unit_to_mm(500), y=sch_unit_to_mm(125))
    design.components[1].sch_pos = Point2D(x=sch_unit_to_mm(500), y=sch_unit_to_mm(700))
    pcb = ET.parse(render_pcb_svg(design, tmp_path / "pcb.svg")).getroot()
    sch = ET.parse(render_schematic_svg(design, tmp_path / "sch.svg")).getroot()
    assert pcb.tag == sch.tag == "{http://www.w3.org/2000/svg}svg"
    for key in ("board-outline", "edge-clearance", "ratlines"):
        assert pcb.find(f".//*[@id='{key}']") is not None
    assert len(pcb.findall(".//*[@class='pin-one']")) == 6
    assert len(pcb.findall(".//*[@class='overlap-warning']")) == 2
    assert "Est. ratline length" in "".join(pcb.itertext())
    forbidden = sch.find(".//*[@id='title-block-forbidden']")
    page = sch.find(".//*[@id='a4-sheet']")
    assert float(forbidden.get("x")) > float(page.get("x"))
    assert float(forbidden.get("y")) > float(page.get("y")) + float(page.get("height")) / 2
    assert sch.find(".//*[@id='title-block-warnings']").text.endswith("1")
    assert sch.find(".//*[@data-net='VBUS']") is not None
    assert len(sch.findall(".//*[@data-module]")) == 6


def test_cli(tmp_path: Path) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["demo-eprj3", "--out", str(tmp_path)]).exit_code == 0
    project = tmp_path / "TypeC-Status"
    assert (project / "pcb_preview.svg").is_file() and (project / "sch_preview.svg").is_file()
    report = runner.invoke(app, ["validate", str(project)])
    assert report.exit_code == 0 and "DFM" in report.output and "PASS" in report.output
    out = tmp_path / "preview"
    assert runner.invoke(app, ["preview", str(project), "--out", str(out)]).exit_code == 0
    assert {p.name for p in out.iterdir()} == {"pcb_preview.svg", "sch_preview.svg"}
    probe = runner.invoke(app, ["doctor"])
    assert probe.exit_code == 0 and "Dry run" in probe.output
    next(project.rglob("*.esch2")).unlink()
    report = runner.invoke(app, ["validate", str(project)])
    assert report.exit_code != 0 and "FAIL" in report.output and "SKIPPED" in report.output


def test_full_project_tools_accept_index_and_reject_wrong_file(project, tmp_path):
    index = project / f"{project.name}.eprj3"
    assert Eprj3IO.read(index) == Eprj3IO.read(project)
    runner = CliRunner()
    assert runner.invoke(app, ["validate", str(index)]).exit_code == 0
    out = tmp_path / "preview"
    assert runner.invoke(app, ["preview", str(index), "--out", str(out)]).exit_code == 0
    assert (out / "sch_preview.svg").is_file() and (out / "pcb_preview.svg").is_file()
    unrelated = project / "other.eprj3"
    unrelated.write_text("{}", "utf8")
    assert not Eprj3IO.validate(unrelated).is_valid
    assert runner.invoke(app, ["audit", str(unrelated)]).exit_code == 3


@pytest.mark.parametrize("open_editor", ["mainland", "international"])
def test_writer_protects_project_open_in_editor(project, design, monkeypatch, open_editor):
    index = project / f"{project.name}.eprj3"
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    monkeypatch.setattr(
        "eda_persona_layout.eda.cli_bridge.discover_lceda_executable",
        lambda edition="auto": "mainland" if edition == "auto" else edition,
    )

    def sessions(self, cmd):
        assert cmd[1:] == ["session", "list"]
        active = [{"path": str(index)}] if self.executable == open_editor else []
        return CliExecResult(True, cmd, 0, "", "", False, {"ok": True, "value": active})

    monkeypatch.setattr(LcedaCliBridge, "run_command", sessions)
    design.components[1].sch_pos.y += 3.5
    with pytest.raises(ValueError, match="open"):
        Eprj3IO.write(design, project.parent)
    assert all(p.read_bytes() == data for p, data in before.items())


def test_edited_native_coordinates_override_precision_metadata(
    design: CircuitDesign, tmp_path: Path
) -> None:
    # This binary float changes on a naive mm -> mil -> mm conversion.
    design.components[0].pcb_pos.x = 60.071000000000005
    design.wires[0].end.x = 1.2345678901234567
    project = Eprj3IO.write(design, tmp_path)
    assert Eprj3IO.read(project) == design
    file = next(project.rglob("*.epcb2"))
    blocks = parse_document_blocks(file.read_text(encoding="utf-8"))
    next(blocks[-1].active("COMPONENT"))[1]["x"] = 1000
    file.write_text(serialize_document_blocks(blocks), encoding="utf-8")
    assert Eprj3IO.read(project).components[0].pcb_pos.x == 25.4


def test_deleted_pad_assignment_invalidates_netlist(project: Path) -> None:
    file = next(project.rglob("*.epcb2"))
    blocks = parse_document_blocks(file.read_text(encoding="utf-8"))
    rec = next(r for r in blocks[-1].records if r.header["type"] == "PAD_NET")
    rec.body, rec.is_tombstone = None, True
    file.write_text(serialize_document_blocks(blocks), encoding="utf-8")
    report = Eprj3IO.validate(project)
    assert not report.is_valid and any("Netlist missing" in e for e in report.errors)


def test_failed_rewrite_restores_original_project(
    project: Path, design: CircuitDesign, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    monkeypatch.setattr(
        "eda_persona_layout.eda.cli_bridge.discover_lceda_executable", lambda *args: None
    )
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    replace = os.replace

    def fail_at_pcb(source: Path, dest: Path) -> None:
        if "new" in source.parts and dest.suffix == ".epcb2":
            raise OSError("blocked by editor")
        replace(source, dest)

    monkeypatch.setattr(os, "replace", fail_at_pcb)
    design.components[1].sch_pos.y += 3.5
    with pytest.raises(OSError, match="blocked by editor"):
        Eprj3IO.write(design, project.parent)
    assert all(p.read_bytes() == content for p, content in before.items())
