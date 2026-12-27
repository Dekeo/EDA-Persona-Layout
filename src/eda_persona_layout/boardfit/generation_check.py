"""Read-only consistency checks for an offline constrained generation.

The result checks local artefacts against each other. It cannot attest who
created them, or establish model identity without independent process records.
"""

import csv
import io
import math
import re
from dataclasses import dataclass
from pathlib import Path

from ..agents.functional_plan import (
    assemble_modules,
    choice_schema,
    module_messages,
    parts_and_terminals,
)
from ..agents.repair_review import topology_id
from ..agents.schemas import DesignBrief
from ..agents.terminal_plan import assemble_terminals, terminal_messages, terminal_schema
from ..core.models import CircuitDesign
from ..core.revision_inputs import ENCLOSURE, SNAPSHOT, TRACE, RevisionFiles, read_revision_files
from ..core.revision_meta import RevisionContext, build_revision_meta, digest, sha256
from ..critic.breathing import review_breathing
from ..critic.critic import DesignCritic
from ..eda.eprj3 import Eprj3IO
from ..llm.circuit_gguf import circuit_payload, json_object
from ..persona.schematic_restyler import verify_pin_connections
from ..placement.enclosure_handoff import build_enclosure_spec
from ..placement.extractor import ConstraintExtractor
from .generation_trace import consistent_execution
from .store import local_path
from .verification import verify_kit_readback

_METHODS = {
    "modules": ("module", module_messages, lambda _: choice_schema(), assemble_modules, 512),
    "terminals": ("terminal", terminal_messages, terminal_schema, assemble_terminals, 1300),
}


class _Inconsistent(ValueError):
    pass


def _check(ok, message):
    if not ok:
        raise _Inconsistent(message)


def _revision(folder):
    files = read_revision_files(folder, 1, direct=True)
    meta = files.meta
    _check(
        meta and meta.ok and meta.generation_mode == "wish" and files.project,
        "缺少成功的新板生成清单或工程",
    )
    _check(meta.raw_hashes == files.hashes, "交付文件缺失、增减或摘要变化")
    # Use only enumerated local paths, never a path supplied by a receipt.
    raw = {Path(k): local_path(folder / k).read_bytes() for k in files.hashes}
    context = RevisionContext(**{k: getattr(meta, k) for k in RevisionContext.model_fields})
    rebuilt = build_revision_meta(context, raw)
    _check(
        rebuilt.model_dump(exclude={"created_at", "status"})
        == meta.model_dump(exclude={"created_at", "status"}),
        "无法从现有工程重建版本清单",
    )
    return files, raw


def _adoption(trace, receipt, wish):
    generation = trace["provider_info"]["generation"]
    local = trace["provider_info"]["local_generation"]
    proposal, call, settings = receipt["proposal"], receipt["model_call"], receipt["settings"]
    version = receipt["version"]
    _check(type(version) is int and version in {1, 2, 3}, "不支持的生成凭据版本")
    review_enabled = settings.get("terminal_review", False)
    _check(
        type(review_enabled) is bool and (not review_enabled or receipt["method"] == "terminals"),
        "复查只能用于指定的本机逐脚请求",
    )
    if version == 3:
        review = generation["terminal_review"]
        _check(
            review_enabled
            and trace["repair_rounds"] == 1
            and review == proposal["terminal_review"]
            and review["status"] == "verified"
            and [
                t["details"]["terminal_review"]
                for t in trace["traces"]
                if "terminal_review" in t["details"]
            ]
            == [review],
            "未能核实唯一一次端子复查及其结论",
        )
        calls = [receipt["initial_call"], call]
    else:
        _check(
            "initial_call" not in receipt
            and "terminal_review" not in generation
            and "terminal_review" not in proposal,
            "端子复查记录与凭据版本不符",
        )
        calls = [call]
    _check(
        trace["ok"] is True
        and type(trace["exit_code"]) is int
        and trace["exit_code"] == 0
        and trace["mode"] == "wish"
        and generation["adopted"] is True
        and proposal["fallback"] is False
        and digest(generation["proposals"]) == digest([proposal])
        and digest(local["calls"]) == digest(calls)
        and digest(settings) == digest(local["settings"])
        and type(proposal["request"]) is int
        and proposal["request"] == len(calls)
        and generation["method"] == receipt["method"] == settings["strategy"] == proposal["method"]
        and generation["wish_sha256"] == receipt["input_sha256"] == sha256(wish.encode()),
        "原始需求、调用记录或最终采纳的方案不一致",
    )
    _check(
        settings["offline"] is True
        and type(settings["process_owned"]) is bool
        and settings["temperature"] == 0
        and settings["seed"] == 42
        and settings["max_requests"] == (2 if review_enabled else 1)
        and re.fullmatch(r"[0-9a-f]{64}", settings["weight_sha256"])
        and proposal["response_sha256"] == call["response_sha256"],
        "模型设置或回复依据不一致",
    )
    for i, attempt in enumerate(calls, 1):
        _check(
            type(attempt["request"]) is int
            and attempt["request"] == i
            and attempt["mode"] == receipt["method"]
            and attempt["received"] is True
            and attempt["valid_json"] is True
            and attempt["truncated"] is False
            and "error" not in attempt
            and attempt["stop"] in {"word", "eos"}
            and type(attempt["http_status"]) is int
            and attempt["http_status"] == 200
            and re.fullmatch(r"[0-9a-f]{64}", attempt["response_sha256"]),
            "模型设置、完整回复或请求状态缺少依据",
        )
    _check(
        consistent_execution(trace, settings, calls, receipt["readback"]),
        "模型来源、调用时序、令牌计数或工作流记录与声明的生成结果不一致",
    )
    return settings, calls, proposal


