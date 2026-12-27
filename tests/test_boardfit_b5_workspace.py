"""B5 action boundaries, persisted sessions and the independent local ruler."""

import json
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest

from eda_persona_layout.boardfit.b5_examples import B5_TEXT
from eda_persona_layout.boardfit.b5_reference import panel_example, panel_measurement
from eda_persona_layout.boardfit.b5_survey_view import load_catalogue
from eda_persona_layout.boardfit.store import StalePlan, project_hash
from eda_persona_layout.boardfit.verification import format_edition
from eda_persona_layout.web.b5_workspace import B5Workspace
from eda_persona_layout.web.server import create_server


@pytest.fixture
def desk(tmp_path):
    with format_edition(None):
        yield B5Workspace(tmp_path / "work")


def sid(opened):
    return {k: opened[k] for k in ("session", "revision")}


def preview(desk, opened, key="shift", **extra):
    return desk.handle(
        "b5-preview",
        {
            **sid(opened),
            "review_digest": opened["ranking"]["review_digest"],
            "key": key,
            "approve_scope": True,
            **extra,
        },
    )


def save(desk, opened, plan):
    return desk.handle(
        "b5-save", {**sid(opened), "id": plan["id"], "approval_digest": plan["approval_digest"]}
    )


def state(view):
    return {"id": view["id"], "generation": view["generation"]}


def test_measurement_plate_is_pure_and_agrees_with_real_file_readback(desk):
    intro = desk.handle("b5-catalogue", {})
    source = intro["intro"]
    assert source["origin"] == "synthetic" and source["writable"] is False
    assert source["states"]["direct"]["ok"] is False
    assert source["states"]["aligned"]["ok"] is True
    assert not desk.studio.root.exists()
    assert desk.handle("b5-history", {})["reviews"] == []
    opened = desk.handle("b5-open", {})
    trial = next(v for v in opened["ranking"]["candidates"] if v["key"] == "shift")
    for name, label in (("direct", "direct"), ("aligned", "compensated"), ("original", "original")):
        for value in ("origin_mm", "margins", "slot_size_mm", "center_mm", "insertion"):
            assert source["states"][name][value] == trial["states"][label][value]
    assert not desk.studio._plans
    assert not list(desk.studio.root.glob("*/local"))
    before = opened["ranking"]["scope"]["source_hash"]
    copy = desk.handle("b5-inspect", {"raw": json.dumps(opened["example"])})
    assert not copy["writable"] and copy["states"] == source["states"]
    refused = desk.handle("b5-decline", sid(opened))
    assert refused["source_unchanged"] and not refused["copy_created"]
    assert not desk.sessions and not desk.studio._plans
    assert project_hash(next(desk.studio.root.rglob("*.eprj3")).parent) == before
    with pytest.raises(StalePlan):
        preview(desk, opened)


@pytest.mark.parametrize("forged", [None, 1, "true", [], {"approved": True}, False])
def test_explicit_boolean_only(desk, forged):
    opened = desk.handle("b5-open", {})
    with pytest.raises(ValueError, match="先确认"):
        preview(desk, opened, approve_scope=forged)
    assert not desk.studio._plans


def test_no_plans_for_sources_from_catalogue_or_unresolved_evidence(desk):
    catalog = desk.handle("b5-catalogue", {})["survey"]
    assert all(not row["write_allowed"] for row in catalog["items"] + catalog["pairs"])
    opened = desk.handle("b5-open", {})
    for key in [v["code"] for v in catalog["items"]] + ["unknown", "mismatch", "shoulder", "tall"]:
        with pytest.raises(ValueError, match="硬约束"):
            preview(desk, opened, key)
        assert not desk.studio._plans
    with pytest.raises(ValueError, match="字段"):
        desk.handle("b5-open", {"path": str(desk.studio.root)})
    with pytest.raises(ValueError, match="字段"):
        preview(desk, opened, project="./supplied")
    for field in ("threshold_mm", "tolerance", "tolerance_mm"):
        with pytest.raises(ValueError, match="字段"):
            preview(desk, opened, **{field: 0.4})
        assert not desk.studio._plans
    with pytest.raises(StalePlan):
        preview(desk, opened, review_digest="0" * 64)
    assert not list(desk.studio.root.glob("*/local"))


