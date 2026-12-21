"""Exercise equivalent natural-language briefs on generated boards in isolation."""

import argparse
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from eda_persona_layout.boardfit.planner import _clauses
from eda_persona_layout.boardfit.store import (
    ReviewStore,
    output_path,
    verify_artifact,
    verify_record,
)
from eda_persona_layout.boardfit.verification import read_verified, save
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.copper_diff import compare_copper
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.llm.local_gguf import offline_model
from eda_persona_layout.placement.breath555 import RING_LEDS
from eda_persona_layout.placement.wire_sizes import gauge_locks, require_gauges

CATEGORIES = {"做": "must_do", "禁": "must_not_change", "可": "allowed", "问": "pending"}


@dataclass(frozen=True)
class Brief:
    key: str
    text: str
    goal: str
    labels: str


BRIEFS = (
    Brief(
        "center",
        "灯环中心移动到 (51,23.5) mm，保留接口位置。",
        "八灯同步右移 1、下移 0.5 mm",
        "做禁",
    ),
    Brief(
        "axis",
        "只允许移动 C3，禁止重布 LEDK，C3 沿 Y 轴向下挪 4.5 mm。",
        "仅 C3 下移 4.5 mm，保留 LEDK",
        "可禁做",
    ),
    Brief(
        "corners",
        "限高 2 mm 的区域从 (40,18) 到 (44,26)，只让 C3 动。其他网络的原布线不变。",
        "仅 C3 避开加长横梁，保护 12 网",
        "做可禁",
    ),
    Brief(
        "button", "将 S1 的中心设为 X=31 mm，Y=45 mm，D2 锁定。", "仅 S1 移至 (31,45) mm", "做禁"
    ),
    Brief(
        "vector",
        "将灯环整体平移 (+1,-0.5) mm，严禁移动按键、接口。",
        "与中心坐标方案的板和铜线一致",
        "做禁",
    ),
    Brief(
        "names",
        "固定 CC1 的过孔和 CC2 的铜线，只有 C3 可调整。X=40–44，Y=22–26，限高 2 mm。插头尺寸待确认。",
        "CC1、CC2 按网络保护，插头待确认",
        "禁可做问",
    ),
    Brief(
        "except",
        "仅允许移动 C3。除 GND 外其他网络全部不动。X=40–44，Y=22–26，限高 2 mm。",
        "仅改 GND，另外 13 网全部锁定",
        "可禁做",
    ),
    Brief(
        "prefer",
        "只有 C3 可调整。尽量保留 RAMP 的原走线。X=40–44，Y=22–26，限高 2 mm。",
        "优先留 RAMP，仍提供重接对照",
        "可可做",
    ),
    Brief(
        "sizes",
        "只允许移动 C3。GND 线宽不能改。保持 RAMP 的线宽和过孔尺寸。X=40–44，Y=22–26，限高 2 mm。",
        "允许重布，逐段保留原线宽及 RAMP 孔规格",
        "可禁禁做",
    ),
    Brief(
        "contact",
        "只准 C3 动。禁止重布 GND。X=40–44，Y=22–26，限高 2 mm。",
        "C3 沿 GND 原线避让，只改 RAMP",
        "可禁做",
    ),
)