def _verify_call(receipt, call, messages, schema, cap):
    payload = circuit_payload(messages, schema, cap)
    _check(
        call["prompt_sha256"] == sha256(payload["prompt"].encode())
        and call["payload_sha256"] == digest(payload)
        and call["schema_sha256"] == digest(schema)
        and call["max_tokens"] == receipt["settings"]["max_tokens"] == cap,
        "需求对应的提示、字段协议或发送参数无法复现",
    )
    chosen = call["selection"]
    _check(digest(chosen) == call["json_sha256"], "回复选择摘要不一致")
    if receipt["version"] >= 2 or "response_json" in call:
        raw = call.get("response_json")
        _check(
            isinstance(raw, str)
            and len(raw.encode()) == call["output_bytes"] <= 16384
            and sha256(raw.encode()) == call["response_sha256"]
            and json_object(raw) == chosen,
            "未取得与本次选择对应的逐字节回复",
        )
    return chosen


def _replay(receipt, brief, calls, proposal):
    _, messages, schema, assemble, cap = _METHODS[receipt["method"]]
    original = _verify_call(receipt, calls[0], messages(brief), schema(brief), cap)
    if receipt["version"] == 3:
        from ..agents.functional_plan import KitConnectionError
        from ..agents.terminal_review import TerminalReview

        try:
            assemble(brief, original)
        except KitConnectionError as exc:
            review = TerminalReview(brief, original, exc.findings)
        else:
            raise _Inconsistent("第一轮接线本已通过，无法复现端子复查的依据")
        patch = _verify_call(receipt, calls[1], review.messages, review.schema, cap)
        plan, assembly = review.apply(patch)
        _check(review.record == proposal["terminal_review"], "端子范围、变化或复查结果不一致")
    else:
        plan, assembly = assemble(brief, original)
    recorded = proposal["assembly"].copy()
    if receipt["version"] == 1:
        # Older reports predate the parameter constraints. An omitted map
        # can only match a request without any explicit parameter.
        recorded.setdefault("requested", {})
    _check(
        assembly == recorded and topology_id(plan) == proposal["topology_sha256"],
        "无法从本次回复独立重建所声明的器件和接线",
    )
    return plan, assembly


def _check_bom(data, parts, links):
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    _check(
        next(reader) == ["位号", "名称", "数值", "封装", "模型选择项", "读回的逻辑接线"],
        "BOM 列定义异常",
    )
    seen = set()
    for ref, name, value, package, choices, pins in reader:
        _check(ref in parts and ref not in seen, "BOM 位号未知或重复")
        seen.add(ref)
        part = parts[ref]
        _check(
            [name, value, package] == [part[k] for k in ("name", "value", "package")]
            and choices == "、".join(k for k, refs in links.items() if ref in refs)
            and pins == " ".join(f"{p}={v}" for p, v in part["pins"].items() if v),
            "BOM 与原生文件的参数或接线不符",
        )
    _check(seen == set(parts), "BOM 有遗漏器件")


