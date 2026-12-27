"""Local 555 workbench. Review input separately from the chosen teaching circuit.

A workspace has one live sheet of paper: editing, starting in another tab or
opening an archive invalidates its pending confirmation. No model or external
path is accepted through this API. A generated project is still provisional
until the exact bytes in the private directory have passed readback.
"""

import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

from ..agents.functional_plan import ModuleChoice, assembly_record, choice_schema, expand_choice
from ..agents.generation_scope import inspect_request
from ..agents.orchestrator import HardwareWorkflowOrchestrator
from ..agents.repair_review import topology_id
from ..agents.schemas import DesignBrief
from ..boardfit.generation_check import inspect_generation
from ..boardfit.generation_evidence import CONTRACT_FILE, read_bom, review_requirements
from ..boardfit.store import StalePlan, local_path, output_path
from ..core.revision_meta import META_FILE, digest, sha256
from ..core.units import (
    A4_SCH_HEIGHT_UNITS,
    A4_SCH_WIDTH_UNITS,
    A4_TITLE_BLOCK_FORBIDDEN,
    SCH_UNIT_MM,
)
from ..critic.breathing import requests_breathing
from ..eda.eprj3 import Eprj3IO, publish_files
from ..llm.circuit_gguf import json_object
from ..llm.provider import UnifiedLLMClient, resolve_provider

_DEFAULT_TEXT = "需要锂电供电的呼吸灯，用 TLC555，带 USB-C 充电。呼吸主灯需要8颗，充电指示灯另计。"
_DEFAULTS = {
    "light": "single_red",
    "timing_r": "100k",
    "timing_c": "22uF",
    "emitter": "220",
    "program": "10k",
    "indicator_series": "R_LED",
}
_ID = re.compile("[0-9a-f]{32}")
_CHECK_FIELDS = {"session", "seq", "text", "choice"}
_STALE = "原话、选项或工作台已变化。请重新核对并确认新副本。"


def _options():
    schema = choice_schema()["properties"]
    return {k: [v for v in schema[k]["enum"] if v != "none"] for k in _DEFAULTS}


def _selection(choice):
    """Only an explicit known teaching circuit may be previewed or generated."""
    if (
        not isinstance(choice, dict)
        or set(choice) != _DEFAULTS.keys()
        or any(choice[k] not in values for k, values in _options().items())
    ):
        raise ValueError("样板选项不完整或超出允许范围，请重新核对。")
    return ModuleChoice(
        inlet="USB-C_CC",
        cell="protected_1S",
        charger="TP4056",
        timer="TLC555",
        drive="BCV47",
        charger_input="inlet.VBUS",
        load_power="switch.OUT",
        brightness="timer.RAMP",
        return_path="common_GND",
        **choice,
    )


