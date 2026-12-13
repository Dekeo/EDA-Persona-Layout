"""v0.19: scope checks on real offline deliveries and append-only HTTP decisions."""

import hashlib
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from test_v10_routing_workspace_desktop import serving

from eda_persona_layout.agents.architect import _mock_revision
from eda_persona_layout.core.change_plan import check_plan, draft_change_plan, verify_revision
from eda_persona_layout.core.revision_diff import compare_revisions, load_revision_inputs
from eda_persona_layout.llm.store import ProviderStoreManager
from eda_persona_layout.placement.solver import PhysicsEnclosurePlacer

FIXTURES = Path(__file__).parent / "fixtures" / "v18"
MOVE = "只把 USB-C 移到右边缘，不加测试排针"
HEADER = "明确允许新增 1 个测试排针，第一脚 VBUS、第二脚 GND，侧孔同步开孔"
RESIZE = "锁定 J1 坐标、角度和板面，板宽从 70 改为 80 mm"


def read(path):
    return json.loads(path.read_bytes())


def post(client, url, **body):
    response = client.post(url, json=body)
    assert response.is_success, response.text[:500]
    return response.json()


def fails(response, status, code):
    assert response.status_code == status, response.text[:500]
    assert response.json()["code"] == code, response.json()


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setenv("EDA_PERSONA_OFFLINE_ONLY", "1")
    monkeypatch.setenv("EDA_PERSONA_CONFIG_DIR", str(tmp_path / "config"))
    return {
        "output_root": tmp_path / "runs",
        "manager": ProviderStoreManager(tmp_path / "private" / "providers.json"),
    }


def initial(client):
    run = post(
        client,
        "/api/wish",
        wish_text="555 呼吸灯，Type-C 充电",
        model_mode="mock",
        include_enclosure=True,
        require_acceptance=True,
    )
    assert run["accepted_revision"] == 1 and run["status"] == "accepted"
    return "/api/runs/" + run["run_id"], Path(run["output_dir"])


def preview(client, url, text, **params):
    return post(client, url + "/change-plan/preview", instruction=text, **params)


def candidate(client, url, text=MOVE, **params):
    p = preview(client, url, text, **params)
    assert not p["conflicts"]
    run = post(
        client,
        url + "/chat",
        message=text,
        change_plan=p["plan"],
        base_rev=p["base_rev"],
        base_hash=p["base_hash"],
        require_acceptance=True,
    )
    assert run["accepted_revision"] == p["base_rev"]
    return run


def endpoint(url, rev, action):
    return f"{url}/revisions/{rev}/{action}"


def test_19_01_mock_negation_fixed_and_injected_jtest_blocked(work):
    a = load_revision_inputs(FIXTURES / "rev1_base", 1, direct=True)
    b = load_revision_inputs(FIXTURES / "rev2_jtest_bug", 2, direct=True)
    for negative in (
        "不加测试排针",
        "不要增加排针",
        "别加 test pin",
        "禁止新增器件",
        "无需加测试排针",
        "不要测试排针",
    ):
        assert not _mock_revision(a.design, "只移 USB-C，" + negative).get_component("J_TEST")
    plan = draft_change_plan(
        MOVE, a.design, base_rev=1, base_hash=a.input_hash, base_enclosure=a.enclosure
    )
    report = check_plan(
        plan, compare_revisions(a, b), b.design, base_design=a.design, target_enclosure=b.enclosure
    )
    assert not report.can_accept and {r.kind for r in report.hard_failures} == {
        "no_added_components",
        "preserve_endpoints",
    }
    assert len(report.hard_failures[1].evidence["endpoints_added"]) == 2
    with serving(**work) as c:
        url, root = initial(c)
        run = candidate(c, url)
        assert run["plan_check"]["can_accept"] and run["status"] == "candidate"
        assert not load_revision_inputs(root, 2).design.get_component("J_TEST")
        for file in ("design_snapshot.json", "enclosure_spec.json"):
            shutil.copyfile(FIXTURES / "rev2_jtest_bug" / file, root / "rev_2" / file)
        response = c.post(endpoint(url, 2, "accept"), json={"confirm_soft_warnings": True})
        fails(response, 400, "hard_rule_failed")
        assert {"no_added_components", "preserve_endpoints"} <= {
            r["kind"] for r in response.json()["plan_check"]["hard_failures"]
        }
        assert c.get(url).json()["accepted_revision"] == 1


