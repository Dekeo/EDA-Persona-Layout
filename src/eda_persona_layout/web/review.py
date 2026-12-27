"""Append-only review decisions. All writes run under the owning session's lock."""

import json
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter

from ..core.change_plan import (
    AcceptanceRecord,
    ChangePlan,
    PlanCheckReport,
    draft_change_plan,
    verify_revision,
)
from ..core.revision_inputs import read_revision_files
from ..core.revision_meta import (
    META_FILE,
    RevisionCheck,
    RevisionContext,
    RevisionError,
    StrictModel,
    build_revision_meta,
    digest,
    read_revision_meta,
    sha256,
)
from ..eda.eprj3 import publish_files
from .workspace import migrate_copy_metadata, write_json

INDEX = "session_index.json"
CHECKS = TypeAdapter(list[PlanCheckReport])
APPROVED = {"accepted", "rollback", "baseline_selected"}


class SessionIndex(StrictModel):
    schema_version: Literal[1] = 1
    accepted_revision: int | None = None
    latest_revision: int
    history: list[AcceptanceRecord] = Field(default_factory=list)
    migration_record: dict | None = None
    needs_baseline_selection: bool = False


class ReviewError(RevisionError):
    def __init__(self, code, message, status=400, **details):
        super().__init__(code, message)
        self.status = status
        self.details = details


def _local(path):
    if path.resolve() != path:
        raise RevisionError("unsafe_path", "版本记录不能指向其他目录")
    return path


def _read(path, model):
    if not _local(path).is_file():
        return None
    return model.model_validate_json(path.read_bytes())


def _save(path, data):
    write_json(_local(path), data)


def _validate_base(rev, input_hash, body):
    if (
        type(body.get("base_rev", rev)) is not int
        or body.get("base_rev", rev) != rev
        or body.get("base_hash", input_hash) != input_hash
    ):
        raise ReviewError(
            "stale_base",
            "基准版本已更新，请按最新基准重新对照。",
            409,
            accepted_revision=rev,
            base_hash=input_hash,
        )


def next_revision(root, latest):
    rev = latest + 1
    while (root / f"rev_{rev}").exists():
        rev += 1
    return rev


