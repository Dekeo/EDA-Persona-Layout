"""Reproducible decimal, revision, archive and assembly evidence. Only one test needs a client."""

import io
import json
import os
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

import pytest
from test_v10_routing_workspace_desktop import serving
from test_v19_change_plan import candidate, initial
from typer.testing import CliRunner

from eda_persona_layout.cli import app
from eda_persona_layout.core.models import BoardOutline, CircuitDesign, ComponentSpec, Point2D
from eda_persona_layout.core.revision_meta import RevisionContext, build_revision_meta, sha256
from eda_persona_layout.eda.cli_bridge import LcedaCliBridge, discover_lceda_executable
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.native_builder import NativeLcedaBuilder, export_mfg
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.manufacturing.placement import compare_placement, parse_bom
from eda_persona_layout.manufacturing.validate import project_hash, verify_manifest_integrity
from eda_persona_layout.manufacturing.workflow import delivery_view, run_delivery
from eda_persona_layout.placement.constraints import PlacementConstraintSet
from eda_persona_layout.placement.enclosure_handoff import (
    build_enclosure_spec,
    export_openscad_shell,
)
from eda_persona_layout.sourcing.cost import calculate_cost
from eda_persona_layout.web.review import ReviewSession

D = Decimal
QUOTE = {
    "lcsc_part": "C100",
    "source": "本地报价单",
    "currency": "CNY",
    "valid_until": "2026-12-13",
    "tiers": [[1, "0.12"], [30, "0.08"], [100, "0.06"]],
    "moq": 25,
    "pack_multiple": 10,
}
FEES = {
    "board_count": 10,
    "spare_ratio": "0.10",
    "pcb_unit_cost": "3.50",
    "setup_cost": "12.00",
    "smt_point_cost": "0.05",
    "as_of_date": "2026-12-13",
}


def resistors():
    parts = [
        ComponentSpec(
            designator=ref,
            name="resistor",
            lcsc_part="C100",
            package="0603",
            sch_pos=Point2D(x=20 + i * 40, y=60),
            pcb_pos=Point2D(x=x, y=y),
            layer=side,
            pcb_rotation=angle,
            width_mm=2,
            footprint_depth_mm=1,
            height_mm=1,
        )
        for i, (ref, x, y, side, angle) in enumerate(
            [("R1", 4, 6, "top", 90), ("R2", 23, 12, "bottom", 270)]
        )
    ]
    return CircuitDesign(
        project_name="Pricing",
        board=BoardOutline(width_mm=30, height_mm=20),
        components=parts,
        nets=[],
    )


def test_22_05_batch_cost_with_attrition_moq_pack_and_dnp():
    for dnp, points, need, total, unit in [
        ([], 20, 22, "50.40", "5.04"),
        (["R2"], 10, 11, "49.90", "4.99"),
    ]:
        cost = calculate_cost(resistors(), price_table=[QUOTE], dnp_refs=dnp, **FEES)
        line = cost["lines"][0]
        assert line["raw_need"] == points and line["with_spare"] == need
        assert line["purchase_qty"] == 30 and line["tier_min_qty"] == 30
        assert line["subtotal"] == D("2.40") and line["unit_price"] == D("0.08")
        assert cost["smt_points"] == points and cost["complete"]
        assert cost["grand_total"] == D(total) and cost["per_board"] == D(unit)
        assert isinstance(cost["grand_total"], D) and "外壳" in cost["note"]
        if dnp:
            assert cost["lines"][1]["status"] == "dnp" and not cost["lines"][1]["purchase_qty"]


def test_22_06_missing_or_expired_price_never_fakes_grand_total():
    for table, state in [([], "missing"), ([{**QUOTE, "valid_until": "2026-12-12"}], "expired")]:
        cost = calculate_cost(resistors(), price_table=table, **FEES)
        assert not cost["complete"] and cost["grand_total"] is cost["per_board"] is None
        assert cost["known_subtotal"] == D("48.00")
        assert cost["missing_or_expired_parts"] == ["C100"]
        line = cost["lines"][0]
        assert line["price_status"] == state and line["with_spare"] == 22 and line["action"]
        assert line["subtotal"] is None
    with pytest.raises(ValueError):
        calculate_cost(resistors(), price_table=[{**QUOTE, "currency": "USD"}], **FEES)