def test_19_02_allow_single_test_header_and_block_duplicate(work):
    with serving(**work) as c:
        url, root = initial(c)
        run = candidate(c, url, HEADER)
        assert run["plan_check"]["can_accept"], run["plan_check"]["hard_failures"]
        a, b = (load_revision_inputs(root, i) for i in (1, 2))
        plan = draft_change_plan(
            HEADER, a.design, base_rev=1, base_hash=a.input_hash, base_enclosure=a.enclosure
        )
        assert compare_revisions(a, b).endpoints_added == [
            ("GND", "J_TEST", "2"),
            ("VBUS", "J_TEST", "1"),
        ]
        for change in ("duplicate", "pin", "cutout"):
            copy = replace(
                b,
                design=b.design.model_copy(deep=True),
                enclosure=b.enclosure.model_copy(deep=True),
            )
            part = copy.design.get_component("J_TEST")
            if change == "duplicate":
                copy.design.components.append(part.model_copy(update={"designator": "J_TEST2"}))
            elif change == "pin":
                part.pins[0].net = "GND"
            else:
                copy.enclosure.side_cutouts = [
                    s for s in copy.enclosure.side_cutouts if s.designator != "J_TEST"
                ]
            assert "allow_added_component" in {
                r.kind for r in verify_revision(plan, a, copy).hard_failures
            }
        accepted = post(c, endpoint(url, 2, "accept"), confirm_soft_warnings=True)
        assert accepted["accepted_revision"] == 2
        assert preview(c, url, HEADER)["conflicts"][0]["kind"] == "duplicate_header"


def test_19_03_locked_j1_pose_preserved_and_0_01mm_drift_detected(work):
    with serving(**work) as c:
        url, root = initial(c)
        run = candidate(c, url, RESIZE)
        assert run["plan_check"]["can_accept"], run["plan_check"]["hard_failures"]
        a, b = (load_revision_inputs(root, i).design for i in (1, 2))
        assert (a.board.width_mm, b.board.width_mm) == (70, 80)
        before, after = a.get_component("J1"), b.get_component("J1")
        assert (before.pcb_pos, before.pcb_rotation, before.layer) == (
            after.pcb_pos,
            after.pcb_rotation,
            after.layer,
        )
        after.pcb_pos.x += 0.01
        (root / "rev_2" / "design_snapshot.json").write_text(b.model_dump_json(), encoding="utf-8")
        report = post(c, endpoint(url, 2, "recheck"), other_parts_policy="notify_on_move")[
            "plan_check"
        ]
        ev = next(
            r["evidence"] for r in report["hard_failures"] if r["kind"] == "lock_component_pose"
        )
        assert (ev["ref"], ev["dist_mm"], ev["pos_tol_mm"]) == ("J1", 0.01, 0.001)
        fails(c.post(endpoint(url, 2, "accept"), json={}), 400, "hard_rule_failed")


def test_19_04_contradictory_plan_and_infeasible_board_rejected_without_overwriting(work):
    with serving(**work) as c:
        url, root = initial(c)
        before = load_revision_inputs(root, 1)
        for text in ("锁定 J1 原位，同时移至对侧", "把板框改为 7×5 mm"):
            plan = preview(c, url, text)["plan"]
            conflict = plan["conflicts"][0]
            assert conflict["message"]
            if "7" in text:
                assert conflict["recommended_min_board_mm"][0] > 7
                assert conflict["placement_verified"]
            fails(c.post(url + "/chat", json={"change_plan": plan}), 400, "plan_conflict")
        assert read(root / "plan_conflicts.json")[-1]["conflicts"]
        assert (
            not (root / "rev_2").exists()
            and load_revision_inputs(root, 1).input_hash == before.input_hash
        )
        fit = PhysicsEnclosurePlacer.solve(
            before.design, locked_poses={"J1": {"x_mm": -4, "y_mm": 0}}
        )
        assert (
            not fit.feasible
            and fit.recommended_min_board_mm
            and "J1" in str(fit.infeasibility_reasons)
        )
        assert c.get(url).json()["accepted_revision"] == 1