def _check_geometry(pcb, sch, snapshot, plan, delivery, raw):
    """Check poses and enclosure against the actual documents, not just their file list."""
    _check(
        pcb.board == snapshot.board == plan.board and pcb.dfm == snapshot.dfm == plan.dfm,
        "板框或设计规则与原始组装方案不一致",
    )
    for part in snapshot.components:
        placed = pcb.get_component(part.designator)
        symbol = sch.get_component(part.designator)
        exclude = {"sch_pos", "pcb_pos"}
        _check(
            placed.model_dump(exclude=exclude) == part.model_dump(exclude=exclude)
            and symbol.sch_rotation == part.sch_rotation,
            f"{part.designator} 的朝向、板面、尺寸或端子定义与快照不一致",
        )
        for a, b in [(placed.pcb_pos, part.pcb_pos), (symbol.sch_pos, part.sch_pos)]:
            _check(
                math.dist((a.x, a.y), (b.x, b.y)) < 1e-5,
                f"{part.designator} 的快照与图纸位置不一致",
            )
    include = delivery["include_enclosure"]
    _check(type(include) is bool, "缺少外壳要求")
    rules = ConstraintExtractor.extract(pcb, include_enclosure=include)
    audit = DesignCritic.audit(pcb, rules, require_breathing=True)
    _check(
        audit.passed
        and audit.layout_metrics.feasible
        and not audit.title_block_intrusions
        and json_object(raw[Path("critic_report.json")]) == audit.model_dump(mode="json"),
        "电气、布局或标题栏检查与盘上重验不一致",
    )
    expected = {"mode": "bare_board"}
    if include:
        expected = build_enclosure_spec(pcb, rules).model_dump(mode="json")
    _check(
        json_object(raw[Path(ENCLOSURE)]) == expected,
        "根据盘上 PCB 重建的外壳、开孔或安装位置与交付不一致",
    )
    return {
        "board_mm": [pcb.board.width_mm, pcb.board.height_mm],
        "overlaps": len(audit.layout_metrics.overlap_pairs),
        "outside_board": len(audit.layout_metrics.out_of_board_components),
        "title_intrusions": len(audit.title_block_intrusions),
        "include_enclosure": include,
        "edge_openings": len(expected.get("side_cutouts", [])),
        "top_windows": len(expected.get("top_windows", [])),
        "mounting_bosses": len(expected.get("mounting_bosses", [])),
    }


def _check_design(project, snapshot, receipt, trace, plan, raw):
    pcb = Eprj3IO.read(project)
    sch = Eprj3IO.read_schematic(project)
    snapshot.require_integrity()
    pcb.require_integrity()
    sch.require_integrity()
    parts = parts_and_terminals(pcb)
    symbols = parts_and_terminals(sch)
    _check(
        topology_id(pcb)
        == topology_id(plan)
        == topology_id(snapshot)
        == trace["provider_info"]["generation"]["final_topology_sha256"]
        and parts == receipt["readback"]
        and parts == parts_and_terminals(plan),
        "模型选择、导出快照和 PCB 器件或网络不一致",
    )
    # Schematic symbols do not encode the domain's placement role.
    _check(
        symbols.keys() == parts.keys()
        and all(
            symbols[r][k] == part[k]
            for r, part in parts.items()
            for k in ("name", "value", "package", "pins")
        )
        and not verify_pin_connections(sch)
        and not verify_pin_connections(pcb),
        "原理图端子、图形连线与 PCB 不一致",
    )
    graph = review_breathing(pcb)
    delivery = trace["delivery"]
    geometry = _check_geometry(pcb, sch, snapshot, plan, delivery, raw)
    previous = delivery["disk_functions"].copy()
    initial = delivery["functional_review"].copy()
    if receipt["version"] == 1:
        previous.setdefault("isolated", [])
        initial.setdefault("isolated", [])
    _check(
        graph["passed"] and graph == previous == initial,
        "供电、充电、定时或驱动的逐脚复验不符",
    )
    routing = snapshot.metadata["routing"]
    _check(
        delivery["copper_verified"] is True
        and delivery["track_segments"] == len(routing["tracks"])
        and delivery["via_count"] == len(routing["vias"])
        and not delivery["unrouted_pairs"]
        and routing["tracks"]
        and not routing["unrouted_pairs"],
        "缺少完整铜连接依据",
    )
    Eprj3IO.verify_offline_routing(pcb, routing)
    try:
        measured = verify_kit_readback(pcb)
    except ValueError as exc:
        raise _Inconsistent(f"盘上图纸或实际焊盘复验未通过。{exc}") from exc
    if "saved_geometry" in delivery:
        _check(delivery["saved_geometry"] == measured, "封装、铜线或原理图读回记录不符")
    geometry.update(measured)
    return parts, pcb, geometry


