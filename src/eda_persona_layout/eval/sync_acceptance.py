"""Publish six-case evidence from an eval-models run into the acceptance matrix."""

import os
import re
from pathlib import Path
from urllib.parse import quote

from pydantic import ValidationError

from ..eda.eprj3 import publish_files
from .model_matrix import MatrixReport, _vendor_file

CASES = (
    "case01_555_breathing_led",
    "case02_panel_ring",
    "case03_buck_control_placement",
    "edge01_small_enclosure_conflict",
    "edge02_opening_rollback",
    "edge03_critic_self_heal",
)


def _cell(value: str) -> str:
    return " ".join(value.split()).replace("&", "&amp;").replace("<", "&lt;").replace("|", "&#124;")


def sync_model_matrix_to_acceptance(summary_json_path: Path, acceptance_path: Path) -> int:
    try:
        report = MatrixReport.model_validate_json(summary_json_path.read_bytes())
    except ValidationError:
        raise ValueError("Invalid eval-models summary.json") from None
    if set(report.case_ids) - set(CASES):
        raise ValueError("Summary contains cases outside the current acceptance suite")
    if not report.models:
        raise ValueError("The summary contains no model runs")

    # Keep one complete run per vendor. Never pool passing cases across models.
    best = {}
    for model in report.models:
        if model.app_version != report.app_version:
            raise ValueError("Mixed application versions")
        outcomes = {c.case_id: c.passed for c in model.cases}
        if len(outcomes) != len(model.cases) or set(outcomes) != set(report.case_ids):
            raise ValueError("Inconsistent case IDs")
        online = model.api_style != "mock" and model.model_requests > 0
        passed = sum(outcomes.get(c, False) for c in CASES)
        qualified = online and model.passed_all and passed == len(CASES)
        rank = (qualified, passed, online)
        vendor = model.vendor.lower()
        if vendor not in best or rank > best[vendor][0]:
            best[vendor] = (rank, model, outcomes)

    rows = [
        "| 厂商 | 配置模型 / 服务端版本 | 作品版本 | Case 01 | Case 02 | Case 03 | Edge 01 | Edge 02 | Edge 03 | 运行日志 | 实测状态 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    count = 0
    for (qualified, _, online), model, outcomes in (best[v] for v in sorted(best)):
        count += int(qualified)
        if online:
            status = "实测通过" if qualified else "未通过全部六案"
        else:
            status = "离线基线" if model.api_style == "mock" else "无模型调用"
        versions = ", ".join(model.reported_models) or "未返回版本"
        log = summary_json_path.parent / (_vendor_file(model.vendor) + ".json")
        relative = Path(os.path.relpath(log, acceptance_path.parent)).as_posix()
        cells = [
            _cell(model.vendor),
            _cell(f"{model.model} / {versions}"),
            _cell(model.app_version),
            *({True: "通过", False: "失败", None: "未测"}[outcomes.get(c)] for c in CASES),
            f"[逐案日志]({quote(relative, safe='/._~-')})",
            status,
        ]
        rows.append("| " + " | ".join(cells) + " |")

    original = acceptance_path.read_bytes().decode("utf-8")
    heading = re.search(r"^## 三、\s*全球模型厂商兼容性实测矩阵[^\r\n]*", original, re.MULTILINE)
    if not heading:
        raise ValueError("Acceptance matrix heading missing")
    section = re.split(r"^#{1,2} ", original[heading.end() :], maxsplit=1, flags=re.MULTILINE)[0]
    table = re.search(r"^\|[^\r\n]+(?:\r?\n\|[^\r\n]+)+", section, re.MULTILINE)
    if not table or not re.fullmatch(r"[|:\s-]+", table[0].splitlines()[1]):
        raise ValueError("Acceptance matrix table missing")
    newline = "\r\n" if "\r\n" in table[0] else "\n"
    start = heading.end() + table.start()
    end = heading.end() + table.end()
    updated = original[:start] + newline.join(rows) + original[end:]
    publish_files(acceptance_path.parent, {Path(acceptance_path.name): updated.encode()})
    return count
