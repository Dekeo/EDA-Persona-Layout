"""Race two independent clients and simulate lost rollback responses in test copies."""

import argparse
import json
import multiprocessing
import os
import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path

import boardfit_interleave
from boardfit_stress import RIB, WIDE, expect, fixture

from eda_persona_layout.boardfit.store import (
    ReviewStorageError,
    ReviewStore,
    StalePlan,
    file_hash,
    output_path,
    project_hash,
    verify_artifact,
    verify_record,
)
from eda_persona_layout.boardfit.verification import read_verified, save
from eda_persona_layout.boardfit.workflow import Studio


def accept(root, rid, barrier, queue):
    app = Studio(root)
    local = app.store.resume(rid)
    barrier.wait(timeout=30)
    try:
        result = app.review(rid, "accept", "local", generation=local["generation"])
    except StalePlan as exc:
        queue.put({"id": rid, "status": "stale", "message": str(exc)})
    else:
        queue.put({"id": rid, "status": "accepted", "current": result["current_hash"]})


def interrupted_rollback(root, rid, committed):
    class Interrupted(ReviewStore):
        @contextmanager
        def _write(self):
            with super()._write() as db:
                yield db
                entry = db.execute("SELECT COUNT(*) FROM review_events").fetchone()
                expect(entry == (4,), "未写入事务中的回滚证据")
                if not committed:
                    os._exit(80)
            # The transaction committed, but the UI did not receive a reply.
            os._exit(81)

    Interrupted(root).review(rid, "rollback", generation=1)


def finish(children, code=0):
    try:
        for proc in children:
            proc.start()
        for proc in children:
            proc.join(45)
            expect(proc.exitcode == code, f"子进程退出码为 {proc.exitcode}，预期 {code}")
    finally:
        for proc in children:
            if proc.is_alive():
                proc.terminate()
                proc.join(10)
            proc.close()


DELAYED = {
    "lag-deleted": "评审索引",
    "lag-template": "模板基准索引",
    "lag-foreign": "当前版本指针",
    "lag-orphan": "评审索引",
    "lag-broken": "检查点损坏",
    "lag-gap": "操作序号不连续",
    "lag-repeat": "版本指针或操作记录不符",
}


def database_faults(root, store, before, key, winner, loser):
    """Only damage private database copies. Do not edit any project byte."""
    faults = []
    current = store.path.read_bytes()
    mark = store.checkpoint.read_bytes()
    for name, expected in (
        ("missing-head", "当前版本指针"),
        ("changed-head", "当前版本指针"),
        ("lost-journal", "检查点"),
        ("missing-earlier", "之前的操作记录"),
        ("changed-earlier", "之前的操作记录"),
        ("wrong-template", "模板基准索引"),
        ("missing-pending", "评审索引"),
        ("bad-review-structure", "评审结构"),
        ("old-db", "检查点"),
        ("missing-db", "版本库缺失"),
        ("unreadable-db", "版本库正忙"),
        ("altered-review", "评审状态"),
        ("bad-checkpoint", "检查点损坏"),
        *DELAYED.items(),
        ("delayed-checkpoint", ""),
    ):
        folder = root / "faults" / name
        folder.mkdir(parents=True)
        private = ReviewStore(folder)
        if name != "missing-db":
            payload = {"old-db": before[0], "unreadable-db": b"invalid test data"}.get(
                name, current
            )
            private.path.write_bytes(payload)
        checkpoint = {"bad-checkpoint": b"{", "delayed-checkpoint": before[1]}.get(name, mark)
        if name in DELAYED:
            checkpoint = before[1]
        private.checkpoint.write_bytes(checkpoint)
        if name in {
            "missing-head",
            "changed-head",
            "lost-journal",
            "altered-review",
            "missing-earlier",
            "changed-earlier",
            "wrong-template",
            "missing-pending",
            "bad-review-structure",
            *DELAYED,
        }:
            with closing(sqlite3.connect(private.path)) as db, db:
                if name == "missing-head":
                    db.execute("DELETE FROM heads WHERE workspace=?", (key,))
                elif name == "changed-head":
                    db.execute("UPDATE heads SET current='null' WHERE workspace=?", (key,))
                elif name == "lost-journal":
                    db.execute(
                        "DELETE FROM review_events WHERE seq=(SELECT MAX(seq) FROM review_events)"
                    )
                elif name == "missing-earlier":
                    db.execute("DELETE FROM review_events WHERE seq=1")
                elif name == "changed-earlier":
                    db.execute("UPDATE review_events SET entry='{}' WHERE seq=1")
                elif name in {"wrong-template", "lag-template"}:
                    db.execute("INSERT INTO templates VALUES (?,?)", (key, loser))
                elif name in {"missing-pending", "lag-deleted"}:
                    db.execute("DELETE FROM reviews WHERE id=?", (loser,))
                elif name == "lag-foreign":
                    db.execute("INSERT INTO heads VALUES ('missing',0,'null')")
                elif name == "lag-orphan":
                    db.execute(
                        "INSERT INTO reviews SELECT 'new',data FROM reviews WHERE id=?", (loser,)
                    )
                elif name == "lag-broken":
                    db.execute("UPDATE review_events SET entry='{}' WHERE seq=3")
                elif name == "lag-gap":
                    db.execute("UPDATE review_events SET seq=4 WHERE seq=3")
                elif name == "lag-repeat":
                    db.execute(
                        "INSERT INTO review_events(workspace,entry) SELECT workspace,entry FROM review_events WHERE seq=3"
                    )
                elif name == "bad-review-structure":
                    db.execute("UPDATE reviews SET data='[]' WHERE id=?", (winner,))
                else:
                    item = store.get(winner)
                    item["previous"] = {"id": loser}
                    db.execute("UPDATE reviews SET data=? WHERE id=?", (json.dumps(item), winner))
        original = file_hash(private.path) if private.path.exists() else None
        if expected:
            try:
                private.review(loser, "accept", "local", 0)
            except ReviewStorageError as exc:
                observed = str(exc)
                expect(expected in observed, f"{name} 给出的诊断不符")
            else:
                raise AssertionError(name + " 被当成了有效版本")
        else:
            generation, head = private.head(key)
            expect(generation == 1 and head["id"] == winner, "检查点落后时未恢复已提交版本")
            observed = "已恢复经过提交的版本 1"
        after = file_hash(private.path) if private.path.exists() else None
        expect(
            after == original and private.checkpoint.read_bytes() == checkpoint, "修改了故障副本"
        )
        faults.append(
            {"name": name, "blocked": bool(expected), "reason": observed, "database": original}
        )
        print(name, observed, flush=True)
    return faults


