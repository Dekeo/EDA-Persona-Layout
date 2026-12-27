"""The 6+4 gate never needs a client, catalogue, shell drawing or prior output."""

import json
from copy import deepcopy
from pathlib import Path
from shutil import copytree

import pytest

from eda_persona_layout.boardfit import workflow
from eda_persona_layout.boardfit.b5_examples import B5_TEXT, demo_record, make_original
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.port_records import PortRecord, inspect_record
from eda_persona_layout.boardfit.replacement import verify_exchange
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.units import mm_to_pcb_mil
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import StreamRecord, serialize_document_blocks
from eda_persona_layout.eda.port_exchange import compare_pattern, instance, read_identity


def part(name):
    return demo_record(name, reviewed=True)


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("original"))


@pytest.fixture
def studio(tmp_path):
    with format_edition(None):
        yield Studio(tmp_path / "studio")


def propose(studio, draft, key="shift", *, text=B5_TEXT, approved=True, **kwargs):
    return studio.plan_replacement(
        draft,
        text,
        ref="J1",
        old=part("original"),
        new=part(key) if isinstance(key, str) else key,
        approve_scope=approved,
        **kwargs,
    )


def confirm(studio, plan):
    return studio.confirm(plan["id"], approval_digest=plan["approval_digest"])


def edit(project, fn, section="PCB"):
    src = Eprj3IO.read(project)._eprj3_source
    fn(src.main(section))
    suffix = "*.epcb2" if section == "PCB" else "*.esch2"
    next(Path(project).rglob(suffix)).write_bytes(
        serialize_document_blocks(src.docs[section]).encode()
    )


def assert_refused(studio, plan, reason, status="blocked"):
    assert not plan["id"] and not studio._plans and not studio.root.exists()
    assert plan["replacement"]["outcome"] == status
    problems = [i["message"] for i in plan["replacement"]["issues"]]
    assert any(reason in p for p in problems), problems


