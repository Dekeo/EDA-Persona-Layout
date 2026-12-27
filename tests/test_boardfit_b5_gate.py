"""Stress the B5 writing boundary without relying on the whole-project hash guard."""

import json
from copy import deepcopy
from pathlib import Path
from shutil import copytree

import pytest

from eda_persona_layout.boardfit import workflow
from eda_persona_layout.boardfit.b5_examples import B5_TEXT, demo_record, make_original
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.replacement import exchange_for, verify_exchange
from eda_persona_layout.boardfit.store import CheckpointDelayed, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.eda.anchored_port import read_anchor_pads
from eda_persona_layout.eda.eprj3 import EXT, Eprj3IO
from eda_persona_layout.eda.eprj3_stream import _Editor, serialize_document_blocks
from eda_persona_layout.eda.port_exchange import Exchange, instance, read_identity


def _prepare(studio, inputs):
    draft = studio.open_project(*inputs)
    plan = studio.plan_replacement(
        draft,
        B5_TEXT,
        ref="J1",
        old=demo_record("original", reviewed=True),
        new=demo_record("shift", reviewed=True),
        approve_scope=True,
    )
    assert plan["id"]
    return draft, plan


def _save(studio, plan):
    with format_edition(None):
        return studio.confirm(plan["id"], approval_digest=plan["approval_digest"])


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return make_original(tmp_path_factory.mktemp("test-source"))


@pytest.fixture(scope="module")
def pair(tmp_path_factory, original):
    studio = workflow.Studio(tmp_path_factory.mktemp("test-pair"))
    draft, plan = _prepare(studio, original)
    review = _save(studio, plan)
    project = Path(review["candidates"]["local"]["project"])
    return draft, plan["replacement"], project, studio.root / review["id"]


@pytest.mark.parametrize(
    "fault",
    [
        "descriptor_source",
        "descriptor_duplicate",
        "hidden_supplier",
        "duplicate_descriptor",
        "duplicate_link_sch",
        "duplicate_link_pcb",
        "swap_id",
        "primitives",
        "hidden_model",
        "channel",
        "mirrored",
        "numeric_angle",
        "layer_type",
    ],
)
def test_identity_cannot_be_masked_by_merged_attributes(original, fault):
    design = Eprj3IO.read(original[0])
    source = design._eprj3_source
    sch, board = source.main("SCH_PAGE"), source.main("PCB")
    uid, body, attrs, _ = instance(board, "J1")
    if fault == "descriptor_source":
        desc = json.loads(attrs["DeviceName"])
        body["attrs"]["DeviceName"] = json.dumps({**desc, "Supplier": "unexpected"})
    elif fault == "descriptor_duplicate":
        body["attrs"]["DeviceName"] = '{"source":"other",' + attrs["DeviceName"][1:]
    elif fault == "hidden_supplier":
        body["attrs"]["Supplier Part"] = "C1"
        _Editor(board).add("ATTR", {"parentId": uid, "key": "Supplier Part", "value": ""})
    elif fault == "duplicate_descriptor":
        for _ in range(2):
            _Editor(board).add(
                "ATTR", {"parentId": uid, "key": "DeviceName", "value": attrs["DeviceName"]}
            )
    elif fault == "duplicate_link_sch":
        tag = next(r for r in instance(sch, "R1")[3] if r["key"] == "Unique ID")
        tag["value"] = attrs["Unique ID"]
    elif fault == "duplicate_link_pcb":
        instance(board, "R1")[1]["attrs"]["Unique ID"] = attrs["Unique ID"]
    elif fault == "swap_id":
        body["pinSwapInfo"][uid + "e1"]["pinClass"] = "different"
    elif fault == "primitives":
        body["footprintPrimitives"] = False
    elif fault == "hidden_model":
        body["attrs"]["3D Model Title"] = "other"
    elif fault == "channel":
        body["attrs"]["Channel ID"] = instance(board, "R1")[2]["Channel ID"]
    elif fault == "mirrored":
        instance(sch, "J1")[1]["isMirror"] = True
    elif fault == "numeric_angle":
        body["angle"] = False
    else:
        body["layerId"] = True
    with pytest.raises(ValueError, match="J1"):
        read_anchor_pads(design, "J1", read_identity(design, "J1"))


