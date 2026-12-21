"""Generate an actual long-lived review directory and verify all accepted versions."""

import argparse
from pathlib import Path
from time import perf_counter

from eda_persona_layout.boardfit.store import ReviewStore, output_path, project_hash, verify_review
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.eda.eprj3 import Eprj3IO


def advance(root, x, key=None):
    studio = Studio(root)
    draft = studio.open_template("single", key=key)
    preview = studio.plan(draft, f"将 S1 移到 ({x},45)，其余开孔不动。")
    t = perf_counter()
    row = studio.confirm(preview["id"])
    if draft.base_hash and row["baseline"]["hash"] != draft.base_hash:
        raise ValueError("连续改版的初始状态与上一版不一致")
    u = perf_counter()
    result = studio.review(row["id"], "accept", "panel", draft.generation)
    v = perf_counter()
    fresh = Studio(root).open_template("single", key=draft.key)
    actual = fresh.design.get_component("S1").pcb_pos.x
    if (
        result["generation"] != draft.generation + 1
        or project_hash(result["current_project"]) != result["current_hash"]
        or fresh.base_hash != result["current_hash"]
        or abs(actual - x) > 0.0001
    ):
        raise ValueError("重新打开后的版本号、工程摘要或按键坐标错误")
    return {
        "id": row["id"],
        "key": row["key"],
        "n": result["generation"],
        "s1": actual,
        "hash": result["current_hash"],
        "baseline": row["baseline"]["hash"],
        "seconds": [round(d, 5) for d in (u - t, v - u, perf_counter() - v)],
    }


def generate(folder):
    folder = output_path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    root = folder / "projects/boardfit"
    rows = [advance(root, 31), advance(root, 32.5)]
    key = None
    for i in range(1, 35):
        rows.append(advance(root, 30 + i / 10, key))
        key = rows[-1]["key"]
        save(folder / "bench.json", {"cases": rows})
    print(len(rows), "reviews created")


def verify_sequence(folder, rows, inserted):
    store = ReviewStore(folder / "projects/boardfit")
    recent = store.history(limit=len(rows) + 2)
    if (
        len(rows) != 36
        or [r["id"] for r in recent] != [inserted, *[v["id"] for v in reversed(rows)]]
        or recent[0]["status"] != "pending"
        or len({r["key"] for r in rows}) != 3
    ):
        raise ValueError("并发新增后评审顺序、操作状态或工作区数量不符")
    pending = store.resume(inserted, include_events=True)
    if (
        pending["stale"]
        or pending["plan"]["items"]["S1"]["x"] != 34.125
        or pending["current_hash"] != pending["baseline"]["hash"]
        or [entry["action"] for entry in pending["events"]] != ["saved"]
    ):
        raise ValueError("翻页期间生成的候选已改变或被自动接受")
    previous = {}
    for i, row in enumerate(rows):
        item = store.get(row["id"])
        verify_review(item)
        selected = item["candidates"]["panel"]
        loaded = Eprj3IO.read(Path(selected["project"]))
        x = loaded.get_component("S1").pcb_pos.x
        expected = [31, 32.5][i] if i < 2 else 30 + (i - 1) / 10
        key = row["key"]
        if (
            item["key"] != key
            or item["generation"] != row["n"]
            or item["status"] != "accepted"
            or item["choice"] != "panel"
            or selected["hash"] != row["hash"]
            or item["baseline"]["hash"] != row["baseline"]
            or abs(x - expected) > 0.0001
            or x != row["s1"]
            or selected["checks"]["unrouted_pairs"]
            or (previous.get(key) and previous[key]["hash"] != row["baseline"])
            or row["n"] != (1 if i < 2 else i - 1)
            or len(row["seconds"]) != 3
            or min(row["seconds"]) < 0
        ):
            raise ValueError(f"第 {i + 1} 条历史工程与连续回读记录不同")
        previous[key] = row
    for key, row in previous.items():
        generation, head = store.head(key)
        if generation != row["n"] or head["hash"] != row["hash"] or head["id"] != row["id"]:
            raise ValueError("当前版指针与最后一次接受的记录不一致")
    return store.events(rows[-1]["key"], limit=128)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    generate(parser.parse_args().out)
