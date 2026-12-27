"""Physical land evidence must outlive export and remain separate from a logical graph."""

import json
from math import cos, radians, sin
from shutil import copytree

import pytest

from eda_persona_layout.agents.orchestrator import route_offline_design
from eda_persona_layout.boardfit.panel import template
from eda_persona_layout.boardfit.store import project_hash
from eda_persona_layout.boardfit.verification import verify_kit_readback
from eda_persona_layout.eda.eprj3 import Eprj3IO, _parts
from eda_persona_layout.eda.eprj3_stream import (
    _Editor,
    compact,
    parse_document_blocks,
    serialize_document_blocks,
)
from eda_persona_layout.eda.library_synth import offline_routing_pads
from eda_persona_layout.eda.saved_pads import Footprints
from eda_persona_layout.placement.autorouter import Pad, verify_copper_paths


def test_parallel_copper_contact_is_required_even_when_the_main_pin_works():
    board = template("single")
    pads = [
        Pad(ref, number, "CC1", (x, 12.0), 1, 1, (1,))
        for ref, number, x in [("J1", "A5", 5), ("R1", "1", 10), ("R1", "1B", 15)]
    ]
    route = {
        "tracks": [{"net": "CC1", "layer": 1, "start": [5, 12], "end": [10, 12], "width": 0.2}],
        "vias": [],
    }
    verify_copper_paths(board, pads[:2], route, only={"CC1"})
    with pytest.raises(ValueError, match=r"R1\.1B"):
        verify_copper_paths(board, pads, route, only={"CC1"})
    route["tracks"][0]["end"] = [15, 12]
    verify_copper_paths(board, pads, route, only={"CC1"})


def test_same_number_is_not_an_authorization_for_two_physical_pads():
    board = template("single")
    pads = [
        Pad(ref, number, "CC1", (x, 12.0), 1, 1, (1,))
        for ref, number, x in [("J1", "A5", 5), ("R1", "1", 15), ("R1", "1", 10)]
    ]
    route = {
        "tracks": [{"net": "CC1", "layer": 1, "start": [5, 12], "end": [10, 12], "width": 0.2}],
        "vias": [],
    }
    with pytest.raises(ValueError, match=r"R1\.1"):
        verify_copper_paths(board, pads, route, only={"CC1"})


@pytest.mark.parametrize("second", ["CC2", None])
def test_reused_contact_id_cannot_hide_in_a_different_or_empty_net(second):
    board = template("single")
    pads = [
        Pad("J1", "A5", "CC1", (5, 12), 1, 1, (1,)),
        Pad("R1", "1", "CC1", (10, 12), 1, 1, (1,)),
        Pad("R1", "1", second, (18, 12), 1, 1, (1,)),
    ]
    route = {
        "tracks": [{"net": "CC1", "layer": 1, "start": [5, 12], "end": [10, 12], "width": 0.2}],
        "vias": [],
    }
    with pytest.raises(ValueError, match=r"R1\.1"):
        verify_copper_paths(board, pads, route, only={"CC1"})


@pytest.fixture(scope="module")
def legacy(tmp_path_factory):
    board = template("single")
    assert not route_offline_design(board).unrouted_pairs
    return Eprj3IO.write(board, tmp_path_factory.mktemp("legacy"))


def test_missing_physical_records_are_never_recoded_as_verified_nc(legacy):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    before = project_hash(legacy)
    pcb = Eprj3IO.read(legacy)
    result = inspect_physical(pcb)
    assert project_hash(legacy) == before
    assert result["status"] == "pending" and not result["physical_verified"]
    assert not result["errors"]
    assert result["counts"]["logical"] == 56
    assert result["counts"]["pads"] == 56
    assert result["counts"]["mechanical"] == 4
    assert result["counts"]["unconnected"] == 0
    assert result["counts"]["pending"] >= 3
    for ref, missing in (("U1", "6"), ("U2", "3")):
        part = result["parts"][ref]
        assert part["status"] == "pending" and part["version"] is None
        assert f"{ref}.{missing}" in str(part["pending"])
        assert missing not in {pad["number"] for pad in part["pads"]}
        assert missing not in {pin["number"] for pin in part["logical"]}
        assert all(p["source"] for p in [*part["logical"], *part["pads"]])
        assert part["next_step"] and part["source"]
    chip = result["parts"]["U1"]
    ep = next(p for p in chip["pads"] if p["number"] == "9")
    assert ep["kind"] == "ep" and ep["net"] == "GND" and ep["pin"] == "9"
    assert "U1.9" in str(chip["pending"]) and "EP" in str(chip["pending"])
    assert ep["local_mm"] != [0, 0]
    assert result["checks"]["copper"] == "passed"
    assert result["checks"]["real_package"] == "not_run"