@pytest.mark.parametrize(
    "fault",
    [
        "datum",
        "unit",
        "body",
        "minor",
        "extra_shape",
        "paste",
        "solder",
        "bool_layer",
        "bool_offset",
        "bool_radius",
        "dimension",
        "angle",
        "nan",
        "pin_center",
        "negative_pad",
        "missing_paste",
        "special",
    ],
)
def test_matching_but_invalid_libraries_cannot_pass(original, fault):
    design = Eprj3IO.read(original[0])
    identity = read_identity(design, "J1")
    for section in ("PCB", "SCH_PAGE"):
        blocks = design._eprj3_source.docs[section]
        fp = next(b for b in blocks if b.uuid == identity[section]["footprint"])
        canvas = next(fp.active("CANVAS"))[1]
        pad = next(row for _, row in fp.active("PAD") if row["num"] == "10")
        outline = next(p for _, p in fp.active("POLY") if p["layerId"] == 48)
        if fault == "datum":
            canvas["originX"] = 10
        elif fault == "unit":
            canvas["unit"] = "mm"
        elif fault == "body":
            outline["path"][4] += 3
        elif fault == "minor":
            outline["path"][0] += 1e-3
        elif fault == "extra_shape":
            _Editor(fp).add("POLY", deepcopy(outline), "unexpected")
        elif fault == "paste":
            pad["topPasteExpansion"] = 1
        elif fault == "missing_paste":
            del pad["bottomPasteExpansion"]
        elif fault == "solder":
            pad["bottomSolderExpansion"] = 5
        elif fault == "bool_layer":
            pad["layerId"] = True
        elif fault == "bool_offset":
            pad["padOffsetX"] = False
        elif fault == "bool_radius":
            pad["defaultPad"]["radius"] = False
        elif fault == "dimension":
            pad["defaultPad"]["width"] = True
        elif fault == "angle":
            pad["relativeAngle"] = False
        elif fault == "nan":
            pad["centerY"] = float("inf")
        elif fault == "pin_center":
            pad["centerX"] += 2
        elif fault == "negative_pad":
            pad["defaultPad"]["height"] = -5
        else:
            pad["specialPad"] = [{"layerId": 2}]
    with pytest.raises(ValueError, match="J1"):
        read_anchor_pads(design, "J1", identity)


def test_raw_pad_order_is_irrelevant_but_physical_ids_are_not(original):
    design = Eprj3IO.read(original[0])
    identity = read_identity(design, "J1")
    for section in ("PCB", "SCH_PAGE"):
        blocks = design._eprj3_source.docs[section]
        fp = next(b for b in blocks if b.uuid == identity[section]["footprint"])
        records = [r for r in fp.records if r.header["type"] == "PAD"]
        indices = [i for i, r in enumerate(fp.records) if r in records]
        for pos, record in zip(indices, reversed(records), strict=True):
            fp.records[pos] = record
    result = read_anchor_pads(design, "J1", identity)
    assert [p["pad_id"] for p in result] == [f"e{i}" for i in range(10, 0, -1)]


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("fixed", "原壳"),
        ("cavity", "原壳"),
        ("zones", "原壳"),
        ("label", "标注"),
        ("routing", "网络"),
        ("duplicate", "网络"),
        ("unrouted", "未布"),
        ("trace", "走线"),
        ("via", "过孔"),
        ("extension", "索引"),
        ("trace_extension", "属性"),
        ("loss", "索引"),
        ("bool", "索引"),
        ("attr_insert", "属性"),
        ("attr_style", "属性"),
        ("raw_type", "记录"),
    ],
)
def test_forward_audit_does_not_ignore_index_or_new_attributes(pair, fault, reason):
    draft, assessment, project, _ = pair
    before = Eprj3IO.read(draft.source)
    after = Eprj3IO.read(project)
    index = after._eprj3_source.index["metadata"][EXT]["metadata"]
    profile = index["enclosure_profile"]
    routing = index["routing"]
    pcb = after._eprj3_source.main("PCB")
    if fault == "fixed":
        profile["fixed_cavity"] = False
    elif fault == "cavity":
        profile["max_internal_height_mm"] += 5
    elif fault == "zones":
        profile["height_keepout_zones"].append({"name": "unknown"})
    elif fault == "label":
        next(v for v in index["silkscreen"] if v["ref"] == "J1" and v["kind"] == "designator")[
            "y"
        ] += 1
    elif fault == "routing":
        routing["routed_nets"].remove("VBUS")
    elif fault == "duplicate":
        routing["routed_nets"].append("VBUS")
    elif fault == "unrouted":
        routing["unrouted_pairs"].append(["J1", "R1"])
    elif fault == "trace":
        routing["tracks"][0]["width"] += 0.01
    elif fault == "via":
        routing["vias"][0]["drill"] += 0.01
    elif fault == "extension":
        routing["extra"] = {"private": "foreign"}
    elif fault == "trace_extension":
        routing["tracks"][0]["extra"] = True
    elif fault == "loss":
        before._eprj3_source.index["metadata"][EXT]["metadata"]["routing"]["extra"] = True
    elif fault == "bool":
        index["include_enclosure"] = int(index["include_enclosure"])
    elif fault == "raw_type":
        instance(pcb, "R1")[1]["locked"] = 0
    else:
        added = next(r for r in instance(pcb, "J1")[3] if r["key"] == "Manufacturer Part")
        if fault == "attr_insert":
            added["extra"] = {"unverified": True}
        else:
            added["keyVisible"] = True
    with pytest.raises(ValueError, match=reason):
        verify_exchange(before, after, draft.spec, assessment)


