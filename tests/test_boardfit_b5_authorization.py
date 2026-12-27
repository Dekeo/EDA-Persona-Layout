"""Exercise the literal brief through consent, isolated writing and disk audit."""

import json
from copy import deepcopy
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace

import pytest

from eda_persona_layout.boardfit.b5_examples import make_original
from eda_persona_layout.boardfit.b5_review import fixture_pair, rank_fixture, select_fixture
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.replacement import exchange_for, verify_exchange
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.boardfit.verification import save as save_record
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.core.units import mm_to_pcb_mil
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import serialize_document_blocks
from eda_persona_layout.eda.port_exchange import instance
from eda_persona_layout.llm.local_gguf import LocalGGUF
from eda_persona_layout.web.b5_workspace import B5Workspace, review_view

FIXED = "J1已停产，只能原位换型并沿用壳体"
READ_ONLY = "J1停产了，只出报告"
BOUNDED = "开孔位置不变，J1 位移不超过 0.320 mm"


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    with format_edition(None):
        yield make_original(tmp_path_factory.mktemp("auth-source"))


def plan(studio, draft, text, key="direct"):
    return studio.plan_replacement(draft, text, ref="J1", **fixture_pair(key), approve_scope=True)


def confirm(studio, preview):
    with format_edition(None):
        return studio.confirm(preview["id"], approval_digest=preview["approval_digest"])


@pytest.fixture(scope="module")
def saved(original, tmp_path_factory):
    studio = Studio(tmp_path_factory.mktemp("signed"))
    draft = studio.open_project(*original)
    preview = plan(studio, draft, FIXED)
    run = confirm(studio, preview)
    return draft, preview, studio.root / run["id"], Path(run["candidates"]["local"]["project"])


@pytest.mark.parametrize("text", [FIXED, READ_ONLY, FIXED + "，这次只出报告"])
def test_studio_supersedes_earlier_permission(original, tmp_path, text):
    studio = Studio(tmp_path / "trial")
    draft = studio.open_project(*original)
    old = plan(studio, draft, BOUNDED, "shift")
    denied = plan(studio, draft, text, "shift")
    assert not denied["id"] and "approval_digest" not in denied
    with pytest.raises(ValueError, match="失效"):
        confirm(studio, old)
    if "报告" in text:
        direct = plan(studio, draft, text)
        assert not direct["id"] and "approval_digest" not in direct
        assert direct["replacement"]["approved_scope"] is False
        assert direct["replacement"]["states"]["direct"]["ok"]
    assert not studio._plans and not studio.root.exists()
    assert project_hash(draft.source) == draft.source_hash


@pytest.mark.parametrize(
    "change", ["missing", "null", "bool", "readonly", "instruction", "target", "protection", "pose"]
)
def test_recomputed_plan_digest_is_not_confirmation(original, tmp_path, change):
    studio = Studio(tmp_path / "trial")
    preview = plan(studio, studio.open_project(*original), FIXED)
    stored = studio._plans[preview["id"]]
    item = stored[1]
    scope = item["replacement"]["scope"]
    if change == "missing":
        del scope["max_shift_mm"]
    elif change == "null":
        scope["max_shift_mm"] = None
    elif change == "bool":
        scope["max_shift_mm"] = False
    elif change == "readonly":
        scope["preview_only"] = True
    elif change == "instruction":
        item["instruction"] = READ_ONLY
    elif change == "target":
        item["replacement"]["ref"] = "S1"
    elif change == "protection":
        item["protected_nets"] = []
    else:
        stored[4]["J1"]["y"] -= 0.35
    item["approval_digest"] = digest({k: v for k, v in item.items() if k != "approval_digest"})
    with pytest.raises(ValueError, match="约束|确认|位移|合成"):
        confirm(studio, item)
    assert not studio._plans and not studio.root.exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_shift_mm", "drop"),
        ("max_shift_mm", None),
        ("max_shift_mm", 1),
        ("max_shift_mm", False),
        ("preview_only", "drop"),
        ("preview_only", True),
        ("preview_only", 0),
        ("allowed", []),
        ("user_locked", True),
    ],
)
def test_writer_and_reader_reject_partial_or_modified_constraints(saved, field, value):
    draft, preview, _, project = saved
    info = deepcopy(preview["replacement"])
    if value == "drop":
        del info["scope"][field]
    else:
        info["scope"][field] = value
    with pytest.raises(ValueError, match="位移|只读|约束"):
        exchange_for(info)
    with pytest.raises(ValueError, match="位移|只读|约束"):
        verify_exchange(draft.design, Eprj3IO.read(project), draft.spec, info)