class ReviewSession:
    def __init__(self, root, payload=None):
        self.root = root
        self.views = {v["rev"]: v for v in payload["revisions"]} if payload else {}
        self.index = _read(root / INDEX, SessionIndex) or SessionIndex(
            latest_revision=max(self.views, default=1), needs_baseline_selection=bool(payload)
        )
        self.index.latest_revision = max(self.index.latest_revision, max(self.views, default=1))

    def folder(self, rev):
        return _local(self.root if rev == 1 else self.root / f"rev_{rev}")

    def get(self, rev):
        if type(rev) is not int or rev not in self.views:
            raise ReviewError("revision_not_found", "未找到当前会话的该版本。", 404)
        return self.views[rev]

    def approved(self, rev):
        return next(
            (r for r in reversed(self.index.history) if r.rev == rev and r.decision in APPROVED),
            None,
        )

    def requires_review(self):
        """A workbench session stays gated even if a later client omits its flags."""
        current = self.index.accepted_revision
        if not current:
            return self.index.needs_baseline_selection and any(
                view.get("project_dir") or view.get("snapshot_hash") for view in self.views.values()
            )
        meta = read_revision_meta(self.folder(current), run_id=self.root.name, rev=current)
        return bool(self.index.migration_record or (meta and meta.status == "accepted"))

    def base(self, body, *, legacy=False):
        rev = self.index.accepted_revision
        if not rev:
            raise ReviewError("baseline_required", "请先指定正式基准版本。", 409)
        self.get(rev)
        files = read_revision_files(self.root, rev)
        _validate_base(rev, files.input_hash, body)
        record = self.approved(rev)
        # v0.11 can reconstruct an absent snapshot from an otherwise unchanged project.
        recovered = (
            legacy
            and files.meta
            and "design_snapshot.json" not in files.hashes
            and files.hashes
            == {k: v for k, v in files.meta.raw_hashes.items() if k != "design_snapshot.json"}
            and files.project
        )
        if not record or (record.target_hash != files.input_hash and not recovered):
            raise ReviewError(
                "stale_base", "已接受版文件发生变化，请核对基准。", 409, accepted_revision=rev
            )
        return files.load()

    def preview(self, body, *, execute=False, legacy=False):
        base = self.base(body, legacy=legacy)
        supplied = ChangePlan.model_validate(body["change_plan"]) if "change_plan" in body else None
        if supplied:
            _validate_base(base.rev, base.input_hash, supplied.model_dump())
        instruction = body["instruction"]
        if not isinstance(instruction, str) or not instruction.strip() or not base.design:
            raise ReviewError("missing_inputs", "请提供改板指令和可读取的基准设计。")
        include = body.get("include_enclosure", base.include_enclosure is not False)
        if type(include) is not bool:
            raise TypeError
        policy = body.get(
            "other_parts_policy", supplied.other_parts_policy if supplied else "notify_on_move"
        )
        plan = draft_change_plan(
            instruction,
            base.design,
            base_rev=base.rev,
            base_hash=base.input_hash,
            base_enclosure=(base.enclosure or {}) if include else None,
            other_parts_policy=policy,
        )
        if supplied and supplied.conflicts:
            plan.conflicts = supplied.conflicts
        if plan.conflicts:
            path = _local(self.root / "plan_conflicts.json")
            records = json.loads(path.read_bytes()) if path.is_file() else []
            _save(path, [*records, plan.model_dump()])
            if execute:
                raise ReviewError("plan_conflict", "请先澄清改板范围。", conflicts=plan.conflicts)
        if supplied and (
            supplied.instruction != instruction
            or supplied.rules != plan.rules
            or supplied.other_parts_policy != policy
            or supplied.plan_id != plan.plan_id
        ):
            raise ReviewError("plan_conflict", "指令、外壳或规则已变化，请重新预览。")
        return plan

    def checks(self, rev):
        path = _local(self.folder(rev) / "plan_checks.json")
        return CHECKS.validate_json(path.read_bytes()) if path.is_file() else []

    def attach(self, payload):
        """Rehydrate UI state from the same authoritative records after a restart."""
        views = []
        for view in payload["revisions"]:
            rev = view["rev"]
            folder = self.folder(rev)
            meta = read_revision_meta(folder, run_id=self.root.name, rev=rev)
            plan = _read(folder / "change_plan.json", ChangePlan)
            reports = [r.model_dump(mode="json") for r in self.checks(rev)]
            report = reports[-1] if reports else None
            record = next((r for r in reversed(self.index.history) if r.rev == rev), None)
            status = "candidate"
            if self.approved(rev):
                status = "accepted"
            elif not view["ok"]:
                status = "generation_failed"
            elif record and record.decision == "rejected":
                status = "rejected"
            elif report and not report["can_accept"]:
                status = "plan_failed"
            views.append(
                {
                    **view,
                    "status": status,
                    "checks": meta.model_dump()["checks"] if meta else {},
                    "change_plan": plan.model_dump() if plan else None,
                    "plan_checks": reports,
                    "plan_check": report,
                    "rollback_from_rev": meta.rollback_from_rev if meta else None,
                    "acceptance": record.model_dump() if record else None,
                    "can_rollback": bool(
                        self.index.accepted_revision
                        and rev < self.index.accepted_revision
                        and view["ok"]
                        and self.approved(rev)
                    ),
                }
            )
        return {
            **payload,
            "revisions": views,
            "session_index": self.index.model_dump(),
            "accepted_revision": self.index.accepted_revision,
            "needs_baseline_selection": self.index.needs_baseline_selection,
            **{
                key: views[-1][key]
                for key in (
                    "status",
                    "change_plan",
                    "plan_check",
                    "plan_checks",
                    "rollback_from_rev",
                )
            },
        }

    def save(self):
        _save(self.root / INDEX, self.index.model_dump())

    def update_meta(self, rev, *, status=None, report=None, failed=False):
        folder = self.folder(rev)
        meta = read_revision_meta(folder, run_id=self.root.name, rev=rev)
        if not meta:
            return
        if status:
            meta.status = status
        if report or failed:
            meta.checks["change_plan"] = RevisionCheck(
                status="not_run" if failed else "passed" if report.can_accept else "failed",
                reason="生成失败"
                if failed
                else "硬规则未通过"
                if not report.can_accept
                else "联动移动需确认"
                if report.needs_confirmation
                else "改板范围核对通过",
            )
        _save(folder / META_FILE, meta.model_dump())

    def record(
        self,
        rev,
        decision,
        *,
        plan=None,
        report=None,
        reason="",
        confirmed=False,
        rollback_from=None,
        legacy=False,
    ):
        base = self.index.accepted_revision
        previous = self.approved(base)
        record = AcceptanceRecord(
            rev=rev,
            base_rev=plan.base_rev if plan else base,
            base_hash=plan.base_hash if plan else previous.target_hash if previous else None,
            target_hash=report.target_hash
            if report
            else read_revision_files(self.root, rev).input_hash,
            decision=decision,
            reason=reason,
            confirmed_soft_warnings=confirmed,
            rollback_from_rev=rollback_from,
            plan_id=plan.plan_id if plan else None,
            check_id=report.check_id if report else None,
        )
        if decision in APPROVED:
            self.index.accepted_revision = rev
        if decision == "baseline_selected":
            self.index.migration_record = record.model_dump()
            self.index.needs_baseline_selection = False
        self.index.history.append(record)
        _save(self.folder(rev) / "acceptance.json", record.model_dump())
        # v0.18 callers keep the four original publication checks. The index
        # records acceptance independently of that immutable legacy marker.
        if not legacy:
            self.update_meta(
                rev,
                status="accepted"
                if decision in APPROVED
                else "rejected"
                if decision == "rejected"
                else "candidate",
                failed=decision == "generation_failed" and bool(plan),
            )
        self.save()

    def append_report(self, plan, report, *, legacy=False):
        rev = report.target_rev
        reports = [*self.checks(rev), report]
        _save(self.folder(rev) / "change_plan.json", plan.model_dump())
        _save(self.folder(rev) / "plan_checks.json", [r.model_dump(mode="json") for r in reports])
        if not legacy:
            self.update_meta(rev, report=report)
        if not report.can_accept:
            self.record(
                rev,
                "plan_failed",
                plan=plan,
                report=report,
                legacy=legacy,
                reason="；".join(r.message for r in report.hard_failures),
            )
        else:
            self.save()

    def publish_candidate(self, plan, report):
        """Publish a checked candidate without changing the accepted baseline."""
        self.index.latest_revision = report.target_rev
        self.update_meta(plan.base_rev, status="accepted")
        self.append_report(plan, report)

    def publish(self, rev, result, plan, *, legacy=False):
        if result.ok and plan and not legacy:
            self.publish_candidate(plan, result.plan_check)
            return
        self.index.latest_revision = rev
        if plan and not legacy:
            self.update_meta(plan.base_rev, status="accepted")
        if not result.ok:
            if plan:
                _save(self.folder(rev) / "change_plan.json", plan.model_dump())
            self.record(
                rev,
                "generation_failed",
                plan=plan,
                legacy=legacy,
                reason=str(result.critic_report.findings_by_designator),
            )
        elif rev == 1:
            self.record(rev, "accepted", legacy=legacy, reason="首轮生成成功")
        elif plan:
            report = result.plan_check
            self.append_report(plan, report, legacy=legacy)
            if legacy and report.can_accept:
                self.record(
                    rev,
                    "accepted",
                    plan=plan,
                    report=report,
                    legacy=True,
                    reason="兼容旧版普通改板",
                )
        else:
            self.save()

    def decide(self, rev, action, body):
        view = self.get(rev)
        reason = body.get("reason", "")
        if not isinstance(reason, str):
            raise TypeError
        if action == "select-baseline":
            if not self.index.needs_baseline_selection or self.index.accepted_revision:
                raise ReviewError("baseline_exists", "此会话已有基准，不能重复迁移。", 409)
            inputs = read_revision_files(self.root, rev).load()
            if (
                not view["ok"]
                or not inputs.design
                or inputs.integrity_warnings
                or view.get("status") in ("plan_failed", "rejected")
            ):
                raise ReviewError("invalid_baseline", "请选用有完整设计证据的历史版本。")
            self.record(rev, "baseline_selected", reason=reason)
            return
        if not view["ok"] or self.approved(rev) or view["status"] == "rejected":
            raise ReviewError("not_candidate", "仅能处理尚未决策的有效候选。")
        plan = _read(self.folder(rev) / "change_plan.json", ChangePlan)
        if not plan:
            raise ReviewError("missing_plan", "此版本没有待审计划。")
        reports = self.checks(rev)
        last = reports[-1] if reports else None
        if action == "reject":
            self.record(rev, "rejected", reason=reason, plan=plan, report=last)
            return
        base = self.base(body)
        if (
            action == "recheck"
            and any(r.kind == "set_passive_value" for r in plan.rules)
            and (
                body.get("rebase")
                or body.get("other_parts_policy", "strict_lock") != "strict_lock"
                or "change_plan" in body
                or "rules" in body
            )
        ):
            raise ReviewError("plan_conflict", "仿真调参范围已锁定，基准变化后请重新仿真。")
        if action == "recheck" and body.get("rebase") is True:
            plan = self.preview(
                {
                    "instruction": plan.instruction,
                    "other_parts_policy": plan.other_parts_policy,
                    "include_enclosure": view["include_enclosure"],
                },
                execute=True,
            )
        _validate_base(base.rev, base.input_hash, plan.model_dump())
        if action == "recheck":
            proposed = (
                ChangePlan.model_validate(body["change_plan"]) if "change_plan" in body else plan
            )
            _validate_base(base.rev, base.input_hash, proposed.model_dump())
            if proposed.conflicts or proposed.instruction != plan.instruction:
                raise ReviewError("plan_conflict", "重核须保留原指令并解决冲突。")
            policy = body.get("other_parts_policy", proposed.other_parts_policy)
            rules = body.get("rules", [r.model_dump() for r in proposed.rules])
            revised = ChangePlan.model_validate(
                {**proposed.model_dump(), "rules": rules, "other_parts_policy": policy}
            )
            # Policy changes can't silently remove the component and net guards.
            for rule in plan.rules:
                if (
                    rule.kind not in ("other_components_policy", "lock_component_pose")
                    and rule not in revised.rules
                ):
                    raise ReviewError("plan_conflict", "重核不能删除原有器件、网络和板框约束。")
            for rule in revised.rules:
                if (
                    rule.kind not in ("other_components_policy", "lock_component_pose")
                    and rule not in plan.rules
                ):
                    raise ReviewError("plan_conflict", "更换改板目标需要重新预览并生成候选。")
                if rule.kind == "other_components_policy":
                    rule.severity = "hard" if policy == "strict_lock" else "soft"
                    rule.params = {"policy": policy}
            if sum(r.kind == "other_components_policy" for r in revised.rules) != 1:
                raise ReviewError("plan_conflict", "请指定唯一的其余器件策略。")
            revised.plan_id = digest(
                [
                    base.input_hash,
                    base.rev,
                    plan.instruction,
                    [r.model_dump() for r in revised.rules],
                ]
            )
            plan = revised
        report = verify_revision(plan, base, read_revision_files(self.root, rev).load())
        if action == "recheck":
            self.append_report(plan, report)
            return
        if not last or last.model_dump(mode="json", exclude={"check_id"}) != report.model_dump(
            mode="json", exclude={"check_id"}
        ):
            self.append_report(plan, report)
            last = report
        if not report.can_accept:
            raise ReviewError(
                "hard_rule_failed",
                "存在硬规则违规，不能接受。",
                plan_check=last.model_dump(mode="json"),
            )
        if report.needs_confirmation and body.get("confirm_soft_warnings") is not True:
            raise ReviewError("soft_confirmation_required", "请确认联动移动的影响。")
        self.record(
            rev,
            "accepted",
            reason=reason,
            plan=plan,
            report=last,
            confirmed=body.get("confirm_soft_warnings") is True,
        )

    def rollback(self, body):
        base = self.base(body)
        target = body["target_rev"]
        view = self.get(target)
        approved = self.approved(target)
        if not approved or target >= base.rev or not view["ok"]:
            raise ReviewError("candidate_not_accepted", "只能回滚到此前已接受的有效版本。", 409)
        reason = body.get("reason", "")
        if not isinstance(reason, str):
            raise TypeError
        source = read_revision_files(self.root, target)
        if source.input_hash != approved.target_hash or not source.project:
            raise ReviewError("integrity_error", "历史版本已变化，不能回滚。", 409)
        rev = next_revision(self.root, self.index.latest_revision)
        folder = self.folder(target)
        files = {Path(name): _local(folder / name).read_bytes() for name in source.hashes}
        for path in source.project.rglob("*"):
            if _local(path).is_file():
                files[path.relative_to(folder)] = path.read_bytes()
        context = RevisionContext(
            run_id=self.root.name, rev=rev, parent_rev=base.rev, generation_mode="rollback"
        )
        if {path.as_posix(): sha256(data) for path, data in files.items()} != source.hashes:
            raise ReviewError("integrity_error", "回滚源文件在复制时已变化。", 409)
        migrate_copy_metadata(files)
        meta = build_revision_meta(context, files)
        meta.rollback_from_rev = target
        if source.meta and meta.module_digests != source.meta.module_digests:
            raise ReviewError("integrity_error", "回滚设计或结构摘要不符。", 409)
        files[Path(META_FILE)] = meta.model_dump_json().encode()
        destination = self.folder(rev)
        publish_files(destination, files)
        copy = read_revision_files(self.root, rev)
        if copy.hashes != meta.raw_hashes:
            raise ReviewError("integrity_error", "回滚副本哈希不符。", 409)
        self.index.latest_revision = rev
        self.record(rev, "rollback", reason=reason, rollback_from=target)
        return rev

    def delivery(self, rev, *, review=False, official=False):
        current = self.index.accepted_revision
        if rev is None:
            rev, official = current, True
        if not current and not (review and not official):
            raise ReviewError("baseline_required", "尚未指定正式基准版本。", 409)
        self.get(rev)
        if review and not official:
            return rev, True
        record = self.approved(rev)
        if not record or (official and rev != current):
            raise ReviewError(
                "candidate_not_accepted", "请先接受该版本，或显式下载候选评审副本。", 409
            )
        if read_revision_files(self.root, rev).input_hash != record.target_hash:
            raise ReviewError("integrity_error", "已接受版文件已变化，请先核对。", 409)
        return rev, False
