"""Local B5 actions. The browser can only select a server-generated test case."""

import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from uuid import uuid4

from ..boardfit.b5_examples import B5_TEXT, make_original
from ..boardfit.b5_intake import (
    blank_sheet,
    example_sheet,
    inspect_sheet,
    intro_sheet,
)
from ..boardfit.b5_library_sheet import curated, sheet_components
from ..boardfit.b5_review import rank_fixture, select_fixture, validate_ranking
from ..boardfit.b5_survey_view import load_catalogue
from ..boardfit.b5_sweep import Sweep
from ..boardfit.port_audit import audit_handoff, audit_replacement
from ..boardfit.store import StalePlan, project_hash, verify_readback, verify_review
from ..boardfit.workflow import Studio
from ..eda.eprj3 import Eprj3IO
from ..llm.local_gguf import LocalGGUF
from .preview_requests import PreviewRequests


def _fields(body, required=(), optional=()):
    if (
        not isinstance(body, dict)
        or set(body) - set(required) - set(optional)
        or set(required) - set(body)
    ):
        raise ValueError("请求字段不符。B5 不接收外部工程路径、模型地址或写入参数。")


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("无效的本机编号")
    return value


def _review(studio, rid):
    run = studio.store.resume(_identifier(rid))
    exchange = run["plan"].get("replacement", {})
    if not exchange.get("anchored") or not exchange.get("synthetic_fixture"):
        raise ValueError("请选择本工作区中的十焊盘合成记录")
    return run


def review_view(studio, rid):
    """Serve independently read disk data, never the planner's candidate prediction."""
    from .boardfit import board_view

    run = _review(studio, rid)
    folder = studio.root / rid
    info = run["plan"]["replacement"]
    view = {
        "id": rid,
        "created": run["created"],
        "generation": run["generation"],
        "status": run["status"],
        "stale": run["stale"],
        "warning": run.get("warning"),
        "checkpoint_warning": run.get("checkpoint_warning"),
        "historical_only": False,
        "active_hash": run["current_hash"],
        "model": info["new"]["record"]["model"],
        "prior_model": info["old"]["record"]["model"],
        "baseline_hash": run["baseline"]["hash"],
        "shell_hash": info["shell_hash"],
        "instruction": run["plan"]["instruction"],
        "synthetic": True,
        "accepted_choice": run.get("choice"),
    }
    if run.get("evidence_error"):
        view.update(audit={"passed": False, "issues": [run["evidence_error"]]}, stale=True)
        return view
    audit = audit_replacement(folder)
    view.update(audit=audit)
    if not audit["passed"]:
        view["stale"] = True
        view["historical_only"] = True
        permission = audit.get("permission_recheck", {})
        if permission.get("next_step"):
            view["warning"] = "历史记录仅供查阅。" + permission["reason"] + permission["next_step"]
        return view
    before, after = verify_review(run)
    if "amendment" in run["plan"]:
        view["amendment"] = run["plan"]["amendment"]
    if "b5_advice" in run["plan"]:
        from ..boardfit.b5_reading import frozen_reading

        view["reading"] = frozen_reading(view["instruction"], info, run["plan"]["b5_advice"])
    candidate = run["candidates"]["local"]
    for label, artifact, manifest in (
        ("before", run["baseline"], before),
        ("after", candidate, after["local"]),
    ):
        design = Eprj3IO.read(artifact["project"])
        verify_readback(design, manifest)
        view[label] = board_view(design, copper=True)
    view.update(
        formats=candidate["formats"],
        before_formats=run["baseline"]["formats"],
        checks=candidate["checks"],
        protected=info["scope"]["protected"],
        allowed=info["scope"]["allowed"],
    )
    verify_review(run)
    # Rejection records are still useful evidence after a later head change.
    # This does not clear stale or allow another decision on that snapshot.
    view["historical_only"] = bool(
        view["stale"] and not view["warning"] and view["status"] == "rejected" and audit["passed"]
    )
    return view