def test_readonly_trials_reject_browser_metrics_pending_preview_and_expired_rank(desk):
    opened = desk.handle("b5-open", {})
    body = {
        **sid(opened),
        "key": "shift",
        "um": None,
        "review_digest": opened["ranking"]["review_digest"],
    }
    row = desk.handle("b5-sample", body)
    assert row["sample"]["um"] == -350
    assert row["info"]["writable"] is row["sample"]["writable"] is False
    assert desk.handle("b5-sample", dict(body, um=-300))["sample"]["status"] == "review"
    for change in (
        {"um": True},
        {"key": "C2688790"},
        {"key": "shoulder"},
        {"metrics": {}},
        {"um": -299.1},
    ):
        with pytest.raises(ValueError):
            desk.handle("b5-sample", {**body, **change})
    with pytest.raises(StalePlan):
        desk.handle("b5-sample", dict(body, review_digest="0" * 64))
    assert not desk.studio._plans and not list(desk.studio.root.glob("*/local"))
    plan = preview(desk, opened)
    with pytest.raises(StalePlan, match="预览"):
        desk.handle("b5-sample", body)
    assert desk.handle("b5-discard", {**sid(opened), "id": plan["id"]})["discarded"]
    desk.handle("b5-rank", {**sid(opened), "text": B5_TEXT, "protected": [], "use_model": False})
    with pytest.raises(StalePlan):
        desk.handle("b5-sample", body)
    assert not desk.studio._plans


def test_new_ranking_and_decline_invalidate_every_pending_preview(desk):
    opened = desk.handle("b5-open", {})
    plan = preview(desk, opened)
    options = {**sid(opened), "text": B5_TEXT, "protected": ["VBUS"], "use_model": False}
    ranked = desk.handle("b5-rank", options)
    assert ranked["session"] == opened["session"] and ranked["revision"] != opened["revision"]
    assert "VBUS" in ranked["ranking"]["scope"]["protected_nets"]
    assert not desk.studio._plans
    with pytest.raises(StalePlan):
        save(desk, opened, plan)
    with pytest.raises(ValueError, match="硬约束"):
        preview(desk, ranked, "shift")
    direct = preview(desk, ranked, "direct")
    desk.handle("b5-decline", sid(ranked))
    with pytest.raises(StalePlan):
        save(desk, ranked, direct)
    assert not desk.studio._plans and not desk.sessions
    assert not list(desk.studio.root.glob("*/local"))


def test_failed_rerank_drops_previous_scope_even_with_same_revision(desk):
    opened = desk.handle("b5-open", {})
    plan = preview(desk, opened)
    with pytest.raises(ValueError, match="离线模型"):
        desk.handle("b5-rank", {**sid(opened), "text": B5_TEXT, "protected": [], "use_model": True})
    with pytest.raises(StalePlan):
        preview(desk, opened)
    with pytest.raises(StalePlan):
        save(desk, opened, plan)
    assert not desk.studio._plans


def test_confirmation_is_single_use_and_scoped_to_review(desk):
    a, b = (desk.handle("b5-open", {}) for _ in range(2))
    pa = preview(desk, a)
    pb = preview(desk, b)
    with pytest.raises(StalePlan):
        save(desk, b, pa)
    assert desk.handle("b5-discard", {**sid(a), "id": pa["id"]})["discarded"]
    with pytest.raises(StalePlan):
        save(desk, a, pa)
    with pytest.raises(ValueError):
        save(desk, b, {**pb, "approval_digest": "0" * 64})
    with pytest.raises(StalePlan):
        save(desk, b, pb)
    assert not list(desk.studio.root.glob("*/local"))


def test_restart_accept_reopen_and_rollback_keep_copper_on_disk(desk):
    opened = desk.handle("b5-open", {})
    plan = preview(desk, opened)
    run = save(desk, opened, plan)
    assert run["status"] == "pending" and not run["stale"]
    assert run["baseline_hash"] == run["active_hash"] == opened["ranking"]["scope"]["source_hash"]
    assert run["audit"]["passed"] and run["audit"]["changed_nets"] == ["CC1", "CC2", "VBUS"]
    assert len(run["after"]["pads"]["J1"]) == 10
    assert run["before"]["copper"]["tracks"] != run["after"]["copper"]["tracks"]
    assert all(r["status"] == "not_run" for r in run["formats"] + run["before_formats"])
    with pytest.raises(StalePlan):
        save(desk, opened, plan)
    with pytest.raises((ValueError, StalePlan)):
        desk.handle("b5-copy", state(run))
    reopened = B5Workspace(desk.studio.root)
    assert reopened.handle("b5-history", {})["reviews"][0]["id"] == run["id"]
    with pytest.raises(StalePlan):
        reopened.handle("b5-review", dict(state(run), action="accept", generation=False))
    accept = reopened.handle("b5-review", dict(state(run), action="accept"))
    assert accept["active_hash"] == run["audit"]["observed_hash"]
    with pytest.raises(StalePlan):
        desk.handle("b5-review", dict(state(run), action="reject"))
    editable = reopened.handle("b5-copy", state(accept))
    assert editable["rechecked"] and Path(editable["project"]).exists()
    after = desk.handle("b5-review", dict(state(accept), action="rollback"))
    assert after["status"] == "rolled_back" and after["active_hash"] == run["baseline_hash"]
    last = reopened.handle("b5-resume", {"id": run["id"]})
    assert (
        last["generation"] == 2 and last["audit"]["observed_hash"] == run["audit"]["observed_hash"]
    )
    assert Path(editable["project"]).exists()


