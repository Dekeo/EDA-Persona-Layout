"""Generate a local, network-free HTML report from real, verified BoardFit runs."""

import argparse
import json
import os
import re
from datetime import datetime
from math import dist
from pathlib import Path
from tempfile import NamedTemporaryFile

from boardfit_evidence import (
    browser_evidence,
    child,
    control_evidence,
    historical_data,
    installation_evidence,
    language_evidence,
    native_evidence,
    paired_stress,
    recovery_evidence,
    regression_evidence,
    stream_evidence,
    stress_evidence,
)
from boardfit_round import group_digest, verify_round

from eda_persona_layout.boardfit.panel import rules_for
from eda_persona_layout.boardfit.store import (
    ReviewStore,
    evidence_bytes,
    file_hash,
    guard,
    local_path,
    project_files,
    project_hash,
    verify_artifact,
    verify_readback,
    verify_record,
)
from eda_persona_layout.boardfit.verification import (
    geometry,
    height_margins,
    mounting_clearance,
    read_verified,
    revision,
    routing_impact,
)
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.revision_diff import compare_revisions
from eda_persona_layout.core.revision_meta import digest, sha256
from eda_persona_layout.placement.constraints import HeightKeepoutZone
from eda_persona_layout.placement.enclosure_handoff import EnclosureSpec
from eda_persona_layout.placement.local_revision import pose
from eda_persona_layout.placement.wire_sizes import gauge_locks, require_gauges
from eda_persona_layout.web.boardfit import board_view

REPO = Path(__file__).resolve().parents[1]
STATIC = REPO / "src/eda_persona_layout/web/static"
REPORT = Path(__file__).parent / "report"


def footprint():
    return digest(
        {
            "pyproject.toml": sha256((REPO / "pyproject.toml").read_bytes()),
            **{
                p.relative_to(REPO).as_posix(): sha256(p.read_bytes())
                for folder in ("src/eda_persona_layout", "tests")
                for p in sorted((REPO / folder).rglob("*"))
                if p.suffix in {".py", ".js", ".html", ".css", ".json"} and p.is_file()
            },
        }
    )


def load(path):
    return json.loads(path.read_bytes())


def case_data(row, root, folder):
    run = row["run"]
    label = row["case"]
    here = local_path(root / folder / label)
    here.relative_to(root)
    store = ReviewStore(here)
    if store.get(run["id"]) != run or load(here / run["id"] / "case.json") != row:
        raise ValueError("案例摘要、磁盘评审状态或逐例记录不符")
    if row["outcome"] != "passed":
        raise ValueError("案例未通过，不能标为已复验")
    details = review_data(run, here, root, label, row["evidence"])
    events = store.events(run["key"])
    if events:
        actions = ["saved", "accept", "rollback"] if label == "C" else ["saved"]
        baseline = run["baseline"]["hash"]
        if [entry["action"] for entry in events] != actions:
            raise ValueError("案例的操作时间线与预期不符")
        for generation, event in enumerate(events):
            expected = row["evidence"]["accepted_hash"] if event["action"] == "accept" else baseline
            if (
                event["review"] != run["id"]
                or event["generation"] != generation
                or event["baseline"] != baseline
                or event["current"] != expected
                or event["choice"] != (run.get("choice") if generation else None)
            ):
                raise ValueError("案例的版本号、选择或工程摘要与操作时间线不符")
    details["events"] = events
    return details