def test_absent_pcb_is_not_a_zero_pad_board_or_a_success():
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    report = inspect_physical(template("single"))
    assert report["status"] == "pending" and not report["physical_verified"]
    assert report["counts"]["pads"] is None and report["counts"]["unconnected"] is None
    assert report["checks"]["copper"] == "not_run"


def _teaching(angle=90, layer="top"):
    from eda_persona_layout.boardfit.teaching_fixture import teaching_board

    return teaching_board(angle=angle, layer=layer)


@pytest.fixture(scope="module")
def teaching(tmp_path_factory):
    return Eprj3IO.write(_teaching(), tmp_path_factory.mktemp("teaching"), create_only=True)


def test_educational_pin_map_survives_both_native_documents(teaching):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    before = project_hash(teaching)
    pcb = Eprj3IO.read(teaching)
    sch = Eprj3IO.read_schematic(teaching)
    report = inspect_physical(pcb)
    assert report["status"] == "verified_fixture", report
    assert not report["physical_verified"] and "教学" in report["scope"]
    assert not report["errors"] and report["checks"]["clearance"] == "passed"
    assert not pcb.validate_integrity() and not sch.validate_integrity()
    assert {n.net_name: sorted(n.nodes) for n in sch.nets} == {
        n.net_name: sorted(n.nodes) for n in pcb.nets
    }
    assert verify_kit_readback(pcb)["saved_pad_count"] == 14
    assert report["counts"]["logical"] == 8
    assert report["counts"]["pads"] == 14
    assert report["counts"]["unconnected"] == 2
    assert report["counts"]["mechanical"] == 3
    assert report["counts"]["pending"] == 0
    for ref in ("X1", "X2"):
        part = report["parts"][ref]
        assert part["version"] and part["source"] and "教学" in part["source"]
        assert part["physical_verified"] is False
        pads = {p["number"]: p for p in part["pads"]}
        assert set(pads) == {"1", "2", "3", "4", "5", "6", "EP"}
        assert pads["3"]["kind"] == "nc" and pads["3"]["net"] is None
        assert pads["6"]["kind"] == "mechanical" and pads["6"]["net"] is None
        assert pads["EP"]["kind"] == "ep" and pads["EP"]["net"] == "SPREADER"
        assert pads["2"]["net"] == pads["5"]["net"] == "RETURN"
        assert pads["2"]["pin"] == pads["5"]["pin"] == "2"
        assert next(p for p in part["logical"] if p["number"] == "2")["pads"] == ["2", "5"]
    assert report["parts"]["H1"]["holes"][0]["drill_mm"] == pytest.approx(2.4)
    assert project_hash(teaching) == before


def test_teaching_pad_records_explicitly_distinguish_open_metal_and_nonplated_holes(teaching):
    saved = Eprj3IO.read(teaching)
    main = saved._eprj3_source.main("PCB")
    refs = {uid: attrs["Designator"] for uid, _, attrs in _parts(main)}
    lookup = {}
    for uid, row in main.active("PAD_NET"):
        _, component_id, num, pad_id = json.loads(uid)
        key = f"{refs[component_id]}.{num}"
        assert pad_id and key not in lookup
        meta = row["attrsMap"]["BoardFitTeaching"]
        assert meta["version"] == "1.1"
        lookup[key] = (meta["kind"], meta["pin"], row["padNet"])
    assert len(lookup) == 15
    assert {k: v for k, v in lookup.items() if v[-1] == ""} == {
        "X1.3": ("nc", None, ""),
        "X2.3": ("nc", None, ""),
        "X1.6": ("mechanical", None, ""),
        "X2.6": ("mechanical", None, ""),
        "H1.1": ("hole", None, ""),
    }
    assert lookup["X1.2"] == lookup["X1.5"] == ("signal", "2", "RETURN")
    assert lookup["X1.EP"] == ("ep", "EP", "SPREADER")


