"""Reproduce B5 negative controls on new fixtures, with no client or remote services.

The CLI deliberately has no input project argument. The only mutation hooks
are confined to a fresh synthetic fixture's own just-written candidates.
Run in its own process. All failures are kept apart from formal examples.
"""

import argparse
import json
from collections import Counter
from contextlib import contextmanager
from itertools import permutations, product
from pathlib import Path
from unittest.mock import patch

from eda_persona_layout.boardfit import workflow
from eda_persona_layout.boardfit.b5_examples import B5_TEXT, make_original
from eda_persona_layout.boardfit.b5_intake import inspect_sheet
from eda_persona_layout.boardfit.b5_library_sheet import curated, seed_sheet, sheet_components
from eda_persona_layout.boardfit.b5_review import fixture_pair
from eda_persona_layout.boardfit.b5_survey_view import load_catalogue
from eda_persona_layout.boardfit.port_audit import audit_replacement
from eda_persona_layout.boardfit.replacement import _scope
from eda_persona_layout.boardfit.store import (
    StalePlan,
    file_hash,
    local_path,
    output_path,
    project_files,
    project_hash,
)
from eda_persona_layout.boardfit.verification import format_edition, save
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.core.units import mm_to_pcb_mil
from eda_persona_layout.eda.eprj3 import Eprj3IO
from eda_persona_layout.eda.eprj3_stream import serialize_document_blocks

if __package__:
    from . import boardfit_b4_real_ports as b4
else:
    import boardfit_b4_real_ports as b4


def require(check, message):
    if not check:
        raise ValueError(message)


def _snapshot(source):
    board, shell = source
    return {"project": project_hash(board), "shell": file_hash(shell)}


def _materials(library, survey):
    """Bind the optional raw files to the same read-only catalogue, if supplied."""
    paths = {}
    if survey is not None:
        folder = local_path(survey)
        manifest = local_path(folder / "目录清单.json")
        paths["目录清单.json"] = file_hash(manifest)
        listed = json.loads(local_path(folder / "来源摘要.json").read_bytes())
    else:
        listed = None
    if library is not None:
        folder = local_path(library)
        for code in b4.DRAWINGS:
            for kind in ("device", "meta", "land", "symbol"):
                filename = f"{kind}-{code}.json"
                name = "library/" + filename
                paths[name] = file_hash(local_path(folder / filename))
                if listed is not None:
                    require(paths[name] == listed.get(name), f"原始回执与筛查来源摘要不同 · {name}")
    return paths


@contextmanager
def _negative(folder, source, result):
    """Observe both the parent tree and the planner. Evidence is written afterwards."""
    before = _snapshot(source)
    require(not folder.exists(), "拦截探针需要未使用的工作目录")
    studio = Studio(folder)
    yield studio
    after = _snapshot(source)
    result.update(
        before=before,
        after=after,
        plans=len(studio._plans),
        candidate_root_created=folder.exists(),
        review_created=studio.store.path.exists(),
    )
    require(after == before, "只读测试时原板或原壳已变化")
    require(
        not studio._plans and not folder.exists() and not studio.store.path.exists(),
        "本应拦截的输入产生了计划、候选或评审记录",
    )