def _validate_text(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 4096 or not text.strip() or "\0" in text:
        raise ValueError("请填写完整要求，最多 4096 个字符。")


def _preview(body):
    text = body["text"]
    _validate_text(text)
    choice = _selection(body["choice"])
    record = inspect_request(text)
    circuit = expand_choice(choice, "BoardFit-555").to_design()
    assembly = assembly_record(circuit, choice) | {"requested": record["requested"]}
    review = review_requirements(record, circuit, method="reference", assembly=assembly)
    if not requests_breathing(text):
        review["problems"].insert(
            0,
            {
                "key": "scope",
                "code": "REQUIREMENT_UNRESOLVED",
                "message": "样板用于锂电、555 呼吸灯和 USB-C 充电。请说明所需的电路和供电方式。",
            },
        )
    return {
        "requirements": record,
        "review": review,
        "ready": not review["problems"],
        "choice": body["choice"],
        "topology_sha256": topology_id(circuit),
        "selection_sha256": assembly["selection_sha256"],
    }


def _binding(preview, body, target):
    return {
        "version": 1,
        "operation": "create_copy",
        "target": target,
        "session_sha256": sha256(body["session"].encode()),
        "seq": body["seq"],
        "input_sha256": preview["requirements"]["input_sha256"],
        "requirements_revision": preview["requirements"]["revision"],
        "selection_sha256": preview["selection_sha256"],
        "topology_sha256": preview["topology_sha256"],
        "proposal_check": digest(preview["review"]),
    }


def _build(directory, body, receipt):
    # All choices are explicit and rechecked by the same workflow as CLI
    # generation. No approval flag from a model or from the text is used.
    client = UnifiedLLMClient(resolve_provider("mock"))
    worker = HardwareWorkflowOrchestrator(
        client,
        native_lcsc_build=False,
        reference_selection=_selection(body["choice"]).model_dump(),
        reference_confirmation=receipt,
    )
    result = worker.run_wish(
        DesignBrief(wish_text=body["text"], project_name="BoardFit-555", max_repair_rounds=0),
        directory,
    )
    if not result.ok:
        issues = result.critic_report.findings_by_designator.values()
        reason = " / ".join(issue["message"] for group in issues for issue in group)
        raise ValueError(reason or "未完成独立读回，没有保存工程。")


def _read(folder, *, text=None):
    if text is None:
        text = json_object(local_path(folder / CONTRACT_FILE).read_bytes())["text"]
    if not isinstance(text, str):
        raise TypeError("本地副本缺少原始需求。")
    report, proof = inspect_generation(folder, text)
    if not proof:
        raise ValueError("副本复验失败。" + report["error"])
    if report["method"] != "reference" or proof.files.meta.run_id != folder.name:
        raise ValueError("副本编号与本次样板记录不符。")
    return report, proof


def _render(folder, report, proof):
    from .boardfit import board_view

    sheet = Eprj3IO.read_schematic(proof.files.project)
    parts = {
        c.designator: {
            "x_mm": c.sch_pos.x,
            "y_mm": c.sch_pos.y,
            "rotation_deg": c.sch_rotation,
            "name": c.name,
            "value": c.value,
            "pins": {p.number: p.net for p in c.pins},
        }
        for c in sheet.components
    }
    board = board_view(proof.pcb, copper=True)
    prefix = {"modules": "module", "terminals": "terminal"}.get(report["method"], "generation")
    bom = read_bom(local_path(folder / f"{prefix}_bom.csv").read_bytes())
    if not proof.unchanged():
        raise StalePlan("读取期间副本发生变化，请重新从盘上打开。")
    return {
        "copy": {
            "id": folder.name,
            "path": str(folder),
            "project": str(proof.files.project),
            "hashes": proof.files.hashes,
            "created": proof.files.meta.created_at,
        },
        "requirements": report["requirements"],
        "review": report["requirement_check"],
        "ready": False,
        "choice": {k: report["choices"][k] for k in _DEFAULTS if k in report["choices"]},
        "geometry": report["geometry"],
        "topology_sha256": report["topology_sha256"],
        "board": board,
        "sheet": {
            "parts": parts,
            "wires": [line.model_dump(mode="json") for line in sheet.wires],
            "labels": [name.model_dump(mode="json") for name in sheet.net_labels],
            "size_mm": [A4_SCH_WIDTH_UNITS * SCH_UNIT_MM, A4_SCH_HEIGHT_UNITS * SCH_UNIT_MM],
            "title_screen_mm": [v * SCH_UNIT_MM for v in A4_TITLE_BLOCK_FORBIDDEN],
        },
        "bom": bom,
    }


class GenerationViewer:
    """Bind one local input at startup. Requests contain no filesystem selector."""

    def __init__(self, folder, *, wish_text=None):
        self.folder = local_path(folder)
        self.session = uuid4().hex
        if wish_text is not None:
            _validate_text(wish_text)
        self.wish_text = wish_text
        self.version = self._version()
        if self.version[CONTRACT_FILE] is None and wish_text is None:
            raise ValueError("目录缺少需求原件。核对旧档时请用 --wish-text 提供生成时的原话。")

    def _version(self):
        contract = local_path(self.folder / CONTRACT_FILE, must_exist=False)
        return {
            META_FILE: sha256(local_path(self.folder / META_FILE).read_bytes()),
            CONTRACT_FILE: sha256(contract.read_bytes()) if contract.is_file() else None,
        }

    def handle(self, action, body):
        if action == "lamp-start" and not body:
            return {"session": self.session, "readonly": True}
        if action != "lamp-read" or body != {"session": self.session}:
            raise StalePlan("只读窗口只能查看启动时指定的本机工程。")
        if self.version != self._version():
            raise StalePlan("工程版本或需求原件已变化，请核实后重启只读窗口。")
        text = self.wish_text
        if text is None:
            text = json_object(local_path(self.folder / CONTRACT_FILE).read_bytes()).get("text")
            _validate_text(text)
        report, proof = inspect_generation(self.folder, text)
        if not proof:
            raise ValueError("盘上复验失败。" + report["error"])
        data = _render(self.folder, report, proof)
        if self.version != self._version():
            raise StalePlan("读取期间原件版本变化。请重新核对。")
        data["provenance"] = {
            k: report[k]
            for k in (
                "method",
                "source",
                "requirements_source",
                "local_evidence",
                "weight_sha256",
                "response_hashes",
                "request_seconds",
                "response_verified",
                "terminal_review",
                "program",
                "choices",
                "selection_sha256",
                "critic_advice",
            )
            if k in report
        }
        return data


class LampWorkspace:
    def __init__(self, root):
        self.root = output_path(root)
        self._lock = Lock()
        self._session = None
        self._seq = 0
        self._plan = None

    def _folder(self, target):
        if not isinstance(target, str) or not _ID.fullmatch(target):
            raise ValueError("请从工作台选择本机副本编号。")
        return output_path(self.root / target)

    def _history(self):
        root = output_path(self.root)
        if not root.is_dir():
            return []
        history = []
        for path in root.iterdir():
            if not _ID.fullmatch(path.name):
                continue
            try:
                meta = local_path(self._folder(path.name) / META_FILE)
                history.append({"id": path.name, "modified": meta.stat().st_mtime})
            except (ValueError, OSError):
                continue
        return sorted(history, key=lambda row: -row["modified"])[:40]

    def _start(self, body):
        if body:
            raise ValueError("样板工作台只接受本机生成的会话。")
        with self._lock:
            self._session = token = uuid4().hex
            self._seq = 0
            self._plan = None
        return {
            "session": token,
            "text": _DEFAULT_TEXT,
            "choice": _DEFAULTS.copy(),
            "options": _options(),
            "history": self._history(),
        }

    def _live(self, body):
        if (
            not self._session
            or body.get("session") != self._session
            or type(body.get("seq")) is not int
            or body["seq"] != self._seq
        ):
            raise StalePlan(_STALE)

    def _advance(self, body):
        with self._lock:
            if not self._session or body.get("session") != self._session:
                raise StalePlan(_STALE)
            seq = body.get("seq")
            if type(seq) is not int or not 0 < seq < 2**53:
                self._plan = None
                raise ValueError("无效的输入版本，请重新核对。")
            if seq <= self._seq:
                raise StalePlan(_STALE)
            self._seq = seq
            self._plan = None

    def handle(self, action, body):
        if action == "start":
            return self._start(body)
        if action == "confirm":
            return self._confirm(body)
        self._advance(body)
        fields = {"session", "seq"}
        if action == "discard" and set(body) == fields:
            return {"discarded": True}
        if action == "check" and set(body) == _CHECK_FIELDS:
            preview = _preview(body)
            with self._lock:
                self._live(body)
                if preview["ready"]:
                    target = uuid4().hex
                    commitment = digest(_binding(preview, body, target))
                    self._plan = (target, commitment)
                    preview.update(id=target, approval_digest=commitment)
                return preview
        if action == "read" and set(body) == fields | {"copy"}:
            folder = self._folder(body["copy"])
            response = _render(folder, *_read(folder))
            with self._lock:
                self._live(body)
                return response
        raise ValueError("样板核对只接受当前会话、输入、选项或本机副本编号。")

    def _confirm(self, body):
        with self._lock:
            if not self._session or body.get("session") != self._session or not self._plan:
                raise StalePlan(_STALE)
            target, expected = self._plan
            self._plan = None
            self._live(body)
            if (
                set(body) != _CHECK_FIELDS | {"id", "approval_digest", "confirmed"}
                or body["id"] != target
                or body["approval_digest"] != expected
                or body["confirmed"] is not True
            ):
                raise StalePlan(_STALE)
        preview = _preview(body)
        binding = _binding(preview, body, target)
        if not preview["ready"] or digest(binding) != expected:
            raise StalePlan(_STALE)
        receipt = binding | {"confirmed": True, "approval_digest": expected}
        folder = self._folder(target)
        if folder.exists():
            raise StalePlan("目标目录已存在，未覆盖。请重新核对。")
        with TemporaryDirectory(prefix="boardfit-555-") as temp:
            private = Path(temp) / target
            _build(private, body, receipt)
            report, verified = _read(private, text=body["text"])
            if (
                report["topology_sha256"] != binding["topology_sha256"]
                or report["selection_sha256"] != binding["selection_sha256"]
                or report["requirements"]["revision"] != binding["requirements_revision"]
            ):
                raise StalePlan("生成内容与确认方案不一致。")
            files = {}
            for name, checksum in verified.files.hashes.items():
                data = local_path(private / name).read_bytes()
                if sha256(data) != checksum:
                    raise StalePlan("生成附件发生变化，请重新核对。")
                files[Path(name)] = data
            files[Path(META_FILE)] = verified.files.meta.model_dump_json(indent=2).encode()
            if not verified.unchanged():
                raise StalePlan("写入前工程附件已变化。")
            with self._lock:
                self._live(body)
                publish_files(self._folder(target), files, create_only=True)
        return _render(folder, *_read(folder, text=body["text"]))
