"""Synthetic folder projects only. No network or installed editor required."""

from pathlib import Path
from threading import Thread

import httpx
import pytest

from eda_persona_layout.cli import demo_design
from eda_persona_layout.core.models import Point2D
from eda_persona_layout.core.units import sch_unit_to_mm
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge
from eda_persona_layout.eda.eprj3 import Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import (
    _document,
    _Editor,
    parse_document_blocks,
    serialize_document_blocks,
)
from eda_persona_layout.eda.native_builder import _position_wire_names
from eda_persona_layout.eda.sch_connectivity import resolve_part, trace_sheet
from eda_persona_layout.persona.learner import learn_from_edit
from eda_persona_layout.persona.profile import get_builtin_profile, load_personal
from eda_persona_layout.persona.schematic_restyler import (
    SchematicRestyler,
    restyle_project,
    verify_restyle_independent,
)
from eda_persona_layout.web.server import create_server

OFFLINE = LcedaCliBridge(dry_run=True)


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    design = demo_design()
    for c in design.components:
        if c.designator.startswith(("C", "R")):
            c.package = "0402"
    design = SchematicRestyler.apply(design, get_builtin_profile("compact_signal_flow")).design
    root = Eprj3IO.write(design, tmp_path / "input")
    next(root.rglob("*.epcb2")).write_bytes(b"unreadable PCB, no POLY or PAD_NET")
    return root


def sheet(root):
    path = next(root.rglob("*.esch2"))
    return path, parse_document_blocks(path.read_bytes().decode())


def save(path, blocks):
    path.write_bytes(serialize_document_blocks(blocks).encode())


def test_copy_and_cut(project, tmp_path):
    path, blocks = sheet(project)
    _, body, _attrs = next(p for p in _parts(blocks[-1]) if p[2].get("Designator") == "C1")
    body["partId"] = "mismatched"
    save(path, blocks)
    before = path.read_bytes()
    result = restyle_project(
        project, tmp_path / "out", get_builtin_profile("modular_netlabel"), bridge=OFFLINE
    )
    dest = Path(result["project_path"]).parent
    assert result["audit"]["passed"] and result["pcb_hash_unchanged"]
    assert result["audit"]["verification_source"] == "offline_sch_geometry"
    assert result["net_rename_map"] == {}
    assert path.read_bytes() == before
    copied, blocks = sheet(dest)
    page = blocks[-1]
    uid, _ = next(page.active("WIRE"))
    name = next(a["value"] for _, a in page.active("ATTR") if a["parentId"] == uid)
    _Editor(page).remove(
        lambda k, i, b: i == uid or b.get("lineGroup") == uid or b.get("parentId") == uid
    )
    save(copied, blocks)
    report = verify_restyle_independent(project, dest, OFFLINE)
    assert not report.passed and report.pcb_hash_unchanged
    assert report.broken_connections == [f"C1.1: {name} → NC"]


def test_ambiguous_and_multi_page(project, tmp_path):
    path, blocks = sheet(project)
    _, body, attrs = next(p for p in _parts(blocks[-1]) if p[2].get("Designator") == "C1")
    symbol = next(b for b in blocks if b.uuid == attrs["Symbol"])
    body["partId"] = "unknown"
    editor = _Editor(symbol)
    editor.add("PART", {"title": "B"}, "B")
    editor.add("PIN", {**next(symbol.active("PIN"))[1], "partId": "B"})
    save(path, blocks)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="C1.*ambiguous"):
        restyle_project(
            project, tmp_path / "out", get_builtin_profile("modular_netlabel"), bridge=OFFLINE
        )
    assert not (tmp_path / "out").exists()
    path.with_name("P2.esch2").write_bytes(before)
    with pytest.raises(ValueError, match="单页"):
        Eprj3IO.read_schematic(project)
    assert path.read_bytes() == before


def renamed(project, origin, target):
    path, blocks = sheet(project)
    for _, attr in blocks[-1].active("ATTR"):
        if attr["key"] == "NET" and attr["value"] == origin:
            attr["value"] = target
    save(path, blocks)


@pytest.fixture
def edited(project, tmp_path):
    renamed(project, "3V3", "5V")
    d = Eprj3IO.read_schematic(project)
    after = Eprj3IO.write(
        SchematicRestyler.apply(d, get_builtin_profile("modular_netlabel")).design,
        tmp_path / "edited",
    )
    renamed(after, "5V", "+5V")
    path, blocks = sheet(after)
    for b in blocks:
        if b.doc_type == "FOOTPRINT":
            for _, m in b.active("META"):
                if m["title"] == "0402":
                    m["title"] = "0603"
    save(path, blocks)
    return after