BOM = 'Designator\tName\tSupplier Part\r\n"R1, R2"\t10k\tC100\r\n'
PNP = "Designator\tMid X\tMid Y\tLayer\tRotation\r\nR1\t4mm\t6mm\tT\t90\r\nR2\t23mm\t12mm\tBottom\t270\r\n"


def test_22_07_utf16_grouped_bom_pnp_duplicates_wrong_part_and_dnp():
    board = resistors()
    assert [r["ref"] for r in parse_bom(BOM.encode("utf16"))] == ["R1", "R2"]

    def check(bom=BOM, pnp=PNP, **kwargs):
        data = {"bom.csv": bom.encode("utf16"), "pnp.csv": pnp.encode("utf16")}
        result = compare_placement(board, board, data, {}, **kwargs)
        return [(i["code"], i["ref"], i["filename"]) for i in result["issues"]]

    assert not check()
    assert ("duplicate_ref", "R1", "bom.csv") in check(BOM + "R1\t10k\tC100\n")
    assert ("duplicate_ref", "R1", "pnp.csv") in check(pnp=PNP + PNP.splitlines()[1] + "\n")
    assert ("wrong_part", "R1", "bom.csv") in check(BOM.replace("C100", "C101"))
    assert ("missing_placement", "R1", "pnp.csv") in check(pnp=PNP.replace(PNP.splitlines()[1], ""))
    assert ("wrong_layer", "R2", "pnp.csv") in check(pnp=PNP.replace("Bottom", "Top"))
    assert ("angle_mismatch", "R1", "pnp.csv") in check(pnp=PNP.replace("90", "180"))
    no_r2 = PNP.split("R2")[0]
    assert not check(pnp=no_r2, dnp_refs=["R2"])
    board.metadata["manual_refs"] = ["R2"]
    assert not check(pnp=no_r2)
    board.components[1].role = "mounting_hole"
    assert not check(pnp=no_r2, bom=BOM.replace(", R2", ""))


def gerber(drill=True, width=30):
    archive = io.BytesIO()
    with ZipFile(archive, "w") as z:
        for suffix in ("GTL", "GBL", "GTS", "GBS"):
            z.writestr("Gerber." + suffix, "%FSLAX24Y24*%\n%MOMM*%\nD10*\nX1000Y1000D03*\nM02*")
        if drill:
            z.writestr("slots.xln", "M48\nMETRIC,TZ\n%\nT01\nX1Y2\nM30")
        z.writestr(
            "BoardOutline.GKO",
            f"%FSLAX24Y24*%\n%MOMM*%\nG01X0Y0D02*X{width * 10000}Y0D01*Y200000D01*X0D01*Y0D01*M02*",
        )
    return archive.getvalue()