@dataclass
class Session:
    draft: object
    ranking: dict
    revision: str
    review_digest: str
    preview: str | None = None
    edited: bool = False
    amending: str | None = None
    selecting: object | None = None
    saving: str | None = None
    request_id: str | None = None

    def editing_state(self):
        return {"amending": self.amending} if self.amending else {}

    def begin_edit(self, change):
        """Remember the server's prior order even when the page loses its draft."""
        self.check_comparison(restoring=True)
        was_amending = self.amending
        scope = self.ranking["scope"]
        approval = scope["approval"]
        pending = [e for e in approval["events"] if e["timing"] in ("pending", "denied")]
        authority = (
            bool(pending)
            and not scope["locked"]
            and not scope["clarifications"]
            and not any(e["timing"] == "analysis" for e in approval["events"])
        )
        if (
            not self.amending
            and authority
            and (
                approval.get("prerequisites")
                or any(
                    e.get("medium")
                    or e["actor"] not in (None, "我", "我方", "本人")
                    or e.get("actors")
                    for e in pending
                )
            )
        ):
            # Ordinary typing must not downgrade a named or documentary
            # requirement into an anonymous renewal after reloading.
            self.amending = "authority"
        if change is None:
            return
        _fields(change, {"kind", "review_digest"})
        if change["review_digest"] != self.review_digest:
            raise StalePlan("补充条件对应的原话已失效，请重新比选。")
        kind = change["kind"]
        if kind == "restore" and was_amending:
            return kind
        if self.amending and kind != self.amending:
            raise ValueError("请先完成或撤回当前补充，不能切换核对对象。")
        if not ((kind == "authority" and authority) or (kind == "connector" and approval["edge"])):
            raise ValueError("上次比选没有对应的待核对条件。")
        self.amending = kind

    def replace_ranking(self, ranking):
        self.ranking = ranking
        self.review_digest = ranking["review_digest"]
        self.edited = False
        self.amending = None
        self.revision = uuid4().hex

    def check_comparison(self, *, restoring=False):
        if self.edited and not restoring:
            raise StalePlan("需求已经编辑，请重新比选再继续。")
        if not self.ranking or self.ranking.get("review_digest") != self.review_digest:
            raise StalePlan("本页比选摘要已失效，请重新比选。")