def test_exact_frozen_brief_and_zero_recorded_on_disk(saved):
    draft, preview, folder, project = saved
    audit = audit_replacement(folder)
    assert audit["passed"] and audit["original_unchanged"]
    assert audit["travel_mm"] == audit["max_shift_mm"] == 0
    assert audit["displacement_mm"] == 0
    assert audit["preview_only"] is False
    data = json.loads((folder / "constraints.json").read_bytes())
    assert data["approval_digest"] == preview["approval_digest"]
    assert data["authorization"]["instruction"] == FIXED
    assert data["authorization"]["max_shift_mm"] == 0
    assert data["authorization"]["ref"] == "J1"
    assert data["authorization"]["model"] == "BF-1001"
    assert project_hash(draft.source) == draft.source_hash
    pos = Eprj3IO.read(project).get_component("J1").pcb_pos
    assert pos == Eprj3IO.read(draft.source).get_component("J1").pcb_pos


@pytest.mark.parametrize("dx,dy", [(0, -0.35), (0.000000001, -0.000000001)])
def test_read_disk_even_when_diff_or_display_would_hide_motion(saved, tmp_path, dx, dy):
    draft, preview, folder, project = saved
    path = copytree(project, tmp_path / project.name)
    design = Eprj3IO.read(path)
    source = design._eprj3_source
    part = instance(source.main("PCB"), "J1")[1]
    pos = design.get_component("J1").pcb_pos
    part.update(x=mm_to_pcb_mil(pos.x + dx), y=mm_to_pcb_mil(pos.y + dy))
    next(path.rglob("*.epcb2")).write_bytes(serialize_document_blocks(source.docs["PCB"]).encode())
    actual = Eprj3IO.read(path)
    assert actual.get_component("J1").pcb_pos != pos
    with pytest.raises(ValueError, match="位移上限"):
        verify_exchange(draft.design, actual, draft.spec, preview["replacement"])
    audit = audit_replacement(folder, path)
    assert not audit["passed"] and not audit["readback_passed"]
    assert any("位移上限" in reason for reason in audit["issues"])
    assert audit_replacement(folder)["passed"]


def test_tiny_second_axis_crosses_nonzero_limit_before_display_rounding(original, tmp_path):
    studio = Studio(tmp_path / "trial")
    draft = studio.open_project(*original)
    run = confirm(studio, plan(studio, draft, BOUNDED, "shift"))
    folder = studio.root / run["id"]
    exact = audit_replacement(folder)
    assert exact["passed"] and exact["travel_mm"] == 0.320
    project = Path(run["candidates"]["local"]["project"])
    path = copytree(project, tmp_path / "diagonal" / project.name)
    design = Eprj3IO.read(path)
    source = design._eprj3_source
    part = instance(source.main("PCB"), "J1")[1]
    part["x"] = mm_to_pcb_mil(design.get_component("J1").pcb_pos.x + 0.000001)
    next(path.rglob("*.epcb2")).write_bytes(serialize_document_blocks(source.docs["PCB"]).encode())
    rejected = audit_replacement(folder, path)
    assert not rejected["passed"] and not rejected["readback_passed"]
    assert rejected["travel_mm"] > rejected["max_shift_mm"] == 0.320
    assert round(rejected["travel_mm"], 8) == 0.320
    assert any("位移上限" in reason for reason in rejected["issues"])
    assert audit_replacement(folder)["passed"]


def test_explicit_copy_permission_and_absent_numeric_limit_survive_readback(original, tmp_path):
    studio = Studio(tmp_path / "trial")
    draft = studio.open_project(*original)
    wording = "按键位置不变。请生成报告，并允许在新副本中为 J1 换型。"
    preview = plan(studio, draft, wording, "shift")
    auth = preview["replacement"]["authorization"]
    assert auth["max_shift_mm"] is None and auth["preview_only"] is False
    run = confirm(studio, preview)
    audit = audit_replacement(studio.root / run["id"])
    assert audit["passed"] and audit["original_unchanged"]
    assert audit["travel_mm"] == 0.35 and audit["max_shift_mm"] is None