@pytest.mark.parametrize(
    "key,dy,changed",
    [
        ("direct", 0, []),
        ("shift", -0.35, ["CC1", "CC2", "VBUS"]),
        ("negative", 0.25, ["VBUS"]),
    ],
)
def test_full_exchange_from_two_documents_and_an_independent_audit(
    studio, sample, key, dy, changed
):
    before = project_hash(sample[0])
    draft = studio.open_project(*sample)
    new = part(key)
    new.pattern.pads.reverse()
    new.pattern.shields.reverse()
    plan = propose(studio, draft, new)
    assert plan["id"] and not studio.root.exists()
    info = plan["replacement"]
    assert info["synthetic_fixture"] and info["anchored"]
    assert info["delta_mm"] == [0, dy]
    assert info["routing_preview"]["changed_nets"] == changed
    assert len(plan["locks"]) == 23
    assert {"D1", "D2", "S1", "H1", "H2", "H3", "H4"} <= set(plan["locks"])
    run = confirm(studio, plan)
    candidate = run["candidates"]["local"]
    assert run["status"] == "pending"
    # The local envelope passes, while the whole assembly lacks STEP coverage.
    assert candidate["exchange"]["plug"]["plug_clearance_verified"] is True
    assert candidate["checks"]["step"] == "missing"
    assert candidate["checks"]["plug_clearance_verified"] is False
    assert all(row["status"] == "not_run" for row in candidate["formats"])
    report = audit_replacement(studio.root / run["id"])
    assert report["passed"] and report["byte_identical"]
    assert report["readback_passed"] and report["electrical_passed"]
    assert report["plug"]["plug_clearance_verified"] is True
    assert report["full_assembly_plug_verified"] is False
    assert report["assembly"] == "needs_manual_review"
    assert not report["step_coverage"]["complete"]
    assert report["original_unchanged"] and report["attachments"]["fixture.txt"]
    assert report["measured"]["insertion"]["engagement_mm"] == 4
    assert report["worst_remaining_mm"] >= 0
    assert report["net_count"] == 15 and report["schematic"]["traced_pins"] == 60
    assert len(report["pads"]) == 10
    assert all(not p["differences"] for p in report["pads"])
    assert len({p["pad_id"] for p in report["pads"]}) == 10
    shields = [p for p in report["pads"] if p["role"] == "anchor"]
    assert len(shields) == 4 and all(p["net"] == "SHIELD" for p in shields)
    assert all(len(d["sha256"]) == 64 and d["count"] > 0 for d in report["library_blocks"].values())
    assert all(d["retained"] > 0 for d in report["retention"].values())
    assert all(
        row["manufacturer_part"] == row["value"] == new.model for row in report["identity"].values()
    )
    assert report["moved"] == (["J1"] if dy else [])
    assert report["displacement_mm"] == abs(dy)
    assert report["fixed_components"] == 23 and len(report["drills_mm"]) == 4
    assert report["changed_nets"] == changed and report["other_nets"] == []
    need = report["necessary_changes"]
    assert need["equals_lower_bound"] and need["required_nets"] == changed
    assert not need["additional_nets"] and not need["unresolved"]
    assert need["limit_mm"] == draft.design.dfm.min_trace_spacing_mm
    observed = {
        (p["prior"]["net"], p["prior"]["pad"]): (p["prior"]["gap_mm"], p["current"]["gap_mm"])
        for row in need["required"]
        for p in row["spacing"]
    }
    assert all(previous < need["limit_mm"] <= new for previous, new in observed.values())
    if key == "shift":
        assert observed == {
            ("VBUS", "J1.B5"): (-0.025, 0.45),
            ("VBUS", "J1.B12"): (0.25, 0.5),
            ("CC1", "J1.B9"): (0.175, 0.425),
            ("CC2", "J1.A5"): (0.225, 0.475),
        }
        assert {r["net"] for r in need["required"] if r["connectivity"]} == {"CC1", "CC2"}
    elif key == "negative":
        assert observed == {("VBUS", "J1.A5"): (0.2, 0.45)}
    else:
        assert observed == {}
    assert len(report["preserved_nets"]) == 15 - len(changed)
    assert report["unrouted_pairs"] == 0
    for net in report["preserved_nets"]:
        row = report["records"][net]
        assert row["before"] == row["intact"] == row["after"] and row["in_order"]
    # Recompute forward from disk, even if a prediction is completely wrong.
    altered = deepcopy(info)
    altered.update(states={}, selected="bogus", delta_mm=[90, 90], routing_preview={})
    actual = Eprj3IO.read(candidate["project"])
    assert actual.get_component("J1").pcb_pos.y == pytest.approx(27 + dy)
    assert (
        verify_exchange(draft.design, actual, draft.spec, altered)["measured"]["along_error_mm"]
        == 0
    )
    assert project_hash(sample[0]) == before
    if key == "shift":
        reload = Studio(studio.root)
        rid = run["id"]
        accepted = reload.review(rid, "accept", "local", run["generation"])
        editable = reload.store.editable_copy(rid, accepted["generation"], "local")
        assert audit_replacement(studio.root / rid, editable["project"])["passed"]
        resumed = Studio(studio.root).store.resume(rid)
        assert not resumed["stale"] and resumed["current_hash"] == candidate["hash"]
        back = reload.review(rid, "rollback", generation=accepted["generation"])
        assert back["current_hash"] == before == project_hash(sample[0])
        assert back["status"] == "rolled_back"
        with pytest.raises(StalePlan):
            reload.store.editable_copy(rid, accepted["generation"], "local")
    else:
        assert studio.review(run["id"], "reject")["status"] == "rejected"
        with pytest.raises(ValueError):
            studio.review(run["id"], "accept", "local")


@pytest.mark.parametrize(
    "key,status,reason",
    [
        ("unknown", "review", "10 缺少实际网络"),
        ("tall", "blocked", "上沿"),
        ("mismatch", "blocked", "J1.8"),
        ("shoulder", "blocked", "包胶止挡"),
    ],
)
def test_missing_network_and_interferences_cannot_authorize(studio, sample, key, status, reason):
    before = project_hash(sample[0])
    plan = propose(studio, studio.open_project(*sample), key)
    assert_refused(studio, plan, reason, status)
    if key == "shoulder":
        margins = plan["replacement"]["states"]["direct"]["margins"]
        assert margins["plug_fit_x"]["remaining_mm"] > 0
        assert margins["plug_fit_z"]["remaining_mm"] > 0
        assert margins["plug_shoulder"]["remaining_mm"] < 0
    assert project_hash(sample[0]) == before