def check_generation(folder, wish_text, *, require_local=False):
    """Verify a new-board generation folder; never run inference or update it."""
    report, _ = inspect_generation(folder, wish_text, require_local=require_local)
    return report


@dataclass(frozen=True)
class VerifiedGeneration:
    folder: Path
    files: RevisionFiles
    parts: dict
    pcb: CircuitDesign
    assembly: dict

    def unchanged(self):
        after = read_revision_files(self.folder, 1, direct=True)
        return after.meta == self.files.meta and after.hashes == self.files.hashes


def inspect_generation(folder, wish_text, *, require_local=False):
    """The in-memory board is available only after every requested check passed."""
    result = {
        "passed": False,
        "source": "unknown",
        "local_evidence": False,
        "response_verified": False,
        "checks": {},
        "scope": "核对本地文件的一致性。进程归属依据运行记录，未独立认证推理方、原生 ERC/DRC 或实物。",
    }
    stage = "读取版本清单"
    try:
        folder = local_path(folder)
        _check(folder.is_dir(), "请指定包含生成附件的输出目录")
        files, raw = _revision(folder)
        result["checks"]["manifest"] = True
        stage = "核对需求与采纳记录"
        trace = json_object(raw[Path(TRACE)])
        mode = trace["provider_info"]["generation"]["method"]
        _check(mode in _METHODS, "只支持本机模块组合和逐脚选网的成功输出")
        prefix = _METHODS[mode][0]
        _check(
            sum(Path(f"{name}_origin.json") in raw for name, *_ in _METHODS.values()) == 1
            and sum(Path(f"{name}_bom.csv") in raw for name, *_ in _METHODS.values()) == 1,
            "生成附件缺失或有多个来源",
        )
        receipt = json_object(raw[Path(f"{prefix}_origin.json")])
        _check(
            receipt["files"]
            == {k: v for k, v in files.hashes.items() if k.startswith(files.project.name + "/")},
            "工程与当时的生成凭据不一致",
        )
        settings, calls, proposal = _adoption(trace, receipt, wish_text)
        result.update(
            method=mode,
            legacy=receipt["version"] == 1,
            source="recorded_local" if settings["process_owned"] else "synthetic",
            weight_sha256=settings["weight_sha256"],
            response_sha256=calls[-1]["response_sha256"],
            response_hashes=[call["response_sha256"] for call in calls],
            request_seconds=[call["seconds"] for call in calls],
        )
        stage = "重放原始选择"
        plan, assembly = _replay(receipt, DesignBrief(wish_text=wish_text), calls, proposal)
        result["response_verified"] = all("response_json" in call for call in calls)
        if "terminal_review" in proposal:
            result["terminal_review"] = proposal["terminal_review"]
        result["checks"]["adoption"] = True
        stage = "重读原生图纸和铜连接"
        snapshot = CircuitDesign.model_validate_json(raw[Path(SNAPSHOT)])
        parts, pcb, geometry = _check_design(files.project, snapshot, receipt, trace, plan, raw)
        result["geometry"] = geometry
        result["checks"].update(
            pcb=True,
            schematic=True,
            functions=True,
            copper=True,
            layout=True,
            title_block=True,
            enclosure=geometry["include_enclosure"],
            saved_pads=True,
            clearance=True,
        )
        stage = "逐项核对 BOM"
        _check_bom(raw[Path(f"{prefix}_bom.csv")], parts, assembly["links"])
        result["checks"]["bom"] = True
        verified = VerifiedGeneration(folder, files, parts, pcb, assembly)
        _check(verified.unchanged(), "复验期间工程发生变化，请在稳定副本上重试")
        result.update(
            parts=len(parts),
            terminals=sum(len(p["pins"]) for p in parts.values()),
            logical_nets=len(pcb.nets),
            topology_sha256=topology_id(pcb),
            selection_sha256=assembly["selection_sha256"],
            local_evidence=settings["process_owned"] and result["response_verified"],
            choices=assembly["choices"],
            requested=assembly["requested"],
            program=assembly["expanded_by_program"],
        )
        _check(
            not require_local or result["local_evidence"],
            "缺少本机自启推理记录或逐字节回复，不能据此计入实际模型生成",
        )
        result["passed"] = True
        return result, verified
    except _Inconsistent as exc:
        result["error"] = str(exc)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        OverflowError,
        StopIteration,
        RecursionError,
        csv.Error,
    ):
        result["error"] = f"{stage}失败，文件缺失、内容有误或协议不兼容"
    return result, None