def test_explicit_rejection_creates_no_active_candidate(desk):
    opened = desk.handle("b5-open", {})
    run = save(desk, opened, preview(desk, opened, "direct"))
    rejected = desk.handle("b5-review", dict(state(run), action="reject"))
    assert rejected["status"] == "rejected" and rejected["active_hash"] == run["baseline_hash"]
    with pytest.raises(StalePlan):
        desk.handle("b5-review", dict(state(run), action="accept"))
    with pytest.raises(ValueError):
        desk.handle("b5-resume", {"id": "../" + run["id"]})


def test_reference_recalculates_both_holes_and_all_panel_limits():
    data = load_catalogue()
    assert not data["full"] and not any(i["write_allowed"] for i in data["items"])
    pair = next(x for x in data["pairs"] if x["from"] == "C2880644")
    assert [x["residual_mm"] for x in pair["holes"]] == pytest.approx([0.226822] * 2)
    assert all(x["same_pad_records"] and not x["write_allowed"] for x in data["pairs"])
    panel = panel_example()
    c = panel["conditions"]
    case = panel["nominal"]
    assert not panel["writable"] and not c["measured_legacy_shell"]
    assert case["z_error_mm"] == pytest.approx(-0.12)
    assert case["remaining_mm"] == pytest.approx(1.49572083)
    assert case["overmold_side_mm"] == pytest.approx(-0.175)
    assert case["overmold_corner_mm"] == pytest.approx(-1.26985363)
    assert case["partial_worst_intrusion_mm"] == pytest.approx(0.4)
    for key, sign in (("critical_low_mm", -1), ("critical_high_mm", 1)):
        value = case[key]
        for change in (-0.01, -0.0001, 0, 0.0001, 0.01):
            result = panel_measurement(c, value + sign * change)
            assert result["clear"] is (change <= 0)
            if not change:
                assert result["remaining_mm"] == 0
    for wrong in (True, "0", -1, 500, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            panel_measurement(c, wrong)


@contextmanager
def running(tmp_path, dedicated):
    with create_server(
        port=0, output_root=tmp_path / "service", offline_models=True, b5_only=dedicated
    ) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def fetch(path, data=None, **headers):
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=10)) as client:
                if data is None:
                    client.request("GET", path, headers=headers)
                else:
                    client.request(
                        "POST",
                        path,
                        json.dumps(data).encode(),
                        {"Content-Type": "application/json", **headers},
                    )
                response = client.getresponse()
                return (
                    response.status,
                    response.read(),
                    response.getheader("Content-Security-Policy"),
                )

        try:
            yield fetch
        finally:
            server.shutdown()
            thread.join(timeout=5)
        assert not thread.is_alive()


def test_local_http_b5_has_no_provider_or_legacy_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "settings"))
    with running(tmp_path, True) as fetch:
        status, home, policy = fetch("/")
        assert status == 200 and b"b5_draw.js" in home and b"app.js" not in home
        assert "'unsafe-inline'" not in policy and "default-src 'self'" in policy
        assert fetch("/?case=B5")[1] == home
        for path in ("/api/providers", "/api/style/personal", "/entry.js"):
            assert fetch(path)[0] == 404
        for action in ("open", "b3-open", "confirm", "review"):
            assert fetch("/api/boardfit/" + action, {})[0] == 404
        marker = "/api/boardfit/b5-catalogue"
        assert fetch(marker, {}, Origin="http://localhost:1")[0] == 403
        assert fetch(marker, {}, Host="localhost:1")[0] == 403
        assert fetch(marker, {"path": "./example"})[0] == 400
        response, raw, _ = fetch(marker, {})
        assert response == 200
        assert json.loads(raw)["intro"]["states"]["aligned"]["ok"]
        assert fetch("/api/boardfit/b5-inspect", {"raw": "{}"})[0] == 400
        assert fetch("/api/boardfit/b5-inspect", {"raw": "x" * (2 * 1024**2)})[0] == 413
    assert not list(tmp_path.rglob("*.eprj3"))


def test_legacy_workbench_remains_independent(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "settings"))
    with running(tmp_path, False) as fetch:
        legacy = fetch("/")[1]
        assert b'id="bf-replace"' in legacy and b'id="bf-b5"' in legacy
        assert fetch("/?case=B3")[1] == fetch("/?classic=1")[1] == legacy
        assert b"b5_draw.js" in fetch("/?case=B5")[1]