def test_19_05_soft_notify_vs_strict_lock_preserves_history(work):
    with serving(**work) as c:
        url, root = initial(c)
        run = candidate(c, url)
        report = run["plan_check"]
        assert report["needs_confirmation"] and report["can_accept"]
        assert report["soft_warnings"][0]["evidence"]["moved"]
        assert "整板重布" in report["routing_disclosure"]
        fails(c.post(endpoint(url, 2, "accept"), json={}), 400, "soft_confirmation_required")
        strict = post(c, endpoint(url, 2, "recheck"), other_parts_policy="strict_lock")
        assert not strict["plan_check"]["can_accept"]
        assert strict["plan_checks"][0] == report
        fails(
            c.post(endpoint(url, 2, "accept"), json={"confirm_soft_warnings": True}),
            400,
            "hard_rule_failed",
        )
        relaxed = post(c, endpoint(url, 2, "recheck"), other_parts_policy="notify_on_move")
        checks = read(root / "rev_2" / "plan_checks.json")
        assert checks == relaxed["plan_checks"] and len(checks) == 3
        assert len({r["target_hash"] for r in checks}) == 1
        assert not (root / "rev_3").exists()
        assert (
            post(c, endpoint(url, 2, "accept"), confirm_soft_warnings=True)["accepted_revision"]
            == 2
        )
        assert read(root / "rev_2" / "acceptance.json")["confirmed_soft_warnings"]


def test_19_06_concurrent_revisions_from_same_base_return_stale_conflict(work):
    with serving(**work) as c:
        url, _ = initial(c)
        p = preview(c, url, MOVE)
        with ThreadPoolExecutor(2) as pool:
            candidates = list(
                pool.map(lambda _: post(c, url + "/chat", change_plan=p["plan"]), range(2))
            )
        assert sorted(r["revision"] for r in candidates) == [2, 3]
        post(c, endpoint(url, 2, "accept"), confirm_soft_warnings=True)
        fails(
            c.post(endpoint(url, 3, "accept"), json={"confirm_soft_warnings": True}),
            409,
            "stale_base",
        )
        fails(c.post(url + "/chat", json={"change_plan": p["plan"]}), 409, "stale_base")
        fails(c.post(endpoint(url, 3, "accept"), json={"base_rev": 2}), 409, "stale_base")
        assert c.get(url + "/diff?base=2&target=3").is_success
        current = c.get(url).json()
        assert current["accepted_revision"] == 2 and len(current["revisions"]) == 3
        again = post(c, endpoint(url, 3, "recheck"), rebase=True)
        assert [r["base_rev"] for r in again["plan_checks"]] == [1, 2]


def test_19_07_accept_reject_rollback_append_only_and_restart_persisted(work):
    with serving(**work) as c:
        url, root = initial(c)
        candidate(c, url)
        assert post(c, endpoint(url, 2, "reject"), reason="位置不合适")["accepted_revision"] == 1
        c3 = candidate(c, url, RESIZE)
        assert c3["revisions"][-1]["parent_rev"] == 1
        post(c, endpoint(url, 3, "accept"), confirm_soft_warnings=True)
        before = [load_revision_inputs(root, i).input_hash for i in range(1, 4)]
        result = post(c, url + "/rollback", target_rev=1, reason="恢复原型")
        assert result["accepted_revision"] == result["revision"] == 4
        assert result["revisions"][-1]["parent_rev"] == 3
        assert result["rollback_from_rev"] == 1
        assert result["revisions"][-1]["generation_mode"] == "rollback"
        assert (
            read(root / "revision_meta.json")["module_digests"]
            == read(root / "rev_4" / "revision_meta.json")["module_digests"]
        )
        assert load_revision_inputs(root, 4).input_hash == before[0]
        fails(c.post(url + "/rollback", json={"target_rev": 2}), 409, "candidate_not_accepted")
    with serving(**work) as c:
        restored = c.get(url).json()
        assert restored["accepted_revision"] == 4
        assert [load_revision_inputs(root, i).input_hash for i in range(1, 4)] == before
        assert [r["decision"] for r in restored["session_index"]["history"]] == [
            "accepted",
            "rejected",
            "accepted",
            "rollback",
        ]
        assert c.get("/api/download-project", params={"id": root.name}).is_success
        failed = candidate(c, url, "锁定 H2 原位，板宽改为 40 mm")
        assert failed["status"] == "generation_failed" and failed["accepted_revision"] == 4
        candidate(c, url)
        res = post(c, endpoint(url, 6, "recheck"), other_parts_policy="strict_lock")
        assert res["accepted_revision"] == 4
        assert [r["decision"] for r in res["session_index"]["history"][-2:]] == [
            "generation_failed",
            "plan_failed",
        ]


