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
    decode_sheet,
    example_sheet,
    inspect_sheet,
    intro_sheet,
)
from ..boardfit.b5_library_sheet import curated, sheet_components
from ..boardfit.b5_review import rank_fixture, select_fixture
from ..boardfit.b5_survey_view import load_catalogue
from ..boardfit.b5_sweep import Sweep
from ..boardfit.port_audit import audit_handoff, audit_replacement
from ..boardfit.store import StalePlan, project_hash, verify_readback, verify_review
from ..boardfit.workflow import Studio
from ..eda.eprj3 import Eprj3IO
from ..llm.local_gguf import LocalGGUF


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
        return view
    before, after = verify_review(run)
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
    preview: str | None = None


class B5Workspace:
    """Separate version history. Only newly generated fixtures can receive an ID."""

    def __init__(self, root, model=None, survey=None):
        self.studio = Studio(Path(root), model)
        self.sessions = OrderedDict()
        self.lock = Lock()
        self.catalogue = load_catalogue(survey)

    def _get(self, body):
        session = self.sessions.get(_identifier(body["session"]))
        if not session or session.revision != body["revision"]:
            raise StalePlan("本页候选已更新或服务已重启，请重新读取合成原板。")
        return session

    def _new(self):
        project, shell = make_original(self.studio.root / "sources")
        draft = self.studio.open_project(project, shell)
        ranking = rank_fixture(self.studio, draft)
        token = uuid4().hex
        if len(self.sessions) >= 8:
            _, old = self.sessions.popitem(last=False)
            self.studio.discard_replacements(old.draft)
        current = Session(draft, ranking, uuid4().hex)
        self.sessions[token] = current
        return {
            "session": token,
            "revision": current.revision,
            "ranking": ranking,
            "example": example_sheet(draft),
        }

    def _change(self, action, body):
        common = {"session", "revision"}
        allowed = {
            "b5-rank": {"text", "protected", "use_model"},
            "b5-preview": {"review_digest", "key", "approve_scope"},
            "b5-sample": {"review_digest", "key", "um"},
            "b5-save": {"id", "approval_digest"},
            "b5-discard": {"id"},
            "b5-decline": set(),
        }
        _fields(body, common | allowed[action])
        session = self._get(body)
        draft = session.draft
        if action == "b5-rank":
            self.studio.discard_replacements(draft)
            session.preview = None
            # Invalidate the previous comparison even when the new text fails.
            session.ranking = {}
            if not isinstance(body["protected"], list) or type(body["use_model"]) is not bool:
                raise TypeError("请提供保护网络数组和明确的本机模型选择")
            if body["use_model"] and not isinstance(self.studio.model, LocalGGUF):
                raise ValueError("当前未启动离线模型，仍可使用规则")
            ranking = rank_fixture(
                self.studio,
                draft,
                body["text"],
                protected=body["protected"],
                use_model=body["use_model"],
            )
            session.ranking = ranking
            session.revision = uuid4().hex
            return {"session": body["session"], "revision": session.revision, "ranking": ranking}
        if action in ("b5-sample", "b5-preview"):
            if not session.ranking or body["review_digest"] != session.ranking["review_digest"]:
                raise StalePlan("本页比选摘要已失效")
            if action == "b5-sample":
                if session.preview:
                    raise StalePlan("请先取消当前预览，再进行只读位移试算")
                self.studio._guard(draft)
                sweep = Sweep.prepare(draft, session.ranking, body["key"])
                info = sweep.info
                um = body["um"]
                if um is None:
                    um = info["picked_um"] if info["picked_um"] is not None else info["center_um"]
                sample = sweep.sample(um)
                self.studio._guard(draft)
                return {"info": info, "sample": sample}
            plan = select_fixture(
                self.studio,
                draft,
                session.ranking,
                body["key"],
                approve_scope=body["approve_scope"],
            )
            session.preview = plan["id"]
            return {
                "id": plan["id"],
                "approval_digest": plan["approval_digest"],
                "key": body["key"],
                "model": plan["replacement"]["new"]["record"]["model"],
                "locks": plan["locks"],
                "protected": plan["protected_nets"],
                "routing": plan["replacement"]["routing_preview"],
                "delta_mm": plan["replacement"]["delta_mm"],
                "base_hash": draft.base_hash,
                "records_digest": plan["replacement"]["records_digest"],
            }
        if action == "b5-decline":
            self.studio.discard_replacements(draft)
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
        if action == "b5-discard":
            self.studio.discard(rid)
            return {"discarded": True}
        run = self.studio.confirm(rid, approval_digest=body["approval_digest"])
        del self.sessions[body["session"]]
        return review_view(self.studio, run["id"])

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
                "sheets": curated(self.catalogue),
                "readings": sheet_components(self.catalogue),
                "model": self.studio.model.config.model
                if isinstance(self.studio.model, LocalGGUF)
                else None,
            }
        if action == "b5-inspect":
            _fields(body, {"raw"})
            if not isinstance(body["raw"], str):
                raise TypeError("请提供完整的 JSON 原文")
            raw = body["raw"].encode("utf-8")
            result = inspect_sheet(raw, survey=self.catalogue)
            # The structured editor never reparses arbitrary JSON with a
            # last-key-wins browser parser. It starts from validated fields.
            return {**result, "sheet": decode_sheet(raw).model_dump()}
        with self.lock:
            if action == "b5-open":
                _fields(body)
                return self._new()
            if action in (
                "b5-rank",
                "b5-preview",
                "b5-sample",
                "b5-save",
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