def exercise(root):
    root = output_path(root)
    root.mkdir(parents=True, exist_ok=False)
    source, spec = fixture(root / "source")
    review_dir = root / "review"
    source_digest = project_hash(source)
    shell_digest = file_hash(spec)
    runs = {}
    for zone in (RIB, WIDE):
        app = Studio(review_dir)
        draft = app.open_project(source, spec)
        plan = app.plan(draft, "仅允许移动 C3", zones=[zone])
        run = app.confirm(plan["id"])
        runs[run["id"]] = run["candidates"]["local"]["hash"]
    expect(len(set(runs.values())) == 2, "两组限高未生成不同候选")
    before = app.store.path.read_bytes(), app.store.checkpoint.read_bytes()
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    queue = ctx.Queue()
    try:
        finish([ctx.Process(target=accept, args=(review_dir, rid, barrier, queue)) for rid in runs])
        states = [queue.get(timeout=10) for _ in runs]
    finally:
        queue.close()
        queue.join_thread()
    (winner,) = [row["id"] for row in states if row["status"] == "accepted"]
    (loser,) = [row["id"] for row in states if row["status"] == "stale"]
    points = []

    def check(step, recovered, count):
        reopened = Studio(review_dir)
        store = reopened.store
        with closing(sqlite3.connect(store.path)) as db:
            expect(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "版本库损坏")
        generation, head = store.head(draft.key)
        current = store.resume(winner)
        stale = store.resume(loser)
        expect(stale["status"] == "pending" and stale["stale"], "旧窗口状态被错误应用")
        expect(len(store.events(draft.key)) == count, "记录重复或缺失")
        expect(current["status"] == ("rolled_back" if recovered else "accepted"), "评审状态错误")
        expect(generation == (2 if recovered else 1), "版本计数错误")
        if recovered:
            expect(head is None, "回滚没有恢复原版")
        else:
            expect(head["id"] == winner and head["hash"] == runs[winner], "当前版本被覆盖")
        active = source_digest if recovered else runs[winner]
        for item in (current, stale):
            verify_record(item)
            verify_artifact(item["candidates"]["local"])
            expect(
                item["current_hash"] == project_hash(item["current_project"]) == active, "版本错误"
            )
        expect(
            project_hash(source) == source_digest and file_hash(spec) == shell_digest,
            "源板或原壳被修改",
        )
        design, _ = read_verified(current["current_project"])
        part = design.get_component("C3")
        points.append(
            {
                "step": step,
                "generation": generation,
                "state": current["status"],
                "other_state": stale["status"],
                "other_stale": stale["stale"],
                "current": active,
                "count": count,
                "C3_mm": [part.pcb_pos.x, part.pcb_pos.y],
            }
        )
        print(step, generation, current["status"], points[-1]["C3_mm"], flush=True)

    check("process_race", False, 3)
    faults = database_faults(root, ReviewStore(review_dir), before, draft.key, winner, loser)
    for done, code, step in ((False, 80, "before_commit"), (True, 81, "after_commit")):
        finish([ctx.Process(target=interrupted_rollback, args=(review_dir, winner, done))], code)
        check(step, done, 4 if done else 3)
    store = ReviewStore(review_dir)
    for rid, action, generation in ((winner, "rollback", 1), (loser, "accept", 0)):
        try:
            store.review(rid, action, "local", generation)
        except StalePlan:
            continue
        raise AssertionError("过期请求被重复应用")
    check("replayed_requests", True, 4)
    concurrent = boardfit_interleave.exercise(root / "interleave", ctx)
    save(root / "interleave" / "observed.json", concurrent)
    print("concurrent_file_edits", len(concurrent["records"]), "blocked", flush=True)
    result = {
        "passed": True,
        "source": source.relative_to(root).as_posix(),
        "spec": spec.relative_to(root).as_posix(),
        "original": source_digest,
        "shell_hash": shell_digest,
        "candidates": runs,
        "race": states,
        "checkpoints": points,
        "events": store.events(draft.key),
        "faults": faults,
        "interleave": concurrent,
    }
    save(root / "recovery.json", result)
    return result


if __name__ == "__main__":
    os.environ["EDA_PERSONA_OFFLINE_ONLY"] = "1"
    if Path(sys.prefix).resolve() != Path(__file__).resolve().parents[1] / ".venv":
        raise RuntimeError("请使用项目 .venv")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    exercise(parser.parse_args().out)