def inspect_review(root, brief, rid, model):
    """Reconstruct effects from the project files, independently of the UI."""
    state = ReviewStore(root / brief.key).get(rid)
    verify_record(state)
    plan = state["plan"]
    if state["status"] != "pending" or plan["instruction"] != brief.text or plan["model"] != model:
        raise ValueError("案例输入、模型或待审核状态不符")
    real = model != "Mock"
    if real:
        phrases = _clauses(brief.text).values()
        grouped = {name: [] for name in CATEGORIES.values()}
        for category, phrase in zip(brief.labels, phrases, strict=True):
            grouped[CATEGORIES[category]].append(phrase)
        for key, values in grouped.items():
            if plan["intent"][key] != values:
                raise ValueError(f"{brief.key} 的原文分类与预期不符 {key}")
    saved = state["candidates"][state["recommended"]]
    verify_artifact(saved)
    before, old = read_verified(state["baseline"]["project"])
    after, new = read_verified(saved["project"])
    original = {
        c.designator: [c.pcb_pos.x, c.pcb_pos.y, c.pcb_rotation, c.layer] for c in before.components
    }
    result = {
        c.designator: [c.pcb_pos.x, c.pcb_pos.y, c.pcb_rotation, c.layer] for c in after.components
    }
    moved = sorted(ref for ref in original if original[ref] != result[ref])
    changed = compare_copper(old, new)["changed_nets"]
    protected = plan["protected_nets"]
    checks = saved["checks"]
    if (
        result.keys() != original.keys()
        or sorted(saved["moved"]) != moved
        or sorted(saved["changed_nets"]) != changed
        or set(changed).intersection(protected)
        or checks["unrouted_pairs"]
        or checks["overlaps"]
        or checks["violations"]
        or checks["lock_drift"]
        or not checks["netlist_equal"]
        or checks["offline_copper"] != "passed"
    ):
        raise ValueError("实际工程与审核范围、连通性或保护条件不符")
    if brief.key in ("center", "vector"):
        ok = moved == sorted(RING_LEDS) and all(
            abs(result[r][0] - original[r][0] - 1) < 1e-5
            and abs(result[r][1] - original[r][1] + 0.5) < 1e-5
            for r in moved
        )
    elif brief.key == "button":
        ok = moved == ["S1"] and result["S1"][:2] == [31, 45] and "D2" in plan["intent"]["locks"]
    else:
        ok = moved == ["C3"] and plan["intent"]["only_move"] == ["C3"]
        if brief.key == "axis":
            ok &= result["C3"][:2] == [42, 19.5] and protected == ["LEDK"]
        else:
            y1 = 18 if brief.key == "corners" else 22
            ok &= (
                len(plan["zones"]) == 1
                and plan["zones"][0]["bbox"]
                == {
                    "min_x": 40,
                    "max_x": 44,
                    "min_y": y1,
                    "max_y": 26,
                }
                and plan["zones"][0]["max_height_mm"] == 2
            )
            if brief.key == "corners":
                ok &= set(protected) == {n.net_name for n in before.nets} - {"GND", "RAMP"}
            elif brief.key == "except":
                ok &= set(protected) == {n.net_name for n in before.nets} - {"GND"}
                ok &= changed == ["GND"]
            elif brief.key == "prefer":
                ok &= not protected and plan["preferred_nets"] == ["RAMP"]
                ok &= "RAMP" not in changed and any(
                    "RAMP" in other["changed_nets"] for other in state["candidates"].values()
                )
            elif brief.key == "sizes":
                sizes = gauge_locks(
                    old, {"GND": ["width_mm"], "RAMP": ["width_mm", "diameter_mm", "drill_mm"]}
                )
                require_gauges(new, sizes)
                ok &= not protected and plan["gauge_locks"] == checks["gauge_locks"] == sizes
                ok &= changed == ["GND", "RAMP"]
            elif brief.key == "contact":
                ok &= protected == ["GND"] and changed == ["RAMP"]
                ok &= any(r["succeeded"] for r in saved["contact_searches"])
            else:
                ok &= protected == ["CC1", "CC2"]
    if not ok:
        raise ValueError(f"{brief.key} 回读位姿或约束不符")
    return {
        "key": brief.key,
        "input": brief.text,
        "goal": brief.goal,
        "model": model,
        "labels": brief.labels if real else None,
        "corrections": plan["intent"]["classification_checks"],
        "moved": moved,
        "protected": protected,
        "preferred": plan["preferred_nets"],
        "changed": changed,
        "unrouted": checks["unrouted_pairs"],
        "fingerprint": digest([result, new]),
        "id": rid,
        "plan": f"{brief.key}/{rid}/plan.json",
        "project": Path(saved["project"]).relative_to(root).as_posix(),
    }


def experiment(out, local_model):
    root = output_path(out)
    root.mkdir(parents=True, exist_ok=False)
    data = {"model": local_model or "Mock", "rows": [], "passed": False}
    with offline_model(local_model) as model:
        for brief in BRIEFS:
            start = perf_counter()
            app = Studio(root / brief.key, model)
            ring = brief.key in ("center", "vector")
            draft = app.open_template(
                "ring" if ring else "single", reuse=not ring and brief.key != "button"
            )
            plan = app.plan(draft, brief.text, model=bool(model))
            review = app.confirm(plan["id"])
            row = inspect_review(root, brief, review["id"], data["model"])
            row["measurement"] = model.measurements[-1] if model else None
            row["seconds"] = round(perf_counter() - start, 3)
            data["rows"].append(row)
            save(root / "language.json", data)
            print(brief.key, row["moved"], row["changed"], row["seconds"], flush=True)
    by_key = {row["key"]: row["fingerprint"] for row in data["rows"]}
    if by_key["center"] != by_key["vector"]:
        raise ValueError("灯环中心与向量两种输入得到的板或布线不一致")
    data["passed"] = True
    save(root / "language.json", data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--local-model", choices=["qwen3-vl:4b"])
    options = parser.parse_args()
    experiment(options.out, options.local_model)