def test_undrawn_copper_cannot_produce_an_apparent_fixture_pass(tmp_path):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    board = _teaching()
    board.metadata.pop("routing")
    path = Eprj3IO.write(board, tmp_path)
    report = inspect_physical(Eprj3IO.read(path))
    assert report["status"] == report["parts"]["X1"]["status"] == "pending"
    assert report["checks"]["copper"] == report["checks"]["clearance"] == "not_run"
    assert report["pending"] and not report["physical_verified"]


@pytest.mark.parametrize(
    "angle,layer", [(0, "top"), (90, "bottom"), (180, "top"), (270, "top"), (37, "bottom")]
)
def test_independent_raw_footprint_transform_including_unconnected_pads(tmp_path, angle, layer):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    root = Eprj3IO.write(_teaching(angle, layer), tmp_path)
    report = inspect_physical(Eprj3IO.read(root))
    assert report["status"] == "verified_fixture", report
    item = report["parts"]["X1"]
    # Parse raw library and instance lines without the production geometry reader.
    lib, instances, doc, members = {}, {}, None, {}
    for line in next(root.rglob("*.epcb2")).read_text(encoding="utf8").splitlines():
        if not line or line.endswith("|||"):
            continue
        header, payload = line.split("||", 1)
        header, body = json.loads(header), json.loads(payload[:-1])
        if header["type"] == "DOCHEAD":
            doc, uid = body["docType"], body["uuid"]
        if doc == "FOOTPRINT" and header["type"] == "PAD":
            lib.setdefault(uid, {})[body["num"]] = body
        if doc == "PCB" and header["type"] == "COMPONENT":
            instances[header["id"]] = body
        if doc == "PCB" and header["type"] == "ATTR" and body["key"] == "Designator":
            members[body["value"]] = body["parentId"]
    instance = instances[members["X1"]]
    assert instance["angle"] == angle
    assert instance["layerId"] == (1 if layer == "top" else 2)
    lands = lib[instance["attrs"]["Footprint"]]
    assert set(lands) == {p["number"] for p in item["pads"]}
    for p in item["pads"]:
        land = lands[p["number"]]
        x, y = land["centerX"], land["centerY"]
        assert p["local_mm"] == pytest.approx([x * 0.0254, y * 0.0254])
        if instance["layerId"] == 2:
            x = -x
        a = radians(instance["angle"])
        world = [
            (instance["x"] + x * cos(a) - y * sin(a)) * 0.0254,
            (instance["y"] + x * sin(a) + y * cos(a)) * 0.0254,
        ]
        assert p["center_mm"] == pytest.approx(world, abs=1e-7)