def test_unknown_does_not_imply_zero_or_no_drill(studio, sample):
    data = part("shift").model_dump()
    for key in ("slots", "edge_cutouts", "insertion_tolerance_mm"):
        del data["pattern"][key]
    for key in ("role", "net", "rotation_deg", "plated", "hole", "function", "shape", "layer", "x"):
        del data["pattern"]["pads"][-1][key]
    del data["fields"]["reach"]["tolerance"]
    new = PortRecord.model_validate(data)
    assert new.pattern.pads[-1].x is None
    assert inspect_record(new)["missing_tolerances"] == ["reach"]
    plan = propose(studio, studio.open_project(*sample), new)
    assert_refused(studio, plan, "插深公差", "review")
    assert len(plan["replacement"]["issues"]) >= 13
    assert not plan["replacement"]["states"]


@pytest.mark.parametrize(
    "key,value,label",
    [
        ("net", "GND", "实际网络"),
        ("function", "GND", "引脚功能"),
        ("role", "contact", "用途"),
        ("x", 0.2, "中心 X"),
        ("y", 0.2, "中心 Y"),
        ("width", 0.2, "宽"),
        ("height", 0.2, "高"),
        ("layer", 2, "层"),
        ("rotation_deg", 90, "旋转"),
        ("plated", False, "镀层"),
        ("shape", "OVAL", "形状"),
        ("hole", "slot", "孔型"),
        ("drill_mm", 0.5, "钻孔"),
    ],
)
def test_each_anchor_property_is_compared(sample, key, value, label):
    design = Eprj3IO.read(sample[0])
    pattern = part("direct").pattern
    setattr(pattern.pads[-1], key, value)
    rows, failures = compare_pattern(design, "J1", pattern, read_identity(design, "J1"))
    assert rows[-1]["differences"] == [key]
    assert len(failures) == 1
    assert label in failures[0] and "J1.10" in failures[0]


def test_repeated_tab_id_preserves_every_row_and_exposes_missing_number(studio, sample):
    new = part("shift")
    new.pattern.pads[-1].number = "7"
    new.pattern.shields[-1] = "7"
    plan = propose(studio, studio.open_project(*sample), new)
    assert_refused(studio, plan, "J1.7")
    rows = plan["replacement"]["pattern_checks"]["new"]
    repeated = [p for p in rows if p["pin"] == "7"]
    assert len(rows) == 11 and len(repeated) == 2
    assert all("count" in p["differences"] for p in repeated)
    assert len({p["record"]["y"] for p in repeated}) == 2
    assert rows[-1]["pin"] == "10" and rows[-1]["record"] is None


@pytest.mark.parametrize(
    "key,value,detail",
    [
        ("mount", "vertical", "安装方式"),
        ("face", "+X", "插接方向"),
        ("datum", "unknown", "基准"),
        ("edge_cutouts", ["notch"], "切口"),
        ("slots", ["milling"], "开槽"),
        ("locators", ["pilot"], "定位孔"),
        ("family", "power-6+2-smt", "八焊盘"),
    ],
)
def test_unsupported_pattern_is_diagnostic_only(studio, sample, key, value, detail):
    new = part("direct")
    setattr(new.pattern, key, value)
    if key == "family":
        new.pattern.pads = new.pattern.pads[:8]
    assert_refused(studio, propose(studio, studio.open_project(*sample), new), detail)


def test_manual_or_corrected_record_is_always_read_only(studio, sample):
    draft = studio.open_project(*sample)
    for kind in ("manual", "mock", "json"):
        new = part("direct")
        new.source.kind = kind
        new.source.sha256 = new.source.image_sha256 = ""
        plan = propose(studio, draft, new)
        assert_refused(studio, plan, "Mock" if kind == "mock" else "只读", "review")
    new = part("shift")
    new.fields["reach"].corrected = 3.4
    assert_refused(studio, propose(studio, draft, new), "只读", "review")
    assert_refused(studio, propose(studio, draft, demo_record("direct")), "未确认", "review")