def review_data(run, here, root, label, evidence, *, rolled_back=False):
    verify_record(run)
    paths = {}
    drawings = {}
    candidates = {}
    copper_by_kind = {}
    before = None
    for key, info in {"baseline": run["baseline"], **run["candidates"]}.items():
        project = Path(info["project"]).resolve()
        project.relative_to(here / run["id"])
        files = verify_artifact(info)
        spec = EnclosureSpec.model_validate_json(evidence_bytes(info["spec"], info["spec_hash"]))
        design, copper = read_verified(project)
        verify_readback(design, files)
        copper_by_kind[key] = copper
        drawings[key] = board_view(design, copper=True)
        paths[key] = project.relative_to(root).as_posix()
        if key == "baseline":
            before = copper
            base = revision(1, design, spec, info["hash"], before)
            continue
        if run["plan"]["mode"] == "reuse" and spec != base.enclosure:
            raise ValueError("原壳规格发生漂移")
        if info["checks"].get("offline_schematic") != copper["schematic"]:
            raise ValueError(f"{key} 原理图引脚追踪与磁盘数据不符")
        zones = [HeightKeepoutZone.model_validate(z) for z in run["plan"]["zones"]]
        rules = rules_for(design, spec, zones)
        expected_mounts = {r.designator: r.keepout_radius_mm for r in rules.mounting_keepouts}
        constraints = load(project.parent.parent / "constraints.json")
        if not run["plan"]["dimensions"] or constraints["dimensions"] != run["plan"]["dimensions"]:
            raise ValueError("尺寸来源与审核计划不一致")
        if not (
            expected_mounts
            == run["plan"]["mounting_keepouts_mm"]
            == constraints["mounting_keepouts_mm"]
            == info["checks"]["mounting_keepouts_mm"]
        ) or info["checks"]["offline_clearance"] != mounting_clearance(design, copper, rules):
            raise ValueError(f"{key} 安装禁区或铜线间距与冻结原壳复验不符")
        violations, offsets, _ = geometry(design, spec, rules, run["plan"]["tolerance_mm"])
        if height_margins(design, rules) != info["checks"].get("height_margins", {}):
            raise ValueError(f"{key} 限高区间隔与回读的器件包围框不一致")
        if violations or offsets != info["checks"]["center_offsets_mm"]:
            raise ValueError(f"{key} 开孔或机械约束与回读结果不一致")
        locks = constraints["poses"]
        if set(locks) != set(run["plan"]["locks"]):
            raise ValueError("锁定范围与计划不一致")
        for ref, expected in locks.items():
            actual_pose = pose(design.get_component(ref))
            if (
                actual_pose["layer"] != expected["layer"]
                or abs((actual_pose["pcb_rotation"] - expected["pcb_rotation"] + 180) % 360 - 180)
                > 1e-5
                or dist([actual_pose["x"], actual_pose["y"]], [expected["x"], expected["y"]]) > 1e-5
            ):
                raise ValueError(f"{ref} 出现未记录的锁定漂移")
        diff = load(project.parent / "diff.json")
        actual_diff = compare_revisions(
            base,
            revision(2, design, spec, info["hash"], copper),
            pos_tol_mm=1e-5,
            angle_tol_deg=1e-5,
        )
        if (
            actual_diff.added
            or actual_diff.removed
            or actual_diff.endpoints_added
            or actual_diff.endpoints_removed
            or actual_diff.layout["moved"] != diff["layout"]["moved"]
            or info["moved"] != [p["ref"] for p in actual_diff.layout["moved"]]
            or any(
                actual_diff.routing[k] != info[k] or diff["routing"][k] != info[k]
                for k in ("direct_nets", "other_nets", "preserved_nets")
            )
            or len(copper["vias"]) != info["via_count"]
            or abs(
                sum(dist(t["start"], t["end"]) for t in copper["tracks"]) - info["track_length_mm"]
            )
            > 1e-6
        ):
            raise ValueError("复查位姿、网表或逐网结果不符")
        actual = compare_copper(before, copper)
        recorded = {
            name: {field: r[field] for field in ("added", "removed")}
            for name, r in diff["routing"]["changes"].items()
        }
        if actual["status"] != "compared" or json.loads(json.dumps(actual["changes"])) != recorded:
            raise ValueError("几何与差异证据不符")
        if (
            actual["changed_nets"] != info["changed_nets"]
            or diff["routing"]["changed_nets"] != info["changed_nets"]
        ):
            raise ValueError("布线变化网络清单与回读结果不符")
        protected = set(run["plan"]["protected_nets"])
        gauges = run["plan"].get("gauge_locks", {})
        if gauges != info["checks"].get("gauge_locks", {}) or (
            gauges and gauge_locks(before, gauges) != gauges
        ):
            raise ValueError("网络尺寸限制与回读证据不一致")
        require_gauges(copper, gauges)
        if (
            protected != set(info["checks"]["protected_nets"])
            or not protected.issubset(actual["preserved_nets"])
            or protected.intersection(info.get("routing_trace", {}).get("released", ()))
        ):
            raise ValueError("禁止重布的网络与回读原线不一致")
        candidates[key] = {
            k: info[k]
            for k in (
                "moved",
                "changed_nets",
                "direct_nets",
                "other_nets",
                "preserved_nets",
                "displacement_mm",
                "track_length_mm",
                "via_count",
                "checks",
                "formats",
                "seconds",
                "hash",
            )
        }
        candidates[key]["diff"] = {"layout": diff["layout"], "routing": diff["routing"]}
        candidates[key]["trace"] = info.get("routing_trace", {})
        impact = routing_impact(base, design, actual_diff, copper=copper_by_kind[key], rules=rules)
        if "routing_impact" in info:
            if (
                info["routing_impact"] != impact
                or load(project.parent / "routing-impact.json") != impact
                or info["checks"].get("size_review") != impact["size_review"]
            ):
                raise ValueError("逐网改线原因与原焊盘或铜线不符")
            candidates[key]["impactFile"] = (
                (project.parent / "routing-impact.json").relative_to(root).as_posix()
            )
        candidates[key]["impact"] = impact
    for kind in ("keep", "rejoin"):
        if kind not in candidates:
            continue
        child = candidates[kind]
        info = run["candidates"][kind]
        ref = info["reference_kind"]
        primary = candidates[ref]
        delta = compare_copper(copper_by_kind[ref], copper_by_kind[kind])
        expected = {
            "same_poses": True,
            "changed_between": delta["changed_nets"],
            "extra_nets": sorted(set(child["changed_nets"]) - set(primary["changed_nets"])),
            "extra_other": sorted(set(child["other_nets"]) - set(primary["other_nets"])),
            "also_preserved": sorted(set(child["preserved_nets"]) - set(primary["preserved_nets"])),
            "length_delta_mm": round(child["track_length_mm"] - primary["track_length_mm"], 6),
            "via_delta": child["via_count"] - primary["via_count"],
        }
        if (
            not expected["changed_between"]
            or child["diff"]["layout"] != primary["diff"]["layout"]
            or expected != info["comparison"]
        ):
            raise ValueError("相同位姿的两种局部走线与回读结果不同")
        child.update(comparison=expected, reference_kind=ref, kind=kind)
    selected = candidates[run["recommended"]]
    store = ReviewStore(here)
    if run["status"] != ("rolled_back" if label == "C" or rolled_back else "pending"):
        raise ValueError("案例状态与预期不符")
    if label == "C":
        if not (
            all(ref in evidence["intercepted"] for ref in ("S1", "D2"))
            and run["choice"] == run["recommended"]
            and selected["hash"] == evidence["accepted_hash"]
            and evidence["restored_hash"] == run["current_hash"] == run["baseline"]["hash"]
            and store.head(run["key"]) == (run["generation"], None)
        ):
            raise ValueError("窗口拦截或回滚证据不一致")
    elif label == "A":
        lights = [r for r, p in run["plan"]["items"].items() if p["group"]]
        if len(lights) != 8 or evidence["windows"] != {
            ref: selected["checks"]["center_offsets_mm"][ref] for ref in lights
        }:
            raise ValueError("窗口实际偏差与案例报告不一致")
    elif label in {"B", "B2"}:
        center = next(p for p in drawings["local"]["parts"] if p["ref"] == "C3")
        if any(abs(center[k] - evidence["center"][k]) > 1e-5 for k in ("x", "y")):
            raise ValueError("实际电容位置与摘要不符")
        if "retrace" in candidates:
            other = candidates["retrace"]
            delta = compare_copper(copper_by_kind["local"], copper_by_kind["retrace"])
            alt = evidence["comparison"]
            if (
                selected["diff"]["layout"] != other["diff"]["layout"]
                or delta["changed_nets"] != alt["changed_between"]
                or sorted(set(other["other_nets"]) - set(selected["other_nets"]))
                != alt["extra_other"]
                or abs(
                    other["track_length_mm"] - selected["track_length_mm"] - alt["length_delta_mm"]
                )
                > 1e-6
                or other["via_count"] - selected["via_count"] != alt["via_delta"]
            ):
                raise ValueError("同位置重布对照的差异或代价与实际工程不符")
    return {
        "case": label,
        "folder": (here / run["id"]).relative_to(root).as_posix(),
        "input": run["plan"]["instruction"],
        "dimensions": run["plan"]["dimensions"],
        "zones": run["plan"]["zones"],
        "shellHash": run["baseline"]["spec_hash"],
        "pending": run["plan"]["pending"],
        "model": run["plan"]["model"],
        "seconds": run["seconds"],
        "locks": run["plan"]["locks"],
        "evidence": evidence,
        "paths": paths,
        "drawings": drawings,
        "candidates": candidates,
        "status": run["status"],
        "recommended": run["recommended"],
        "hash": run["baseline"]["hash"],
    }