def _damage(root, fault):
    path = next(root.rglob("*.esch2" if fault.startswith("sheet") else "*.epcb2"))
    blocks = parse_document_blocks(path.read_text(encoding="utf8"))
    pcb = blocks[-1]
    parts = {a["Designator"]: (uid, body, a) for uid, body, a in _parts(pcb) if "Designator" in a}
    uid, instance, attrs = parts["H1" if fault.startswith("hole") else "X1"]
    fp = next(b for b in blocks if b.uuid == attrs["Footprint"])
    pads = {p["num"]: (pid, p) for pid, p in fp.active("PAD")}
    if fault == "lost-nc":
        _Editor(fp).remove(lambda k, key, row: k == "PAD" and row["num"] == "3")
    elif fault == "duplicate":
        pads["3"][1]["num"] = "1"
    elif fault == "ep":
        pads["EP"][1]["centerX"] += 1
    elif fault in {"version", "sheet-version"}:
        next(fp.active("META"))[1]["description"] += " v0"
    elif fault == "sheet-pin":
        symbol = next(b for b in blocks if b.uuid == attrs["Symbol"])
        row = next(b for _, b in symbol.active("ATTR") if b.get("value") == "EP")
        row["value"] = "NC"
    elif fault == "sheet-device":
        device = next(b for b in blocks if b.uuid == attrs["Device"])
        next(device.active("META"))[1]["attributes"]["Footprint"] = "missing"
    elif fault == "sheet-supplier":
        _Editor(pcb).add("ATTR", {"parentId": uid, "key": "Supplier Part", "value": "C1234"})
    elif fault == "instance":
        instance["attrs"]["Footprint"] = "unresolved"
    elif fault == "origin":
        next(fp.active("CANVAS"))[1]["originY"] = 100
    elif fault == "pad-angle":
        pads["EP"][1]["padAngle"] = 90
    elif fault == "hole-plated":
        next(fp.active("PAD"))[1]["plated"] = True
    elif fault == "hole-drill":
        h = next(fp.active("PAD"))[1]["hole"]
        h["width"] = h["height"] = h["width"] - 1.0
    elif fault in {"hole-keepout", "installed-height", "missing-height"}:
        raw = instance["attrs"]
        props = json.loads(raw["edaPersonaLayout"])
        if fault == "missing-height":
            props.pop("height_mm")
        else:
            props["keepout_radius_mm" if fault == "hole-keepout" else "height_mm"] = 0
        raw["edaPersonaLayout"] = compact(props)
    elif fault == "library-net":
        pads["3"][1]["netName"] = "RETURN"
    else:
        records = {
            fields[2]: row
            for key, row in pcb.active("PAD_NET")
            if (fields := json.loads(key))[1] == uid
        }
        if fault == "swap":
            a, b = records["1"], records["4"]
            a["padNet"], b["padNet"] = b["padNet"], a["padNet"]
        elif fault in {"nc", "anchor"}:
            number = "3" if fault == "nc" else "6"
            if number in records:
                records[number]["padNet"] = "RETURN"
            else:
                key = compact(["PAD_NET", uid, number, pads[number][0]])
                _Editor(pcb).add("PAD_NET", {"padNet": "RETURN"}, key)
        elif fault == "parallel":
            _Editor(pcb).remove(
                lambda k, key, row: k == "PAD_NET" and json.loads(key)[1:3] == [uid, "5"]
            )
        elif fault == "binding":
            record = next(
                r
                for r in pcb.records
                if r.header["type"] == "PAD_NET" and json.loads(r.header["id"])[1:3] == [uid, "5"]
            )
            record.header["id"] = compact(["PAD_NET", uid, "5", pads["2"][0]])
        elif fault == "secondary-role":
            records["5"]["attrsMap"]["BoardFitTeaching"]["pin"] = "4"
        elif fault == "missing-open":
            _Editor(pcb).remove(
                lambda k, key, row: k == "PAD_NET" and json.loads(key)[1:3] == [uid, "3"]
            )
        else:
            raise AssertionError(fault)
    path.write_text(serialize_document_blocks(blocks), encoding="utf8")


@pytest.mark.parametrize(
    "fault",
    [
        "lost-nc",
        "duplicate",
        "swap",
        "nc",
        "anchor",
        "ep",
        "version",
        "hole-plated",
        "hole-drill",
        "hole-keepout",
        "installed-height",
        "missing-height",
        "library-net",
        "parallel",
        "binding",
        "instance",
        "origin",
        "pad-angle",
        "sheet-version",
        "sheet-pin",
        "sheet-device",
        "sheet-supplier",
        "secondary-role",
        "missing-open",
    ],
)
def test_damaged_footprints_and_bindings_never_verify(teaching, tmp_path, fault):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    path = copytree(teaching, tmp_path / teaching.name)
    _damage(path, fault)
    digest = project_hash(path)
    pcb = Eprj3IO.read(path)
    result = inspect_physical(pcb)
    assert result["status"] == "conflict" and result["errors"]
    assert ("H1" if fault.startswith("hole") else "X1") in str(result["errors"])
    assert not result["physical_verified"]
    with pytest.raises(ValueError):
        verify_kit_readback(pcb)
    assert project_hash(path) == digest