def test_model_claiming_unrestricted_movement_cannot_approve(original, tmp_path, monkeypatch):
    fake = LocalGGUF("test", "a" * 64, None, None, None)
    reply = {
        "ref": "J1",
        "replacement_reason": "停产",
        "keep_quote": "",
        "keep_shell": False,
        "keep_mounts": False,
        "keep_buttons": False,
        "keep_windows": False,
        "movement_quote": "",
        "movement": "仅接口",
        "traces_quote": "",
        "protect_nets": [],
        "traces": "必要走线",
        "preview_quote": "",
        "preview_only": False,
    }
    monkeypatch.setattr(
        fake,
        "chat_structured",
        lambda *args: SimpleNamespace(content=json.dumps(reply), model="test", latency_ms=1),
    )
    studio = Studio(tmp_path / "trial", fake)
    draft = studio.open_project(*original)
    for text, key in ((FIXED, "shift"), (READ_ONLY, "direct"), (FIXED + "，只读", "direct")):
        ranked = rank_fixture(studio, draft, text, use_model=True)
        advice = ranked["advice"]
        assert advice["status"] == "observed" and advice["differences"]
        assert not advice["can_approve"]
        with pytest.raises(ValueError):
            select_fixture(studio, draft, ranked, key, approve_scope=True)
        assert not studio._plans and not studio.root.exists()


def session(view):
    return {key: view[key] for key in ("session", "revision")}


def rerank(desk, view, text):
    return desk.handle(
        "b5-rank", {**session(view), "text": text, "protected": [], "use_model": False}
    )


def choose(desk, view, key):
    return desk.handle(
        "b5-preview",
        {
            **session(view),
            "review_digest": view["ranking"]["review_digest"],
            "key": key,
            "approve_scope": True,
        },
    )


def save(desk, view, plan):
    with format_edition(None):
        return desk.handle(
            "b5-save",
            {
                **session(view),
                "id": plan["id"],
                "approval_digest": plan["approval_digest"],
            },
        )


@pytest.mark.parametrize("text", [FIXED, READ_ONLY, FIXED + "，只出报告"])
def test_replay_after_edit_and_new_explicit_permission(tmp_path, text):
    desk = B5Workspace(tmp_path / "workspace")
    opened = desk.handle("b5-open", {})
    old = choose(desk, opened, "shift")
    revised = rerank(desk, opened, text)
    for view in (opened, revised):
        with pytest.raises(ValueError):
            save(desk, view, old)
    with pytest.raises(ValueError):
        choose(desk, revised, "shift")
    if "报告" in text:
        with pytest.raises(ValueError):
            choose(desk, revised, "direct")
    trial = desk.handle(
        "b5-sample",
        {
            **session(revised),
            "key": "shift",
            "um": None,
            "review_digest": revised["ranking"]["review_digest"],
        },
    )
    assert not trial["sample"]["writable"] and "id" not in trial
    if "原位" in text:
        assert trial["sample"]["status"] == "blocked"
        assert any("上限" in s for s in trial["sample"]["reasons"])
    assert not desk.studio._plans and not list(desk.studio.root.glob("*/local"))
    allowed = rerank(desk, revised, BOUNDED)
    with pytest.raises(ValueError):
        save(desk, allowed, old)
    fresh = choose(desk, allowed, "shift")
    assert fresh["approval_digest"] != old["approval_digest"]
    assert fresh["delta_mm"] == [0, -0.32]
    result = save(desk, allowed, fresh)
    assert result["audit"]["passed"] and result["audit"]["original_unchanged"]
    assert result["audit"]["travel_mm"] == result["audit"]["max_shift_mm"] == 0.32
    assert result["audit"]["measured"]["center_limit_mm"] == 0.1
    assert len(list(desk.studio.root.glob("*/local"))) == 1


def test_refresh_keeps_latest_scope_but_drops_preview_and_approval(tmp_path):
    desk = B5Workspace(tmp_path / "workspace")
    view = desk.handle("b5-open", {})
    old = choose(desk, view, "shift")
    refreshed = desk.handle("b5-refresh", session(view))
    assert refreshed["revision"] != view["revision"]
    assert refreshed["ranking"]["review_digest"] == view["ranking"]["review_digest"]
    assert not desk.studio._plans
    for page in (view, refreshed):
        with pytest.raises(ValueError):
            save(desk, page, old)
    restricted = rerank(desk, refreshed, FIXED + "，仅分析，不写入")
    again = desk.handle("b5-refresh", session(restricted))
    assert again["ranking"]["scope"]["preview_only"] is True
    assert again["ranking"]["scope"]["max_shift_mm"] == 0
    for key in ("direct", "shift"):
        with pytest.raises(ValueError, match="只读"):
            choose(desk, again, key)
    assert not desk.studio._plans and not list(desk.studio.root.glob("*/local"))


def test_save_rechecks_session_even_if_ranking_is_replaced_in_memory(tmp_path):
    desk = B5Workspace(tmp_path / "workspace")
    view = desk.handle("b5-open", {})
    old = choose(desk, view, "shift")
    current = desk.sessions[view["session"]]
    # A different, internally consistent comparison must not authorize this preview.
    current.ranking = rank_fixture(Studio(tmp_path / "other"), current.draft, READ_ONLY)
    with pytest.raises(ValueError, match="比选|只读"):
        save(desk, view, old)
    assert not desk.studio._plans and not list(desk.studio.root.glob("*/local"))