def test_stale_confirmation_hard_constraints_and_protected_tracks(studio, sample):
    draft = studio.open_project(*sample)
    old = propose(studio, draft, "direct")
    assert_refused(studio, propose(studio, draft, approved=False), "请先确认", "review")
    with pytest.raises(ValueError, match="失效"):
        confirm(studio, old)
    assert_refused(studio, propose(studio, draft, locked=["J1"]), "用户锁定")
    assert_refused(studio, propose(studio, draft, protected=["VBUS"]), "VBUS")
    assert_refused(
        studio, propose(studio, draft, text="只评估，J1 停产，保留外壳"), "仅评估", "review"
    )
    plan = propose(studio, draft)
    with pytest.raises(StalePlan, match="确认"):
        studio.confirm(plan["id"], approval_digest="0" * 64)
    assert not studio.root.exists()


def _move_trace(block):
    row = next(r for _, r in block.active("LINE") if r["netName"] == "VIN")
    row["endX"] = row["startX"]
    row["endY"] = row["startY"] + mm_to_pcb_mil(0.1)


def test_injected_copper_fault_in_writer_is_quarantined(studio, sample, monkeypatch):
    before = project_hash(sample[0])
    write = workflow.write_board_copy

    def inject(*args, **kwargs):
        project = write(*args, **kwargs)
        edit(project, _move_trace)
        return project

    monkeypatch.setattr(workflow, "write_board_copy", inject)
    plan = propose(studio, studio.open_project(*sample))
    with pytest.raises(StalePlan, match="工程文件不符"):
        confirm(studio, plan)
    folder = studio.root / plan["id"]
    receipt = json.loads((folder / "quarantine.json").read_bytes())
    assert not receipt["eligible"] and receipt["folder"] == "quarantine-local"
    assert not (folder / "local").exists()
    assert list((folder / receipt["folder"]).rglob("*.epcb2"))
    assert not studio.store.path.exists()
    with pytest.raises(ValueError):
        studio.review(plan["id"], "accept", "local")
    assert project_hash(sample[0]) == before


def test_trace_damage_after_readback_invalidates_acceptance(studio, sample):
    before = project_hash(sample[0])
    run = confirm(studio, propose(studio, studio.open_project(*sample)))
    project = run["candidates"]["local"]["project"]
    edit(project, _move_trace)
    report = audit_replacement(studio.root / run["id"])
    assert not report["passed"] and not report["byte_identical"] and not report["electrical_passed"]
    assert any("VIN" in s for s in report["issues"])
    assert any("离线核查" in s for s in report["issues"])
    recovered = Studio(studio.root)
    resumed = recovered.store.resume(run["id"])
    assert resumed["stale"] and resumed["evidence_error"]
    with pytest.raises(StalePlan):
        recovered.review(run["id"], "accept", "local", run["generation"])
    assert recovered.store.get(run["id"])["status"] == "pending"
    assert project_hash(sample[0]) == before


def test_tombstone_foreign_fields_and_attachment_preserved_and_verified(studio, sample, tmp_path):
    project = copytree(sample[0], tmp_path / sample[0].name)
    blob = bytes(range(256))
    (project / "opaque.bin").write_bytes(blob)

    def add_opaque(block):
        header = {"type": "ATTR", "id": "unrelated", "ticket": 1000}
        block.records.append(StreamRecord(header, None, True))
        instance(block, "J1")[1]["vendor_extension"] = {"literal": "a|||b", "n": 42}

    for kind in ("PCB", "SCH_PAGE"):
        edit(project, add_opaque, kind)
    before = project_hash(project)
    draft = studio.open_project(project, sample[1])
    run = confirm(studio, propose(studio, draft))
    folder = studio.root / run["id"]
    report = audit_replacement(folder)
    assert report["passed"] and report["attachments"]["opaque.bin"]
    assert all(v["tombstones"] == 1 for v in report["retention"].values())
    path = Path(run["candidates"]["local"]["project"])
    saved = Eprj3IO.read(path)._eprj3_source
    for kind in ("PCB", "SCH_PAGE"):
        assert instance(saved.main(kind), "J1")[1]["vendor_extension"]["literal"] == "a|||b"
    damaged = copytree(path, tmp_path / "fault" / path.name)
    (damaged / "opaque.bin").write_bytes(blob[::-1])
    edit(damaged, lambda block: instance(block, "J1")[1].pop("vendor_extension"))
    report = audit_replacement(folder, damaged)
    assert not report["passed"] and report["electrical_passed"] and not report["readback_passed"]
    assert any("记录越界修改" in s for s in report["issues"])
    assert any("opaque.bin" in s for s in report["issues"])
    assert project_hash(project) == before


