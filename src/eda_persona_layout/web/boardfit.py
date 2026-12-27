"""Same-origin adapter for BoardFit. Only IDs may select stored candidates."""

import json
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from uuid import uuid4

from ..boardfit.contrast import compare_candidates
from ..boardfit.dimensions import dimensions
from ..boardfit.native_check import previous_native, verify_native
from ..boardfit.store import StalePlan, evidence_bytes, verify_readback, verify_review
from ..boardfit.workflow import Studio
from ..core.revision_meta import digest
from ..eda.board_shape import outline_radius
from ..eda.component_dimensions import KEY as MEASUREMENTS
from ..eda.eprj3 import Eprj3IO
from ..eda.saved_pads import Footprints
from .b5_workspace import B5Workspace
from .lamp_workspace import LampWorkspace
from .port_workspace import PortWorkspace
from .preview_requests import PreviewRequests


def board_view(design, *, copper=False):
    board = design.board.bbox()
    view = {
        "width": board.width,
        "height": board.height,
        "corner_radius_mm": outline_radius(design),
        "name": design.project_name,
        "parts": [
            {
                "ref": c.designator,
                "role": c.role,
                "x": c.pcb_pos.x - board.min_x,
                "y": c.pcb_pos.y - board.min_y,
                "w": c.width_mm,
                "h": c.footprint_depth_mm,
                "z": c.height_mm,
                "height_source": (
                    design.metadata.get(MEASUREMENTS, {}).get(c.designator, {}).get("source")
                    if "height_mm" in design.metadata.get(MEASUREMENTS, {}).get(c.designator, {})
                    else "工程标称"
                    if "height_mm" in c.model_fields_set
                    else "缺失，待补录"
                ),
                "rotation": c.pcb_rotation,
                "layer": c.layer,
                "package": c.package,
                "value": c.value,
            }
            for c in design.components
        ],
        "nets": {n.net_name: sorted({ref for ref, _ in n.nodes}) for n in design.nets},
    }
    if copper:
        route = Eprj3IO.read_copper(design)
        for row in [*route["tracks"], *route["vias"]]:
            for key in ("start", "end", "center"):
                if key in row:
                    x, y = row[key]
                    row[key] = [x - board.min_x, y - board.min_y]
        view["copper"] = route
        pads = {}
        footprints = Footprints.read(design)
        view["drills"] = dict(footprints.holes)
        for pad in footprints(design):
            w, h = pad.local_size or (pad.width, pad.height)
            pads.setdefault(pad.ref, []).append(
                {
                    "x": pad.center[0] - board.min_x,
                    "y": pad.center[1] - board.min_y,
                    "w": w,
                    "h": h,
                    "net": pad.net,
                    "number": pad.number,
                    "layers": pad.layers,
                    "shape": pad.shape,
                    "drill": pad.drill_diameter,
                    "rotation": design.get_component(pad.ref).pcb_rotation if pad.local_size else 0,
                }
            )
        view["pads"] = pads
    return view