def _real(root, source, survey, library):
    """Report pair conflicts independently from the deliberately disjoint test board."""
    root.mkdir()
    samples = b4.samples(library)
    results = {}
    for row in survey["pairs"]:
        left, right = row["from"], row["to"]
        name = left + "-" + right
        result = {
            "pair": row,
            "origin": "local_catalogue" if survey["full"] else "reference_excerpt",
            "expected": "无写入资格，不能生成计划、评审或候选副本",
            "fixture_type": "单独做防误写检查的合成原板，未安装所选真实件",
        }
        with _negative(root / ("try-" + name), source, result) as studio:
            require(
                not row["write_allowed"] and row["status"] in ("blocked", "review"),
                "真实料号缺原板量测数据，不能授予写入资格",
            )
            if left in samples and right in samples:
                # A real drawing/source match is checked independently of these
                # production planner guards. Do not acknowledge a real part.
                plan = studio.plan_replacement(
                    studio.open_project(*source),
                    B5_TEXT,
                    ref="J1",
                    old=b4.port_record(left, samples[left]),
                    new=b4.port_record(right, samples[right]),
                    approve_scope=False,
                )
                review = plan["replacement"]
                require(
                    not plan["id"]
                    and review["outcome"] == "blocked"
                    and any(
                        i["kind"] == "blocked" and i["field"] != "scope" for i in review["issues"]
                    ),
                    f"{name} 应由独立结构或身份问题拒绝",
                )
                result["planner"] = {
                    "id": plan["id"],
                    "approved": review["approved_scope"],
                    "outcome": review["outcome"],
                    "issues": review["issues"],
                }
        results[name] = result
    for key, sheet in curated(survey).items():
        result = results[key]
        file = root / (key + "-sheet.json")
        save(file, sheet)
        raw = file.read_bytes()
        observed = {}
        with _negative(root / ("read-" + key), source, observed):
            # First no board: never present a mismatch to a teaching sample as
            # evidence that two supplier connectors are incompatible.
            intake = inspect_sheet(raw, survey=survey)
            require(
                intake["catalogue"]["verified"]
                and not intake["writable"]
                and intake["status"] == result["pair"]["status"]
                and not intake["states"]
                and not intake["copy"],
                key + " 回执复核结果与独立筛查不符",
            )
            bound = inspect_sheet(raw, survey=survey, project=source[0])
            require(
                not bound["writable"]
                and bound["status"] == "blocked"
                and any(
                    f["field"] == "original.model" and f["kind"] == "blocked"
                    for f in bound["findings"]
                )
                and bound["copy"]["before"] == bound["copy"]["after"] == project_hash(source[0]),
                "与试验板身份不同的量测表未正确拒绝",
            )
        observed.update(
            independent_status=intake["status"],
            input_sha256=intake["input_sha256"],
            findings=len(intake["findings"]),
            board_probe=bound["status"],
            board_conflicts=[f for f in bound["findings"] if f["kind"] == "blocked"],
        )
        result["inspection"] = observed
        save(root / (key + "-findings.json"), intake)
        save(root / (key + "-disjoint-fixture.json"), bound)
    save(root / "pairs.json", results)
    return results


def exercise_sheets(survey):
    """Cross-check the picker and CLI against the untransformed catalogue, in both orders."""
    fragments = sheet_components(survey)
    parts = {r["code"]: r for r in survey["items"]}
    pairs = {frozenset((r["from"], r["to"])): r for r in survey.get("aligned", [])}
    rows = []
    for a, b in permutations(sorted(fragments), 2):
        sheet = seed_sheet(survey, a, b)
        for name, code in (("original", a), ("candidate", b)):
            require(
                sheet[name] == fragments[code]["record"]
                and sheet["receipts"][name] == fragments[code]["receipt"]
                and not sheet[name]["confirmed"]
                and not sheet[name]["pattern"]["confirmed"],
                f"{code} 页面预填与 CLI 底稿不符",
            )
            for pad, raw in zip(sheet[name]["pattern"]["pads"], parts[code]["pads"], strict=True):
                require(
                    pad["number"] == raw["pin"]
                    and pad["x"] == round(0.0254 * raw["x"], 10)
                    and pad["y"] == round(0.0254 * raw["y"], 10)
                    and pad["rotation_deg"] == (360 - raw["angle"]) % 360
                    and all(pad[k] is None for k in ("role", "function", "net")),
                    f"{code} 底稿改动了原始坐标、编号、方向或者臆测用途",
                )
        observed = inspect_sheet(json.dumps(sheet, ensure_ascii=False).encode(), survey=survey)
        pair = pairs[frozenset((a, b))]
        blocked = (
            not pair["raw_equal_except_id"]
            or pair["same_mount"] is False
            or any(parts[code]["status"] == "blocked" for code in (a, b))
        )
        expect = "blocked" if blocked else "review"
        require(
            observed["mode"] == "read_only"
            and observed["catalogue"]["verified"]
            and not observed["writable"]
            and not observed["states"]
            and not observed["copy"]
            and observed["status"] == expect,
            f"{a} 与 {b} 量测表读回结论不符",
        )
        rows.append(
            {
                "original": a,
                "candidate": b,
                "input_sha256": observed["input_sha256"],
                "expected": expect,
                "actual": observed["status"],
                "writable": observed["writable"],
                "has_states": bool(observed["states"]),
                "copy": observed["copy"],
            }
        )
    return {
        "summary": {
            "codes": len(fragments),
            "ordered_sheets": len(rows),
            "states": dict(Counter(r["actual"] for r in rows)),
            "write_allowed": sum(r["writable"] for r in rows),
            "scope": "按原件、候选顺序组成只读表。未变更局部坐标，未启用写入接口。",
        },
        "items": rows,
    }


