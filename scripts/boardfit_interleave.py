"""File edits after the last SQL row is staged, in a disposable workspace only."""

from copy import deepcopy

from eda_persona_layout.boardfit.store import (
    ReviewStore,
    StalePlan,
    file_hash,
    local_path,
    project_hash,
    verify_review,
)
from eda_persona_layout.boardfit.workflow import Studio
from eda_persona_layout.core.revision_meta import sha256


def paths(folder):
    yield from (
        "baseline/original-shell.json",
        "baseline/enclosure_spec.json",
        "plan.json",
        "constraints.json",
        "comparison.json",
        "local/enclosure_spec.json",
        "local/routing-impact.json",
        "local/pcb_preview.svg",
        "full/diff.json",
    )
    for name in ("baseline", "local"):
        (board,) = (folder / name).rglob("*.epcb2")
        yield board.relative_to(folder).as_posix()


def changed(raw):
    # Same byte count and same path. Existence and size cannot establish equality.
    return raw[:-1] + (b" " if raw[-1:] != b" " else b"\n")


def writer(directory, pipe):
    root = local_path(directory)
    allowed = set(paths(root))
    with pipe:
        while name := pipe.recv():
            if name not in allowed:
                raise ValueError("测试文件不在临时副本清单中")
            file = local_path(root / name)
            file.relative_to(root)
            prior = file.read_bytes()
            try:
                file.write_bytes(changed(prior))
                pipe.send(file_hash(file))
                if pipe.recv() != "restore":
                    raise ValueError("缺少还原信号")
            finally:
                file.write_bytes(prior)
            pipe.send(file_hash(file))


def snapshot(directory, key):
    store = ReviewStore(directory)
    generation, head = store.head(key)
    return {
        "generation": generation,
        "head": head["hash"] if head else None,
        "states": [r["status"] for r in store.history()],
        "events": [v["action"] for v in store.events(key)],
        "checkpoint": file_hash(store.checkpoint) if store.checkpoint.exists() else None,
    }


def exercise(root, ctx):
    from boardfit_stress import RIB, fixture

    root.mkdir(exist_ok=False)
    source, shell = fixture(root / "original")
    app = Studio(root / "fixture")
    draft = app.open_project(source, shell)
    plan = app.plan(draft, "只移动 C3，原壳不变", zones=[RIB])
    pending = app.confirm(plan["id"])
    folder = app.root / plan["id"]
    work = root / "review"
    records = []
    conn, end = ctx.Pipe()
    process = ctx.Process(target=writer, args=(folder, end))
    process.start()
    end.close()

    def reply():
        if not conn.poll(25):
            raise TimeoutError("独立测试进程未确认文件修改")
        return conn.recv()

    class DuringCommit(ReviewStore):
        def _record(self, db, run, action):
            super()._record(db, run, action)
            conn.send(self.path_to_edit)
            self.modified = reply()

    def submit(store, action):
        if action == "saved":
            return store.publish(deepcopy(pending))
        return store.review(plan["id"], action, "local", 0 if action == "accept" else 1)

    try:
        for action in ("saved", "accept", "rollback"):
            for name in paths(folder):
                before = snapshot(work, draft.key)
                store = DuringCommit(work)
                store.path_to_edit = name
                initial = file_hash(folder / name)
                reason = ""
                try:
                    submit(store, action)
                except StalePlan as exc:
                    reason = str(exc)
                finally:
                    if hasattr(store, "modified"):
                        conn.send("restore")
                        restored = reply()
                after = snapshot(work, draft.key)
                if (
                    not reason
                    or before != after
                    or initial != restored
                    or store.modified == initial
                ):
                    raise AssertionError(f"{action} 阶段并发改动 {name} 未完整回退")
                records.append(
                    {
                        "action": action,
                        "path": name,
                        "before": before,
                        "after": after,
                        "reason": reason,
                        "original": initial,
                        "modified": store.modified,
                        "restored": restored,
                    }
                )
            submit(ReviewStore(work), action)
    finally:
        if process.is_alive():
            conn.send(None)
        conn.close()
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join(5)
    if process.exitcode:
        raise AssertionError("独立文件修改进程异常退出")
    result = {
        "id": plan["id"],
        "source": draft.source_hash,
        "shell": draft.shell_hash,
        "records": records,
        "final": snapshot(work, draft.key),
    }
    verify(root, result)
    return result


def verify(root, data):
    store = ReviewStore(root / "review")
    state = store.resume(data["id"])
    verify_review(state)
    folder = local_path(root / "fixture" / state["id"])
    folder.relative_to(root)
    (index,) = (root / "original").glob("*/*.eprj3")
    if (
        project_hash(index) != data["source"]
        or file_hash(local_path(state["inputs"]["shell"])) != data["shell"]
        or state["current_hash"] != data["source"]
        or state["status"] != "rolled_back"
        or state["stale"]
        or snapshot(root / "review", state["key"]) != data["final"]
        or data["final"]["events"] != ["saved", "accept", "rollback"]
        or data["final"]["generation"] != 2
    ):
        raise ValueError("晚到文件修改实验的源工程、原壳或最终版本不符")
    actions = {
        "saved": (0, [], []),
        "accept": (0, ["pending"], ["saved"]),
        "rollback": (1, ["accepted"], ["saved", "accept"]),
    }
    expected = [(action, name) for action in actions for name in paths(folder)]
    if [(r["action"], r["path"]) for r in data["records"]] != expected:
        raise ValueError("事务并发修改矩阵不完整")
    for row in data["records"]:
        state_before = row["before"]
        generation, states, events = actions[row["action"]]
        raw = local_path(folder / row["path"]).read_bytes()
        if not (
            state_before == row["after"]
            and state_before["generation"] == generation
            and state_before["states"] == states
            and state_before["events"] == events
            and state_before["head"]
            == (state["candidates"]["local"]["hash"] if generation else None)
            and bool(state_before["checkpoint"]) == bool(events)
            and sha256(raw) == row["original"] == row["restored"]
            and sha256(changed(raw)) == row["modified"]
            and "基准已更新" in row["reason"]
        ):
            raise ValueError("提交冲突、检查点或还原结果与副本不符")