def test_disk_audit_reports_a_concrete_damaged_shell_profile(pair, tmp_path):
    _, _, project, root = pair
    damaged = copytree(project, tmp_path / project.name)
    file = next(damaged.glob("*.eprj3"))
    contents = json.loads(file.read_bytes())
    contents["metadata"][EXT]["metadata"]["enclosure_profile"]["wall_thickness_mm"] = 0.5
    file.write_text(json.dumps(contents, ensure_ascii=False), encoding="utf8")
    audit = audit_replacement(root, damaged)
    assert not audit["passed"] and not audit["byte_identical"] and not audit["readback_passed"]
    assert any("原壳" in x for x in audit["issues"])
    assert audit_replacement(root)["passed"]


@pytest.mark.parametrize("stage", ["writer", "summary", "journal"])
def test_unexpected_failures_before_durable_save_remain_ineligible(
    tmp_path, original, monkeypatch, stage
):
    studio = workflow.Studio(tmp_path / "trial")
    _, plan = _prepare(studio, original)
    before = project_hash(original[0])
    write = workflow.write_board_copy
    save = workflow.save

    def failed_writer(*args, **kwargs):
        write(*args, **kwargs)
        raise RuntimeError("writing engine interrupted")

    def failed_save(path, content, *args, **kwargs):
        if path.name == "comparison.json":
            raise OSError("summary interrupted")
        return save(path, content, *args, **kwargs)

    def failed_record(*args, **kwargs):
        raise OSError("journal interrupted")

    if stage == "writer":
        monkeypatch.setattr(workflow, "write_board_copy", failed_writer)
    elif stage == "summary":
        monkeypatch.setattr(workflow, "save", failed_save)
    else:
        monkeypatch.setattr(studio.store, "_record", failed_record)
    with pytest.raises((RuntimeError, OSError), match="interrupted"):
        _save(studio, plan)
    root = studio.root / plan["id"]
    assert not (root / "local").exists()
    report = json.loads((root / "quarantine.json").read_bytes())
    assert report["eligible"] is False and "interrupted" in report["reason"]
    assert list((root / report["folder"]).rglob("*.epcb2"))
    assert project_hash(original[0]) == before
    assert not workflow.Studio(studio.root).store.history_page()["reviews"]


def test_delayed_checkpoint_after_journal_commit_keeps_verified_copy(
    tmp_path, original, monkeypatch
):
    studio = workflow.Studio(tmp_path / "trial")
    _, plan = _prepare(studio, original)

    def delay(*args, **kwargs):
        raise OSError("interrupted")

    monkeypatch.setattr(studio.store, "_checkpoint", delay)
    with pytest.raises(CheckpointDelayed):
        _save(studio, plan)
    folder = studio.root / plan["id"]
    assert (folder / "local").is_dir() and not (folder / "quarantine.json").exists()
    restored = workflow.Studio(studio.root).store.resume(plan["id"])
    assert not restored["stale"] and restored["status"] == "pending"
    assert audit_replacement(folder)["passed"]


def _extend_index(project, fn):
    file = next(project.glob("*.eprj3"))
    raw = json.loads(file.read_bytes())
    fn(raw["metadata"][EXT]["metadata"])
    file.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf8")