def _preview(studio, source, key="shift", **extra):
    return studio.plan_replacement(
        studio.open_project(*source),
        B5_TEXT,
        ref="J1",
        **fixture_pair(key),
        approve_scope=True,
        **extra,
    )


def _confirm(studio, plan):
    return studio.confirm(plan["id"], approval_digest=plan["approval_digest"])


def _missing(root, source):
    results = {}
    for key, candidate, expected, reason, extra in (
        ("unknown", "unknown", "review", "10", {}),
        ("anchor", "mismatch", "blocked", "J1.8", {}),
        ("protected", "shift", "blocked", "VBUS", {"protected": ["VBUS"]}),
        ("locked", "shift", "blocked", "J1", {"locked": ["J1"]}),
        ("insertion", "shoulder", "blocked", "包胶", {}),
    ):
        row = {"fixture": candidate, "scope": extra, "expected": expected, "look_for": reason}
        with _negative(root / ("deny-" + key), source, row) as studio:
            plan = _preview(studio, source, candidate, **extra)
            review = plan["replacement"]
            row.update(id=plan["id"], observed=review["outcome"], issues=review["issues"])
            require(
                not plan["id"]
                and row["observed"] == expected
                and any(reason in issue["message"] for issue in row["issues"]),
                key + " 没有按预期拦截或定位原因",
            )
        results[key] = row
    stale = {"expected": "更新预览后不得拿旧摘要确认"}
    with _negative(root / "expired", source, stale) as studio:
        prior = _preview(studio, source)
        current = _preview(studio, source, "direct")
        require(current["id"] and prior["id"] != current["id"], "没有两次独立预览")
        try:
            _confirm(studio, prior)
        except ValueError as exc:
            require("失效" in str(exc), "未定位到旧计划")
            stale.update(reason=str(exc), old_plan=prior["id"], superseding=current["id"])
        else:
            raise ValueError("旧计划错误生效")
        studio.discard(current["id"])
    results["expired"] = stale
    save(root / "denied.json", results)
    return results


def _damage_new_trace(project, target):
    """Change a single VIN line on the just-generated copy only."""
    root = Eprj3IO.project_root(local_path(project))
    require(
        root.parent == local_path(target) and target.name == "local",
        "故障注入仅限本次生成的 local 目录直属测试副本",
    )
    design = Eprj3IO.read(root)
    require(design.project_name == "BoardFit-Synthetic-10", "故障注入仅限合成板")
    before = project_files(root)
    stream = design._eprj3_source
    block = stream.main("PCB")
    line = next(r for _, r in block.active("LINE") if r["netName"] == "VIN")
    old = dict(line)
    line["endX"] = line["startX"]
    line["endY"] = line["startY"] + mm_to_pcb_mil(0.1)
    require(old != line, "注入未改变 VIN 铜线")
    (pcb,) = root.rglob("*.epcb2")
    pcb.write_bytes(serialize_document_blocks(stream.docs["PCB"]).encode())
    after = project_files(root)
    changed = [name for name in before if before[name] != after[name]]
    require(changed == [pcb.relative_to(root).as_posix()], "改动超出单份 PCB")
    return {
        "net": old["netName"],
        "unit": "mil",
        "original_line": old,
        "changed_line": line,
        "changed_files": changed,
        "before": digest(before),
        "after": digest(after),
    }