def test_conflicting_names(project, edited, tmp_path):
    rules = {r["key"]: r for r in learn_from_edit(project, edited)["candidates"]}
    assert rules["use_module_boxes"]["value"] is True
    assert rules["wiring_style"]["value"] == "net_label_modular"
    assert rules["power_rail_style"]["value"] == "plus_prefix"
    assert rules["preferred_passive_package"]["value"] == "0603"
    assert "单独确认" in rules["preferred_passive_package"]["evidence"]
    renamed(project, "VBUS", "+5V")
    result = restyle_project(
        project,
        tmp_path / "safe",
        get_builtin_profile("modular_netlabel"),
        bridge=OFFLINE,
        preserve_net_names=False,
    )
    assert result["warnings"] and "5V" not in result["net_rename_map"]
    nets = Eprj3IO.read_schematic(Path(result["project_path"])).nets
    assert {"5V", "+5V"} <= {n.net_name for n in nets}
    assert not any(
        r["key"] == "power_rail_style" for r in learn_from_edit(project, edited)["candidates"]
    )


def test_personal_api(project, edited, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "eda_persona_layout.persona.schematic_restyler.discover_lceda_executable", lambda: None
    )
    monkeypatch.setattr("eda_persona_layout.persona.audit.discover_lceda_executable", lambda: None)
    monkeypatch.setattr(
        "eda_persona_layout.agents.orchestrator.discover_lceda_executable",
        lambda: None,
        raising=False,
    )
    with create_server(port=0, output_root=tmp_path / "runs") as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{server.server_port}", timeout=90, trust_env=False
            ) as client:

                def post(path, **body):
                    r = client.post("/api/" + path, json=body)
                    r.raise_for_status()
                    return r.json()

                path = "/api/style/personal"
                assert "modular_netlabel" in client.get(path).json()["builtin_profiles"]
                extracted = post("style/extract", project_paths=[str(project)], save=True)
                pref = extracted["preferences"]["preferred_passive_package"]
                assert pref["sources"] == [project.name] and pref["support_count"] == 1
                edited_pref = (
                    client.put(
                        path,
                        json={
                            "preferences": {
                                "preferred_passive_package": {"enabled": False},
                                "component_pitch_x_mm": {"value": 26.5},
                            }
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                assert edited_pref["profile"]["preferred_passive_package"] == "0603"
                assert load_personal().effective().component_pitch_x_mm == 26.5
                candidates = post(
                    "style/learn-from-edit", generated_dir=str(project), edited_dir=str(edited)
                )["candidates"]
                for c in candidates:
                    c["action"] = {
                        "use_module_boxes": "save",
                        "preferred_passive_package": "once",
                    }.get(c["key"], "ignore")
                result = post("style/learn-apply", candidates=candidates)
                assert result["once"] == {"preferred_passive_package": "0603"}
                assert load_personal().preferences["preferred_passive_package"].value == "0402"
                assert load_personal().effective().use_module_boxes
                assert not post("style/learn-undo")["profile"]["use_module_boxes"]
                result = post(
                    "restyle",
                    source_path=str(project),
                    output_dir=str(tmp_path / "copy"),
                    use_personal_style=True,
                )
                assert result["audit"]["passed"] and Path(result["after_svg"]).exists()
                assert Path(result["project_dir"]).is_dir()
                assert client.get(result["before_svg_url"]).status_code == 200
                assert client.get(result["after_svg_url"]).status_code == 200
                auto_restyle = post("restyle", source_path=str(project), use_personal_style=True)
                assert (
                    auto_restyle["audit"]["passed"] and Path(auto_restyle["project_dir"]).is_dir()
                )
                run = post("wish", wish_text="555呼吸灯", use_personal_style=True)
                assert run["style_profile"]["component_pitch_x_mm"] == 26.5
                revised = post(
                    "runs/" + run["run_id"] + "/chat",
                    message="增加一颗指示灯",
                    use_personal_style=False,
                )
                assert revised["style_profile"]["profile_name"] == "modular_netlabel"
                assert post("style/reset")["profile"]["component_pitch_x_mm"] == 25.4
        finally:
            server.shutdown()
            thread.join()


def test_unit_suffix_resolution():
    symbol = _document("SYMBOL")
    edit = _Editor(symbol)
    for key in ("A", "B"):
        edit.add("PART", {"title": key}, "Gate." + key)
        edit.add("PIN", {"partId": "Gate." + key})
    assert resolve_part(symbol, "Gate.A", "U1") == "Gate.A"
    assert resolve_part(symbol, "1", "U1") == "Gate.A"
    assert resolve_part(symbol, "U2.B", "U1") == "Gate.B"
    with pytest.raises(ValueError, match="U1.*ambiguous"):
        resolve_part(symbol, "Gate.C", "U1")


def test_rotated_mirror_global_junction_and_t_contact():
    page = _document("SCH_PAGE")
    edit = _Editor(page)
    c = demo_design().components[0]
    c.sch_pos = Point2D(x=0, y=0)
    c.sch_rotation = 270
    # A mirrored local X offset at -10 turns to Y=-10 in the file.
    geom = {c.designator: {"1": (-sch_unit_to_mm(10), 0, 1, 0), "2": (0, 0, 0, 1)}}

    def wire(a, b):
        group = edit.add("WIRE", {})
        edit.add(
            "LINE", {"lineGroup": group, "startX": a[0], "startY": a[1], "endX": b[0], "endY": b[1]}
        )
        return group

    first = wire((-10, -10), (10, -10))
    wire((5, -15), (5, 5))
    wire((-5, -10), (-5, -20))
    wire((0, 0), (5, 0))
    edit.add("ATTR", {"key": "_NETLABEL_", "parentId": first, "value": "VDD"})

    def traced():
        return trace_sheet(page, [c], geom, [({"x": -5, "y": -20}, "VDD")], set())[0]

    assert len(traced()) == 2
    edit.add("JUNCTION", {"x": 5, "y": -10})
    nets = traced()
    assert len(nets) == 1 and nets[0].net_name == "VDD" and len(nets[0].nodes) == 2


def test_mirror_applies_after_rotation(project):
    path, blocks = sheet(project)
    page = blocks[-1]
    _, body, _ = next(p for p in _parts(page) if p[2].get("Designator") == "C1")
    body.update(isMirror=True, rotation=90, x=1100, y=650)
    edit = _Editor(page)
    # Local (-30, 0) becomes (0, -30) before reflection, not (0, +30).
    group = edit.add("WIRE", {})
    edit.add("LINE", {"lineGroup": group, "startX": 1100, "startY": 620, "endX": 1120, "endY": 620})
    edit.add("ATTR", {"key": "NET", "parentId": group, "value": "TEST_MIRROR"})
    save(path, blocks)
    d = Eprj3IO.read_schematic(project)
    assert next(n for n in d.nets if n.net_name == "TEST_MIRROR").nodes == [("C1", "1")]


def test_native_net_text_dedup():
    page = _document("SCH_PAGE")
    edit = _Editor(page)
    group = edit.add("WIRE", {})
    for start, stop in [(0, 10), (10, 50)]:
        edit.add(
            "LINE", {"lineGroup": group, "startX": start, "startY": 0, "endX": stop, "endY": 0}
        )
        edit.add("ATTR", {"key": "NET", "parentId": group, "value": "GND", "valueVisible": True})
    _position_wire_names(page)
    visible = [a for _, a in page.active("ATTR") if a.get("valueVisible")]
    assert len(visible) == 1 and visible[0]["x"] == 30 and visible[0]["align"] == "CENTER_BOTTOM"
    flag = edit.add("COMPONENT", {"x": 50, "y": 0})
    edit.add("ATTR", {"parentId": flag, "key": "Global Net Name", "value": "GND"})
    _position_wire_names(page)
    assert not any(a.get("valueVisible") for _, a in page.active("ATTR") if a["key"] == "NET")


def test_rejects_source_and_modified_pcb(project, tmp_path):
    preset = get_builtin_profile("modular_netlabel")
    with pytest.raises(ValueError, match="separate"):
        restyle_project(project, project.parent, preset, bridge=OFFLINE)
    project_copy = Path(
        restyle_project(project, tmp_path / "other", preset, bridge=OFFLINE)["project_path"]
    ).parent
    next(project_copy.rglob("*.epcb2")).write_bytes(b"changed")
    check = verify_restyle_independent(project, project_copy, OFFLINE)
    assert not check.passed and not check.pcb_hash_unchanged and not check.broken_connections


def test_international_easyeda_pro_discovery_and_terms(tmp_path, monkeypatch):
    from eda_persona_layout.agents.topologies import breathing_light
    from eda_persona_layout.eda.cli_bridge import (
        LcedaCliBridge,
        client_edition,
        discover_lceda_executable,
    )
    from eda_persona_layout.eda.lcsc_resolver import search_terms

    fake_intl = tmp_path / "easyeda-pro.exe"
    fake_intl.write_text("", encoding="utf-8")
    fake_cn = tmp_path / "lceda-pro.exe"
    fake_cn.write_text("", encoding="utf-8")
    monkeypatch.setenv("LCEDA_PRO_PATH", str(fake_cn))
    monkeypatch.setenv("EASYEDA_PRO_PATH", str(fake_intl))
    assert discover_lceda_executable("mainland") == str(fake_cn.resolve())
    assert discover_lceda_executable("international") == str(fake_intl.resolve())
    monkeypatch.delenv("LCEDA_PRO_PATH", raising=False)
    found = discover_lceda_executable("auto")
    assert found == str(fake_intl.resolve())
    assert client_edition(found) == "international"
    assert LcedaCliBridge(found, dry_run=True).edition == "international"
    assert client_edition("lceda-pro.exe") == "mainland"

    design = breathing_light("intl").to_design()
    led = design.get_component("D1")
    led.package = "LED-0805"
    led.name = "red indicator LED"
    terms = search_terms(led, edition="international")
    assert terms[0] == "0805 Red LED"
    r1 = design.get_component("R1")
    assert "基础" not in search_terms(r1, edition="international")[0]