@pytest.mark.parametrize("extra", [{}, {"use_model": False, "preview_only": False}])
def test_even_a_malformed_revised_brief_revokes_the_previous_plan(tmp_path, extra):
    desk = B5Workspace(tmp_path / "workspace")
    opened = desk.handle("b5-open", {})
    old = choose(desk, opened, "shift")
    with pytest.raises(ValueError, match="字段"):
        desk.handle("b5-rank", {**session(opened), "text": READ_ONLY, "protected": [], **extra})
    with pytest.raises(StalePlan):
        save(desk, opened, old)
    with pytest.raises(StalePlan):
        choose(desk, opened, "direct")
    assert not desk.studio._plans and not list(desk.studio.root.glob("*/local"))


@pytest.mark.parametrize("wording", [FIXED, READ_ONLY, "J1停产，禁止更换J1"])
def test_even_matching_digests_do_not_override_literal_instruction(saved, wording):
    draft, preview, _, project = saved
    info = deepcopy(preview["replacement"])
    auth = info["authorization"]
    # Emulate an inconsistent producer that omitted a hard constraint before
    # computing its digests. Each reader still has to interpret the brief.
    info["scope"]["max_shift_mm"] = None
    auth.update(instruction=wording, max_shift_mm=None, scope_digest=digest(info["scope"]))
    info["authorization_digest"] = digest(auth)
    with pytest.raises(ValueError, match="原文|约束"):
        exchange_for(info)
    with pytest.raises(ValueError, match="原文|约束"):
        verify_exchange(draft.design, Eprj3IO.read(project), draft.spec, info)


@pytest.mark.parametrize("change", ["remove", "loosen", "drop_veto", "rename_target"])
def test_modified_disk_consent_cannot_be_accepted(original, tmp_path, change):
    studio = Studio(tmp_path / "trial")
    draft = studio.open_project(*original)
    run = confirm(studio, plan(studio, draft, FIXED))
    folder = studio.root / run["id"]
    record = folder / "constraints.json"
    data = json.loads(record.read_bytes())
    if change == "remove":
        del data["authorization"]
    elif change == "loosen":
        data["authorization"]["max_shift_mm"] = None
    elif change == "drop_veto":
        del data["authorization"]["preview_only"]
    else:
        data["authorization"]["ref"] = "S1"
    save_record(record, data)
    with pytest.raises(StalePlan, match="约束"):
        audit_replacement(folder)
    view = review_view(studio, run["id"])
    assert view["stale"] and not view["audit"]["passed"]
    with pytest.raises(StalePlan, match="约束"):
        studio.review(run["id"], "accept", "local", run["generation"])
    assert project_hash(draft.source) == draft.source_hash


def test_earlier_evidence_without_literal_consent_is_read_only(original, tmp_path, monkeypatch):
    studio = Studio(tmp_path / "trial")
    draft = studio.open_project(*original)
    publish = studio.store.publish

    def publish_old_format(run):
        # Generate a separate, internally consistent legacy review on the test
        # fixture. It predates the additional consent fields in both records.
        folder = studio.root / run["id"]
        record = folder / "constraints.json"
        evidence = run.pop("evidence")
        data = json.loads(record.read_bytes())
        del data["authorization"], data["approval_digest"]
        item = run["plan"]
        del item["replacement"]["authorization"], item["replacement"]["authorization_digest"]
        del item["approval_digest"]
        item["approval_digest"] = digest(item)
        evidence["plan.json"] = save_record(folder / "plan.json", item)
        evidence["constraints.json"] = save_record(record, data)
        evidence["comparison.json"] = save_record(folder / "comparison.json", run)
        run["evidence"] = evidence
        return publish(run)

    monkeypatch.setattr(studio.store, "publish", publish_old_format)
    run = confirm(studio, plan(studio, draft, BOUNDED, "shift"))
    folder = studio.root / run["id"]
    frozen = (folder / "constraints.json").read_bytes()
    result = audit_replacement(folder)
    assert not result["passed"] and result["travel_mm"] == 0.32
    assert result["unconfirmed_limits"]["max_shift_mm"] == 0.32
    assert "max_shift_mm" not in result and "approval_digest" not in result
    assert any("只读" in issue for issue in result["issues"])
    assert review_view(studio, run["id"])["stale"]
    with pytest.raises(StalePlan, match="只读"):
        studio.review(run["id"], "accept", "local", run["generation"])
    assert (folder / "constraints.json").read_bytes() == frozen
    assert project_hash(draft.source) == draft.source_hash