def stress_views(root, folder, stress):
    views = {}
    if not stress:
        return views
    for row in stress["rows"]:
        if not row["ok"] or not row.get("candidate"):
            continue
        here = local_path(root / folder / row["key"] / "review")
        here.relative_to(root)
        run = ReviewStore(here).get(row["id"])
        detail = review_data(run, here, root, row["key"], {})
        if row.get("protected_options") and not set(row["protected_options"]).issubset(
            detail["candidates"]
        ):
            raise ValueError("压力测试缺少指定的保护方案")
        chosen = detail["candidates"][row["candidate"]]
        if chosen["trace"] != row["trace"]:
            raise ValueError("压力测试布线过程与工程记录不同")
        for field in ("other_pad_conflicts", "other_without_pad_conflict"):
            if field in row and row[field] != chosen["impact"][field]:
                raise ValueError("其他网络的焊盘干涉分类不符")
        detail["title"] = row["title"]
        detail["demonstrated"] = row["candidate"]
        if row["key"] in ("slot-four", "slot-shift"):
            grid = local_path(here.parent / "grid")
            control = ReviewStore(grid).get(row["grid_control"])
            other = review_data(control, grid, root, row["key"] + "-grid", {})
            if (
                any(
                    other[field] != detail[field]
                    for field in ("hash", "shellHash", "locks", "zones", "input", "dimensions")
                )
                or other["drawings"]["baseline"] != detail["drawings"]["baseline"]
            ):
                raise ValueError("间隙搜索与网格对照的原板或约束不一致")
            prior = other["candidates"]["local"]
            if (
                prior["displacement_mm"] <= chosen["displacement_mm"]
                or prior["moved"] != chosen["moved"]
                or chosen["other_nets"]
            ):
                raise ValueError("窄槽未在相同移动范围内降低位移并保留无关网络")
            for name in ("paths", "drawings", "candidates"):
                detail[name]["grid"] = other[name]["local"]
            detail["gridFolder"] = other["folder"]
        if "post" in row:
            detail["post"] = load(here.parent / "post.json")
        if "plated" in row:
            detail["plated"] = load(here.parent / "plated.json")
        views[row["key"]] = detail
    return views