def _during_write(root, source):
    studio = Studio(root)
    plan = _preview(studio, source)
    folder = root / plan["id"]
    write = workflow.write_board_copy
    result = {"expected": "保存时拒绝并隔离，不能评审", "before": _snapshot(source)}

    def inject(*args, **kwargs):
        project = write(*args, **kwargs)
        result["fault"] = _damage_new_trace(project, folder / "local")
        return project

    with patch.object(workflow, "write_board_copy", inject):
        try:
            _confirm(studio, plan)
        except StalePlan as exc:
            result["reason"] = str(exc)
        else:
            raise ValueError("写入期间的铜线损伤未被拦截")
    quarantine = json.loads((folder / "quarantine.json").read_bytes())
    require(
        quarantine["folder"] == "quarantine-local"
        and not quarantine["eligible"]
        and "工程文件不符" in result["reason"]
        and not (folder / "local").exists()
        and not studio.store.path.exists()
        and list((folder / quarantine["folder"]).rglob("*.epcb2")),
        "故障副本未安全隔离",
    )
    result.update(after=_snapshot(source), quarantine=quarantine, trial=plan["id"])
    require(result["before"] == result["after"], "隔离时原始输入变化")
    return result


def _after_write(root, source, cause):
    studio = Studio(root)
    result = {"expected": "先通过，篡改后重开失效，禁止接受", "before": _snapshot(source)}
    run = _confirm(studio, _preview(studio, source))
    rid = run["id"]
    folder = root / rid
    healthy = audit_replacement(folder)
    require(healthy["passed"], "故障注入前未能通过独立复核")
    result.update(trial=rid, before_passed=healthy["passed"], good_hash=healthy["observed_hash"])
    if cause == "copper":
        result["fault"] = _damage_new_trace(run["candidates"]["local"]["project"], folder / "local")
        audit = audit_replacement(folder)
        require(
            not audit["passed"]
            and not audit["byte_identical"]
            and not audit["electrical_passed"]
            and any("VIN" in s for s in audit["issues"]),
            "回读没有定位受损的 VIN",
        )
        result["issues"] = audit["issues"]
        save(folder / "damaged.json", {k: v for k, v in audit.items() if k != "project"})
    else:
        # Retain every byte, but put the generated attachment outside the
        # candidate's evidence set. No pre-existing project can be supplied.
        receipt = local_path(folder / "new-drawing.svg")
        displaced = local_path(root / "held-drawing.svg", must_exist=False)
        require(receipt.parent == folder and not displaced.exists(), "只允许隔离本轮附件")
        result["attachment"] = {"name": receipt.name, "sha256": file_hash(receipt)}
        receipt.rename(displaced)
        require(file_hash(displaced) == result["attachment"]["sha256"], "隔离附件字节改变")
    reopened = Studio(root)
    state = reopened.store.resume(rid)
    require(state["stale"] and state["evidence_error"], "重启后仍认可过期证据")
    try:
        reopened.review(rid, "accept", "local", run["generation"])
    except StalePlan as exc:
        result["accept_denied"] = str(exc)
    else:
        raise ValueError("损伤版本被错误接受")
    result.update(
        after=_snapshot(source),
        evidence_error=state["evidence_error"],
        stale=state["stale"],
        status=reopened.store.get(rid)["status"],
    )
    require(
        result["status"] == "pending" and result["after"] == result["before"],
        "拒绝损伤版本后原板或状态改变",
    )
    return result


def exercise_wording(root, source):
    """A controlled grammar test, not an accuracy estimate for free-form Chinese."""
    studio = Studio(root / "must-stay-empty")
    draft = studio.open_project(*source)
    direct = sorted(n.net_name for n in draft.design.nets if any(r == "J1" for r, _ in n.nodes))
    require(
        set(direct) == {"VBUS", "CC1", "CC2", "GND", "SHIELD"}, "合成板 J1 直连网络与试验条件不符"
    )
    separators = ("和", " 与 ", "、", ",", "，", " / ", "/", "+", " ＋ ", " ", " & ", "及", "以及")
    expressions = (
        ("{} 必须保护", False),
        ("保护 {}", False),
        ("禁止调整 {}", False),
        ("{}不许改", False),
        ("{}不能动", False),
        ("{}两条线禁止改动", False),
        ("{}两个网络不能改", False),
        ("{} 走线保持原样", False),
        ("锁定 {} 网络", False),
        ("只允许重布 {}", True),
        ("只能改 {} 的走线", True),
        ("只允许改变 {}", True),
        ("除了{}外，不动其他走线", True),
        ("只许改 {}", True),
    )
    cases = []
    for pair, sep, (pattern, exclusive) in product(
        permutations(direct, 2), separators, expressions
    ):
        text = "J1 换型，" + pattern.format(sep.join(pair)) + "。"
        expected = sorted(pair) if exclusive else sorted(set(direct) - set(pair))
        row = {"text": text, "expected": expected}
        try:
            scope = _scope(draft, "J1", text, (), (), anchored=True)
            row.update(
                actual=scope["allowed"],
                passed=(
                    expected == scope["allowed"]
                    and not scope["preview_only"]
                    and not scope["user_locked"]
                ),
            )
        except ValueError as exc:
            row.update(passed=False, reason=str(exc))
        cases.append(row)
    summary = {
        "cases": len(cases),
        "passed": sum(row["passed"] for row in cases),
        "expressions": len(expressions),
        "separators": len(separators),
        "direct": direct,
        "scope": "每次两个 J1 网名、改变次序和分隔符，逐一比对允许网络。未调用模型、未授权或生成副本。限本组合测试。",
    }
    save(root / "wording.json", {"summary": summary, "records": cases})
    require(not studio.root.exists() and not studio._plans, "文字核对不得生成评审或计划")
    require(summary["passed"] == len(cases), "存在网络清单识别歧义，见 wording.json")
    return summary