def test_unknown_extensions_survive_on_index_and_unique_unchanged_copper(original, tmp_path):
    project = copytree(original[0], tmp_path / original[0].name)
    extra = {"samples": [True, 1, 0.1, "|||", "outer"], "tag": "opaque"}

    def rows(meta):
        route = meta["routing"]
        yield meta["enclosure_profile"]
        yield route
        for group in ("tracks", "vias"):
            yield next(r for r in route[group] if r["net"] not in {"VBUS", "CC1", "CC2"})

    def add(meta):
        for obj in rows(meta):
            obj["opaque"] = extra

    _extend_index(project, add)
    shell = tmp_path / "other-shell.json"
    data = json.loads(original[1].read_bytes())
    zone = {
        "name": "unoccupied",
        "bbox": {"min_x": 5.0, "min_y": 5.0, "max_x": 6.0, "max_y": 6.0},
        "max_height_mm": 6.0,
    }
    data["height_keepout_zones"] = [zone]
    shell.write_text(json.dumps(data), encoding="utf8")
    studio = workflow.Studio(tmp_path / "studio")
    before = project_hash(project)
    _, plan = _prepare(studio, (project, shell))
    review = _save(studio, plan)
    saved = Eprj3IO.read(review["candidates"]["local"]["project"])
    meta = saved._eprj3_source.index["metadata"][EXT]["metadata"]
    assert all(row["opaque"] == extra for row in rows(meta))
    assert meta["enclosure_profile"]["height_keepout_zones"] == [zone]
    report = audit_replacement(studio.root / review["id"])
    assert report["passed"] and report["readback_passed"]
    assert report["retention"]["PCB"]["index"]["after"]["nets"] == report["net_count"]
    assert project_hash(project) == before


@pytest.mark.parametrize(
    "fault,detail",
    [
        ("index-trace", "VBUS"),
        ("pcb-trace", "VBUS"),
        ("label", "标注"),
        ("label_missing", "标注"),
        ("nets", "网络"),
        ("label_type", "标注"),
    ],
)
def test_uncertain_edit_or_existing_index_contradiction_refused_before_copy(
    original, tmp_path, fault, detail
):
    project = copytree(original[0], tmp_path / original[0].name)

    def add(meta):
        if fault == "index-trace":
            for trace in meta["routing"]["tracks"]:
                if trace["net"] == "VBUS":
                    trace["extension"] = 1
        elif fault == "nets":
            meta["routing"]["routed_nets"].clear()
        else:
            labels = meta["silkscreen"]
            row = next(x for x in labels if x["kind"] == "designator" and x["ref"] == "J1")
            if fault == "label_missing":
                labels.remove(row)
            elif fault == "label_type":
                row["angle"] = False
            else:
                row["x"] += 3

    if fault == "pcb-trace":
        src = Eprj3IO.read(project)._eprj3_source
        for _, row in src.main("PCB").active("LINE"):
            if row.get("netName") == "VBUS":
                row["extension"] = 1
        next(project.rglob("*.epcb2")).write_bytes(
            serialize_document_blocks(src.docs["PCB"]).encode()
        )
    else:
        _extend_index(project, add)
    before = project_hash(project)
    studio = workflow.Studio(tmp_path / "studio")
    plan = studio.plan_replacement(
        studio.open_project(project, original[1]),
        B5_TEXT,
        ref="J1",
        old=demo_record("original", reviewed=True),
        new=demo_record("shift", reviewed=True),
        approve_scope=True,
    )
    assert plan["id"] is None and not studio._plans and not studio.root.exists()
    assert plan["replacement"]["outcome"] == "blocked"
    assert any(detail in i["message"] for i in plan["replacement"]["issues"])
    assert project_hash(project) == before


@pytest.mark.parametrize("key", ["anchored", "synthetic_fixture"])
def test_cannot_bypass_the_fixture_gate_with_an_altered_mode_bit(pair, key):
    draft, assessment, project, _ = pair
    other = deepcopy(assessment)
    other[key] = False
    with pytest.raises(ValueError, match="合成"):
        exchange_for(other)
    with pytest.raises(ValueError, match="合成"):
        verify_exchange(draft.design, Eprj3IO.read(project), draft.spec, other)


def test_plain_exchange_cannot_use_the_extended_writer(original):
    design = Eprj3IO.read(original[0])
    with pytest.raises(ValueError, match="固定脚"):
        Exchange("J1", "BF-1000", "BF-1002", 3.3).check_source(design)