def publish(folder, design, evidence, rules):
    spec = build_enclosure_spec(design, rules)
    export_openscad_shell(spec, folder / "enclosure_shell.scad")
    (folder / "enclosure_spec.json").write_text(spec.model_dump_json(), encoding="utf8")
    (folder / "design_snapshot.json").write_text(design.model_dump_json(), encoding="utf8")
    for label in ("sch", "pcb", "enclosure"):
        path = folder / f"{label}_preview.svg"
        if not path.exists():
            path.write_text("<svg/>")
    trace = {
        "ok": True,
        "delivery": {**evidence, "include_enclosure": True},
        "traces": [{"agent": "Schematic", "status": "passed", "details": {"equivalent": True}}],
    }
    (folder / "workflow_trace.json").write_text(json.dumps(trace))
    (folder / "critic_report.json").write_text("{}")
    files = {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    context = RevisionContext(run_id=folder.name, rev=1, parent_rev=None, generation_mode="wish")
    meta = build_revision_meta(context, files)
    (folder / "revision_meta.json").write_text(meta.model_dump_json(), encoding="utf8")
    ReviewSession(folder).record(1, "accepted")


@pytest.fixture
def package(tmp_path):
    folder = tmp_path / "run"
    design = resistors()
    project = Eprj3IO.write(design, folder)
    publish(
        folder,
        design,
        {
            "format_errors": 0,
            "erc": [],
            "pcb_drc": [],
            "unrouted_pairs": [],
            "track_segments": 1,
            "via_count": 0,
            "ratline_count": 0,
        },
        PlacementConstraintSet(),
    )
    base = folder / "mfg" / "batch"
    base.mkdir(parents=True)
    (base / "gerber.zip").write_bytes(gerber())
    (base / "bom.csv").write_bytes(BOM.encode("utf16"))
    (base / "pnp.csv").write_bytes(PNP.encode("utf8"))
    (base / "board.step").write_bytes(
        b"""ISO-10303-21;
HEADER;
ENDSEC;
DATA;
#1=PRODUCT('R1','R1','',(#3));
#2=PRODUCT('R2','R2','',(#3));
#4=CARTESIAN_POINT('',(0.,0.,0.));
#5=AXIS2_PLACEMENT_3D('',#4,$,$);
#6=BLOCK('Board',#5,30.,20.,1.6);
#7=BLOCK('R1',#5,2.,1.,1.);
#8=BLOCK('R2',#5,2.,1.,1.);
ENDSEC;
END-ISO-10303-21;"""
    )

    def seal(**overrides):
        hashes = {p.name: sha256(p.read_bytes()) for p in base.iterdir() if p.name != "export.json"}
        meta = {
            "source_rev": 1,
            "project_hash": project_hash(project),
            "sha256": hashes,
            "files": sorted(hashes),
            "step_scope": "assembly",
            "errors": {},
            **overrides,
        }
        (base / "export.json").write_text(json.dumps(meta))

    seal()
    return folder, base, seal


def test_22_08_mirrored_bottom_pnp_corrupt_zip_and_missing_drill(package):
    folder, base, seal = package
    (base / "pnp.csv").write_bytes(PNP.replace("23mm", "7mm").encode("utf16"))
    seal()
    result = run_delivery(folder, scope="pcba")
    assert result["scope_status"]["pcb_only"] == "passed", result["delivery_manifest"]["issues"]
    assert result["scope_status"]["pcba"] == "blocked"
    assert any(
        i["code"] == "bottom_mirror" and i["ref"] == "R2"
        for i in result["delivery_manifest"]["issues"]
    )
    for blob, code in [
        (b"bad", "corrupt_zip"),
        (gerber(False), "missing_drill"),
        (gerber(width=29), "outline_size_mismatch"),
    ]:
        (base / "gerber.zip").write_bytes(blob)
        seal()
        manifest = run_delivery(folder, scope="pcb_only")["delivery_manifest"]
        assert not manifest["released"] and code in manifest["gerber"]["issues"]


def test_22_09_old_rev_bom_rejected_and_step_failure_blocks_full_assembly(package):
    folder, base, seal = package
    original_gerber = (base / "gerber.zip").read_bytes()
    (base / "bom.csv").write_bytes(BOM.replace("10k", "old").encode("utf16"))
    manifest = run_delivery(folder, scope="pcba")["delivery_manifest"]
    assert not manifest["released"]
    assert any(
        i["filename"] == "bom.csv" and i["code"] == "version_mismatch" for i in manifest["issues"]
    )
    seal(source_revs={"bom.csv": 0})
    assert run_delivery(folder, scope="pcba")["scope_status"]["pcba"] == "blocked"
    (base / "bom.csv").write_bytes(BOM.encode("utf16"))
    seal(step_scope="board_only")
    assert run_delivery(folder, scope="full_assembly")["scope_status"]["full_assembly"] == "blocked"
    (base / "board.step").unlink()
    seal(step_scope=None, errors={"board.step": "native STEP failed"})
    manifest = run_delivery(folder, scope="full_assembly")["delivery_manifest"]
    assert manifest["scope_status"] == {
        "pcb_only": "passed",
        "pcba": "passed",
        "full_assembly": "blocked",
    }
    assert manifest["export_errors"] == {"board.step": "native STEP failed"}
    assert (base / "gerber.zip").read_bytes() == original_gerber
    assert parse_bom((base / "bom.csv").read_bytes())[1]["ref"] == "R2"


def test_22_10_manifest_integrity_and_tamper_detection(package, tmp_path):
    folder, base, _ = package
    response = run_delivery(folder, scope="full_assembly", price_table=[QUOTE], **FEES)
    manifest = response["delivery_manifest"]
    assert manifest["released"], manifest["issues"]
    path = folder / "delivery_manifest.json"
    assert verify_manifest_integrity(path)["ok"]
    for row in manifest["files"]:
        file = folder / row["path"]
        blob = file.read_bytes()
        assert sha256(blob) == row["sha256"] and row["source_rev"] == 1
        file.write_bytes(blob + b"!")
        assert verify_manifest_integrity(path) == {"ok": False, "tampered_files": [file.name]}
        file.write_bytes(blob)
    (base / "pnp.csv").write_bytes(b"changed")
    assert delivery_view(folder, 1)["scope_status"]["pcba"] == "blocked"
    (base / "pnp.csv").write_bytes(PNP.encode())
    run_delivery(folder, scope="pcba", out=tmp_path / "copy")
    assert verify_manifest_integrity(tmp_path / "copy" / path.name)["ok"]
    path.write_bytes(path.read_bytes() + b" ")
    assert verify_manifest_integrity(path)["tampered_files"] == [path.name]


def test_only_bound_native_ground_pours_can_supply_manufacturing_evidence(monkeypatch):
    """A native DRC can attest a plane, never turn it into editable linear copper."""
    from types import SimpleNamespace

    from eda_persona_layout.core.revision_inputs import _read_geometry
    from eda_persona_layout.eda.eprj3_stream import parse_document_blocks

    path = ["R", 0, 100, 200, 100, 0, 0]

    def record(kind, uid, **values):
        return json.dumps({"type": kind, "id": uid}) + "||" + json.dumps(values) + "|"

    rows = [
        record("DOCHEAD", "pcb", docType="PCB", uuid="pcb"),
        record("CANVAS", "CANVAS", unit="mil"),
        record("POLY", "outline", layerId=11, polyType="BOARD_OUTLINE", path=path),
    ]
    for layer in (1, 2):
        uid = f"ground{layer}"
        rows += [
            record(
                "POUR",
                uid,
                layerId=layer,
                netName="GND",
                path=[path],
                pourType={"pourType": "SOLID"},
            ),
            record(
                "POURED", json.dumps(["POURED", uid]), pourFill=[{"fill": True, "path": [path]}]
            ),
        ]
    rows.append(
        record(
            "LINE",
            "track",
            layerId=1,
            netName="SIG",
            width=10,
            startX=20,
            startY=60,
            endX=100,
            endY=60,
        )
    )
    (block,) = parse_document_blocks("\n".join(rows))
    files = {Path("pcb/P.epcb2"): "a" * 64, Path("Demo.eprj3"): "b" * 64}
    source = SimpleNamespace(
        read_hashes=files,
        errors=[],
        baseline=None,
        main=lambda key: block,
        index={"metadata": {"nativeParts": {"R1": {}, "R2": {}}}},
    )
    pads = [
        {
            "ref": ref,
            "number": str(number),
            "net": net,
            "center": [x * 0.0254, y * 0.0254],
            "width": 0.25,
            "height": 0.25,
            "layers": [1],
        }
        for ref, x in [("R1", 20), ("R2", 100)]
        for number, net, y in [(1, "SIG", 60), (2, "GND", 30)]
    ]
    trace = {
        "native_project_sha256": {p.as_posix(): v for p, v in files.items()},
        "erc": [],
        "pcb_drc": [],
        "pcb_warnings": [],
        "ratline_count": 0,
        "format_errors": 0,
        "unrouted_pairs": [],
        "pour_layers": [1, 2],
        "poured_regions": 2,
        "via_count": 0,
        "track_segments": 1,
    }
    design = SimpleNamespace(
        _eprj3_source=source,
        components=[SimpleNamespace(designator=r) for r in ("R1", "R2")],
        nets=[
            SimpleNamespace(net_name=n, nodes=[("R1", k), ("R2", k)])
            for n, k in [("SIG", "1"), ("GND", "2")]
        ],
        metadata={
            "routing_pads": pads,
            "routing": {
                "vias": [],
                "tracks": [
                    {
                        "net": "SIG",
                        "start": [0.508, 1.524],
                        "end": [2.54, 1.524],
                        "width": 0.254,
                        "layer": 1,
                    }
                ],
            },
        },
    )
    monkeypatch.setattr(Eprj3IO, "read", lambda project: design)

    def check(evidence):
        warnings = []
        _, copper = _read_geometry(None, 1, warnings, native_delivery=evidence)
        return warnings, copper

    with pytest.raises(ValueError, match="面铜"):
        Eprj3IO.read_copper(design)
    warnings, copper = check(trace)
    assert not warnings and len(copper["tracks"]) == 1
    for changes in (
        {"native_project_sha256": {}},
        {"pcb_drc": [1]},
        {"ratline_count": 1},
        {"poured_regions": 0},
        {"track_segments": 0},
        {"erc": None},
        {"pcb_warnings": ["bad"]},
    ):
        assert check({**trace, **changes})[0]
    assert check(None)[0]
    pads[-2]["center"] = [4.0, 1.524]
    warnings, copper = check(trace)
    assert warnings and copper["disconnected_net"] == "SIG"
    pads[-2]["center"] = [2.54, 1.524]
    next(block.active("POURED"))[1]["pourFill"] = []
    assert check(trace)[0]
    next(block.active("POURED"))[1]["pourFill"] = [{"fill": True, "path": [path]}]
    next(block.active("POUR"))[1]["netName"] = "SIG"
    assert check(trace)[0]


INTERNATIONAL = discover_lceda_executable("international")


@pytest.mark.skipif(
    os.getenv("EDA_PERSONA_OFFLINE_ONLY") == "1"
    or not INTERNATIONAL
    or Path(INTERNATIONAL).stem.lower() != "easyeda-pro",
    reason="Requires international EasyEDA Pro",
)
@pytest.mark.live_catalogue
def test_22_10_live_international_export_mfg(tmp_path, monkeypatch):
    from eda_persona_layout.agents.topologies import breathing_light
    from eda_persona_layout.persona.profile import get_builtin_profile
    from eda_persona_layout.persona.schematic_restyler import SchematicRestyler

    monkeypatch.setenv("EASYEDA_PRO_PATH", INTERNATIONAL)
    bridge = LcedaCliBridge(INTERNATIONAL, dry_run=False)
    assert bridge.edition == "international"
    profile = get_builtin_profile("modular_netlabel")
    design = SchematicRestyler.apply(breathing_light("BatchCheck").to_design(), profile).design
    evidence = {}
    root = tmp_path / "live"
    root.mkdir()
    project, fit = NativeLcedaBuilder(bridge).build(design, root, profile, evidence=evidence)
    assert evidence["format_errors"] == 0
    publish(root, fit.design, evidence, fit.constraints)
    folder = export_mfg(project / (project.name + ".eprj3"), executable=INTERNATIONAL)
    export = json.loads((folder / "export.json").read_bytes())
    print("international", evidence["format_errors"], export)
    assert {"bom.csv", "gerber.zip", "pnp.csv"} <= set(export["files"])
    result = run_delivery(root, scope="pcba")
    manifest = result["delivery_manifest"]
    report = result["assembly_report"]
    print(
        manifest["scope_status"], manifest["coverage"], report["registration"], report["issues"][:2]
    )
    assert report["registration"]["source"] == "pcb_readback"
    assert max(report["registration"]["residuals_mm"]) <= 0.01
    assert verify_manifest_integrity(root / "delivery_manifest.json")["ok"]
    assert manifest["released"], manifest["issues"]
    if export["step_scope"] != "assembly" or not report["plug_clearance_verified"]:
        assert manifest["scope_status"]["full_assembly"] == "blocked"


def test_delivery_cli(package, tmp_path):
    root, _, _ = package
    runner = CliRunner()
    assert runner.invoke(app, ["verify-delivery", str(root)]).exit_code != 0
    price = tmp_path / "quote.json"
    price.write_text(json.dumps({**FEES, "price_table": [QUOTE]}))
    run = runner.invoke(
        app,
        [
            "verify-delivery",
            str(root),
            "--scope",
            "pcba",
            "--price-table",
            str(price),
            "--boards",
            "10",
        ],
    )
    assert run.exit_code == 0, (run.output, run.exception)
    assert json.loads((root / "cost.json").read_bytes())["grand_total"] == "50.40"
    second = runner.invoke(app, ["check-assembly", str(root), "--out", str(tmp_path / "check")])
    assert second.exit_code == 0 and (tmp_path / "check" / "assembly_report.json").exists()


def test_unreadable_outline_and_changed_acceptance(package):
    root, base, seal = package
    with ZipFile(base / "gerber.zip", "a") as z:
        z.writestr("other.GKO", "unsupported")
    seal()
    result = run_delivery(root, scope="pcb_only")
    assert result["scope_status"]["pcb_only"] == "needs_manual_review"
    assert not result["delivery_manifest"]["released"]
    (base / "gerber.zip").write_bytes(gerber())
    seal()
    assert run_delivery(root, scope="pcb_only")["delivery_manifest"]["released"]
    snapshot = root / "design_snapshot.json"
    snapshot.write_bytes(snapshot.read_bytes() + b" ")
    assert delivery_view(root, 1)["stale"]
    result = run_delivery(root, scope="pcb_only")
    assert not result["delivery_manifest"]["released"]
    assert any(
        issue["code"] == "version_mismatch" for issue in result["delivery_manifest"]["issues"]
    )


def test_asymmetric_origin_rotation_and_exemptions():
    design = resistors()
    text = "Designator,X,Y,Side,Rotation\nR1,3,4,Top,270\nR2,22,10,Bottom,90\n"
    checked = compare_placement(
        design,
        design,
        {"pnp.csv": text.encode(), "bom.csv": BOM.encode()},
        {"pnp_origin_mm": [1, 2], "pnp_rotation": "cw"},
    )
    assert not checked["issues"]
    assert all(r["deviation_mm"] == r["angle_error_deg"] == 0 for r in checked["checks"])


def test_delivery_api_accepted_candidate_and_integrity(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    with serving(
        output_root=tmp_path / "runs", manager=ProviderStoreManager(tmp_path / "providers.json")
    ) as client:
        url, folder = initial(client)
        endpoint = url + "/delivery-check"
        preview = client.get(endpoint).json()
        assert not preview["candidate"] and preview["rev"] == 1
        assert not (folder / "cost.json").exists()
        assert client.post(endpoint + "/run", json={}).status_code == 400
        assert client.get(endpoint + "?rev=1&rev=2").status_code == 400
        run = client.post(
            endpoint + "/run",
            json={"scope": "pcba", "board_count": 10, "spare_ratio": "0.10", "dnp_refs": ["R2"]},
        )
        assert run.status_code == 200, run.text
        assert run.json()["cost"]["grand_total"] is None
        assert run.json()["cost"]["population"]["R2"] == "dnp"
        assert {"assembly", "delivery"} <= json.loads((folder / "revision_meta.json").read_bytes())[
            "checks"
        ].keys()
        for name in ("cost.json", "delivery_manifest.json"):
            assert client.get(endpoint + "?file=" + name).content == (folder / name).read_bytes()
        assert client.get(endpoint + "?file=../session_index.json").status_code == 400
        candidate(client, url)
        assert client.get(endpoint).json()["rev"] == 1
        result = client.post(endpoint + "/run", json={"rev": 2, "scope": "pcb_only"}).json()
        assert result["candidate"] and "候选未接受" in result["notice"]
        assert not result["delivery_manifest"]["released"]
        (folder / "cost.json").write_bytes(b"tampered")
        assert client.get(endpoint).json()["integrity"]["tampered_files"] == ["cost.json"]
        assert client.get(endpoint + "?file=cost.json").status_code == 400