def test_teaching_footprint_does_not_authorize_any_supplier_part(tmp_path):
    board = _teaching()
    board.get_component("X1").lcsc_part = "C12345"
    with pytest.raises(ValueError, match="X1"):
        Eprj3IO.write(board, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("section", ["FOOTPRINT", "SYMBOL", "DEVICE"])
def test_matching_library_copies_cannot_issue_supplier_authority(teaching, tmp_path, section):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    path = copytree(teaching, tmp_path / teaching.name)
    for suffix in ("*.epcb2", "*.esch2"):
        file = next(path.rglob(suffix))
        blocks = parse_document_blocks(file.read_text(encoding="utf8"))
        lib = next(
            b
            for b in blocks
            if b.doc_type == section
            and next(b.active("META"))[1]["title"] in {"BoardFit 教学分接片", "BF-EDU-SPLIT-V1"}
        )
        if section == "DEVICE":
            next(lib.active("META"))[1]["attributes"]["Manufacturer Part Number"] = "unverified"
        else:
            _Editor(lib).add(
                "ATTR",
                {"parentId": "", "key": "Supplier Part", "value": "C9999999999"},
                "same_unverified_label",
            )
        file.write_text(serialize_document_blocks(blocks), encoding="utf8")
    pcb = Eprj3IO.read(path)
    result = inspect_physical(pcb)
    assert result["status"] == "conflict" and "X1" in str(result["errors"])
    with pytest.raises(ValueError, match="X1"):
        verify_kit_readback(pcb)


def test_teaching_round_trip_preserves_unrelated_records_and_library_tombstones(teaching, tmp_path):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    path = copytree(teaching, tmp_path / "source" / teaching.name)
    pcb = next(path.rglob("*.epcb2"))
    lines = pcb.read_text(encoding="utf8").splitlines(keepends=True)
    i = next(i for i, line in enumerate(lines) if '"type":"PAD"' in line)
    tombstone = lines[i].split("||", 1)[0] + "|||\n"
    lines.insert(i + 1, tombstone)
    paper = next(i for i, line in enumerate(lines) if '"docType":"PCB"' in line)
    prefix = "".join(lines[:paper])
    lines.append(
        '{"type":"ATTR","ticket":100000,"id":"kept"}||{"key":"Note","parentId":"","value":"a||b"}|\n'
    )
    pcb.write_bytes("".join(lines).encode())
    before = project_hash(path)
    board = Eprj3IO.read(path)
    assert inspect_physical(board)["status"] == "verified_fixture"
    copy = Eprj3IO.write(board, tmp_path / "saved", create_only=True)
    reopened = next(copy.rglob("*.epcb2")).read_bytes().decode()
    assert reopened.startswith(prefix) and tombstone in reopened and '"value":"a||b"' in reopened
    assert project_hash(path) == before
    assert verify_kit_readback(Eprj3IO.read(copy))["saved_pad_count"] == 14


def test_removing_a_supplier_code_in_memory_does_not_authorize_a_teaching_copy(teaching, tmp_path):
    path = copytree(teaching, tmp_path / "input" / teaching.name)
    pcb = next(path.rglob("*.epcb2"))
    blocks = parse_document_blocks(pcb.read_text(encoding="utf8"))
    obj = next(row for _, row, a in _parts(blocks[-1]) if a["Designator"] == "X1")
    obj["attrs"]["LCSC"] = "C9999999999"
    pcb.write_text(serialize_document_blocks(blocks), encoding="utf8")
    before = project_hash(path)
    board = Eprj3IO.read(path)
    board.get_component("X1").lcsc_part = None
    with pytest.raises(ValueError, match="X1"):
        Eprj3IO.write(board, tmp_path / "new", create_only=True)
    assert not (tmp_path / "new").exists() and project_hash(path) == before


@pytest.mark.parametrize("number", ["3", "5", "6"])
def test_net_labels_alone_do_not_prove_copper_is_correct(tmp_path, number):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    board = _teaching()
    pads = {p.number: p for p in offline_routing_pads(board) if p.ref == "X1"}
    tracks = board.metadata["routing"]["tracks"]
    if number == "5":
        # Only the secondary contact is detached. Do not edit the logical netlist.
        original = len(tracks)
        tracks[:] = [
            t
            for t in tracks
            if not any(pads[number].contains(*t[key], 90) for key in ("start", "end"))
        ]
        assert len(tracks) < original
    else:
        tracks.append(
            {
                "net": "RETURN",
                "layer": 1,
                "width": 0.2,
                "start": pads["2" if number == "3" else "5"].center,
                "end": pads[number].center,
            }
        )
    path = Eprj3IO.write(board, tmp_path)
    original = project_hash(path)
    loaded = Eprj3IO.read(path)
    assert not loaded.validate_integrity()
    proof = inspect_physical(loaded)
    assert proof["status"] == "conflict" and f"X1.{number}" in str(proof["errors"])
    if number == "5":
        assert proof["checks"]["copper"] == "failed" and "X1.2" not in str(proof["errors"])
    else:
        assert proof["checks"]["copper"] == "passed" and proof["checks"]["clearance"] == "failed"
    with pytest.raises(ValueError, match=rf"X1\.{number}"):
        verify_kit_readback(loaded)
    assert project_hash(path) == original


@pytest.mark.parametrize(
    "fault",
    ["sheet-version", "sheet-pin", "sheet-device", "sheet-supplier", "instance", "binding"],
)
def test_generated_gate_rejects_disagreement_in_either_document(teaching, tmp_path, fault):
    path = copytree(teaching, tmp_path / teaching.name)
    _damage(path, fault)
    with pytest.raises(ValueError, match="X1"):
        verify_kit_readback(Eprj3IO.read(path))


def test_a_saved_fixture_cannot_authorize_in_memory_geometry_changes(teaching):
    from eda_persona_layout.boardfit.physical_evidence import inspect_physical

    board = Eprj3IO.read(teaching)
    board.get_component("X1").pcb_pos.x += 1
    result = inspect_physical(board)
    assert result["status"] == "conflict" and "X1" in str(result["errors"])
    assert not result["physical_verified"]


def test_nc_and_anchor_retain_clearance_despite_not_being_logical_endpoints(teaching):
    from eda_persona_layout.placement.copper_clearance import require_clearance

    board = Eprj3IO.read(teaching)
    pads = Footprints.read(board)(board)
    for number in ("3", "6"):
        pad = next(p for p in pads if p.ref == "X1" and p.number == number)
        x, y = pad.center
        fault = {
            "net": "RETURN",
            "layer": pad.layers[0],
            "start": (x - 0.25, y),
            "end": (x + 0.25, y),
            "width": 0.2,
        }
        with pytest.raises(ValueError, match=rf"X1\.{number}"):
            require_clearance(board, pads, {"tracks": [fault], "vias": []})


def test_the_drilled_hole_is_also_a_routing_obstacle(teaching):
    from eda_persona_layout.placement.copper_clearance import require_clearance

    board = Eprj3IO.read(teaching)
    pads = Footprints.read(board)(board)
    center = board.get_component("H1").pcb_pos
    # Cross the required assembly clearance even though the drill itself is clear.
    for layer in (1, 2):
        fault = {
            "net": "AUX",
            "layer": layer,
            "start": [center.x - 0.2, center.y + 2],
            "end": [center.x + 0.2, center.y + 2],
            "width": 0.2,
        }
        with pytest.raises(ValueError, match="H1"):
            require_clearance(board, pads, {"tracks": [fault], "vias": []})