def model_interactions(root, name):
    directory = root / name
    if not (directory / "browser.json").exists():
        return None
    browser = load(directory / "browser.json")
    steps = [
        r
        for r in browser["observations"]
        if r["step"] in ("local-template", "local-review-rollback")
    ]
    ok = any(r["step"] == "complete" and r.get("passed") for r in browser["observations"])
    if not ok or browser["failures"] or browser["blocked"] or len(steps) != 2:
        return {"passed": False, "rows": []}
    timing = load(directory / "model.json")
    store = ReviewStore(directory / "projects/boardfit")
    records = []
    for step, measurement in zip(steps, timing, strict=True):
        run = store.get(step["id"])
        verify_record(run)
        chosen = run["candidates"][run["recommended"]]
        verify_artifact(chosen)
        if (
            run["status"] not in {"rejected", "rolled_back"}
            or run["plan"]["model"] != measurement["model"]
        ):
            raise ValueError("模型评审版本或模型名称不符")
        if run["status"] == "rolled_back" and (
            run["current_hash"] != run["baseline"]["hash"]
            or step["restored"] != run["current_hash"]
        ):
            raise ValueError("本机模型的回滚证据不符")
        records.append(
            {
                "step": step["step"],
                "state": run["status"],
                "model": measurement["model"],
                "seconds": measurement["seconds"],
                "template": run["plan"]["template"],
                "plan": (directory / "projects/boardfit" / run["id"] / "plan.json")
                .relative_to(root)
                .as_posix(),
                "moves": chosen["moved"],
                "changed": chosen["changed_nets"],
            }
        )
    return {"passed": True, "rows": records}


def editable_examples(root, data, items):
    """Verify mutable practice copies at handoff, without freezing later edits."""
    filename = "logs/editable-" + data["prefix"].rstrip("/") + ".json"
    if not data["prefix"] or not (root / filename).is_file():
        return
    report = load(child(root, filename))
    if (
        report["round"] + "/" != data["prefix"]
        or report["source"] != data["hash"]
        or report["cases"].keys() != data["cases"].keys()
    ):
        raise ValueError("可编辑示例与当前彩排不同")
    top = child(root, report["folder"])
    for label, copies in report["cases"].items():
        case = data["cases"][label]
        if copies.keys() != case["candidates"].keys():
            raise ValueError("缺少对应的可编辑示例")
        for kind, row in copies.items():
            index = child(root, row["index"])
            index.relative_to(top)
            source = child(root, case["paths"][kind])
            if (
                index.name != index.parent.name + ".eprj3"
                or case["candidates"][kind]["hash"] != row["hash"]
                or "enclosure_spec.json" not in row["extras"]
            ):
                raise ValueError("可编辑示例索引或开孔规格不同")
            files = project_files(index)
            if (
                digest(files) != row["hash"]
                or len(files) != row["count"]
                or any((index.parent / path).samefile(source / path) for path in files)
            ):
                raise ValueError("手工示例已修改或与评审文件没有分离，请保留手工版本")
            for extra in ("enclosure_spec.json", "constraints.json"):
                raw = (
                    source.parent / extra
                    if extra == "enclosure_spec.json"
                    else source.parent.parent / extra
                )
                if (
                    file_hash(raw) != row["extras"][extra]
                    or file_hash(child(index.parent.parent, extra)) != row["extras"][extra]
                ):
                    raise ValueError("可编辑示例的约束与原记录不符")
    items.add(filename)
    data["editable"] = report