@pytest.mark.parametrize("field", ["device", "native", "swap", "locked", "pad_net", "board_label"])
def test_bound_library_and_file_locks(studio, sample, tmp_path, field):
    path = copytree(sample[0], tmp_path / sample[0].name)
    if field == "device":
        source = Eprj3IO.read(path)._eprj3_source
        dev = instance(source.main("PCB"), "J1")[2]["Device"]
        for section, suffix in (("PCB", "*.epcb2"), ("SCH_PAGE", "*.esch2")):
            lib = next(b for b in source.docs[section] if b.uuid == dev)
            next(lib.active("META"))[1]["metadata"]["edaPersonaSignature"] = "b" * 64
            next(path.rglob(suffix)).write_bytes(
                serialize_document_blocks(source.docs[section]).encode()
            )
    else:

        def change(block):
            uid, body, attrs, _ = instance(block, "J1")
            if field == "native":
                body["attrs"]["Supplier Part"] = "C12345"
            elif field == "board_label":
                body["attrs"]["DeviceName"] = json.dumps({"name": "other", "uuid": attrs["Device"]})
            elif field == "swap":
                body["pinSwapInfo"].clear()
            elif field == "locked":
                body["locked"] = True
            else:
                next(
                    row
                    for k, row in block.active("PAD_NET")
                    if uid in k and row["padNet"] == "SHIELD"
                )["padNet"] = "GND"

        edit(path, change)
    before = project_hash(path)
    plan = propose(studio, studio.open_project(path, sample[1]))
    assert plan["id"] is None and plan["replacement"]["outcome"] == "blocked"
    assert plan["replacement"]["issues"] and not studio.root.exists()
    assert project_hash(path) == before


@pytest.mark.parametrize("bind", ["original", "shell", "record"])
def test_source_edits_invalidate_confirmation(studio, sample, tmp_path, bind):
    project = copytree(sample[0], tmp_path / sample[0].name)
    shell = tmp_path / "shell.json"
    shell.write_bytes(sample[1].read_bytes())
    record = tmp_path / "new.json"
    record.write_text(part("shift").model_dump_json(), encoding="utf8")
    plan = propose(studio, studio.open_project(project, shell), record)
    path = {"shell": shell, "original": project / "fixture.txt", "record": record}[bind]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(StalePlan):
        confirm(studio, plan)
    assert not studio.root.exists()


def test_center_limit_and_two_sides_and_incomplete_tolerances(studio, sample, tmp_path):
    path = tmp_path / "shell.json"
    shell = json.loads(sample[1].read_bytes())
    terms = shell["connector_checks"]["J1"]["tolerances_mm"]

    def attempt(delta):
        if delta is None:
            del terms["along"]
        else:
            terms["along"] = delta
        path.write_text(json.dumps(shell), encoding="utf8")
        return propose(studio, studio.open_project(sample[0], path))

    for delta in (0.069, 0.070):
        good = attempt(delta)
        assert good["id"]
        center = good["replacement"]["states"]["compensated"]["margins"]["center"]
        assert center["remaining_mm"] == pytest.approx(0.07 - delta)
    bad = attempt(0.071)
    assert not bad["id"] and any(
        i.get("shortfall_mm") == 0.001 for i in bad["replacement"]["issues"]
    )
    assert_refused(studio, attempt(None), "原壳公差", "review")
    with pytest.raises(ValueError, match="失效"):
        confirm(studio, good)


@pytest.mark.parametrize("tip,issued", [(6.401, True), (6.4, True), (6.399, False)])
def test_shoulder_full_stroke_boundary(studio, sample, tmp_path, tip, issued):
    shell = json.loads(sample[1].read_bytes())
    # Engagement 4 + wall/gap 2.2 + worst tolerances 0.1 + required reserve 0.1.
    shell["connector_checks"]["J1"]["min_tip_length_mm"] = tip
    path = tmp_path / "shell.json"
    path.write_text(json.dumps(shell), encoding="utf8")
    plan = propose(studio, studio.open_project(sample[0], path))
    shoulder = plan["replacement"]["states"]["compensated"]["margins"]["plug_shoulder"]
    assert shoulder["remaining_mm"] == pytest.approx(tip - 6.4)
    assert bool(plan["id"]) == issued
