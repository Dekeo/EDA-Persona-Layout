"""Read the local experiments independently of the page summary."""

import json
import re
from pathlib import Path
from zipfile import ZipFile

from eda_persona_layout.boardfit.native_check import SCRIPT, summarize
from eda_persona_layout.boardfit.store import (
    ReviewStorageError,
    ReviewStore,
    _linked,
    file_hash,
    local_path,
    project_files,
    project_hash,
    verify_artifact,
    verify_record,
)
from eda_persona_layout.boardfit.verification import (
    height_margins,
    read_verified,
    verify_saved_design,
)
from eda_persona_layout.boardfit.workflow import routing_rules
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.eda.eprj3 import EXT, Eprj3IO
from eda_persona_layout.placement.extractor import ConstraintExtractor
from eda_persona_layout.placement.wire_sizes import WireSizes, gauge_locks, require_gauges


def read(path):
    return json.loads(local_path(path).read_bytes())


def child(root, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("验收证据必须使用本地相对路径")
    path = local_path(root / relative)
    path.relative_to(root)
    return path


def stream_files(root):
    """Do not follow a junction, symbolic link or cloud placeholder during an audit."""
    pending = [local_path(root)]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            if _linked(path):
                raise ValueError("格式检查目录含链接、目录联接或占位文件")
            if path.is_dir():
                pending.append(path)
            elif path.is_file() and path.suffix.lower() in {".esch2", ".epcb2"}:
                yield path


def native_evidence(root, data, items, tag):
    """Only credit projects directly inspected by this build and this client.

    A matching geometric drawing on another board is useful for comparison,
    but does not prove which schematic, PCB or editor session was inspected.
    """
    name = f"logs/native-{tag}.json"
    if not (root / name).is_file():
        return
    batch = read(child(root, name))
    if batch["source"] != data["hash"] or batch["round"] != tag:
        raise ValueError("原生检查与当前彩排版本不符")
    files = batch["files"]
    if batch["index"] not in files or not batch["index"].endswith(".html"):
        raise ValueError("缺少原生检查入口")
    for path, expected in files.items():
        if file_hash(child(root, path)) != expected:
            raise ValueError("原生检查附件已变化 " + path)
    items.update([name, *files])
    views = {**data["stressViews"], **data["cases"]}
    if "reimport" in data:
        views["reimport"] = data["reimport"]["view"]
    receipts = {}
    versions = set()
    script = file_hash(SCRIPT)
    visits = 0
    for relative in batch["reviewed"]:
        record = read(child(root, relative))
        key = record["name"]
        group, role = key.split("/")
        view = views[group]
        expected = view["paths"][role]
        sha = view["hash"] if role == "baseline" else view["candidates"][role]["hash"]
        source = child(root, expected)
        if (
            key in receipts
            or relative not in files
            or record["source"] != expected
            or record["program"] != data["hash"]
            or record["script"] != script
            or record.get("exception")
            or record["intact"] is not True
            or record["source_hash"] != sha
            or project_hash(source) != sha
        ):
            raise ValueError("原生检查对象或源工程哈希不符 " + key)
        design, _ = read_verified(source)
        info = {"file": relative, "saved": False, "passed": True}
        folder = Path(relative).parent
        for step in ["native", "reopened"] if record["reopen"] else ["native"]:
            sample = record[step]
            raw = (folder / sample["file"]).as_posix()
            if files.get(raw) != sample["sha256"] or sample["closed"] is not True:
                raise ValueError("客户端会话或原始回执缺失 " + key)
            evidence = read(child(root, raw))
            result = summarize(evidence, design)
            if result != sample["summary"]:
                raise ValueError("原生检查摘要与原始测量不符 " + key)
            visits += 1
            versions.add(result["version"])
            info["passed"] &= result["passed"]
            if step == "native":
                for kind, image in sample["shots"].items():
                    path = (folder / image["name"]).as_posix()
                    if kind not in ("pcb", "sch") or files.get(path) != image["sha256"]:
                        raise ValueError("原生截图不完整 " + key)
                    info[kind] = path
                info["ratlines"] = result["ratlines"]
                info["saved"] = bool(
                    record["save"] and record["reopen"] and evidence["saves"] == [True, True]
                )
        receipts[key] = info
    if not receipts or len(versions) != 1:
        raise ValueError("缺少同一客户端版本的原生检查回执")
    main = [f"{k}/{role}" for k, v in data["cases"].items() for role in v["candidates"]]
    data["native"] = {
        "index": batch["index"],
        "file": name,
        "client": versions.pop(),
        "main": len(main),
        "confirmed": sum(
            k in receipts and receipts[k]["saved"] and receipts[k]["passed"] for k in main
        ),
        "direct": len(receipts),
        "passed": sum(r["passed"] for r in receipts.values()),
        "visits": visits,
        "receipts": receipts,
    }


def _verify_formats(root, summary):
    detail = read(child(root, summary["file"]))
    files = detail.pop("files")
    if detail != {k: v for k, v in summary.items() if k != "file"}:
        raise ValueError("逐文件格式清单与回归汇总不符")
    expected = {}
    scopes = {"delivery": root}
    outputs = Path(__file__).resolve().parents[1] / "outputs"
    # Older snapshots indexed only the first probes. Current deliveries
    # include all locally generated test streams, kept separate by scope.
    include_trials = "development" in summary
    archived = outputs / ("boardfit-local" if include_trials else "boardfit-local/probes")
    if root == outputs / "boardfit" and archived.is_dir():
        scopes["development" if include_trials else "early_probes"] = local_path(archived)
    for scope, folder in scopes.items():
        for path in stream_files(folder):
            expected[scope, path.relative_to(folder).as_posix()] = file_hash(path)
    passed = failed = delivered = 0
    for row in files:
        key = (row["scope"], row["file"])
        if key not in expected or expected.pop(key) != row["sha256"]:
            raise ValueError("格式检查含重复文件、未知路径或工程已改变")
        if row["status"] == "passed":
            if (
                not summary["cli"]
                or type(row["error"]) is not int
                or row["error"] != 0
                or row.get("return_code") != 0
            ):
                raise ValueError("官方格式通过项缺少零错误的实测结果")
            passed += 1
        elif row["status"] == "failed":
            failed += 1
        elif row["status"] != "not_run" or row["error"] is not None:
            raise ValueError("格式检查状态无效")
        delivered += row["scope"] == "delivery"
    status = "failed" if failed else "passed" if files and passed == len(files) else "not_run"
    if (
        expected
        or len(files) != summary["count"]
        or delivered != summary["delivery"]
        or (include_trials and len(files) - delivered != summary["development"])
        or passed != summary["verified"]
        or failed != summary["failed"]
        or status != summary["status"]
    ):
        raise ValueError("格式校验有遗漏或统计与逐文件记录不一致")
    return files


def regression_evidence(root, summary, *, require_hashes=True, format_rows=None):
    """Check raw logs and recorded results before displaying any green totals."""
    tests = summary["pytest"]
    lint = summary["lint"]
    official = summary["official"]
    log_files = (tests["file"], tests["log"], lint["file"], official["file"])
    for path in log_files:
        if Path(path).parent.as_posix() != "logs/" + summary["tag"]:
            raise ValueError("回归记录来自不同轮次")
    fingerprints = {name: file_hash(child(root, name)) for name in log_files}
    if (require_hashes or "files" in summary) and fingerprints != summary.get("files"):
        raise ValueError("回归日志、测试明细或格式清单已变更")
    detail = read(child(root, tests["file"]))
    rows = detail["tests"]
    counts = {k: sum(r["status"] == k for r in rows) for k in ("passed", "failed", "skipped")}
    if (
        not rows
        or len(rows) != sum(counts.values())
        or counts != detail["counts"]
        or any(tests[k] != v for k, v in counts.items())
        or any(tests[k] != detail[k] for k in ("return_code", "seconds"))
        or bool(tests["return_code"]) != bool(counts["failed"])
    ):
        raise ValueError("测试明细与统计结果不一致")
    for key, status in (("skips", "skipped"), ("failures", "failed")):
        reasons = [r["name"] + " — " + r["reason"] for r in rows if r["status"] == status]
        if reasons != tests[key]:
            raise ValueError("测试明细中的跳过或失败原因不一致")

    def exits(file):
        raw = child(root, file).read_text(encoding="utf8")
        return [int(code) for code in re.findall(r"^exit (-?\d+), [\d.e+-]+ s$", raw, re.MULTILINE)]

    results = [item["rc"] for item in lint["checks"]]
    if (
        exits(tests["log"]) != [tests["return_code"]]
        or [item["cmd"] for item in lint["checks"]]
        != ["ruff check src tests", "ruff format --check src tests"]
        or exits(lint["file"]) != results
        or lint["passed"] != (results == [0, 0])
    ):
        raise ValueError("测试或静态检查的命令日志与汇总不符")
    files = _verify_formats(root, official)
    if format_rows is not None:
        format_rows.extend(files)
    return rows


def _plain_sizes(root, original, design, copper, run, event):
    tracked = routing_rules(design)
    if (
        EXT in read(original).get("metadata", {})
        or tracked["power_rails"]
        or "min_trace_spacing_mm" not in tracked["using_defaults"]
        or tracked != run["plan"]["routing_rules"]
        or event["id"] != run["id"]
        or event["gauges"].keys() != run["candidates"].keys()
    ):
        raise ValueError("原板默认规则来源或评审索引不符")
    before = WireSizes.read(copper)
    profile = {}
    for key, record in run["candidates"].items():
        verify_artifact(record)
        project = local_path(record["project"])
        _, saved = read_verified(project)
        after = WireSizes.read(saved)
        changes = compare_copper(copper, saved)
        impact = read(project.parent / "routing-impact.json")
        if (
            changes["changed_nets"] != record["changed_nets"]
            or impact != record["routing_impact"]
            or any(
                impact["changed"][n]["sizes"] != before.compare(n, after)
                for n in changes["changed_nets"]
            )
        ):
            raise ValueError("导入副本的线宽或过孔尺寸与实际回读不符")
        sizes = before.compare("GND", after)
        if (
            sizes != event["gauges"][key]
            or sizes["main_reduced"]
            or sizes["new_narrow_length_mm"]
            or sizes["before"]["main_mm"] != sizes["after"]["main_mm"]
            or any(
                (v["drill_mm"], v["diameter_mm"]) != before.common_via
                for v in sizes["after"]["vias"]
            )
        ):
            raise ValueError("旧板电源线宽或过孔尺寸改变")
        profile[key] = {
            "sizes": sizes,
            "file": (project.parent / "routing-impact.json").relative_to(root).as_posix(),
            "project": next(project.glob("*.eprj3")).relative_to(root).as_posix(),
        }
        if key == "local":
            raw = changes["changes"]["GND"]
            spots = event["geometry"]
            if len(spots) != 3:
                raise ValueError("缺少 GND 几何定位")
            for spot in spots:
                side, i = spot["key"].split("-")
                group = raw[{"after": "added", "baseline": "removed"}[side]]
                item = [*group["tracks"], *group["vias"]][int(i)]
                xy = (
                    list(item["center"])
                    if "center" in item
                    else [(a + b) / 2 for a, b in zip(item["start"], item["end"], strict=True)]
                )
                if spot["xy"] != xy:
                    raise ValueError("GND 线段或过孔定位与回读不符")
    return {"profiles": profile, "rules": tracked, "geometry": event["geometry"]}


def legacy_evidence(root, name, steps):
    """Verify the incomplete project separately from the measurements and the copy."""
    if "measured-legacy" not in steps:
        return None
    result = steps["measured-legacy"]
    directory = child(root, name)
    sample = child(directory, "legacy")
    row = read(sample / "fixture.json")
    original = child(sample, row["project"])
    complete = child(sample, row["shell"])
    incomplete = child(sample, row["incomplete"])
    unmeasured = read(complete)
    measurements = unmeasured.pop("component_measurements")
    if row.get("plain"):
        unmeasured["component_measurements"] = {
            ref: item for ref, item in measurements.items() if ref != "C3"
        }
    if (
        unmeasured != read(incomplete)
        or measurements != row["measurements"]
        or file_hash(complete) != row["shell_hash"]
        or not project_hash(original) == row["project_hash"] == result["source"] == result["head"]
    ):
        raise ValueError("旧工程样例或测量清单与原始记录不符")
    try:
        verify_saved_design(
            Eprj3IO.read(original, measurements=unmeasured.get("component_measurements"))
        )
    except ValueError as exc:
        if str(exc) != result["missing"] or "C3" not in result["missing"]:
            raise ValueError("旧工程缺尺寸时的拦截原因与实测不符") from exc
    else:
        raise ValueError("缺少 C3 尺寸的样例未能复现拦截")
    original_design, copper = read_verified(original, measurements=measurements)
    run = ReviewStore(directory / "projects/boardfit").get(result["id"])
    verify_record(run)
    candidate = run["candidates"]["local"]
    verify_artifact(candidate)
    reopened, _ = read_verified(candidate["project"])
    if (
        run["status"] != "rejected"
        or result["state"] != run["status"]
        or run["inputs"]["shell_hash"] != row["shell_hash"]
        or run["plan"]["component_measurements"] != measurements
        or run["current_hash"] != result["head"]
        or copper["saved_pad_count"] != row["pads"]
        or original_design.get_component("C3").height_mm != result["measured"]
        or reopened.get_component("C3").height_mm != result["measured"]
        or candidate["moved"] != ["C3"]
        or candidate["changed_nets"] != result["changes"]
        or candidate["other_nets"]
    ):
        raise ValueError("旧工程补录、拒绝或回读证据不一致")
    return {
        "project": original.relative_to(root).as_posix(),
        "incomplete": incomplete.relative_to(root).as_posix(),
        "shell": complete.relative_to(root).as_posix(),
        "plan": (Path(candidate["project"]).parent.parent / "plan.json")
        .relative_to(root)
        .as_posix(),
        "fixture": (sample / "fixture.json").relative_to(root).as_posix(),
        "gauges": _plain_sizes(root, original, original_design, copper, run, steps["native-sizes"])
        if row.get("plain")
        else None,
        "count": len(measurements),
        "pads": row["pads"],
        "part": measurements["C3"],
        "changed": result["changes"],
        "instruction": run["plan"]["instruction"],
    }


def browser_evidence(root, name):
    import boardfit_drills
    import boardfit_mounts

    directory = root / name
    if not (directory / "browser.json").is_file():
        return {"observations": [], "status": "not_run", "shots": []}, None
    directory = child(root, name)
    browser = read(directory / "browser.json")
    steps = {r["step"]: r for r in browser["observations"]}
    browser["shots"] = sorted(p.stem for p in (directory / "screenshots").glob("*.png"))
    browser["status"] = "failed"
    if browser["failures"] or browser["blocked"] or not steps.get("complete", {}).get("passed"):
        return browser, None
    legacy = legacy_evidence(root, name, steps)
    if sizes := steps.get("gauge-locks"):
        state = ReviewStore(directory / "projects/boardfit").resume(
            sizes["id"], include_events=True
        )
        _, original = read_verified(state["baseline"]["project"])
        expected = gauge_locks(
            original, {"GND": ["width_mm"], "RAMP": ["width_mm", "diameter_mm", "drill_mm"]}
        )
        counts = {}
        for kind, candidate in state["candidates"].items():
            _, actual = read_verified(candidate["project"])
            require_gauges(actual, expected)
            if candidate["checks"]["gauge_locks"] != expected:
                raise ValueError("尺寸锁与实际候选不符")
            counts[kind] = sum(v["net"] == "RAMP" for v in actual["vias"])
        if (
            state["plan"]["gauge_locks"] != expected
            or sizes["sizes"] != expected
            or state["status"] != "rejected"
            or sizes["head"] != sizes["source"]
            or sizes["source"] != state["baseline"]["hash"]
            or state["current_hash"] != sizes["head"]
            or state["plan"]["protected_nets"]
            or counts["local"] != 0
            or not counts["full"]
            or "GND 原板没有过孔" not in sizes["missing"]
            or not {"gauge-local", "gauge-locks"} <= set(browser["shots"])
        ):
            raise ValueError("两种过孔状态与浏览器中的尺寸限制或拒绝记录不符")
    if meter := steps.get("height-meter"):
        run = ReviewStore(directory / "projects/boardfit").get(meter["id"])
        verify_record(run)
        selected = run["candidates"]["local"]
        verify_artifact(selected)
        board, _ = read_verified(selected["project"])
        gaps = height_margins(board, ConstraintExtractor.extract(board))
        marks = []
        for entry in gaps["C3"]:
            x, y = entry["body_point_mm"]
            u, v = entry["zone_point_mm"]
            marks.append(
                {
                    "index": entry["index"],
                    "gap": entry["gap_mm"],
                    "line": [x, board.board.height_mm - y, u, board.board.height_mm - v],
                }
            )
        if (
            run["status"] != "pending"
            or meter["head"] != run["current_hash"]
            or meter["source"] != run["baseline"]["hash"]
            or meter["changes"] != selected["changed_nets"]
            or selected["checks"]["height_margins"] != gaps
            or meter["measures"] != marks
            or [r["gap"] for r in marks] != [0.075] * 4
            or not {"slot-C3", "slot-meter"} <= set(browser["shots"])
        ):
            raise ValueError("限高区实测间隔、量距线或工程与浏览器不同")
    if marker := steps.get("hole-replacement"):
        sample = child(directory, "plated")
        (original,) = child(sample, "original").glob("*/*.eprj3")
        state = ReviewStore(directory / "projects/boardfit").resume(
            marker["id"], include_events=True
        )
        proof = boardfit_drills.audit(sample, original, ("Q1", "3", 0.35), state)
        option = state["candidates"][proof["kind"]]
        expected_positions = [
            [*proof["pad_xy_mm"], proof["drill_mm"]],
            [*proof["via"]["center"], proof["via"]["drill"]],
        ]
        if (
            marker["counts"] != proof["records"]
            or marker["state"] != state["status"]
            or state["status"] != "rolled_back"
            or [e["action"] for e in state["events"]] != ["saved", "accept", "rollback"]
            or marker["accepted"] != option["hash"]
            or marker["source"] != proof["source_hash"]
            or marker["source"] != marker["head"]
            or marker["head"] != state["current_hash"]
            or marker["changes"] != option["changed_nets"]
            or "保护网络 LEDK 原过孔与 Q1.3 钻孔重叠" not in marker["denied"]
            or not {"bore-locked", "bore-locator"} <= set(browser["shots"])
            or any(
                abs(x - y) > 1e-5
                for p, q in zip(marker["circles"], expected_positions, strict=True)
                for x, y in zip(p, q, strict=True)
            )
        ):
            raise ValueError("浏览器双孔位置、留线或回滚与实际证据不符")
    if marker := steps.get("post-focus"):
        sample = child(directory, "mounts")
        (original,) = child(sample, "original").glob("*/*.eprj3")
        state = ReviewStore(directory / "projects/boardfit").get(marker["id"])
        proof = boardfit_mounts.audit(sample, original, (39, 32, 5), state)
        hit = state["candidates"]["local"]["routing_impact"]["changed"]["LEDK"]["pad_conflict"]
        rows = state["plan"]["dimensions"]
        if (
            steps.get("dimension-source")
            != {
                "step": "dimension-source",
                "id": marker["id"],
                "fields": len(rows),
                "pending": sum(r["review"] for r in rows),
                "restored": True,
            }
            or "dimensions-source" not in browser["shots"]
        ):
            raise ValueError("浏览器重新载入的尺寸来源与冻结输入不符")
        for candidate in state["candidates"].values():
            verify_artifact(candidate)
        if (
            marker["state"] != state["status"]
            or state["status"] != "rejected"
            or marker["source"] != marker["head"]
            or marker["head"] != state["current_hash"]
            or marker["shape"] != [hit["pad_xy_mm"][0], 48 - hit["pad_xy_mm"][1], 5]
            or marker["touch"] != [hit["xy_mm"][0], 48 - hit["xy_mm"][1]]
            or marker["changes"] != proof["affected"]
            or marker["changes"] != ["LEDK"]
            or not all(v in marker["denied"] for v in ("M9", "LEDK", "-0.625", "0.26"))
            or not {"post-locked", "post-radius"} <= set(browser["shots"])
        ):
            raise ValueError("浏览器安装禁区定位与回读工程或拒绝记录不同")
    expected = {
        "A-drag-undo-reject": "rejected",
        "C-overlap-correct-accept-refresh-rollback": "rolled_back",
        "B-locate-diff": "pending",
        "empty-session-history-rollback": "rolled_back",
    }
    required = {
        *expected,
        "two-tabs-stale-409",
        "B2-same-poses",
        "interrupted-cli",
        "server-restart-accepted-and-pending",
        "viewport",
        "classic-ready",
    }
    if required - steps.keys():
        browser["status"] = "partial"
        return browser, legacy
    store = ReviewStore(directory / "projects/boardfit")
    history = {row["id"]: row for row in store.history()}
    if copy := steps.get("editable-copy"):
        original = steps["C-overlap-correct-accept-refresh-rollback"]
        saved = store.get(original["id"])
        accepted = saved["candidates"][saved["choice"]]
        index = child(directory, copy["index"])
        index.relative_to(directory / "projects/boardfit/editable")
        folder = index.parent.parent
        receipt = read(child(folder, "handoff.json"))
        initial = verify_artifact(accepted)
        actual = project_files(index)
        if (
            saved["status"] != "rolled_back"
            or saved["id"] != copy["id"]
            or receipt["review"] != copy["id"]
            or receipt["choice"] != saved["choice"]
            or receipt["generation"] != saved["generation"] - 1
            or child(folder, receipt["index"]) != index
            or copy["source"] != copy["restored"]
            or copy["restored"] != saved["current_hash"]
            or copy["accepted"] != receipt["hash"]
            or copy["accepted"] != accepted["hash"]
            or copy["files"] != len(actual)
            or actual.keys() != initial.keys()
            or [k for k in initial if actual[k] != initial[k]] != [index.name]
            or index.read_bytes() != (Path(accepted["project"]) / index.name).read_bytes() + b"\n"
            or not {"enclosure_spec.json", "constraints.json"} <= receipt["attachments"].keys()
            or any(file_hash(child(folder, k)) != h for k, h in receipt["attachments"].items())
            or "C-editable" not in browser["shots"]
        ):
            raise ValueError("编辑副本与已接受方案、独立索引编辑或回滚记录不符")
        read_verified(index)
        browser["handoff"] = {
            "receipt": (folder / "handoff.json").relative_to(root).as_posix(),
            "files": len(actual),
            "accepted": copy["accepted"],
            "edited": digest(actual),
            "restored": copy["restored"],
        }
    if guided := steps.get("guided-contact"):
        soft = store.resume(guided["preference"], include_events=True)
        hard = store.resume(guided["id"], include_events=True)
        saved = hard["candidates"]["local"]
        if (
            soft["stale"]
            or hard["stale"]
            or soft["status"] != "rejected"
            or soft["recommended"] != "keep"
            or soft["plan"]["preferred_nets"] != ["RAMP"]
            or soft["plan"]["protected_nets"]
            or "RAMP" in soft["candidates"]["keep"]["changed_nets"]
            or "RAMP" not in soft["candidates"]["local"]["changed_nets"]
            or hard["status"] != "rolled_back"
            or hard["plan"]["protected_nets"] != ["GND"]
            or saved["contact_searches"] != [guided["search"]]
            or not guided["search"]["succeeded"]
            or saved["changed_nets"] != ["RAMP"]
            or saved["hash"] != guided["accepted"]
            or hard["baseline"]["hash"] != hard["current_hash"]
            or [e["action"] for e in hard["events"]] != ["saved", "accept", "rollback"]
            or not {"preference", "guide-pad"} <= set(browser["shots"])
        ):
            raise ValueError("接点回读、软偏好或接受后的回滚证据不符")
    if series := steps.get("long-history"):
        from boardfit_history import verify_sequence

        series_dir = directory / "sequence"
        rows = read(series_dir / "bench.json")["cases"]
        events = verify_sequence(series_dir, rows, series["inserted"])
        if (
            len(events) != 68
            or series["sequence"] != [event["seq"] for event in reversed(events)]
            or series["listed"] != [r["id"] for r in reversed(rows)]
            or series["oldest"] != rows[0]["s1"]
            or series["latest"] != rows[-1]["s1"]
            or not {"history-older", "history-timeline"} <= set(browser["shots"])
        ):
            raise ValueError("浏览器中的历史评审、按键坐标或操作序号与版本库不同")
        series["times"] = [r["seconds"] for r in rows[2:]]
    if proof := steps.get("sibling-proof"):
        state = store.resume(proof["id"], include_events=True)
        errors = proof["blockedCases"]
        if (
            state["stale"]
            or state["status"] != "rejected"
            or proof["state"] != state["status"]
            or state["current_hash"] != state["baseline"]["hash"]
            or proof["source"] != state["current_hash"]
            or proof["head"] != state["current_hash"]
            or proof["changes"] != state["candidates"]["local"]["changed_nets"]
            or [e["action"] for e in state["events"]] != ["saved", "reject"]
            or [(r["kind"], r["button"]) for r in errors]
            != [("full", "show-local"), ("keep", "accept")]
            or any(r["kind"] not in r["error"] or "diff.json" not in r["error"] for r in errors)
            or not {"blocked-full", "blocked-keep", "bundle-restored"} <= set(browser["shots"])
        ):
            raise ValueError("其他候选证据损坏期间的拦截、恢复或拒绝与磁盘记录不同")
    if held := steps.get("held-checkpoint"):
        state = store.resume(held["id"], include_events=True)
        candidate = state["candidates"]["panel"]
        if (
            state["status"] != "rolled_back"
            or state["stale"]
            or state.get("checkpoint_warning")
            or held["code"] != "review_committed"
            or held["accepted"] != candidate["hash"]
            or held["source"] != held["head"]
            or held["head"] != state["current_hash"]
            or [e["action"] for e in state["events"]] != ["saved", "accept", "rollback"]
            or [e["seq"] for e in state["events"]]
            != [held["first"], held["first"] + 1, held["last"]]
            or held["last"] != held["first"] + 2
        ):
            raise ValueError("检查点写入延迟后的实际提交或回滚记录不符")
    if hit := steps.get("kept-contact"):
        state = store.get(hit["id"])
        item = state["candidates"]["keep"]
        if (
            hit["id"] != steps["B-locate-diff"]["id"]
            or hit["comparison"] != item["comparison"]
            or hit["measured"] != item["checks"]["contact_review"]
            or not hit["measured"]
            or not all(c["net"] in item["preserved_nets"] for c in hit["measured"])
        ):
            raise ValueError("留线方案定位信息与焊盘或评审版本不同")
    if loss := steps.get("lost-responses"):
        current = store.resume(loss["id"], include_events=True)
        entries = current["events"]
        if (
            current["status"] != "rolled_back"
            or current["stale"]
            or current["current_hash"] != current["baseline"]["hash"]
            or loss["source"] != loss["head"]
            or loss["source"] != current["current_hash"]
            or loss["checkpointStatus"] != 503
            or [e["action"] for e in entries] != ["saved", "accept", "rollback"]
        ):
            raise ValueError("浏览器丢失响应后的状态与回滚证据不一致")
        for i, (row, event, status) in enumerate(
            zip(loss["observed"], entries, ("pending", "accepted", "rolled_back"), strict=True)
        ):
            if row != {
                "status": status,
                "events": i + 1,
                "deliveries": 1,
                "hash": event["current"],
                "generation": i,
            }:
                raise ValueError("响应丢失后存在重复操作或版本不一致")
    for step, target_state in expected.items():
        state = store.get(steps[step]["id"])
        verify_record(state)
        for candidate in state["candidates"].values():
            verify_artifact(candidate)
        if state["status"] != target_state or state["current_hash"] != state["baseline"]["hash"]:
            raise ValueError(f"浏览器操作 {step} 与磁盘上的评审记录不符")
    stale = steps["two-tabs-stale-409"]
    restart = steps["server-restart-accepted-and-pending"]
    first = store.get(stale["first"])
    second = store.get(stale["second"])
    if switch := steps.get("switch-after-commit"):
        selected = {
            "status": "accepted",
            "choice": first["choice"],
            "generation": 1,
            "stale": False,
        }
        if (
            switch["first"] != first["id"]
            or switch["second"] != second["id"]
            or switch["selected"] != selected
            or switch["superseded"]
            != {"status": "pending", "choice": None, "generation": 0, "stale": True}
            or switch["rolledBack"] != {**selected, "generation": 2, "status": "rolled_back"}
            or switch["accepted"] != stale["head"]
            or switch["restored"] != first["current_hash"]
            or not {"B-switched-choice", "B-switched-stale"} <= set(browser["shots"])
        ):
            raise ValueError("旁观窗口切图后的版本、选择或失效状态与磁盘评审不符")
    verify_record(second)
    for candidate in second["candidates"].values():
        verify_artifact(candidate)
    retrace = second["candidates"]["retrace"]
    if (
        first["key"] != second["key"]
        or first["id"] != steps["empty-session-history-rollback"]["id"]
        or stale["source"] != first["baseline"]["hash"]
        or stale["head"] != first["candidates"][first["choice"]]["hash"]
        or not history[second["id"]]["stale"]
        or second["status"] != "pending"
        or steps["interrupted-cli"]["exitCode"] != 79
        or restart["accepted"] != first["id"]
        or restart["pending"] != steps["B-locate-diff"]["id"]
        or restart["restored"] != first["current_hash"]
        or retrace["comparison"] != steps["B2-same-poses"]["comparison"]
        or retrace["other_nets"] != steps["B2-same-poses"]["other"]
    ):
        raise ValueError("双窗口、重启恢复或同位置重布的实测证据不一致")
    browser["status"] = "passed"
    return browser, legacy


def recovery_evidence(root, name):
    import boardfit_interleave
    from boardfit_recovery import DELAYED

    if not (root / name / "recovery.json").is_file():
        return None
    directory = child(root, name)
    result = read(directory / "recovery.json")
    store = ReviewStore(child(directory, "review"))
    (winner,) = [r for r in result["race"] if r["status"] == "accepted"]
    (loser,) = [r for r in result["race"] if r["status"] == "stale"]
    active = store.resume(winner["id"])
    stale = store.resume(loser["id"])
    for run in (active, stale):
        verify_record(run)
        installed = run["candidates"]["local"]
        verify_artifact(installed)
        if run.get("warning") or installed["hash"] != result["candidates"][run["id"]]:
            raise ValueError("进程竞争的候选文件已改变")
    original = project_hash(child(directory, result["source"]))
    events = store.events(active["key"])
    if (
        not result["passed"]
        or active["key"] != stale["key"]
        or store.head(active["key"]) != (2, None)
        or active["status"] != "rolled_back"
        or stale["status"] != "pending"
        or not stale["stale"]
        or winner["current"] != active["candidates"]["local"]["hash"]
        or not original == active["current_hash"] == stale["current_hash"] == result["original"]
        or file_hash(child(directory, result["spec"])) != result["shell_hash"]
        or events != result["events"]
        or [e["action"] for e in events] != ["saved", "saved", "accept", "rollback"]
        or events[2]["current"] != winner["current"]
        or events[3]["current"] != original
    ):
        raise ValueError("进程竞争、回滚或重启的摘要与版本库不符")
    states = ["process_race", "before_commit", "after_commit", "replayed_requests"]
    for i, (step, row) in enumerate(zip(states, result["checkpoints"], strict=True)):
        installed = active["candidates"]["local"] if i < 2 else active["baseline"]
        design, _ = read_verified(installed["project"])
        c3 = design.get_component("C3").pcb_pos
        if (
            row["step"] != step
            or row["current"] != installed["hash"]
            or row["C3_mm"] != [c3.x, c3.y]
            or row["count"] != (3 if i < 2 else 4)
            or row["generation"] != (1 if i < 2 else 2)
            or row["state"] != ("accepted" if i < 2 else "rolled_back")
            or not row["other_stale"]
            or row["other_state"] != "pending"
        ):
            raise ValueError(f"恢复检查点 {step} 与工程回读不符")
    if "faults" in result:
        names = {row["name"] for row in result["faults"]}
        expected = {
            "missing-head",
            "changed-head",
            "lost-journal",
            "old-db",
            "missing-db",
            "unreadable-db",
            "altered-review",
            "bad-checkpoint",
            "delayed-checkpoint",
        }
        if read(store.checkpoint).get("schema") == 2:
            expected.update(
                {
                    "missing-earlier",
                    "changed-earlier",
                    "wrong-template",
                    "missing-pending",
                    "bad-review-structure",
                }
            )
        if "interleave" in result:
            expected.update(DELAYED)
            directory_race = child(directory, "interleave")
            if result["interleave"] != read(child(directory_race, "observed.json")):
                raise ValueError("并发文件修改证据与进程记录不同")
            boardfit_interleave.verify(directory_race, result["interleave"])
        if len(names) != len(result["faults"]) or names != expected:
            raise ValueError("故障副本的清单不完整")
        for row in result["faults"]:
            folder = child(directory, "faults/" + row["name"])
            private = ReviewStore(folder)
            snapshot = file_hash(private.path) if private.path.exists() else None
            if snapshot != row["database"]:
                raise ValueError("故障演练副本已改变")
            try:
                generation, head = private.head(active["key"])
            except ReviewStorageError as exc:
                if (
                    not row["blocked"]
                    or str(exc) != row["reason"]
                    or row["name"] == "delayed-checkpoint"
                ):
                    raise ValueError("损坏版本的拦截结果与实际回读不符") from exc
            else:
                if (
                    row["name"] != "delayed-checkpoint"
                    or row["blocked"]
                    or generation != 1
                    or head["id"] != winner["id"]
                    or head["hash"] != winner["current"]
                ):
                    raise ValueError("检查点滞后时恢复的版本不符")
    return result


def language_evidence(directory, model="Mock", expected_sha=None):
    from boardfit_language import BRIEFS, inspect_review

    source = read(directory / "language.json")
    if not source["passed"] or source["model"] != model:
        raise ValueError("文字输入测试未完成或模型选项不符")
    signatures = {}
    for row, brief in zip(source["rows"], BRIEFS, strict=True):
        observed = inspect_review(directory, brief, row["id"], model)
        if any(value != row[key] for key, value in observed.items()):
            raise ValueError(f"{brief.key} 文字计划与实际 PCB 不一致")
        signatures[brief.key] = observed["fingerprint"]
        metric = row["measurement"]
        if model == "Mock":
            if metric is not None:
                raise ValueError("Mock 不得计入模型评测")
        elif (
            metric["model"] != model
            or metric["sha256"] != expected_sha
            or metric["mode"] != "llama-server --offline"
            or metric["seconds"] <= 0
            or metric["tokens"] < 1
            or metric["seconds"] > row["seconds"]
        ):
            raise ValueError("本机模型运行记录与案例所用权重或耗时不符")
    if signatures["center"] != signatures["vector"]:
        raise ValueError("两种灯环表达在回读后不能重现同一份几何")
    return source["rows"]


def stress_evidence(directory, *, historical=False):
    import boardfit_contact
    import boardfit_drills
    import boardfit_mounts
    import boardfit_post_timing

    source = read(directory / "stress.json")
    seen = set()
    (index,) = child(directory, "original").glob("*/*.eprj3")
    if project_hash(index) != source["source_hash"]:
        raise ValueError("压力测试源板摘要已变更")
    for row in source["rows"]:
        key = row["key"]
        folder = child(directory, key)
        scenario = read(folder / "input.json")
        if (
            key in seen
            or key != scenario["key"]
            or row["title"] != scenario["title"]
            or row["expected"] != scenario["expected"]
        ):
            raise ValueError("压力测试名称重复或与输入不符")
        seen.add(key)
        if not row["ok"]:
            continue
        if scenario.get("contact"):
            run = None if scenario["error"] else ReviewStore(folder / "review").get(row["id"])
            proof = boardfit_contact.audit(folder, index, scenario["contact"], run)
            if proof != row["contact"] or proof != read(folder / "contact.json"):
                raise ValueError(f"{key} 焊盘接点与保留布线的证据不符")
        if scenario.get("mount"):
            run = None if scenario["error"] else ReviewStore(folder / "review").get(row["id"])
            proof = boardfit_mounts.audit(folder, index, scenario["mount"], run)
            if proof != read(folder / "post.json") or digest(proof) != row["post"]:
                raise ValueError(f"{key} 逐网安装间距与原始工程记录不符")
            if run and boardfit_post_timing.paired(folder, run) != row["pair"]:
                raise ValueError(f"{key} 整体重排同位姿计时依据不符")
        if scenario.get("plated"):
            run = None if scenario["error"] else ReviewStore(folder / "review").get(row["id"])
            proof = boardfit_drills.audit(folder, index, scenario["plated"], run)
            if proof != read(folder / "plated.json") or digest(proof) != row["plated"]:
                raise ValueError(f"{key} 通孔交叠和 ID 留存依据不符")
        if scenario["error"]:
            if scenario["error"] not in row["actual"] or ReviewStore(folder / "review").history():
                raise ValueError(f"{key} 拦截结果与评审状态不符")
            if row.get("failure_report"):
                problems = read(child(folder, row["failure_report"]))
                if not any(scenario["error"] in s for s in problems.values()):
                    raise ValueError(f"{key} 失败原因无法核对")
            elif (folder / "review").exists():
                raise ValueError(f"{key} 计划被拦截却留有写入结果")
            continue
        state = ReviewStore(folder / "review").get(row["id"])
        verify_record(state)
        installed = state["candidates"][row["candidate"]]
        verify_artifact(installed)
        if (
            state["status"] != "pending"
            or sorted(installed["moved"]) != row["moved"]
            or sorted(installed["changed_nets"]) != row["changed"]
            or installed["other_nets"] != row["other"]
            or installed["track_length_mm"] != row["track_length_mm"]
            or installed["via_count"] != row["via_count"]
            or installed["seconds"] != row["solve_seconds"]
        ):
            raise ValueError(f"{key} 的逐项实测与版本库不符")
        board, copper = read_verified(installed["project"])
        poses = {
            c.designator: [c.pcb_pos.x, c.pcb_pos.y, c.pcb_rotation, c.layer]
            for c in board.components
        }
        if historical:
            # The first performance series predates explicit corner radii.
            # Retain the signed historical scope text for its fingerprint.
            # Geometry, all counts and the actual pass still come from the
            # present reader, including its stricter board edge checks.
            saved = installed["checks"]["offline_clearance"]
            current = copper["clearance"]
            fields = {"status", "checked_shapes", "near_pairs", "issues"}
            if any(saved[key] != current[key] for key in fields):
                raise ValueError(f"{key} 的历史净距证据无法重现")
            copper = {**copper, "clearance": saved}
            # The original timing series predated the extra sheet summary.
            # read_verified above still traces the embedded symbols and fails
            # on a fault. Recreate only the keys actually signed at the time.
            if "offline_schematic" not in installed["checks"]:
                copper.pop("schematic")
        elif copper["schematic"] != installed["checks"].get("offline_schematic"):
            raise ValueError(f"{key} 的原理图独立回读与记录不一致")
        if digest([poses, copper]) != row["fingerprint"]:
            raise ValueError(f"{key} 的位姿或铜线证据与实际工程不一致")
    if source["passed"] != (bool(seen) and all(row["ok"] for row in source["rows"])):
        raise ValueError("压力测试汇总与逐项状态不符")
    return source


def control_evidence(directory):
    from boardfit_geometry import FAULTS, IMPORT_FAULTS, modify, validate_standalone
    from boardfit_schematic import SHEETS, inject

    from eda_persona_layout.core.revision_meta import sha256
    from eda_persona_layout.eda.eprj3_stream import parse_document_blocks, serialize_document_blocks

    source = read(directory / "controls.json")
    (index,) = child(directory, "baseline").glob("*/*.eprj3")
    keys = [row["key"] for row in source["rows"]]
    required = {"shape-" + name for name in FAULTS} | {"standalone"}
    required.update("sheet-" + name for name in SHEETS)
    (sch,) = index.parent.rglob("*.esch2")
    raw = sch.read_text("utf8")
    _, base = read_verified(index)
    if len(set(keys)) != len(keys) or not required.issubset(keys):
        raise ValueError("检错对照缺少板框、焊盘或机械孔证据，或输入重复")
    (pcb,) = index.parent.rglob("*.epcb2")
    if file_hash(pcb) != source["pcb_sha256"]:
        raise ValueError("检错对照的基准板文件已变更")
    if not source["original_hash"] == source["original_after"] == project_hash(index):
        raise ValueError("对照实验改变了原始工程")
    if source["passed"] != (bool(source["rows"]) and all(r["ok"] for r in source["rows"])):
        raise ValueError("破坏性对照汇总和逐项状态不符")
    for row in source["rows"]:
        evidence = read(child(directory, row["file"]))
        if not row["ok"]:
            continue
        if row["key"].startswith("sheet-"):
            key = row["key"].removeprefix("sheet-")
            title, reason = SHEETS[key]
            docs = parse_document_blocks(raw)
            inject(docs, key)
            expected = serialize_document_blocks(docs)
            ok = (
                title == row["title"]
                and evidence["key"] == key
                and evidence["expected"] == reason
                and row["actual"] == evidence["observed"]
                and evidence["baseline"] == base["schematic"]
                and evidence["changed_sheet"] == sha256(expected.encode())
                and evidence["pcb"] == source["pcb_sha256"]
            )
            if reason:
                ok = ok and reason in row["actual"] and evidence["trace"] is None
            else:
                ok = ok and all(
                    evidence["trace"][field] == base["schematic"][field]
                    for field in ("connected_pins", "nets", "traced_pins", "status")
                )
        elif row["key"].startswith("shape-"):
            key = row["key"].removeprefix("shape-")
            title, reason = FAULTS[key]
            ok = (
                title == row["title"]
                and row["actual"] == evidence["observed"]
                and evidence["key"] == key
                and reason in row["actual"]
                and (key != "drill" or "M9" in row["actual"])
                and source["pcb_sha256"] != evidence["changed_pcb"]
            )
            if key in IMPORT_FAULTS:
                docs = parse_document_blocks(pcb.read_text("utf8"))
                modify(docs, key)
                stripped = read(index)
                stripped["metadata"][EXT]["metadata"].pop("routing")
                ok = (
                    ok
                    and evidence["cached_route"] is False
                    and evidence["index_sha256"]
                    == sha256(json.dumps(stripped, ensure_ascii=False).encode("utf8"))
                    and evidence["changed_pcb"]
                    == sha256(serialize_document_blocks(docs).encode("utf8"))
                )
                if key in ("via-touch", "via-copy", "via-pad"):
                    hole = base["vias"][0]["drill"]
                    gap = {
                        "via-touch": 0.08 - hole,
                        "via-copy": -hole,
                        "via-pad": -(hole + 0.5) / 2,
                    }[key]
                    ok = ok and f"{gap:g} mm" in row["actual"]
        elif row["key"] == "standalone":
            ok = validate_standalone(directory / "standalone", evidence["id"]) == evidence
            row["projects"] = {k: v["project"] for k, v in evidence["observations"].items()}
        elif row["key"] == "height":
            ok = any(
                v["code"] == "height_keepout" and "C3" in v["designators"]
                for v in evidence["violations"]
            )
        elif row["key"] == "original":
            gap = evidence["frozen"]["interfaces"][0]["min_clearance_mm"]
            follow = evidence["following_control_only"]["interfaces"][0]["min_clearance_mm"]
            ok = abs(gap + 0.8) <= 1e-6 and abs(follow - 0.2) <= 1e-6
        else:
            report = evidence["report"]["routing"]
            if row["key"] in ("reorder", "restored"):
                ok = report["changed_nets"] == [] and report["copper_equivalence_verified"]
            elif row["key"] in ("width", "via", "legacy_via"):
                ok = (
                    report["delta"]["track_segments"] == report["delta"]["via_count"] == 0
                    and len(report["changed_nets"]) == 1
                    and report["changed_nets"][0] in row["actual"]
                    and (row["key"] == "width" or report["connectivity_failed"])
                )
            else:
                ok = (
                    report["status"] == "unverified"
                    and report["changed_nets"] is None
                    and report["preserved_nets"] is None
                    and not report["copper_equivalence_verified"]
                )
                if row["key"] in ("orphan", "island"):
                    faults = report["continuity_issues"]["target"]
                    expected = "track" if row["key"] == "orphan" else "via"
                    ok = ok and any(
                        not f["missing"]
                        and f["orphan_count"] == 1
                        and f["orphan_examples_mm"][0]["kind"] == expected
                        for f in faults
                    )
        if not ok:
            raise ValueError(f"{row['key']} 检错对照缺少相应的原始结论")
    return source


def _geometry_key(board):
    return (
        sorted(
            (p.designator, p.pcb_pos.x, p.pcb_pos.y, p.pcb_rotation, p.layer)
            for p in board.components
        ),
        sorted((n.net_name, sorted(n.nodes)) for n in board.nets),
    )


def paired_stress(root, report, stress, prefix, current):
    """Separate comparisons against an archived version from current pass counts."""
    from boardfit_round import group_digest

    if report["after"]["folder"] + "/" != prefix or report["after"]["source"] != current:
        raise ValueError("稳定性对照未使用当前轮次")
    earlier = None
    for stage in ("before", "after"):
        item = report[stage]
        folder = child(root, item["folder"])
        record = read(child(folder, "round.json"))
        matrix = child(folder, "stress/stress.json")
        if (
            record["source"] != item["source"]
            or record["phase"] != "passed"
            or record["steps"]["stress"]["evidence"] != item["evidence"]
            or file_hash(matrix) != item["summary"]
            or group_digest(matrix.parent) != item["evidence"]
        ):
            raise ValueError("对照的压力矩阵、输入或工程已变化")
        if stage == "before":
            earlier = read(matrix)["rows"]
    pairs = 0
    solved = 0
    for left, right, comparison in zip(earlier, stress["rows"], report["rows"], strict=True):
        fields = (
            "key",
            "expected",
            "ok",
            "actual",
            "candidate",
            "moved",
            "changed",
            "other",
            "fingerprint",
        )
        if (
            any(left.get(f) != right.get(f) for f in fields)
            or right["key"] != comparison["key"]
            or comparison["selected"] != right.get("candidate")
            or comparison["differences"]
            or comparison["before_s"] != left["seconds"]
            or comparison["after_s"] != right["seconds"]
        ):
            raise ValueError("两轮的输入结论或选中方案不同")
        if comparison["selected"]:
            options = comparison["geometry"]
            if not {"baseline", comparison["selected"]} <= options.keys() or any(
                c["changed"] or c["nets"] <= 0 or len(c["poses_netlist"]) != 64
                for c in options.values()
            ):
                raise ValueError("重复生成的实际铜线或位姿记录不完整")
            pairs += len(options)
            solved += 1
    if report["issues"] or report["projects"] != pairs:
        raise ValueError("逐板对照的统计或记录有误")
    return {"pairs": pairs, "solved": solved, "blocked": len(earlier) - solved}


def stream_evidence(root, report, prefix, current, official):
    """Inspect local round-trip results without inferring an official CLI outcome."""
    path = child(root, prefix)
    files = report["files"]
    hashes = {name: r["sha256"] for name, r in files.items()}
    expected = {r["file"][len(prefix) :]: r["sha256"] for r in official}
    if not expected:
        expected = {p.relative_to(path).as_posix(): file_hash(p) for p in stream_files(path)}
    if not (
        report["round"] + "/" == prefix
        and report["source"] == current
        and report["official"] is False
        and hashes == expected
        and report["controls"]["wrong_unit_blocked"]
        and report["controls"]["A4_test_hit"]
        and report["totals"]["byte_exact"] == len(files)
    ):
        raise ValueError("工程流往返记录与磁盘或对照不符")
    counts = {".esch2": 0, ".epcb2": 0}
    for name, row in files.items():
        ext = Path(name).suffix.lower()
        counts[ext] += 1
        if (
            not row["ok"]
            or not row["records"]
            or (ext == ".epcb2" and (row["unit"] != "mil" or row["kind"] != "PCB"))
            or (ext == ".esch2" and (row["y"] != "up" or row["kind"] != "SCH_PAGE"))
        ):
            raise ValueError("画布单位或方向证据缺失")
    checked = 0
    for directory, projects in report["pairs"].items():
        references = {}
        observed = set()
        for project in projects:
            label, kind = project["case"], project["role"]
            if (label, kind) in observed or project["title_hits"]:
                raise ValueError("重复的工程记录或 A4 标题栏冲突")
            observed.add((label, kind))
            sch = files[project[".esch2"]]
            pcb = files[project[".epcb2"]]
            marks = (sch["sha256"], sch["prefix_sha256"], pcb["prefix_sha256"])
            if kind == "baseline":
                references[label] = marks
            if marks != references[label] or any(
                not {"SYMBOL", "FOOTPRINT", "DEVICE"} <= r["prefix"].keys() for r in (sch, pcb)
            ):
                raise ValueError("原理图或前置库证据不符")
            checked += 1
        cases = read(child(path, directory + "/summary.json"))
        if observed != {
            (label, k)
            for label, value in cases.items()
            for k in ("baseline", *value["run"]["candidates"])
        }:
            raise ValueError("案例没有全部匹配原理图和 PCB")
    return {"projects": checked, "schematics": counts[".esch2"], "boards": counts[".epcb2"]}


def installation_evidence(root, current, baseline, paths):
    """Check byte identity of the installed package even if only tests changed."""
    repo = Path(__file__).resolve().parents[1]
    src = repo / "src"
    path = child(root, paths["install"])
    startup = child(root, paths["launcher"])
    temporary = child(root, paths["clean"])
    info = read(path / "wheel-check.json")
    installed = read(path / "installed.json")
    package = info["wheel"]
    if Path(package).name != package or not package.endswith(".whl"):
        raise ValueError("安装包文件名异常")
    package = child(path, package)
    if not (
        info["local_only"]
        and info["passed"]
        and info["source"] == current
        and info["sha256"] == file_hash(package)
        and installed["isolated"]
        and installed["entry"] == "eda_persona_layout.cli:app"
    ):
        raise ValueError("未通过本地隔离安装验证")
    modules = {
        file.relative_to(src).as_posix(): file
        for file in (src / "eda_persona_layout").rglob("*")
        if file.is_file()
        and "__pycache__" not in file.parts
        and file.suffix in {".py", ".js", ".json", ".html", ".css", ".md", ".c", ".h", ".s", ".ld"}
    }
    with ZipFile(package) as archive:
        if info["members"] != len(archive.namelist()) or info["modules"] != len(modules):
            raise ValueError("安装包文件数量变化")
        for filename, file in modules.items():
            if archive.read(filename) != file.read_bytes():
                raise ValueError(f"安装包与当前源码不符 {filename}")
    if not installed["assets"] or any(
        file_hash(child(src / "eda_persona_layout/web/static", name)) != value
        for name, value in installed["assets"].items()
    ):
        raise ValueError("HTTP 静态资源与当前源码不符")
    launcher = read(child(startup, "startup.json"))
    first, second = launcher["runs"]
    if not (
        launcher["isolated_chrome"]
        and launcher["stopped_only_children"]
        and launcher["launcher"] == "启动工作台.cmd"
        and launcher["preview_only"]
        and launcher["released"]
        and first["conflict_visible"]
        and first["startup"] == "double-click"
        and second["startup"] == "packaged-cli"
    ):
        raise ValueError("启动方式、端口互斥与退出记录有误")
    for item in (first, second):
        page = item["page"]
        if not (
            page["http"] == 200
            and page["model"] == "Mock"
            and not page["errors"]
            and not page["external"]
            and sorted(page["locks"]) == sorted(baseline["locks"])
            and page["protected"] == ["GND"]
            and page == read(child(startup, item["startup"] + ".json"))
        ):
            raise ValueError("启动后的预览结果与浏览器记录不符")
    clean = read(child(temporary, "result.json"))
    details = child(temporary, "pytest.txt").read_text(encoding="utf8")
    count = len(re.findall(r" PASSED \[", details))
    if not (
        clean["source"] == current
        and clean["unchanged"]
        and clean["exit"] == 0
        and count > 0
        and f"{count} passed" in clean["summary"]
        and clean["summary"] in details
        and "No prior output tree." in details
    ):
        raise ValueError("独立源目录的复验结果与当前版本不符")
    return {
        "assets": len(installed["assets"]),
        "version": installed["version"],
        "wheel": paths["install"] + "/" + info["wheel"],
        "modules": info["modules"],
        "clean": count,
        "installed": info["finished"],
        "launched": launcher["finished"],
    }


def _protected_history(root, stress_dir, stress):
    """Pair old and new trials only at equal inputs and read-back poses."""
    archived = root / "stress-2"
    current = root / stress_dir
    if current == archived or not (archived / "stress.json").is_file():
        return []
    prior = stress_evidence(archived, historical=True)
    candidates = {r["key"]: r for r in prior["rows"] if r["ok"] and r.get("candidate")}
    baselines = []
    for path in (archived, current):
        (project,) = child(path, "original").glob("*/*.eprj3")
        baselines.append(read_verified(project))
    (a, old_copper), (b, new_copper) = baselines
    if (
        _geometry_key(a) != _geometry_key(b)
        or compare_copper(old_copper, new_copper)["changed_nets"] != []
    ):
        return []

    def inputs(folder, key):
        fields = read(child(folder, key) / "input.json")
        # Only the acceptance threshold for collateral edits was tightened.
        return {k: v for k, v in fields.items() if k not in {"expected", "other_at_most"}}

    def observed(folder, row, copper, base_hash):
        state = ReviewStore(child(folder, row["key"]) / "review").get(row["id"])
        if state["baseline"]["hash"] != base_hash:
            raise ValueError("密集区对照基准与原始工程不符")
        artifact = state["candidates"][row["candidate"]]
        project = local_path(artifact["project"])
        project.relative_to(folder / row["key"] / "review" / row["id"])
        board, actual = read_verified(project)
        changed = compare_copper(copper, actual)["changed_nets"]
        direct = {n.net_name for n in board.nets if any(p in row["moved"] for p, _ in n.nodes)}
        if changed != row["changed"] or sorted(set(changed) - direct) != row["other"]:
            raise ValueError("密集区对照的逐网分类无法回读复现")
        return _geometry_key(board), (project.parent / "report.json").relative_to(root).as_posix()

    pairs = []
    for row in stress["rows"]:
        key = row["key"]
        if not key.startswith(("pocket-", "grid-", "escape-")):
            continue
        if key not in candidates or not row.get("candidate") or not row["ok"]:
            continue
        old = candidates[key]
        if inputs(archived, key) != inputs(current, key):
            continue
        before, first = observed(archived, old, old_copper, prior["source_hash"])
        after, second = observed(current, row, new_copper, stress["source_hash"])
        if before != after:
            continue
        pairs.append(
            {
                "title": row["title"],
                "prior": old["other"],
                "current": row["other"],
                "length": round(row["track_length_mm"] - old["track_length_mm"], 6),
                "vias": row["via_count"] - old["via_count"],
                "first": first,
                "second": second,
            }
        )
    return pairs


def historical_width_changes(before, after):
    """Explain width-only changes without conflating them with the original-board diff."""
    if before.keys() != after.keys():
        return None
    widths = []

    def endpoints(track):
        return track["layer"], tuple(track["start"]), tuple(track["end"])

    for kind, (geometry, copper) in before.items():
        new_geometry, new_copper = after[kind]
        delta = compare_copper(copper, new_copper)
        if delta.get("status") != "compared" or new_geometry != geometry:
            return None
        for net, change in delta["changes"].items():
            old, new = change["removed"], change["added"]
            if old["vias"] or new["vias"] or len(old["tracks"]) != len(new["tracks"]):
                return None
            first = sorted(old["tracks"], key=endpoints)
            second = sorted(new["tracks"], key=endpoints)
            for a, b in zip(first, second, strict=True):
                if endpoints(a) != endpoints(b) or a["width"] == b["width"]:
                    return None
                widths.append({"kind": kind, "net": net, "prior": a["width"], "track": b})
    return widths


def routing_timings(root, stress_dir, stress):
    """Match the slowest completed jobs of the pre-cache run by their exact input."""
    from boardfit_round import group_digest

    archive = root / "pilot-3"
    previous, current = archive / "stress", root / stress_dir
    if previous == current or not (archive / "round.json").is_file():
        return []
    history = read(archive / "round.json")
    if (
        history["phase"] != "passed"
        or group_digest(previous) != history["steps"]["stress"]["evidence"]
    ):
        raise ValueError("历史耗时记录与当时的压力测试目录不符")
    old = read(previous / "stress.json")
    boards = []
    for folder, summary in ((previous, old), (current, stress)):
        (index,) = child(folder, "original").glob("*/*.eprj3")
        if project_hash(index) != summary["source_hash"]:
            raise ValueError("性能比较源板摘要不符")
        boards.append(read_verified(index))
    (a, old_copper), (b, new_copper) = boards
    if (
        _geometry_key(a) != _geometry_key(b)
        or compare_copper(old_copper, new_copper)["changed_nets"] != []
    ):
        return []
    sampled = sorted(
        (r for r in old["rows"] if r["ok"] and r.get("candidate")),
        key=lambda r: -r["seconds"],
    )[:12]
    current_rows = {r["key"]: r for r in stress["rows"] if r["ok"] and r.get("candidate")}

    def observe(folder, row, baseline):
        home = child(folder, row["key"]) / "review"
        run = ReviewStore(home).get(row["id"])
        verify_record(run)
        if run["baseline"]["hash"] != baseline:
            raise ValueError("性能比较的工程副本与基准不一致")
        actual = {}
        for name, result in run["candidates"].items():
            project = local_path(result["project"])
            project.relative_to(home / row["id"] / name)
            verify_artifact(result)
            design, copper = read_verified(project)
            actual[name] = (_geometry_key(design), copper)
        report = (home / row["id"] / "comparison.json").relative_to(root).as_posix()
        return actual, report

    pairs = []
    for first in sampled:
        key = first["key"]
        second = current_rows.get(key)
        if not second or read(previous / key / "input.json") != read(current / key / "input.json"):
            continue
        before, source = observe(previous, first, old["source_hash"])
        after, target = observe(current, second, stress["source_hash"])
        widths = historical_width_changes(before, after)
        pairs.append(
            {
                "key": key,
                "title": first["title"],
                "before": first["seconds"],
                "after": second["seconds"],
                "same": widths == [],
                "widths": widths,
                "projects": len(after),
                "source": source,
                "target": target,
            }
        )
    return pairs


def historical_data(root, stress, stress_dir=None):
    """Optional measured pre-fix results. Never count these as current checks."""
    logs = root / "logs"
    data = {"profiles": [], "moves": [], "regressions": []}
    chain = []
    for label, name in (
        ("旧端点扫描", "connectivity-first.json"),
        ("分层相交检查", "connectivity-sweep.json"),
    ):
        file = logs / name
        if file.is_file():
            series = [p for p in read(file) if p["label"].startswith("chain-")]
            if series and all(
                p["tracks"] > 0 and p["result"] == "ok" and p["seconds"] > 0 for p in series
            ):
                chain.append(
                    {"label": label, "file": file.relative_to(root).as_posix(), "series": series}
                )
    if len(chain) == 2 and [p["tracks"] for p in chain[0]["series"]] == [
        p["tracks"] for p in chain[1]["series"]
    ]:
        data["continuity"] = chain
    for label, name in (
        ("优化前", "projection-profile.txt"),
        ("加入焊盘预检后", "projected-pad-first.txt"),
    ):
        file = logs / name
        if not file.is_file():
            continue
        text = local_path(file).read_text(encoding="utf8")
        timing = re.search(r"calls\) in ([\d.]+) seconds", text)
        calls = re.search(r"^\s*(\d+)\s+.*\(_route\)$", text, re.MULTILINE)
        if timing and calls:
            data["profiles"].append(
                {
                    "label": label,
                    "seconds": float(timing[1]),
                    "calls": int(calls[1]),
                    "file": file.relative_to(root).as_posix(),
                }
            )
    if not stress:
        return data
    if stress_dir:
        data["protection"] = _protected_history(root, stress_dir, stress)
        data["routing_perf"] = routing_timings(root, stress_dir, stress)

    def prior(name):
        file = logs / name
        if not file.is_file():
            return []
        return [
            json.loads(line) for line in local_path(file).read_text(encoding="utf8").splitlines()
        ]

    survey = prior("pose-survey.jsonl")
    panel = prior("panel-before.jsonl")
    dense = prior("dense-probe.jsonl")
    cases = {
        "neighbour": (survey, "R4", [18.5, 23]),
        "coupled": (survey, "C2", [32, 24]),
        "panel-switch": (panel, "S1", [14, 45]),
        "panel-light": (panel, "D2", [14, 45]),
    }
    for row in stress["rows"]:
        if not (row["ok"] and row.get("candidate")):
            continue
        if row["key"] in cases:
            records, ref, target = cases[row["key"]]
            old = next((p for p in records if p["ref"] == ref and p["point"] == target), None)
            if old:
                data["moves"].append(
                    {
                        "name": row["title"],
                        "file": "logs/pose-survey.jsonl"
                        if records is survey
                        else "logs/panel-before.jsonl",
                        "before": len(old["moved"]),
                        "distance": old["displacement_mm"],
                        "after": len(row["moved"]),
                        "updated": row["displacement_mm"],
                    }
                )
        if not row["key"].startswith(("pocket-", "grid-", "escape-")):
            continue
        old = next(
            (
                p
                for p in dense
                if p.get("failure")
                and p["ref"] == row["moved"][0]
                and f"({p['x']}, {p['y']})" in row["title"]
            ),
            None,
        )
        if old:
            trace = row["trace"]
            data["regressions"].append(
                {
                    "name": row["title"],
                    "old": old["failure"],
                    "other": row["other"],
                    "grid": trace["passes"][-1]["grid_mm"],
                    "retry": len(trace["passes"]),
                    "neighbour": trace["neighbour"],
                    "key": row["key"],
                    "id": row["id"],
                    "seconds": row["solve_seconds"],
                }
            )
    return data