def reimport_evidence(root, data, items, tag):
    """An optional second change made to a hand-edited practice copy of B."""
    name = f"logs/reimport-{tag}.json"
    if not (root / name).is_file():
        return
    proof = load(child(root, name))
    directory = child(root, proof["folder"])
    if (
        proof["source"] != data["hash"]
        or proof["round"] != tag
        or file_hash(child(root, proof["script"])) != proof["script_hash"]
        or group_digest(directory) != proof["evidence"]
    ):
        raise ValueError("二次改版的工具、工程或截图与当前记录不同")
    log = load(child(directory, "browser.json"))
    _, row, last = log["observations"]
    if log["blocked"] or log["failures"] or row["step"] != "reimport" or not last["passed"]:
        raise ValueError("二次导入的浏览器验收不完整")
    here = child(directory, "projects/boardfit")
    store = ReviewStore(here)
    run = store.get(row["record"])
    inputs = run["inputs"]
    for key in ("source", "base", "shell"):
        local_path(inputs[key]).relative_to(directory)
    guard(inputs)
    view = review_data(run, here, root, "reimport", {}, rolled_back=True)
    sample = data["editable"]["cases"]["B"]["local"]
    choice = run["choice"]
    candidate = view["candidates"][choice]
    accepted = candidate["hash"]
    history = store.events(run["key"])
    source_hash = inputs["source_hash"]
    shell_hash = inputs["shell_hash"]
    if (
        Path(row["reference"]).as_posix() != sample["index"]
        or row["source"] != [sample["hash"], source_hash, shell_hash]
        or source_hash == sample["hash"]
        or shell_hash != sample["extras"]["enclosure_spec.json"]
        or row["accepted"] != accepted
        or not (view["hash"] == source_hash == run["current_hash"] == row["rollback"])
        or store.head(run["key"]) != (run["generation"], None)
        or [(e["action"], e["current"], e["choice"]) for e in history]
        != [
            ("saved", source_hash, None),
            ("accept", accepted, choice),
            ("rollback", source_hash, choice),
        ]
    ):
        raise ValueError("二次导入的原版、接受记录或回滚版本不符")
    index = child(directory, row["index"])
    parent = index.parent.parent
    receipt = load(child(parent, "handoff.json"))
    note = load(index)["metadata"]["boardFitManualNote"]
    if (
        not (row["copies"] == len(list(child(here, "editable").iterdir())) == 1)
        or "基准已更新" not in row["stale"]
        or not row["note_preserved"]
        or not row["attachment_preserved"]
        or receipt["review"] != row["record"]
        or receipt["hash"] != accepted
        or project_hash(index) != accepted
        or receipt["source_hash"] != source_hash
        or receipt["shell_hash"] != shell_hash
        or receipt["attachments"]["original-shell.json"] != shell_hash
        or any(file_hash(child(parent, k)) != h for k, h in receipt["attachments"].items())
        or not note
        or child(index.parent, "装配/工装编号.txt").read_text(encoding="utf8") != note
    ):
        raise ValueError("编辑副本、附件或旧窗口拦截与回读不符")
    source = local_path(inputs["source"])
    if note != load(child(source, source.name + ".eprj3"))["metadata"]["boardFitManualNote"] or (
        child(source, "装配/工装编号.txt").read_text(encoding="utf8") != note
    ):
        raise ValueError("手工添加的备注或附件与输入不一致")
    zones = [(z["bbox"], z["max_height_mm"]) for z in view["zones"]]
    expected = [
        (z["bbox"], z["max_height_mm"]) for key in ("B", "B2") for z in data["cases"][key]["zones"]
    ]
    for kind, center in zip(("baseline", choice), row["center"], strict=True):
        part = next(p for p in view["drawings"][kind]["parts"] if p["ref"] == "C3")
        if any(abs(part[k] - center[k]) > 1e-5 for k in ("x", "y")):
            raise ValueError("二次改版的 C3 坐标与工程回读不符")
    if (
        zones != expected
        or row["input"] != view["input"]
        or row["choice"] != choice
        or not (view["locks"] == row["locks"] == data["cases"]["B"]["locks"])
        or not (run["plan"]["protected_nets"] == row["protected"] == ["LEDK"])
        or row["center"][0] != {k: data["cases"]["B"]["evidence"]["center"][k] for k in ("x", "y")}
        or row["moved"] != candidate["moved"]
        or row["changed"] != candidate["changed_nets"]
        or row["other"] != candidate["other_nets"]
        or row["length"] != candidate["track_length_mm"]
        or row["vias"] != candidate["via_count"]
        or row["unrouted"] != candidate["checks"]["unrouted_pairs"]
    ):
        raise ValueError("二次改版的输入、锁定或结果与浏览器记录不同")
    items.update([name, proof["script"]])
    items.update(p.relative_to(root).as_posix() for p in directory.rglob("*") if p.is_file())
    view.update(title="二次改版 · 从 B 局部方案继续", demonstrated=choice)
    data["reimport"] = {
        "view": view,
        "folder": proof["folder"],
        "receipt": (parent / "handoff.json").relative_to(root).as_posix(),
    }


