"""Rehearse B5 only on freshly generated synthetic projects."""

from pathlib import Path

from .b5_copy_sheet import fill_from_copy
from .b5_examples import B5_TEXT, make_original
from .b5_intake import blank_sheet, example_sheet, inspect_sheet
from .b5_review import fixture_pair, rank_fixture, select_fixture
from .port_audit import audit_handoff, audit_replacement
from .store import file_hash, project_hash
from .verification import save
from .workflow import Studio


def _require(value, why):
    if not value:
        raise ValueError(why)


def exercise(studio):
    root = studio.root
    source, shell = make_original(root / "fixture")
    draft = studio.open_project(source, shell)
    before = project_hash(source)
    before_shell = file_hash(shell)
    catalogue = rank_fixture(studio, draft, use_model=studio.model is not None)
    save(root / "comparison-cards.json", catalogue)
    save(root / "empty-measurement.json", blank_sheet())
    sheet = root / "teaching-measurement.json"
    save(sheet, fill_from_copy(example_sheet(draft), source, shell))
    inspected = inspect_sheet(sheet.read_bytes(), project=source, shell=shell)
    _require(
        not inspected["writable"]
        and inspected["status"] == "review"
        and inspected["copy"]["shell_complete"]
        and inspected["copy"]["binding_match"] is True
        and len(inspected["copy"]["comparisons"]) == 30
        and not inspected["copy"]["installation"]["issues"]
        and not inspected["copy"]["installation"]["pending"]
        and all(c["match"] is True for c in inspected["copy"]["comparisons"])
        and inspected["copy"]["before"] == before == inspected["copy"]["after"],
        "量测表复核未保持只读",
    )
    save(root / "measurement-review.json", inspected)
    items = {r["key"]: r for r in catalogue["candidates"]}
    eligible = [k for k, v in items.items() if v["status"] == "eligible"]
    _require(eligible == ["direct", "negative", "shift"], "候选硬约束或同板比选结果不符")
    _require(not studio._plans, "比选期间不应生成可写计划")
    checks = {}
    for key in ("mismatch", "tall", "unknown", "shoulder"):
        result = studio.plan_replacement(
            draft, B5_TEXT, ref="J1", **fixture_pair(key), approve_scope=True
        )
        status = result["replacement"]["outcome"]
        expected = "review" if key == "unknown" else "blocked"
        _require(
            status == expected and not result.get("id") and not studio._plans, f"{key} 未正确拦截"
        )
        _require(
            not studio.store.path.exists() and not list(root.glob("*/local")),
            "拦截期间不应产生候选或评审版本",
        )
        changed = project_hash(source)
        _require(
            changed == before and file_hash(shell) == before_shell, "原件或原壳在核对期间发生变化"
        )
        checks[key] = {
            "outcome": status,
            "issues": result["replacement"]["issues"],
            "id_issued": False,
            "copy_created": False,
            "before": before,
            "after": changed,
        }
        save(root / (key + "-denied.json"), result)

    decisions = {}
    for key in eligible:
        # A confirmed comparison is spent. Re-evaluate the same evidence for
        # each independent trial without asking the advisory model to run again.
        current = rank_fixture(studio, draft)
        _require(current["review_digest"] == catalogue["review_digest"], "比选证据发生变化")
        current["advice"] = catalogue["advice"]
        if key == "direct":
            prior = select_fixture(studio, draft, current, key, approve_scope=True)
        plan = select_fixture(studio, draft, current, key, approve_scope=True)
        if key == "direct":
            try:
                studio.confirm(prior["id"], approval_digest=prior["approval_digest"])
            except ValueError as exc:
                _require(
                    "失效" in str(exc) and not (root / prior["id"]).exists(), "旧计划未被正常作废"
                )
                checks["stale_plan"] = {"refused": True, "reason": str(exc)}
            else:
                raise ValueError("已被取代的预览未失效")
        rid = plan["id"]
        run = studio.confirm(rid, approval_digest=plan["approval_digest"])
        folder = root / rid
        review = Studio(root)
        saved = review.store.resume(rid)
        _require(saved["status"] == "pending" and not saved["stale"], "重启后无法恢复待评审候选")
        audit = audit_replacement(folder)
        _require(audit["passed"], "独立回读未通过 · " + " / ".join(audit["issues"]))
        save(folder / "readback.json", audit)
        metrics = items[key]["metrics"]
        for attr in (
            "changed_nets",
            "other_nets",
            "moved",
            "displacement_mm",
            "track_length_mm",
            "via_count",
        ):
            _require(audit[attr] == metrics[attr], f"{key} 复算的 {attr} 与屏幕预览不同")
        _require(
            not audit["unrouted_pairs"]
            and not audit["other_nets"]
            and audit["necessary_changes"]["equals_lower_bound"]
            and len(audit["pads"]) == 10
            and audit["original_unchanged"]
            and audit["plug"]["plug_clearance_verified"]
            and audit["schematic"]["connected_pins"] == audit["schematic"]["traced_pins"],
            "十焊盘副本存在未布通、无关网络改动或其他回读失败",
        )
        outcome = {
            "id": rid,
            "model": items[key]["model"],
            "outcome": items[key]["outcome"],
            "candidate_hash": audit["observed_hash"],
            "recovered": saved["status"],
            "readback": audit,
            "folder": str(folder),
        }
        if key != "shift":
            rejected = review.review(rid, "reject", generation=saved["generation"])
            _require(
                rejected["status"] == "rejected" and rejected["current_hash"] == before,
                "拒绝未生效",
            )
            outcome["decision"] = rejected["status"]
        else:
            accepted = review.review(rid, "accept", "local", saved["generation"])
            copy = review.store.editable_copy(rid, accepted["generation"], "local")
            proof = audit_handoff(folder, copy)
            _require(
                proof["passed"] and accepted["current_hash"] == proof["observed_hash"],
                "编辑副本核对失败",
            )
            save(folder / "editable-readback.json", proof)
            restarted = Studio(root)
            live = restarted.store.resume(rid)
            _require(live["status"] == "accepted" and not live["stale"], "接受后重启未恢复")
            run = restarted.review(rid, "rollback", generation=live["generation"])
            _require(
                run["current_hash"] == before and run["status"] == "rolled_back", "回滚未恢复原板"
            )
            outcome.update(
                decision=run["status"],
                editable=copy,
                accepted_hash=live["current_hash"],
                restored_hash=run["current_hash"],
                editable_rechecked=proof["passed"],
            )
        decisions[key] = outcome
    _require(
        project_hash(source) == before and file_hash(shell) == before_shell,
        "演示结束时原始摘要不符",
    )
    summary = {
        "case": "B5",
        "outcome": "passed",
        "run": run,
        "evidence": {
            "origin": "synthetic",
            "real_exchange": "not_achieved",
            "source_hash": before,
            "shell_hash": before_shell,
            "source_unchanged": True,
            "catalogue": str(root / "comparison-cards.json"),
            "counts": catalogue["counts"],
            "groups": decisions,
            "denied": checks,
            "advice": catalogue["advice"],
            "limits": "六触点和四个独立 SHIELD 焊盘的合成试验，原始输入只读。无真实换型、原生校验或实物试装结论。",
        },
    }
    save(Path(decisions["shift"]["folder"]) / "case.json", summary)
    return summary