class B5Workspace:
    """Separate version history. Only newly generated fixtures can receive an ID."""

    def __init__(self, root, model=None, survey=None):
        self.studio = Studio(Path(root), model)
        self._previews = PreviewRequests(self.studio)
        self.sessions = OrderedDict()
        self.lock = Lock()
        self.catalogue = load_catalogue(survey)

    def _get(self, body):
        if not isinstance(body, dict) or not {"session", "revision"} <= body.keys():
            raise ValueError("请求字段不符，请提供当前会话和比选版本。")
        session = self.sessions.get(_identifier(body["session"]))
        if not session or session.revision != body["revision"]:
            raise StalePlan("本页候选已更新或服务已重启，请重新读取合成原板。")
        return session

    def _new(self):
        project, shell = make_original(self.studio.root / "sources")
        draft = self.studio.open_project(project, shell)
        ranking = rank_fixture(self.studio, draft, comparison_id=uuid4().hex)
        token = uuid4().hex
        if len(self.sessions) >= 8:
            _, old = self.sessions.popitem(last=False)
            self.studio.discard_replacements(old.draft)
        current = Session(draft, ranking, uuid4().hex, ranking["review_digest"])
        self.sessions[token] = current
        return {
            "session": token,
            "revision": current.revision,
            "ranking": ranking,
            "example": example_sheet(draft),
        }

    def _clear_choice(self, session, *, keep):
        self.studio.discard_replacements(session.draft, keep_comparison=keep)
        session.preview = session.selecting = session.request_id = None

    def _prepare(self, action, body):
        common = {"session", "revision"}
        allowed = {
            "b5-edit": set(),
            "b5-rank": {"text", "protected", "use_model"},
            "b5-refresh": set(),
            "b5-preview": {"review_digest", "key", "approve_scope"},
            "b5-sample": {"review_digest", "key", "um"},
            "b5-save": {"id", "approval_digest"},
            "b5-discard": {"id"},
            "b5-decline": set(),
        }
        session = self._get(body)
        if action in ("b5-edit", "b5-rank", "b5-refresh", "b5-preview", "b5-decline"):
            self._clear_choice(
                session, keep=not session.edited and action in ("b5-refresh", "b5-preview")
            )
        if action in ("b5-edit", "b5-rank"):
            # Revoke before field validation. Keep the last submitted text for
            # reference on reload, but never use it for a new authorization.
            session.edited = True
            if action == "b5-edit" or "amend" in body:
                # A malformed edit notification must not shed the existing
                # named party, documentary medium or physical prerequisite.
                # A standalone full rank request is a separate work order.
                session.begin_edit(None)
        try:
            _fields(
                body,
                common | allowed[action],
                {"amend"}
                if action in ("b5-rank", "b5-edit")
                else {"request_id"}
                if action == "b5-preview"
                else (),
            )
        except ValueError:
            if (
                action in ("b5-save", "b5-discard")
                and session.preview
                and session.preview == body.get("id")
            ):
                self.studio.discard(session.preview)
                session.preview = None
            raise
        return session

    def _rank(self, body):
        # Reserve the comparison before releasing the session lock. A slow
        # model response cannot overtake a later edit, cancellation or order.
        with self.lock:
            session = self._prepare("b5-rank", body)
            update = None
            if session.amending and "amend" not in body:
                raise ValueError("原条件仍有效。请补齐依据并重新比选，或撤回补充恢复原话。")
            if "amend" in body:
                change = body["amend"]
                if not isinstance(change, dict) or session.begin_edit(change) == "restore":
                    raise ValueError("请提供补充类型和比选摘要。撤回补充只能恢复原文。")
                update = change["kind"], session.ranking
            if not isinstance(body["protected"], list) or type(body["use_model"]) is not bool:
                raise TypeError("请提供保护网络数组和明确的本机模型选择")
            if body["use_model"] and not isinstance(self.studio.model, LocalGGUF):
                raise ValueError("当前未启动离线模型，仍可使用规则")
            draft = session.draft
            ticket = self.studio.begin_comparison(draft, session_bound=True)
        ranking = rank_fixture(
            self.studio,
            draft,
            body["text"],
            protected=body["protected"],
            use_model=body["use_model"],
            comparison_id=uuid4().hex,
            update=update,
            _ticket=ticket,
        )
        with self.lock:
            session = self._get(body)
            self.studio.check_comparison(draft, ranking["review_digest"])
            session.replace_ranking(ranking)
            return {"session": body["session"], "revision": session.revision, "ranking": ranking}

    def _preview(self, body):
        # Candidate selection is ordered by request arrival. A slow geometric
        # check may finish after an edit, a different choice, or a navigation.
        with self.lock:
            session = self._get(body)
            # Reject an old POST before touching the new choice in this
            # revision. A repeated handle may revoke only its own request.
            try:
                request = self._previews.reserve((body["session"], session.revision), body)
            except StalePlan:
                if body.get("request_id") == session.request_id:
                    self._clear_choice(session, keep=True)
                raise
            self._prepare("b5-preview", body)
            session.check_comparison()
            if body["review_digest"] != session.review_digest:
                raise StalePlan("本页比选摘要已失效")
            draft, ranking = session.draft, session.ranking
            choice = self.studio.choose_comparison(draft, session.review_digest)
            session.selecting = choice
            session.request_id = body.get("request_id")
        plan = None
        issued = False
        try:
            plan = select_fixture(
                self.studio,
                draft,
                ranking,
                body["key"],
                approve_scope=body["approve_scope"],
                _choice=choice,
            )
            with self.lock:
                if self._get(body) is not session or session.selecting is not choice:
                    raise StalePlan("预览已取消或候选已更新，请按最新比选重新确认。")
                self._previews.bind(request, plan["id"])
                result = self._offer(plan, body["key"], session)
                session.preview = plan["id"]
                issued = True
                return result
        finally:
            if plan and not issued:
                self.studio.discard(plan["id"])
            with self.lock:
                if session.selecting is choice:
                    session.selecting = None

    @staticmethod
    def _offer(plan, key, session):
        auth = plan["replacement"]["authorization"]
        return {
            "id": plan["id"],
            "approval_digest": plan["approval_digest"],
            "authorization_version": auth["version"],
            "approval": auth["approval"],
            **({"amendment": plan["amendment"]} if "amendment" in plan else {}),
            "basis_digest": auth["basis_digest"],
            "operation": auth["operation"],
            "review_digest": session.review_digest,
            "key": key,
            "model": plan["replacement"]["new"]["record"]["model"],
            "locks": plan["locks"],
            "protected": plan["protected_nets"],
            "routing": plan["replacement"]["routing_preview"],
            "delta_mm": plan["replacement"]["delta_mm"],
            "base_hash": session.draft.base_hash,
            "records_digest": plan["replacement"]["records_digest"],
        }

    def _save(self, body):
        # Keep the ID cancellable until the final publication check. Releasing
        # the HTTP session lock here lets edits reach Studio during disk I/O.
        with self.lock:
            session = self._prepare("b5-save", body)
            rid = _identifier(body["id"])
            if session.preview != rid or session.saving == rid:
                raise StalePlan("本次预览已经取消、使用或被替换。")
            try:
                session.check_comparison()
            except StalePlan:
                self._clear_choice(session, keep=False)
                raise
            session.saving = rid
            draft, ranking = session.draft, session.ranking
        published = False
        try:
            validate_ranking(draft, ranking)
            with self.lock:
                if self._get(body) is not session or session.preview != rid:
                    raise StalePlan("保存前审批已更新或取消，请按最新比选重新确认。")
            run = self.studio.confirm(rid, approval_digest=body["approval_digest"])
            published = True
        finally:
            self.studio.discard(rid)
            with self.lock:
                if session.saving == rid:
                    session.saving = None
                if session.preview == rid:
                    session.preview = None
                    if published and self.sessions.get(body["session"]) is session:
                        del self.sessions[body["session"]]
        return review_view(self.studio, run["id"])

    def _change(self, action, body):
        session = self._prepare(action, body)
        draft = session.draft
        if action == "b5-edit":
            if "amend" in body and not isinstance(body["amend"], dict):
                raise ValueError("请提供补充类型和当前比选摘要。")
            if session.begin_edit(body.get("amend")) == "restore":
                validate_ranking(draft, session.ranking)
                original = session.ranking
                ranking = rank_fixture(
                    self.studio,
                    draft,
                    original["scope"]["text"],
                    protected=original["protected"],
                    locked=original["locked"],
                    comparison_id=uuid4().hex,
                )
                session.replace_ranking(ranking)
                return {
                    "session": body["session"],
                    "revision": session.revision,
                    "requires_rank": False,
                    "ranking": ranking,
                }
            session.revision = uuid4().hex
            return {
                "session": body["session"],
                "revision": session.revision,
                "requires_rank": True,
                **session.editing_state(),
            }
        if action == "b5-refresh":
            # Recover only the last submitted comparison. Neither confirmation
            # survives a reload, and the browser supplies no scope or plan.
            session.check_comparison(restoring=True)
            self.studio._guard(draft)
            validate_ranking(draft, session.ranking)
            session.revision = uuid4().hex
            return {
                "session": body["session"],
                "revision": session.revision,
                "ranking": session.ranking,
                "requires_rank": session.edited,
                **session.editing_state(),
            }
        if action == "b5-sample":
            session.check_comparison()
            if body["review_digest"] != session.review_digest:
                raise StalePlan("本页比选摘要已失效")
            if session.preview or session.selecting is not None:
                raise StalePlan("请先取消当前预览，再进行只读位移试算")
            self.studio._guard(draft)
            sweep = Sweep.prepare(draft, session.ranking, body["key"])
            info = sweep.info
            um = body["um"]
            if um is None:
                # A literal cap can put the proposed position outside the
                # aperture window. Show why its centre is forbidden.
                um = info["picked_um"]
                if um is None or not info["from_um"] <= um <= info["to_um"]:
                    um = info["center_um"]
            sample = sweep.sample(um)
            self.studio._guard(draft)
            return {"info": info, "sample": sample}
        if action == "b5-decline":
            del self.sessions[body["session"]]
            return {
                "declined": True,
                "copy_created": False,
                "source_unchanged": project_hash(draft.source) == draft.source_hash,
            }
        rid = _identifier(body["id"])
        if not session.preview or rid != session.preview:
            raise StalePlan("本次预览已经取消或被替换")
        session.preview = None
        return {"discarded": self.studio.discard(rid)}

    def _decision(self, action, body):
        _fields(
            body, {"id", "generation", "action"} if action == "b5-review" else {"id", "generation"}
        )
        run = _review(self.studio, body["id"])
        rid = run["id"]
        gen = body["generation"]
        if type(gen) is not int or gen != run["generation"] or run["stale"]:
            raise StalePlan("这份评审已失效或被另一窗口处理，请重新回读。")
        if action == "b5-copy":
            # Verify the saved interpretation before creating a handoff
            # directory. The transactional store also rechecks the receipt.
            audit = audit_replacement(self.studio.root / rid)
            if not audit["passed"]:
                raise StalePlan("历史评审仅供查阅 · " + " / ".join(audit["issues"]))
            item = self.studio.store.editable_copy(rid, gen, "local")
            audit = audit_handoff(self.studio.root / rid, item)
            return {**item, "rechecked": True, "handoff": audit["handoff"]}
        decision = body["action"]
        if decision not in ("accept", "reject", "rollback"):
            raise ValueError("请选择接受、拒绝或回滚")
        if decision == "accept":
            audit = audit_replacement(self.studio.root / rid)
            if not audit["passed"]:
                raise StalePlan("磁盘复核失败 · " + " / ".join(audit["issues"]))
        self.studio.review(rid, decision, "local" if decision == "accept" else None, gen)
        return review_view(self.studio, rid)

    def handle(self, action, body):
        if action == "b5-catalogue":
            _fields(body)
            sheet = intro_sheet()
            return {
                "survey": self.catalogue,
                "text": B5_TEXT,
                "template": blank_sheet(),
                "intro": inspect_sheet(json.dumps(sheet, ensure_ascii=False).encode()),
                "teaching": sheet,
                "teaching_variants": {
                    key: intro_sheet(key)
                    for key in (
                        "direct",
                        "negative",
                        "tall",
                        "stack",
                        "shoulder",
                        "unknown",
                        "mismatch",
                        "drawing",
                    )
                },
                "sheets": curated(self.catalogue),
                "readings": sheet_components(self.catalogue),
                "model": self.studio.model.config.model
                if isinstance(self.studio.model, LocalGGUF)
                else None,
            }
        if action == "b5-inspect":
            _fields(
                body, {"raw"}, {"max_shift_mm", "before_raw", "before_max_shift_mm", "probe_mm"}
            )
            options = dict(body)
            for key in ("raw", "before_raw"):
                if key in options:
                    if not isinstance(options[key], str):
                        raise TypeError("请提供完整的 JSON 原文")
                    options[key] = options[key].encode("utf-8")
            # The structured editor never reparses arbitrary JSON with a
            # last-key-wins browser parser. It starts from validated fields.
            return inspect_sheet(survey=self.catalogue, include_sheet=True, **options)
        if action == "b5-rank":
            return self._rank(body)
        if action == "b5-preview":
            return self._preview(body)
        if action == "b5-save":
            return self._save(body)
        with self.lock:
            if action == "b5-open":
                _fields(body)
                return self._new()
            if action == "b5-discard" and isinstance(body, dict) and "request_id" in body:
                _fields(body, {"session", "revision", "request_id"})
                session = self._get(body)
                discarded, rid = self._previews.cancel(
                    (body["session"], session.revision), body["request_id"]
                )
                if rid and session.preview == rid:
                    session.preview = None
                elif discarded and session.request_id == body["request_id"]:
                    self._clear_choice(session, keep=True)
                return {"discarded": discarded}
            if action in (
                "b5-edit",
                "b5-refresh",
                "b5-sample",
                "b5-discard",
                "b5-decline",
            ):
                return self._change(action, body)
            if action == "b5-history":
                _fields(body, optional={"before"})
                return self.studio.store.history_page(before=body.get("before"))
            if action == "b5-resume":
                _fields(body, {"id"})
                return review_view(self.studio, body["id"])
            if action in ("b5-review", "b5-copy"):
                return self._decision(action, body)
        raise ValueError("未知 B5 操作")