def extra_checks(root, data, items):
    prefix = data["prefix"]
    tag = prefix.rstrip("/")
    if not re.fullmatch("[a-zA-Z0-9_-]+", tag):
        return
    reimport_evidence(root, data, items, tag)
    native_evidence(root, data, items, tag)
    stability = f"logs/stability-{tag}.json"
    if (root / stability).is_file():
        report = load(child(root, stability))
        result = paired_stress(root, report, data["stress"], prefix, data["hash"])
        data["stability"] = {**result, "file": stability, "previous": report["before"]["folder"]}
        items.update([stability, report["before"]["folder"] + "/stress/stress.json"])
    streams = f"streams-{tag}/streams.json"
    if (root / streams).is_file():
        result = stream_evidence(
            root, load(child(root, streams)), prefix, data["hash"], data["roundFiles"]
        )
        data["streamReview"] = {**result, "file": streams}
        items.add(streams)
    moved = f"relocation-{tag}/verification.json"
    if (root / moved).is_file():
        result = load(child(root, moved))
        browser = result["browser"]
        faults = result["faults"]
        if not (
            result["round"] == tag
            and result["passed"]
            and not browser["external"]
            and not browser["faults"]
            and browser["project_copy"]
            and browser["focus"] == "LEDK"
            and len(browser["visited"]) == 6
            and result["verified"]["source"] == data["hash"]
            and result["verified"]["steps"] == len(data["round"]["steps"])
            and len(faults) == 2
            and faults[0]["same_size"]
            and faults[1]["missing"] == "B-C3.png"
            and all(f["rejected"] for f in faults)
        ):
            raise ValueError("目录迁移或损坏对照缺少相应的本机验证")
        image = f"relocation-{tag}/moved.png"
        data["relocation"] = {"file": moved, "image": image, "requests": browser["requests"]}
        items.update([moved, image])
    tools = f"logs/toolchain-{tag}.json"
    if (root / tools).is_file():
        discovery = load(child(root, tools))
        if not discovery["offline"] or not discovery["venv"]:
            raise ValueError("本机工具探测环境不符")
        data["toolchain"] = tools
        items.add(tools)


def local_delivery(root, data):
    """Bind optional local handoff records to this round. Keep user replays independent."""
    items = {name for _, name in data["references"] if name != "进度.md"}
    editable_examples(root, data, items)
    extra_checks(root, data, items)
    for name in ("启动工作台.cmd", "复核验收.cmd", "logs/changed-files.json"):
        if (root / name).is_file():
            items.add(name)
    replay = "logs/replay-" + data["prefix"].rstrip("/") + ".json"
    extras = None
    if data["prefix"] and (root / replay).is_file():
        comparisons = load(child(root, replay))
        paths = load(child(root, comparisons["parallel"]))
        if not all(
            re.fullmatch(r"[a-zA-Z0-9_-]+", paths[k]) for k in ("install", "launcher", "clean")
        ):
            raise ValueError("本机独立测试目录名有误")
        extras = installation_evidence(root, data["hash"], data["cases"]["B"], paths)
        before = load(child(root, paths["pre"]))
        if not (
            comparisons["passed"]
            and comparisons["source"] == paths["source"] == data["hash"]
            and paths["concurrent"]
            and paths["additional"] == comparisons["additional"]
            and paths["additional"] != paths["replay"]
            and comparisons["reference"] == data["runDir"]
            and comparisons["retained"]
            == paths["retained"]
            == before["count"]
            == len(before["hashes"])
            and before["count"]
        ):
            raise ValueError("重复执行的版本或保留文件清单有误")
        for filename, sha in before["hashes"].items():
            relative = "replay/" + filename
            if file_hash(child(root, relative)) != sha:
                raise ValueError("复现目录中已有文件发生变化")
            items.add(relative)
        added = comparisons["additional"]
        if not all(
            re.fullmatch(r"replay/replay-[\d-]+[a-f0-9]{8}", folder)
            for folder in (added, paths["replay"])
        ):
            raise ValueError("重复运行的输出子目录无效")
        expected = {}
        for directory in (paths["replay"], paths["install"] + "/examples", added):
            extra = directory == added
            summary_file = "C.json" if extra else "summary.json"
            summary = load(child(root, f"{directory}/{summary_file}"))
            if set(summary) != ({"C"} if extra else set(data["cases"])):
                raise ValueError("命令行复现缺少案例")
            for label, row in summary.items():
                reference = data["cases"][label]
                actual = case_data(row, root, directory)
                fields = ("model", "input", "zones", "locks", "recommended", "status", "drawings")
                if any(actual[k] != reference[k] for k in fields):
                    raise ValueError(f"命令行复现与本轮案例不符 {directory} {label}")
                for kind, target in actual["paths"].items():
                    expected[target] = (label, kind, reference["paths"][kind])
        rows = comparisons["comparisons"]
        if (
            len(expected) != len(rows)
            or any(r["changed"] for r in rows)
            or {r["target"]: (r["case"], r["role"], r["source"]) for r in rows} != expected
        ):
            raise ValueError("命令行、安装包相同输入复现对照不完整")
        items.update([replay, comparisons["parallel"], paths["pre"], *paths["logs"].values()])
        pending = [
            child(root, paths[k]) for k in ("install", "launcher", "clean", "replay", "additional")
        ]
        while pending:
            for file in pending.pop().iterdir():
                path = local_path(file)
                if path.is_dir():
                    pending.append(path)
                elif path.is_file():
                    items.add(path.relative_to(root).as_posix())
        extras.update(pairs=len(rows), retained=before["count"], file=replay, paths=paths)
    data["installation"] = extras
    data["attachments"] = {name: file_hash(child(root, name)) for name in sorted(items)}


