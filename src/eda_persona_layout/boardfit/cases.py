"""Reproducible training projects. Never confirm or edit a supplied user project here."""

from datetime import datetime
from uuid import uuid4

from ..eda.eprj3 import Eprj3IO
from ..placement.breath555 import RING_LEDS
from .store import output_path, project_hash
from .verification import save
from .workflow import Studio

B_ZONE = {
    "name": "壳内横梁",
    "bbox": {"min_x": 40, "max_x": 44, "min_y": 22, "max_y": 26},
    "max_height_mm": 2,
}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def example(studio, case, *, model=False):
    if case == "B5":
        from .b5_replay import exercise as run_exchange

        return run_exchange(studio)
    if case == "B3":
        from .b3_examples import exercise

        return exercise(studio)
    draft = studio.open_template("ring" if case == "A" else "single", reuse=case in ("B", "B2"))
    edits = {}
    zones = []
    intercepted = None
    if case == "A":
        edits = {
            ref: {"x": p["x"] + 1, "y": p["y"] - 0.5}
            for ref, p in draft.items().items()
            if p["group"]
        }
        text = "用 555 制作八灯环呼吸灯，按面板开孔定位，板框 70 × 48 mm。"
    elif case in ("B", "B2"):
        zone = {**B_ZONE, "bbox": {**B_ZONE["bbox"], "min_y": 18 if case == "B2" else 22}}
        zones = [zone]
        text = f"保留原壳，锁定面板和安装孔。X=40–44，Y={zone['bbox']['min_y']}–26，限高 2 mm，尽量少动器件和布线。"
    elif case == "C":
        d2 = draft.items()["D2"]
        try:
            studio.plan(draft, "移动开关", edits={"S1": {"x": d2["x"], "y": d2["y"]}})
        except ValueError as exc:
            intercepted = str(exc)
        _require(intercepted and "S1" in intercepted and "D2" in intercepted, "未正确拦截窗口冲突")
        text = "使用单灯模板，将 S1 移到 (31,45)，其他窗口不动。"
    else:
        raise ValueError("案例可选 A、B、B2 或 C")
    plan = studio.plan(
        draft, text, edits=edits, zones=zones, model=model, compare_routing=case == "B2"
    )
    run = studio.confirm(plan["id"])
    choice = run["recommended"]
    candidate = run["candidates"][choice]
    checks = candidate["checks"]
    _require(not checks["overlaps"] and not checks["unrouted_pairs"], "发现重叠或未连通网络")
    baseline = run["baseline"]
    before = Eprj3IO.read(baseline["project"])
    after = Eprj3IO.read(candidate["project"])
    evidence = {}
    if case == "A":
        errors = checks["center_offsets_mm"]
        _require(
            set(edits) == set(RING_LEDS) and max(errors[r] for r in edits) <= 0.1, "八灯偏差超限"
        )
        for ref in edits:
            p, q = before.get_component(ref).pcb_pos, after.get_component(ref).pcb_pos
            _require(
                abs(q.x - p.x - 1) < 1e-5 and abs(q.y - p.y + 0.5) < 1e-5, "某灯位没有随面板移动"
            )
        evidence["windows"] = {r: errors[r] for r in edits}
    elif case in ("B", "B2"):
        _require("local" in run["candidates"] and "full" in run["candidates"], str(run["failures"]))
        whole = run["candidates"]["full"]
        _require(
            choice == "local"
            and len(plan["locks"]) == 8
            and len(candidate["moved"]) < len(whole["moved"])
            and len(candidate["changed_nets"]) < len(whole["changed_nets"]),
            "局部改版未减少扰动",
        )
        evidence["locked"] = plan["locks"]
        evidence["center"] = after.get_component("C3").pcb_pos.model_dump()
        if alt := run["candidates"].get("retrace"):
            _require(
                alt["comparison"]["same_poses"] and not alt["checks"]["unrouted_pairs"],
                "同位置布线对照复验失败",
            )
            evidence["comparison"] = alt["comparison"]
    else:
        _require(after.get_component("S1").pcb_pos.x == 31, "修正后的开关位置未生效")
        evidence["intercepted"] = intercepted
        accepted = studio.review(run["id"], "accept", choice)
        evidence["accepted_hash"] = accepted["current_hash"]
        run = studio.review(run["id"], "rollback")
        _require(
            run["current_hash"] == baseline["hash"] == project_hash(run["current_project"]),
            "回滚哈希不符",
        )
        evidence["restored_hash"] = run["current_hash"]
    _require(project_hash(baseline["project"]) == baseline["hash"], "基准工程被修改")
    result = {"case": case, "outcome": "passed", "run": run, "evidence": evidence}
    save(studio.root / run["id"] / "case.json", result)
    return result


def example_folder(output):
    root = output_path(output)
    try:
        root.mkdir(parents=True, exist_ok=False)
        return root
    except FileExistsError:
        target = output_path(
            root / (datetime.now().strftime("replay-%Y%m%d-%H%M%S-") + uuid4().hex[:8])
        )
        target.mkdir(exist_ok=False)
        return target


def run_cases(output, case="all", model=None, on_case=None):
    selected = ("B", "B2", "A", "C") if case.lower() == "all" else (case.upper(),)
    if set(selected) - {"A", "B", "B2", "B3", "B5", "C"}:
        raise ValueError("案例可选 A、B、B2、B3、B5、C 或 all")
    root = example_folder(output)
    results = {}
    for key in selected:
        studio = Studio(root / key, model=model)
        result = example(studio, key, model=model is not None)
        results[key] = result
        if on_case:
            on_case(result)
    save(root / ("summary.json" if len(selected) > 1 else f"{selected[0]}.json"), results)
    if model and hasattr(model, "measurements"):
        save(root / "model.json", model.measurements)
    return results