class PanelWorkspace:
    _drawing_limit = 4 * 1024 * 1024

    def __init__(self, root, model=None, *, survey=None):
        self.studio = Studio(root, model)
        self._previews = PreviewRequests(self.studio)
        self.drafts = {}
        self.lock = Lock()
        self._native_lock = Lock()
        self._drawings = OrderedDict()
        self.ports = PortWorkspace(self, self._previews)
        self.b5 = B5Workspace(self.studio.root / "b5", model, survey)
        self.lamps = LampWorkspace(self.studio.root / "generation")

    def _drawing(self, artifact, manifest, measurements=None):
        # Each request verifies the files first. Only the immutable rendering
        # can be reused. Legacy measurements can differ for identical PCBs.
        key = artifact["hash"], digest(measurements)
        with self.lock:
            raw = self._drawings.get(key)
            if raw is not None:
                self._drawings.move_to_end(key)
        if raw is not None:
            return json.loads(raw)
        design = Eprj3IO.read(artifact["project"], measurements=measurements)
        verify_readback(design, manifest)
        view = board_view(design, copper=True)
        raw = json.dumps(view, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
        if len(raw) <= self._drawing_limit:
            with self.lock:
                self._drawings[key] = raw
                self._drawings.move_to_end(key)
                while (
                    len(self._drawings) > 48
                    or sum(map(len, self._drawings.values())) > self._drawing_limit
                ):
                    self._drawings.popitem(last=False)
        return json.loads(raw)

    def _open(self, body):
        project = body.get("project")
        if body.get("mode", "new") not in ("new", "reuse"):
            raise ValueError("工作方式必须是面板新建或保留原壳")
        if "project" in body and not (
            (isinstance(project, (str, Path)) and str(project).strip())
            or (project == "" and body.get("template") in ("ring", "single"))
        ):
            raise ValueError("请选择本机工程或 .eprj3 索引")
        if body.get("shell") and not project:
            raise ValueError("需要先选择与原壳配对的本地工程")
        if project and body.get("mode") == "new":
            raise ValueError("导入工程只能按保留原壳模式评审")
        if "size" in body and not project:
            size = body["size"]
            if (
                not isinstance(size, (list, tuple))
                or len(size) != 2
                or any(type(v) not in (float, int) or not 10 <= v <= 300 for v in size)
            ):
                raise ValueError("模板板框需要两个 10 至 300 mm 的尺寸")
        if project:
            draft = self.studio.open_project(project, body.get("shell"))
        else:
            draft = self.studio.open_template(
                body.get("template", "ring"),
                reuse=body.get("mode") == "reuse",
                size=body.get("size"),
                key=body.get("workspace"),
            )
        token = uuid4().hex
        with self.lock:
            if len(self.drafts) >= 48:
                self.drafts.pop(next(iter(self.drafts)))
            self.drafts[token] = draft
        try:
            board = board_view(draft.design, copper=draft.base is not None)
        except (ValueError, KeyError, TypeError):
            board = board_view(draft.design)
            draft.notes.append("原板铜线或焊盘几何无法完整解析，当前只展示器件与开孔")
        items = draft.items()
        return {
            "id": token,
            "workspace": draft.key,
            "generation": draft.generation,
            "items": items,
            "dimensions": dimensions(draft, items=items),
            "mode": draft.mode,
            "template": draft.template_name,
            "origin": draft.origin,
            "notes": draft.notes,
            "spec": draft.spec.model_dump(),
            "board": board,
            "source_hash": draft.source_hash,
            "base_hash": draft.base_hash,
            "shell_hash": draft.shell_hash,
            "model": self.studio.model.config.model if self.studio.model else None,
            "zones": [z.model_dump() for z in draft.zones],
        }

    def handle(self, action, body):
        if not isinstance(body, dict):
            raise TypeError("请求内容必须是 JSON 对象")
        if action == "open":
            return self._open(body)
        if action.startswith("lamp-"):
            return self.lamps.handle(action.removeprefix("lamp-"), body)
        if action.startswith("b3-"):
            return self.ports.handle(action, body)
        if action.startswith("b5-"):
            return self.b5.handle(action, body)
        if action == "history":
            return self.studio.store.history_page(before=body.get("before"))
        if action == "plan":
            if not isinstance(body.get("draft"), str):
                raise ValueError("请提供当前面板草稿和设计要求")
            with self.lock:
                draft = self.drafts.get(body.get("draft"))
            if draft is None:
                raise ValueError("草稿已过期，请重新载入面板")
            request = self._previews.reserve(body["draft"], body)
            superseded = self.studio.superseded_panel(
                draft,
                body.get("text"),
                submitted_scope=any(
                    key in body
                    for key in ("protected_nets", "locked", "protect_others", "zones", "tolerance")
                ),
            )
            if "text" not in body or body.get("model", "mock") not in ("local", "mock"):
                if not superseded:
                    self.studio.discard_draft(draft)
                if "text" not in body:
                    raise ValueError("请提供当前面板草稿和设计要求")
                raise ValueError("请明确选择 Mock 或本机离线模型")
            if superseded:
                edits = body.get("edits")
                refs = "、".join(r for r in draft.items() if isinstance(edits, dict) and r in edits)
                raise StalePlan(
                    f"切换模板或调整板框后，旧草稿的{refs or '面板'}坐标可能冲突。"
                    "请从当前预览返回编辑，重新核对坐标和锁定项。"
                )
            result = self.studio.plan(
                draft,
                body["text"],
                edits=body.get("edits"),
                zones=body.get("zones", []),
                locked=body.get("locked", []),
                protected=body.get("protected_nets", []),
                protect_others=body.get("protect_others", False),
                compare_routing=body.get("compare_routing", False),
                balance_contacts=body.get("balance_contacts", False),
                tolerance=body.get("tolerance", 0.1),
                model=body.get("model") == "local",
            )
            try:
                if (
                    result["board_size_mm"] != list(draft.spec.board_size_mm)
                    or result["template"] != draft.template_name
                ):
                    result["resized_draft"] = self._open(
                        {
                            "mode": draft.mode,
                            "template": result["template"],
                            "workspace": draft.key,
                            "size": result["board_size_mm"],
                        }
                    )
                self._previews.bind(request, result.get("id"))
            except Exception:
                if result.get("id"):
                    self.studio.discard(result["id"])
                raise
            return result
        if action == "discard" and set(body) == {"draft", "request_id"}:
            if not isinstance(body["draft"], str) or len(body["draft"]) != 32:
                raise ValueError("请提供当前面板草稿。")
            discarded, _ = self._previews.cancel(body["draft"], body["request_id"])
            return {"discarded": discarded}
        rid = body.get("id")
        if not isinstance(rid, str) or not rid:
            raise ValueError("缺少有效的计划或评审编号")
        if action == "discard":
            if set(body) != {"id"}:
                raise ValueError("撤销预览只需要本次计划编号。")
            return {"discarded": self.studio.discard(rid)}
        if action == "confirm":
            if set(body) - {"id", "approval_digest"}:
                self.studio.discard(rid)
                raise ValueError("确认时不能改写需求或保护范围。旧计划已失效，请重新预览。")
            if "approval_digest" in body:
                return self.studio.confirm(rid, approval_digest=body["approval_digest"])
            return self.studio.confirm(rid)
        if action == "native":
            if set(body) != {"id", "generation", "choice"}:
                raise ValueError("原生核查只接受评审编号、当前版本和候选名称。")
            if not self._native_lock.acquire(blocking=False):
                raise ValueError("本工作台已有原生检查正在进行，请稍后再试。")
            try:
                return verify_native(self.studio.store, rid, body["generation"], body["choice"])
            finally:
                self._native_lock.release()
        if action == "editable-copy":
            if set(body) != {"id", "generation", "choice"}:
                raise ValueError("编辑副本只使用当前工作台中新建的独立目录")
            return self.studio.store.editable_copy(rid, body["generation"], body["choice"])
        if action == "review":
            if set(body) - {"id", "generation", "choice", "action"}:
                raise ValueError("评审只接受已保存的版本、操作和候选名称。")
            if type(body.get("generation")) is not int or body["generation"] < 0:
                raise ValueError("评审需要当前版本号，请刷新页面")
            if body.get("action") not in ("accept", "reject", "rollback"):
                raise ValueError("不支持的评审操作")
            if (
                "choice" in body
                and body["choice"] is not None
                and not isinstance(body["choice"], str)
            ):
                raise ValueError("请选择有效的候选方案")
            return self.studio.review(rid, body["action"], body.get("choice"), body["generation"])
        if action == "resume":
            return self.studio.store.resume(rid, include_events=True)
        if action == "events":
            return self.studio.store.earlier_events(rid, body.get("before"))
        if action == "contrast":
            if set(body) != {"id", "generation", "left", "right"}:
                raise ValueError("方案对比只接受评审编号、版本和两个候选名称")
            run = self.studio.store.get(rid)
            pair, left, right = compare_candidates(
                run, body["generation"], body["left"], body["right"]
            )
            state = self.studio.store.detail_state(rid)["review"]
            if (
                state["generation"] != run["generation"]
                or state["status"] != run["status"]
                or state["choice"] != run.get("choice")
            ):
                raise StalePlan("对比期间评审已改变，请刷新。")
            pair.update(
                review=state,
                before=board_view(left, copper=True),
                after=board_view(right, copper=True),
            )
            return pair
        if action == "detail":
            run = self.studio.store.get(rid)
            kind = body.get("choice")
            if not isinstance(kind, str) or kind not in run["candidates"]:
                raise ValueError("没有该候选的工程证据")
            candidate = run["candidates"][kind]
            old = run["baseline"]
            # The UI renders a side-by-side table even when only one PCB
            # is selected. Recheck every column before serving that view.
            baseline, manifests = verify_review(run)
            diff = evidence_bytes(
                Path(candidate["project"]).parent / "diff.json",
                candidate.get("evidence", {}).get("diff.json"),
            )
            before = self._drawing(old, baseline, run["plan"].get("component_measurements") or None)
            after = self._drawing(candidate, manifests[kind])
            return {
                **self.studio.store.detail_state(rid),
                "native": previous_native(self.studio.store, run, kind),
                "before": before,
                "after": after,
                "diff": json.loads(diff),
            }
        raise ValueError("未知的工作台操作")