def replay(out, *, survey=None, library=None, wording=False):
    root = output_path(out)
    inputs = [local_path(v) for v in (survey, library) if v is not None]
    require(
        not root.exists() and all(not root.is_relative_to(v) for v in inputs),
        "只接受资料目录以外的新输出目录",
    )
    inventory = load_catalogue(survey)
    receipts = _materials(library, survey)
    root.mkdir(parents=True)
    with format_edition(None):
        source = make_original(root / "synthetic" / "original")
        before = _snapshot(source)
        grammar = exercise_wording(root / "synthetic", source) if wording else None
        real = _real(root / "real", source, inventory, local_path(library) if library else None)
        sheet_report = exercise_sheets(inventory)
        save(root / "real" / "ordered-sheets.json", sheet_report)
        denied = _missing(root / "synthetic", source)
        fault = root / "faults"
        results = {"write": _during_write(fault / "during", source)}
        for cause in ("copper", "attachment"):
            results[cause] = _after_write(fault / cause, source, cause)
        save(fault / "results.json", results)
        after = _snapshot(source)
        require(before == after, "试验原板或原壳被改动")
        require(_materials(library, survey) == receipts, "对照期间的库回执发生变化")
        if survey is not None:
            require(inventory == load_catalogue(survey), "对照期间的目录不一致")
    summary = {
        "outcome": "passed",
        "material_hashes": receipts,
        "synthetic_board": source[0].relative_to(root).as_posix(),
        "shell": source[1].relative_to(root).as_posix(),
        "before": before,
        "after": after,
        "real_exchange": False,
        "real_source": inventory["scope"],
        "raw_library_compared": library is not None,
        "real_pairs": {k: v["pair"]["status"] for k, v in real.items()},
        "planner_probes": [k for k, v in real.items() if "planner" in v],
        "receipt_sheets": [k for k, v in real.items() if "inspection" in v],
        "ordered_sheets": sheet_report["summary"],
        "wording": grammar,
        "no_plan_or_copy": all(
            not row["candidate_root_created"] and not row["plans"]
            for row in (*real.values(), *denied.values())
        ),
        "synthetic_denied": list(denied),
        "faults": results,
        "limits": "真实件只读。faults 为故意破坏的合成对照，不能当作合格样板或原生检查回执。",
    }
    save(root / "summary.json", summary)
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True, help="未使用的本机测试目录")
    ap.add_argument("--survey", type=Path, help="本机筛查目录，省略则只用内置摘录")
    ap.add_argument("--library", type=Path, help="本机完整库回执目录，省略则用固定读数")
    ap.add_argument(
        "--wording", action="store_true", help="穷举合成板双网络保护与仅允许改线语句组合"
    )
    args = ap.parse_args()
    report = replay(args.out, survey=args.survey, library=args.library, wording=args.wording)
    keys = (
        "outcome",
        "real_exchange",
        "real_pairs",
        "no_plan_or_copy",
        "synthetic_denied",
        "ordered_sheets",
        "wording",
    )
    print(json.dumps({k: report[k] for k in keys}, ensure_ascii=False))


if __name__ == "__main__":
    main()