def test_19_08_legacy_session_baseline_selection_and_official_download_guard(work):
    with serving(**work) as c:
        url, root = initial(c)
    (root / "session_index.json").unlink()
    with serving(**work) as c:
        session = c.get(url).json()
        assert session["needs_baseline_selection"] and session["accepted_revision"] is None
        download = "/api/download-project?id=" + root.name
        fails(c.get(download), 409, "baseline_required")
        fails(
            c.post(url + "/change-plan/preview", json={"instruction": MOVE}),
            409,
            "baseline_required",
        )
        migrated = post(c, url + "/select-baseline", rev=1, reason="核对历史原型")
        assert migrated["session_index"]["migration_record"]["rev"] == 1
        assert not migrated["needs_baseline_selection"]
        run = candidate(c, url)
        for query in ("&rev=2", "&rev=2&official=1&allow_candidate=1"):
            fails(c.get(download + query), 409, "candidate_not_accepted")
        response = c.get(download + "&rev=2&allow_candidate=1")
        assert response.is_success and "candidate" in response.headers["content-disposition"]
        assert c.get(download).content == c.get(download + "&rev=1&official=1").content
        for payload in ({"project_dir": run["project_dir"]}, {"run_id": root.name, "rev": 2}):
            fails(c.post("/api/export-mfg", json=payload), 409, "candidate_not_accepted")

        def hashes():
            return {
                p: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in root.rglob("*")
                if p.is_file()
            }

        before = hashes()
        post(
            c,
            "/api/style/learn-apply",
            candidates=[
                {
                    "key": "use_module_boxes",
                    "value": True,
                    "action": "save",
                    "source": "review test",
                    "evidence": "手动增加模块框",
                }
            ],
        )
        post(c, "/api/style/learn-undo")
        post(c, "/api/style/reset")
        assert hashes() == before


def test_native_reverification_and_false_edge_preference():
    a = load_revision_inputs(FIXTURES / "rev1_base", 1, direct=True)
    b = load_revision_inputs(FIXTURES / "rev2_move_only", 2, direct=True)
    plan = draft_change_plan(
        MOVE, a.design, base_rev=1, base_hash=a.input_hash, base_enclosure=a.enclosure
    )
    native = replace(
        b,
        delivery={
            "mode": "native",
            "pcb_drc": [],
            "unrouted_pairs": [],
            "ratline_count": 0,
            "format_errors": 0,
        },
    )
    report = verify_revision(plan, a, native)
    assert report.native_reverified and report.can_accept
    native.delivery["pcb_drc"] = ["example"]
    assert not verify_revision(plan, a, native).can_accept
    b.design.get_component("J1").pcb_pos.x -= 10
    assert "edge_position" in {r.kind for r in verify_revision(plan, a, b).hard_failures}


def test_review_cannot_be_silently_disabled_and_strict_locks_are_placed_first(work):
    with serving(**work) as c:
        url, root = initial(c)
        plan = preview(c, url, MOVE, other_parts_policy="strict_lock")["plan"]
        plan["rules"] = [r for r in plan["rules"] if r["kind"] != "no_added_components"]
        fails(c.post(url + "/chat", json={"change_plan": plan}), 400, "plan_conflict")
        assert not (root / "rev_2").exists()
        strict = candidate(c, url, MOVE, other_parts_policy="strict_lock")
        report = strict["plan_check"]
        assert report["can_accept"] and not report["needs_confirmation"]
        assert [m["ref"] for m in c.get(url + "/diff").json()["diff"]["layout"]["moved"]] == ["J1"]
        post(c, endpoint(url, 2, "accept"))
        run = post(c, url + "/chat", message="把 J1 移到上边缘")
        assert run["status"] == "candidate" and run["accepted_revision"] == 2
        assert (
            read(root / "rev_3" / "revision_meta.json")["checks"]["change_plan"]["status"]
            == "passed"
        )
        fails(c.post(endpoint(url, 3, "accept"), json={"base_hash": "wrong"}), 409, "stale_base")


def test_failed_first_attempt_never_selects_an_invalid_baseline(work, monkeypatch):
    def failed(*args, **kwargs):
        raise ValueError("模拟生成失败")

    monkeypatch.setattr("eda_persona_layout.agents.architect.ArchitectAgent.plan_from_wish", failed)
    with serving(**work) as c:
        run = post(c, "/api/wish", wish_text="555", require_acceptance=True)
        assert not run["ok"] and run["accepted_revision"] is None
        assert run["session_index"]["history"][0]["decision"] == "generation_failed"
        fails(
            c.get("/api/download-project", params={"id": run["run_id"]}), 409, "baseline_required"
        )