@pytest.mark.parametrize("suffix", ["eprj3", "epcb2", "esch2", "ecfg"])
def test_json_duplicate_names_are_not_silently_erased_by_reencoding(original, tmp_path, suffix):
    project = copytree(original[0], tmp_path / original[0].name)
    file = next(project.rglob(f"*.{suffix}"))
    data = file.read_bytes()
    # A name repeated with escaping is still the same JSON property.
    extension = b'"opaque":{"key":2,"ke\\u0079":1},'
    if suffix == "eprj3":
        data = data.replace(b"{", b"{" + extension, 1)
    else:
        data = data.replace(b"||{", b"||{" + extension, 1)
    assert extension in data
    file.write_bytes(data)
    before = project_hash(project)
    studio = workflow.Studio(tmp_path / "trial")
    with pytest.raises(ValueError, match="重复.*key"):
        studio.open_project(project, original[1])
    assert project_hash(project) == before and not studio.root.exists()


@pytest.mark.parametrize("section", ["PCB", "SCH_PAGE", "FOOTPRINT", "SYMBOL"])
def test_active_identity_ambiguity_must_not_be_confused_with_a_tombstone(original, section):
    design = Eprj3IO.read(original[0])
    source = design._eprj3_source
    identity = read_identity(design, "J1")
    if section in ("FOOTPRINT", "SYMBOL"):
        uuid = identity["SCH_PAGE"][section.lower()]
        documents = [next(b for b in source.docs[s] if b.uuid == uuid) for s in ("PCB", "SCH_PAGE")]
    else:
        documents = [source.main(section)]
    for doc in documents:
        a, b = [r for r in doc.records if r.header["type"] == "ATTR" and r.body][:2]
        b.header["id"] = a.header["id"]
    with pytest.raises(ValueError, match="ID 重复"):
        read_anchor_pads(design, "J1", identity)


@pytest.mark.parametrize("override", [0.10000001, 0.4, 1])
def test_fixture_center_limit_cannot_be_relaxed_by_generic_request(original, tmp_path, override):
    studio = workflow.Studio(tmp_path / "studio")
    before = project_hash(original[0])
    draft, current = _prepare(studio, original)
    with pytest.raises(ValueError, match="B5.*0.1"):
        studio.plan_replacement(
            draft,
            B5_TEXT,
            ref="J1",
            old=demo_record("original", reviewed=True),
            new=demo_record("shift", reviewed=True),
            approve_scope=True,
            tolerance=override,
        )
    assert current["id"] not in studio._plans and not studio.root.exists()
    assert project_hash(original[0]) == before


@pytest.mark.parametrize("stage", ["writer", "readback"])
@pytest.mark.parametrize("override", [0.10000001, 0.4, 1, True, None])
def test_fixture_center_limit_independent_of_plan_flags_and_saved_pose(pair, stage, override):
    draft, info, candidate, _ = pair
    altered = deepcopy(info)
    altered["threshold_mm"] = override
    with pytest.raises(ValueError, match="B5.*0.1"):
        if stage == "writer":
            exchange_for(altered)
        else:
            verify_exchange(
                draft.design, Eprj3IO.read(candidate), draft.spec, altered, zones=draft.zones
            )


def test_tighter_limit_propagates_without_reverting_to_demo_default(original, tmp_path):
    studio = workflow.Studio(tmp_path / "studio")
    draft = studio.open_project(*original)
    plan = studio.plan_replacement(
        draft,
        B5_TEXT,
        ref="J1",
        old=demo_record("original", reviewed=True),
        new=demo_record("shift", reviewed=True),
        approve_scope=True,
        tolerance=0.08,
    )
    assert plan["id"] and plan["tolerance_mm"] == plan["replacement"]["threshold_mm"] == 0.08
    assert plan["replacement"]["outcome"] == "compensated"
    assert plan["replacement"]["delta_mm"] == [0, -0.35]
    saved = _save(studio, plan)
    audit = audit_replacement(studio.root / saved["id"])
    assert audit["passed"] and audit["measured"]["center_limit_mm"] == 0.08
    assert audit["worst_remaining_mm"] == pytest.approx(0.03)


def test_approval_cannot_cover_disagreeing_board_and_exchange_limits(original, tmp_path):
    studio = workflow.Studio(tmp_path / "studio")
    before = project_hash(original[0])
    _, visible = _prepare(studio, original)
    plan = studio._plans[visible["id"]][1]
    # A recomputed digest alone must not hide a discrepancy between the two checks.
    plan["tolerance_mm"] = 0.4
    plan["approval_digest"] = digest({k: v for k, v in plan.items() if k != "approval_digest"})
    with pytest.raises(ValueError, match="对中限值不一致"):
        _save(studio, plan)
    assert not studio._plans and not studio.root.exists()
    assert project_hash(original[0]) == before