def publish(root, data):
    """Swap the entry last. An interrupted run leaves the last complete version usable."""
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    files = {
        "evidence.js": ("window.boardfitEvidence=" + encoded + ";\n").encode(),
        "copper.js": (STATIC / "copper.js").read_bytes(),
        "dimensions.js": (STATIC / "dimensions.js").read_bytes(),
        "dimensions.css": (STATIC / "dimensions.css").read_bytes(),
        "report.css": (REPORT / "report.css").read_bytes(),
        "report.js": (REPORT / "report.js").read_bytes(),
        "source.json": json.dumps(
            {
                "source_sha256": data["hash"],
                "runs": {k: v["paths"] for k, v in data["cases"].items()},
            },
            ensure_ascii=False,
            indent=2,
        ).encode(),
    }
    version = digest({k: sha256(v) for k, v in files.items()})[:20]
    assets = local_path(root / "assets" / version, must_exist=False)
    assets.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = local_path(assets / name, must_exist=False)
        if target.is_file() and target.read_bytes() == content:
            continue
        with NamedTemporaryFile(dir=assets, delete=False) as stage:
            stage.write(content)
        os.replace(stage.name, target)
    html = (
        (REPORT / "index.html")
        .read_text(encoding="utf8")
        .replace('"assets/', f'"assets/{version}/')
    )
    with NamedTemporaryFile(dir=root, delete=False) as stage:
        stage.write(html.encode())
    if not data.get("prefix") and (data.get("round") or {}).get("phase") == "passed":
        # Preserve the already audited entry when adding a regression in place.
        home = local_path(root / "验收入口.html")
        original = load(local_path(root / "logs/offline.json"))["entry_sha256"]
        archive = local_path(root / "验收-独立彩排.html", must_exist=False)
        if not archive.exists() and file_hash(home) == original:
            with archive.open("xb") as out:
                out.write(home.read_bytes())
        if not archive.is_file() or file_hash(archive) != original:
            Path(stage.name).unlink(missing_ok=True)
            raise ValueError("原独立入口未能保留，未更换当前页面")
    os.replace(stage.name, root / "验收入口.html")


def build(
    root,
    run_dir,
    model_dir,
    browser_dir,
    *,
    stress_dir="stress-1",
    controls_dir="controls-1",
    recovery_dir="recovery-1",
    model_ui_dir="model-ui-1",
    round_dir=None,
    final=False,
    milestone=None,
):
    root = local_path(root)
    record = None
    prefix = ""
    current = footprint()
    if round_dir:
        folder = local_path(root / round_dir)
        prefix = "" if root == folder else folder.relative_to(root).as_posix() + "/"
        record = verify_round(folder, current, final=final)
        run_dir, browser_dir, model_dir, model_ui_dir, stress_dir, controls_dir, recovery_dir = (
            prefix + group
            for group in (
                "examples",
                "browser",
                "model",
                "model-ui",
                "stress",
                "controls",
                "recovery",
            )
        )
    elif final:
        raise ValueError("正式验收需要指定本轮完整彩排目录 --round")
    cases = {
        k: case_data(v, root, run_dir) for k, v in load(root / run_dir / "summary.json").items()
    }
    if set(cases) != {"A", "B", "B2", "C"}:
        raise ValueError("案例证据不全")
    model = []
    if (root / model_dir / "model.json").is_file():
        timing = load(root / model_dir / "model.json")
        results = load(root / model_dir / "summary.json")
        for (key, row), m in zip(results.items(), timing, strict=True):
            reviewed = case_data(row, root, model_dir)
            if reviewed["model"] != m["model"] or reviewed["input"] != cases[key]["input"]:
                raise ValueError("模型记录与案例输入不符")
            r = row["run"]
            c = r["candidates"][r["recommended"]]
            model.append(
                {
                    **m,
                    "case": key,
                    "created": r["created"],
                    "outcome": row["outcome"],
                    "moved": c["moved"],
                    "changes": c["changed_nets"],
                    "runSeconds": r["seconds"],
                    "project": reviewed["paths"][r["recommended"]],
                }
            )
    browser, legacy = browser_evidence(root, browser_dir)
    evidence_path = root / "logs" / milestone / "checks.json" if milestone else root / "checks.json"
    checks = load(local_path(evidence_path)) if evidence_path.exists() else {}
    if (final or milestone) and (
        checks.get("footprint") != current or not checks.get("source_unchanged")
    ):
        raise ValueError("当前源文件与回归版本不符，请更新回归证据")
    stress_path = root / stress_dir / "stress.json"
    controls_path = root / controls_dir / "controls.json"
    stress = stress_evidence(stress_path.parent) if stress_path.is_file() else None
    controls = control_evidence(controls_path.parent) if controls_path.is_file() else None
    recovery = recovery_evidence(root, recovery_dir)
    if final and not (recovery or {}).get("faults"):
        raise ValueError("缺少进程竞争和回滚中断证据")
    if final and (not stress or not controls or browser["status"] != "passed" or not legacy):
        raise ValueError("缺少浏览器、对照或约束压力测试记录")
    language = {}
    if record:
        language["mock"] = language_evidence(folder / "language")
        if any(not c["events"] for c in cases.values()):
            raise ValueError("缺少案例的评审操作时间线")
        if bool(model) != bool(record["model"]):
            raise ValueError("模型运行选项与实际模型证据不符")
        if model:
            language["local"] = language_evidence(
                folder / "model-language", record["model"], model[0]["sha256"]
            )
            for mock, local in zip(language["mock"], language["local"], strict=True):
                for field in (
                    "key",
                    "input",
                    "moved",
                    "protected",
                    "preferred",
                    "changed",
                    "fingerprint",
                ):
                    if mock[field] != local[field]:
                        raise ValueError(f"模型与 Mock 输入或回读结果不同 {mock['key']} / {field}")
        if not recovery or not recovery.get("interleave"):
            raise ValueError("缺少独立进程并发修改证据")
        if not stress["passed"] or not controls["passed"] or browser["status"] != "passed":
            raise ValueError("场景、检错或浏览器验证尚未通过")
        observed = {r["step"] for r in browser["observations"]}
        expected = {
            "rollback-timeline",
            "clearance-focus",
            "kept-contact",
            "edit-preview-back",
            "source-readonly",
            "post-focus",
            "hole-replacement",
            "dimension-source",
            "lost-responses",
            "switch-after-commit",
            "height-meter",
            "sibling-proof",
            "long-history",
            "guided-contact",
            "gauge-locks",
            "editable-copy",
        }
        if not legacy or expected - observed:
            raise ValueError("缺少浏览器补录、定位、回滚记录或预览返回证据")
    round_files = []
    if milestone or final:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", checks["tag"]):
            raise ValueError("无效的回归标签")
        if final and checks != load(local_path(root / "logs" / checks["tag"] / "checks.json")):
            raise ValueError("验收汇总与本轮回归记录不同")
        records = []
        checks["pytest"]["rows"] = regression_evidence(
            root, checks, require_hashes=final, format_rows=records
        )
        if record:
            round_files = [
                r for r in records if r["scope"] == "delivery" and r["file"].startswith(prefix)
            ]
            if not round_files:
                raise ValueError("逐文件清单缺少当前轮次的格式记录")
    data = {
        "timestamp": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %z"),
        "root": str(REPO),
        "launcher": (root / "启动工作台.cmd").is_file(),
        "final": final,
        "round": record,
        "prefix": prefix,
        "runDir": run_dir,
        "modelDir": model_dir,
        "modelUiDir": model_ui_dir,
        "modelUi": model_interactions(root, model_ui_dir),
        "browserDir": browser_dir,
        "cases": cases,
        "model": model,
        "language": language,
        "browser": browser,
        "legacy": legacy,
        "checks": checks if final or milestone else {},
        "roundFiles": round_files,
        "stage": "本轮验收" if final else "独立目录彩排" if record else "开发快照 · 以最终回归为准",
        "stress": stress,
        "stressViews": stress_views(root, stress_dir, stress),
        "stressDir": stress_dir,
        "history": historical_data(root, stress, stress_dir),
        "references": [
            [title, name]
            for title, name in (
                ("本地交付说明", "交付说明.md"),
                ("本次改动文件", "改动文件.md"),
                ("开发记录", "进度.md"),
                ("接手时的基线", "logs/baseline.txt"),
            )
            if (root / name).is_file()
        ],
        "controls": controls,
        "recovery": recovery,
        "recoveryDir": recovery_dir,
        "controlsDir": controls_dir,
        "hash": current,
    }
    if record and record["model"] and not (data["modelUi"] or {}).get("passed"):
        raise ValueError("缺少本机离线模型的交互验收")
    local_delivery(root, data)
    if current != footprint():
        raise ValueError("生成验收入口期间源文件变化，上一份入口仍然有效")
    publish(root, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("outputs/boardfit"))
    parser.add_argument("--examples", default="examples-3")
    parser.add_argument("--model", default="model-2")
    parser.add_argument("--browser", default="browser-5")
    parser.add_argument("--model-ui", default="model-ui-1")
    parser.add_argument("--stress", default="stress-1")
    parser.add_argument("--controls", default="controls-1")
    parser.add_argument("--recovery", default="recovery-1")
    parser.add_argument("--round", help="完整彩排目录，相对于 --root")
    parser.add_argument("--milestone")
    parser.add_argument("--final", action="store_true")
    options = parser.parse_args()
    build(
        options.root,
        options.examples,
        options.model,
        options.browser,
        stress_dir=options.stress,
        controls_dir=options.controls,
        recovery_dir=options.recovery,
        round_dir=options.round,
        model_ui_dir=options.model_ui,
        final=options.final,
        milestone=options.milestone,
    )
