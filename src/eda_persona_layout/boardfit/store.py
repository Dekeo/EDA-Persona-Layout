"""Immutable project copies. Only the active pointer and review state are mutable."""

import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager, suppress
from datetime import datetime
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

from ..core.revision_meta import digest, sha256
from ..eda.eprj3 import Eprj3IO, install_new_directory

HISTORY_PAGE = 32
EVENTS_PAGE = 64


class StalePlan(ValueError):
    def __init__(self, why=""):
        self.reason = why
        super().__init__("基准已更新，请刷新后重新生成计划。" + why)


class ReviewStorageError(ValueError):
    """A missing or inconsistent journal must not look like an empty workspace."""

    def __init__(self, reason):
        super().__init__(reason + "。请保留完整工作台目录，核对版本库和检查点后重新载入。")


class CheckpointDelayed(ReviewStorageError):
    """SQL has committed. A caller must read the result, never repeat the write."""

    def __init__(self):
        super().__init__("操作已提交，独立检查点未能同步写入，请重读结果并检查磁盘空间与文件占用")


def _review_data(raw):
    """Handle a valid JSON scalar or partial object as storage damage."""
    value = json.loads(raw)
    if (
        not isinstance(value, dict)
        or not all(
            isinstance(value.get(field), str) and value[field]
            for field in ("id", "key", "current_hash", "current_project")
        )
        or value.get("status") not in ("pending", "accepted", "rejected", "rolled_back")
        or type(value.get("generation")) is not int
        or value["generation"] < 0
        or not all(
            isinstance(value.get(field), dict)
            for field in ("inputs", "plan", "baseline", "candidates")
        )
        or not isinstance(value["plan"].get("instruction"), str)
        or value["plan"].get("mode") not in ("reuse", "new")
    ):
        raise ReviewStorageError("版本库中的评审结构不完整")
    return value


def _linked(path):
    return _link_info(path.lstat())


def _link_info(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def local_path(path, *, must_exist=True):
    value = Path(path).expanduser()
    if str(value).startswith(("//", "\\\\")):
        raise ValueError("请使用本机磁盘路径")
    if os.name == "nt":
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(value.absolute().anchor) not in (2, 3, 6):
            raise ValueError("请选择可用的本地磁盘，不能使用映射网络盘")
    value = Path(os.path.abspath(value))
    resolved = _resolve_local(value, must_exist)
    if not must_exist and os.path.normcase(str(resolved)) == os.path.normcase(
        "\\\\?\\" + str(value)
    ):
        # A sibling publisher can create the shared parent inside Windows
        # realpath(). The missing-path error then changes from 3 to 2, leaving
        # the extended prefix on an otherwise identical nonexistent path.
        # Recheck every ancestor; do not merely strip a device prefix.
        resolved = _resolve_local(value, must_exist)
        if resolved != value:
            raise ValueError("输出位置未稳定，请核实本机目标目录。")
    if str(resolved).startswith(("//", "\\\\")):
        raise ValueError("本地路径解析异常，请核实目标目录。")
    return resolved


def _resolve_local(value, must_exist):
    for ancestor in [*reversed(value.parents), value]:
        try:
            if _linked(ancestor):
                raise ValueError("请使用本机独立副本，不支持符号链接、目录联接或云占位文件")
        except FileNotFoundError:
            break
    if must_exist and not value.exists():
        raise ValueError("未找到本地文件或目录")
    return value.resolve()


def output_path(path):
    """Never turn an existing editor project (or one of its subfolders) into a workspace."""
    root = local_path(path, must_exist=False)
    if root.exists() and not root.is_dir():
        raise ValueError("输出路径需要本机目录")
    for parent in (root, *root.parents):
        # Renaming a project directory does not necessarily rename its index.
        # Only look for an alternate index beside a native PCB and SCH tree.
        if parent.name and (
            (parent / (parent.name + ".eprj3")).is_file()
            or (
                (parent / "sch").is_dir()
                and (parent / "pcb").is_dir()
                and any(parent.glob("*.eprj3"))
            )
        ):
            raise ValueError("输出目录不能位于现有 EDA 工程内，请使用本机独立目录")
    return root


def file_hash(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def project_files(path):
    """Hash file names as well as bytes, including opaque project attachments."""
    root = Eprj3IO.project_root(local_path(path))
    pending = [root]
    files = {}
    while pending:
        for p in sorted(pending.pop().iterdir()):
            if _linked(p):
                raise ValueError("工程包含链接或目录联接，请先制作独立本地副本")
            if p.is_dir():
                pending.append(p)
            elif p.is_file():
                files[p.relative_to(root).as_posix()] = file_hash(p)
    if f"{root.name}.eprj3" not in files:
        raise ValueError("未找到与工程目录同名的 .eprj3 文件")
    return files


def project_hash(path):
    return digest(project_files(path))


def require_write_instruction(plan):
    """The general revision workflow has no B5 receipt. Read its actual text."""
    from .port_brief import write_permission

    info = plan.get("replacement")
    if isinstance(info, dict) and info.get("anchored"):
        return  # Enforced separately against the captured scope and disk receipt.
    text = plan.get("instruction")
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise StalePlan("缺少可核对的完整原话，请重新输入并预览。")
    permission = write_permission(
        text,
        confirm_copy="replacement" in plan,
        operation="replace" if "replacement" in plan else plan.get("mode"),
    )
    if not permission["allowed"]:
        raise StalePlan("原话限制为仅分析。" + permission["reason"])
    if plan.get("preview_only"):
        raise StalePlan("仅分析计划不能写入，请更新需求并重新预览。")
    if "replacement" in plan:
        from .replacement import require_b3_permission

        require_b3_permission(plan)
    if "write_permission" in plan:
        saved = plan["write_permission"]
        # Older plans predate the display-only annotations. Compare every
        # recorded field, including the full operational events, unchanged.
        if isinstance(saved, dict) and "context" not in saved:
            permission = {k: v for k, v in permission.items() if k != "context"}
        if digest(saved) != digest(permission):
            raise StalePlan("原话与保存的许可依据不一致，请按最新要求重新预览。")


def require_recorded_evidence(run):
    """The file index may agree with disk yet differ from the confirmed review."""
    if "prior_evidence_digest" in run:
        raise StalePlan("评审材料与保存时的操作记录不一致，仅供查阅。请重新比选并确认。")


def _require_current_request(run):
    require_write_instruction(run["plan"])
    require_recorded_evidence(run)


def verify_readback(design, manifest):
    """A concurrent edit can be undone before the next directory hash is taken."""
    expected = {Path(key): value for key, value in manifest.items()}
    consumed = design._eprj3_source.read_hashes
    if not consumed or any(expected.get(key) != value for key, value in consumed.items()):
        raise StalePlan("读取到的工程内容与冻结记录不符。")


def verify_saved_sources(design):
    """Check only files consumed by the native parser. A note isn't a new drawing."""
    source = design._eprj3_source
    if source is None or not source.root or not source.read_hashes:
        raise ValueError("未取得保存文件的路径和摘要，请从工程副本重读。")
    for relative, expected in source.read_hashes.items():
        detail = f"读入后的工程文件 {relative.as_posix()} 已变化或不可访问，请重新读取后核对。"
        try:
            file = local_path(source.root / relative)
            current = file_hash(file) if file.is_file() else None
        except (OSError, ValueError) as exc:
            raise ValueError(detail) from exc
        if current != expected:
            raise ValueError(detail)


def verify_project(path, expected):
    try:
        manifest = project_files(path)
    except (OSError, ValueError) as exc:
        raise StalePlan("工程文件发生变化。") from exc
    if digest(manifest) != expected:
        raise StalePlan("工程内容与记录不符。")
    return manifest


def guard(inputs, *targets):
    # On the first revision of an import, source and base are the same
    # directory. Check each distinct path/digest pair once per guard.
    seen = set()
    for target in targets:
        if target:
            entry = target["project"], target["hash"]
            if entry not in seen:
                verify_project(*entry)
                seen.add(entry)
    for key in ("source", "base"):
        if inputs.get(key):
            entry = inputs[key], inputs[key + "_hash"]
            if entry not in seen:
                verify_project(*entry)
                seen.add(entry)
    if inputs.get("shell"):
        try:
            actual = file_hash(local_path(inputs["shell"]))
        except (ValueError, OSError) as exc:
            raise StalePlan("原壳文件已移除。") from exc
        if actual != inputs["shell_hash"]:
            raise StalePlan("原壳规格已改变。")
    for item in inputs.get("replacement_inputs", ()):
        try:
            actual = file_hash(local_path(item["path"]))
        except (ValueError, OSError) as exc:
            raise StalePlan("换型图纸或尺寸记录已移除。") from exc
        if actual != item["sha256"]:
            raise StalePlan("换型图纸或核定尺寸发生变化，请重新核对。")


def evidence_bytes(path, expected):
    try:
        data = local_path(path).read_bytes()
    except (OSError, ValueError) as exc:
        raise StalePlan("评审文件已移除。") from exc
    if sha256(data) != expected:
        raise StalePlan(f"评审文件已更改或未记录 {Path(path).name}。")
    return data


def _local_filename(name):
    if not isinstance(name, str) or not name or name.endswith((".", " ")):
        return False
    if any(c in name for c in ("/", "\\", ":", "\x00")):
        return False
    if hasattr(os.path, "isreserved"):
        return not os.path.isreserved(name)
    return not Path(name).is_reserved()


def _verify_sidecars(spec, files):
    """Check the flat set of files next to a resolved local enclosure spec."""
    # Like project_files(), traverse the parents once for the whole group.
    # Only direct children are admissible. Recheck each leaf and compare
    # the directory identity at both ends, including in a warm drawing.
    folder = spec.parent
    before = folder.lstat()
    if _link_info(before):
        raise StalePlan("评审目录被替换为链接。")
    for name, expected in files.items():
        if not _local_filename(name):
            raise StalePlan("评审文件名必须是同一目录下的本机文件。")
        path = folder / name
        if not os.path.samestat(before, folder.lstat()):
            raise StalePlan("评审目录在读取过程中发生变化。")
        try:
            info = path.lstat()
            changed = (
                _link_info(info) or not stat.S_ISREG(info.st_mode) or file_hash(path) != expected
            )
        except OSError as exc:
            raise StalePlan(f"评审文件缺失或不可读 {name}。") from exc
        if changed:
            raise StalePlan(f"评审文件已更改 {name}。")
    if local_path(folder) != folder or not os.path.samestat(before, folder.lstat()):
        raise StalePlan("评审目录在读取过程中发生变化。")


def verify_artifact(artifact):
    manifest = verify_project(artifact["project"], artifact["hash"])
    try:
        spec = local_path(artifact["spec"])
        if file_hash(spec) != artifact["spec_hash"]:
            raise StalePlan("冻结的开孔或原壳规格发生变化。")
        _verify_sidecars(spec, artifact.get("evidence", {}))
    except StalePlan:
        raise
    except (OSError, ValueError) as exc:
        raise StalePlan("原壳或评审文件已移除。") from exc
    return manifest


def _record_files(run, folder):
    """Require the original index, including material that lives outside comparison.json."""
    files = run.get("evidence")
    required = {"plan.json", "constraints.json", "comparison.json"}
    info = run["plan"].get("replacement")
    if info is not None:
        required.update(("old-connector.json", "new-connector.json"))
        required.update(info.get("attachments", {}))
    if not isinstance(files, dict) or not required <= files.keys():
        missing = required - files.keys() if isinstance(files, dict) else required
        raise StalePlan("缺少评审摘要 " + "、".join(sorted(missing)) + "。请重新比选。")
    documents = {}
    for name, expected in files.items():
        if not _local_filename(name):
            raise StalePlan("评审文件名必须是同一目录下的本机文件。")
        if name in ("plan.json", "constraints.json", "comparison.json"):
            try:
                documents[name] = json.loads(evidence_bytes(folder / name, expected))
            except StalePlan as exc:
                raise StalePlan(f"计划或约束文件已变更 {name}。{exc.reason}") from exc
        elif file_hash(local_path(folder / name)) != expected:
            raise StalePlan(f"计划或约束文件已变更 {name}。")
    if info is not None:
        for name, recorded in info.get("attachments", {}).items():
            if files[name] != recorded:
                raise StalePlan(f"换型附件与冻结记录不一致 {name}。")
        for side in ("old", "new"):
            name = f"{side}-connector.json"
            record = json.loads(evidence_bytes(folder / name, files[name]))
            # Early releases kept the measurement rows beside the raw record.
            if digest(record.get("record", record)) != digest(info[side]["record"]):
                raise StalePlan(f"换型资料与计划不一致 {name}。")
    return documents


def _verify_record_content(run, documents):
    original = documents["comparison.json"]
    fields = original.keys() - {"current_hash", "current_project", "generation", "status"}
    required = {"id", "key", "plan", "baseline", "candidates", "inputs", "recommended"}
    if not required <= fields <= run.keys() or digest({k: run[k] for k in fields}) != digest(
        {k: original[k] for k in fields}
    ):
        raise StalePlan("版本库中的评审内容与冻结的候选汇总不一致。")
    plan = run["plan"]
    if plan["id"] != run["id"] or digest(plan) != digest(documents["plan.json"]):
        raise StalePlan("评审编号或原始计划与版本库不一致。")
    constraints = documents["constraints.json"]
    keys = (
        "zones",
        "protected_nets",
        "preferred_nets",
        "gauge_locks",
        "component_measurements",
        "mounting_keepouts_mm",
        "dimensions",
    )
    boundary = plan["frozen_zone_count"]
    zones = plan["zones"]
    if (
        not isinstance(constraints["poses"], dict)
        or not 0 <= boundary <= len(zones)
        or digest(constraints["inherited"]) != digest(zones[:boundary])
        or digest(constraints["requested"]) != digest(zones[boundary:])
        or any(digest(constraints[k]) != digest(plan[k]) for k in keys if k in plan)
    ):
        raise StalePlan("冻结约束与计划不一致。")


def verify_record(run):
    """Compare the frozen plan and constraints with their transactional digests."""
    manifest = verify_artifact(run["baseline"])
    folder = Path(run["baseline"]["project"]).parent.parent
    try:
        _verify_record_content(run, _record_files(run, folder))
    except StalePlan:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise StalePlan("计划或约束证据缺失或不可读。请重新比选。") from exc
    return manifest


def verify_review(run):
    """Every alternative is part of the comparison the operator saw."""
    baseline = verify_record(run)
    candidates = {}
    for kind, candidate in run["candidates"].items():
        try:
            candidates[kind] = verify_artifact(candidate)
        except StalePlan as exc:
            raise StalePlan(f"请检查候选目录 {kind}。{exc.reason}") from exc
    return baseline, candidates


class ReviewStore:
    def __init__(self, root, *, publication_check=None):
        self.path = local_path(root / "versions.sqlite3", must_exist=False)
        self.checkpoint = self.path.with_suffix(".checkpoint.json")
        self._publication_check = publication_check

    @staticmethod
    def _journal_digest(db, seq):
        # A global last row cannot witness earlier events from other boards.
        # Hash the prefix only: the database may already contain a newer commit.
        return digest(
            db.execute(
                "SELECT seq,workspace,entry FROM review_events WHERE seq<=? ORDER BY seq",
                (seq,),
            ).fetchall()
        )

    @staticmethod
    def _indexes(db):
        return {
            "heads": digest(
                db.execute(
                    "SELECT workspace,generation,current FROM heads ORDER BY workspace"
                ).fetchall()
            ),
            "reviews": digest(db.execute("SELECT id FROM reviews ORDER BY id").fetchall()),
            "templates": digest(
                db.execute(
                    "SELECT workspace,first_review FROM templates ORDER BY workspace"
                ).fetchall()
            ),
        }

    def _prior_indexes(self, db, seq, newest):
        """Undo only the uncheckpointed events in memory, then check the sealed prefix.

        SQL can commit just before a process exits. Accept that suffix only
        when it accounts for every index change, including other workspaces.
        No SQL or file is repaired here.
        """
        heads = {
            k: (g, current)
            for k, g, current in db.execute("SELECT workspace,generation,current FROM heads")
        }
        reviews = {key for (key,) in db.execute("SELECT id FROM reviews")}
        templates = dict(db.execute("SELECT workspace,first_review FROM templates"))
        events = db.execute(
            "SELECT seq,workspace,entry FROM review_events WHERE seq>? ORDER BY seq DESC", (seq,)
        )
        expected = newest
        for number, workspace, text in events:
            event = json.loads(text)
            if number != expected:
                raise ReviewStorageError("检查点之后的操作序号不连续")
            expected -= 1
            head = heads.get(workspace)
            generation = head[0] if head else 0
            action = event["action"]
            rid = event["review"]
            if (
                rid not in reviews
                or type(event["generation"]) is not int
                or generation != event["generation"]
                or digest(head) != event["head_digest"]
            ):
                raise ReviewStorageError("检查点之后的版本指针或操作记录不符")
            row = self._read(db, rid)
            if (
                row["key"] != workspace
                or row["baseline"]["hash"] != event["baseline"]
                or digest(row.get("previous")) != event["previous_digest"]
            ):
                raise ReviewStorageError("检查点之后的评审基准不符")
            if action == "saved":
                reviews.remove(rid)
            elif action in ("accept", "rollback"):
                choice = event["choice"]
                selected = row["candidates"][choice]
                accepted = {
                    "project": selected["project"],
                    "hash": selected["hash"],
                    "id": rid,
                    "choice": choice,
                }
                old = row["previous"]
                target, prior = (accepted, old) if action == "accept" else (old, accepted)
                if generation < 1 or json.loads(head[1]) != target or row.get("choice") != choice:
                    raise ReviewStorageError("检查点之后的接受或回滚目标不符")
                if generation == 1:
                    if action != "accept" or prior is not None:
                        raise ReviewStorageError("首次接受的版本没有有效基准")
                    del heads[workspace]
                    if not row["inputs"].get("source") and templates.pop(workspace, None) != rid:
                        raise ReviewStorageError("检查点之后的模板基准不符")
                else:
                    heads[workspace] = (generation - 1, json.dumps(prior))
            elif action != "reject":
                raise ReviewStorageError("检查点之后存在未知操作")
        if expected != seq:
            raise ReviewStorageError("检查点之后的操作序号不连续")
        return {
            "heads": digest(sorted((k, *row) for k, row in heads.items())),
            "templates": digest(sorted(templates.items())),
            "reviews": digest(sorted((rid,) for rid in reviews)),
        }

    def _check_checkpoint(self, db):
        path = local_path(self.checkpoint, must_exist=False)
        if not path.exists():
            return
        try:
            mark = json.loads(path.read_bytes())
            if not isinstance(mark, dict) or type(mark.get("seq")) is not int or mark["seq"] <= 0:
                raise ReviewStorageError("版本库检查点损坏")
            event = db.execute(
                "SELECT workspace,entry FROM review_events WHERE seq=?", (mark["seq"],)
            ).fetchone()
            if not event or digest(event) != mark["digest"]:
                raise ReviewStorageError("版本库早于本地检查点，或操作记录已改变")
            newest = db.execute("SELECT MAX(seq) FROM review_events").fetchone()[0]
            if set(mark) != {"seq", "digest"}:
                # Upgrade old two-field markers on the next normal commit.
                if mark.get("schema") != 2 or mark["journal"] != self._journal_digest(
                    db, mark["seq"]
                ):
                    raise ReviewStorageError("版本库检查点之前的操作记录缺失或已改变")
                indexes = (
                    self._indexes(db)
                    if newest == mark["seq"]
                    else self._prior_indexes(db, mark["seq"], newest)
                )
                for name, label in (
                    ("heads", "当前版本指针"),
                    ("templates", "模板基准索引"),
                    ("reviews", "评审索引"),
                ):
                    if indexes[name] != mark["indexes"][name]:
                        raise ReviewStorageError(label + "与本地检查点不符")
            return newest == mark["seq"]
        except (KeyError, TypeError, UnicodeError, json.JSONDecodeError) as exc:
            raise ReviewStorageError("版本库检查点损坏") from exc

    def _checkpoint(self, db):
        # A crash between commit and checkpoint leaves a valid newer database.
        # Never advance the witness until SQL has committed. Serialize this
        # small write with other services, always using the newest event.
        db.execute("BEGIN IMMEDIATE")
        self._check_checkpoint(db)
        row = db.execute(
            "SELECT seq,workspace,entry FROM review_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        if not row:
            raise ReviewStorageError("缺少本次事务的评审记录")
        mark = {
            "seq": row[0],
            "digest": digest(row[1:]),
            "schema": 2,
            "journal": self._journal_digest(db, row[0]),
            "indexes": self._indexes(db),
        }
        pending = None
        try:
            with NamedTemporaryFile(
                dir=self.path.parent, prefix=".versions-", suffix=".tmp", delete=False
            ) as temp:
                pending = Path(temp.name)
                temp.write(json.dumps(mark).encode())
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(pending, self.checkpoint)
            pending = None
        finally:
            if pending:
                with suppress(OSError):
                    pending.unlink(missing_ok=True)

    @contextmanager
    def _connection(self, *, write=False):
        path = local_path(self.path, must_exist=False)
        marker = local_path(self.checkpoint, must_exist=False)
        if not path.exists() and marker.exists():
            raise ReviewStorageError("版本库缺失，已阻止重新初始化")
        if not path.exists() and not write:
            yield None
            return
        # Reading an existing review must also work from read-only media.
        # Only the explicit transactional write path can create a database.
        mode = ("rwc" if not marker.exists() else "rw") if write else "ro"
        try:
            with (
                closing(
                    sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=15)
                ) as db,
                db,
            ):
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                self._check_checkpoint(db)
                yield db
                if write:
                    db.commit()
                    try:
                        self._checkpoint(db)
                    except Exception as exc:
                        # Any checkpoint failure occurs strictly after commit.
                        # The caller must never move the saved project or retry.
                        raise CheckpointDelayed() from exc
        except sqlite3.DatabaseError as exc:
            raise ReviewStorageError("版本库正忙、不可读或已损坏") from exc
        except json.JSONDecodeError as exc:
            raise ReviewStorageError("版本库中的评审数据无法解析") from exc

    @contextmanager
    def _write(self):
        output_path(self.path.parent)
        local_path(self.path, must_exist=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection(write=True) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS heads (workspace TEXT PRIMARY KEY, generation INTEGER NOT NULL, current TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, data TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS templates (workspace TEXT PRIMARY KEY, first_review TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS review_events ("
                "seq INTEGER PRIMARY KEY, workspace TEXT NOT NULL, entry TEXT NOT NULL)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS events_by_workspace ON review_events(workspace,seq)"
            )
            yield db

    @staticmethod
    def _record(db, run, action):
        # The head, the decision and its evidence are a single durable unit.
        # Events deliberately contain no absolute paths, text prompts or model data.
        row = db.execute(
            "SELECT generation,current FROM heads WHERE workspace=?", (run["key"],)
        ).fetchone()
        entry = {
            "at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "review": run["id"],
            "action": action,
            "choice": run.get("choice"),
            "generation": run["generation"],
            "baseline": run["baseline"]["hash"],
            "current": run["current_hash"],
            "head_digest": digest(row),
            "previous_digest": digest(run.get("previous")),
            # The checkpoint already binds the event journal. A rollback or
            # rejection must never re-approve a reindexed set of files.
            "evidence_digest": run.get("prior_evidence_digest", digest(run.get("evidence"))),
        }
        db.execute(
            "INSERT INTO review_events(workspace,entry) VALUES (?,?)",
            (run["key"], json.dumps(entry)),
        )

    def events(self, key, limit=EVENTS_PAGE):
        with self._connection() as db:
            return self._events(db, key, limit)

    @staticmethod
    def _events(db, key, limit, before=None):
        if (
            not db
            or not db.execute("SELECT 1 FROM sqlite_master WHERE name='review_events'").fetchone()
        ):
            return []
        if before is None:
            rows = db.execute(
                "SELECT seq,entry FROM review_events WHERE workspace=? ORDER BY seq DESC LIMIT ?",
                (key, limit),
            )
        else:
            if not db.execute(
                "SELECT 1 FROM review_events WHERE workspace=? AND seq=?", (key, before)
            ).fetchone():
                raise ValueError("操作记录与当前评审不属于同一工作区")
            rows = db.execute(
                "SELECT seq,entry FROM review_events WHERE workspace=? AND seq<? "
                "ORDER BY seq DESC LIMIT ?",
                (key, before, limit),
            )
        return [{"seq": seq, **json.loads(data)} for seq, data in rows][::-1]

    def _timeline(self, db, key, before=None):
        events = self._events(db, key, EVENTS_PAGE + 1, before)
        return {
            "events": events[-EVENTS_PAGE:],
            "earlier_seq": events[-EVENTS_PAGE]["seq"] if len(events) > EVENTS_PAGE else None,
        }

    def earlier_events(self, rid, before):
        if type(before) is not int or not 0 < before < 2**63:
            raise ValueError("请从当前时间线选择更早的操作")
        with self._connection() as db:
            if not db:
                raise ValueError("没有已保存的评审")
            return self._timeline(db, self._read(db, rid)["key"], before)

    def head(self, key):
        with self._connection() as db:
            if not db:
                return 0, None
            return self._head(db, key)

    def get(self, rid):
        with self._connection() as db:
            if not db:
                raise ValueError("没有已保存的评审")
            return self._read(db, rid)

    def detail_state(self, rid):
        """Read a fresh review status and its timeline in one SQLite snapshot."""
        with self._connection() as db:
            if not db:
                raise ValueError("没有已保存的评审")
            run = self._read(db, rid)
            key = run["key"]
            generation, _ = self._head(db, key)
            return {
                "review": {
                    "status": run["status"],
                    "choice": run.get("choice"),
                    "generation": run["generation"],
                    "stale": generation != run["generation"],
                },
                **self._timeline(db, key),
            }

    def initial(self, key):
        """The first accepted template has the original PCB even after a full rollback."""
        with self._connection() as db:
            return self._initial(db, key)

    def _initial(self, db, key):
        if (
            not db
            or not db.execute("SELECT 1 FROM sqlite_master WHERE name='templates'").fetchone()
        ):
            return None
        row = db.execute("SELECT first_review FROM templates WHERE workspace=?", (key,)).fetchone()
        return self._read(db, row[0]) if row else None

    def history(self, limit=HISTORY_PAGE):
        return self.history_page(limit=limit)["reviews"]

    def history_page(self, *, before=None, limit=None):
        """An intervening insert in another tab never shifts the next page."""
        if limit is None:
            limit = HISTORY_PAGE
        fetch = limit + 1 if limit >= 0 else -1
        if before is not None and (not isinstance(before, str) or not before):
            raise ValueError("无效的评审记录位置")
        with self._connection() as db:
            if (
                not db
                or not db.execute("SELECT 1 FROM sqlite_master WHERE name='reviews'").fetchone()
            ):
                return {"reviews": [], "earlier": None}
            if before is None:
                rows = db.execute(
                    "SELECT id,data FROM reviews ORDER BY rowid DESC LIMIT ?", (fetch,)
                )
            else:
                anchor = db.execute("SELECT rowid FROM reviews WHERE id=?", (before,)).fetchone()
                if not anchor:
                    raise ValueError("找不到上次查看的评审，请重新打开记录")
                rows = db.execute(
                    "SELECT id,data FROM reviews WHERE rowid<? ORDER BY rowid DESC LIMIT ?",
                    (anchor[0], fetch),
                )
            heads = {}
            summaries = []
            earlier = None
            for rid, data in rows:
                if len(summaries) == limit:
                    if summaries:
                        earlier = summaries[-1]["id"]
                    break
                run = _review_data(data)
                if run["id"] != rid:
                    raise ReviewStorageError("评审标识与版本库索引不符")
                if run["key"] not in heads:
                    heads[run["key"]] = self._head(db, run["key"])[0]
                summaries.append(
                    {
                        "id": run["id"],
                        "status": run["status"],
                        "stale": heads.get(run["key"], 0) != run["generation"],
                        "instruction": run["plan"]["instruction"][:80],
                        "created": run.get("created", ""),
                        "mode": run["plan"]["mode"],
                        "choice": run.get("choice"),
                        "generation": run["generation"],
                    }
                )
            return {"reviews": summaries, "earlier": earlier}

    def resume(self, rid, *, include_events=False):
        # Reconstruct one consistent view if another tab commits while we
        # read. Release the SQL snapshot before hashing project files.
        with self._connection() as db:
            if not db:
                raise ValueError("没有已保存的评审")
            run = self._read(db, rid)
            generation, current = self._head(db, run["key"])
            run["stale"] = generation != run["generation"]
            active = current or run["baseline"]
            if not current and run["inputs"]["source"]:
                active = {"project": run["inputs"]["source"], "hash": run["inputs"]["source_hash"]}
            elif not current and (original := self._initial(db, run["key"])):
                active = original["baseline"]
            if include_events:
                run.update(self._timeline(db, run["key"]))
            if not self._check_checkpoint(db):
                run["checkpoint_warning"] = (
                    "版本库已提交，独立检查点尚未同步。请保留完整目录，检查磁盘空间及文件占用。"
                )
        run.update(current_project=active["project"], current_hash=active["hash"])
        try:
            guard(run["inputs"])
            verify_project(active["project"], active["hash"])
        except StalePlan as exc:
            run.update(stale=True, warning=str(exc))
        # A moved source can leave a valid historical comparison. Corrupt
        # frozen evidence invalidates the figures even in a read-only view.
        try:
            verify_review(run)
        except StalePlan as exc:
            run.update(stale=True, warning=str(exc), evidence_error=str(exc))
        else:
            # An intact historical review need not be writable under today's
            # rules. Keep the drawings and differences visible for inspection.
            try:
                _require_current_request(run)
                if "replacement" in run["plan"]:
                    from .b5_authorization import require_receipt

                    require_receipt(run)
            except StalePlan as exc:
                run.update(stale=True, historical_only=True, warning=str(exc))
        return run

    def _read(self, db, rid):
        # A first publication can be interrupted before the schema transaction
        # commits. SQLite then recovers a valid database with no tables.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='reviews'").fetchone():
            raise ValueError("评审生成中断，请从原工程重新预览")
        row = db.execute("SELECT data FROM reviews WHERE id=?", (rid,)).fetchone()
        if not row:
            raise ValueError("结果不存在或生成中断，请返回草稿")
        run = _review_data(row[0])
        if run["id"] != rid:
            raise ReviewStorageError("评审编号与版本库索引不符")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_events'").fetchone():
            events = db.execute(
                "SELECT entry FROM review_events WHERE workspace=? ORDER BY seq DESC", (run["key"],)
            )
            for (item,) in events:
                event = json.loads(item)
                if event["review"] != rid:
                    continue
                expected = {
                    "saved": "pending",
                    "accept": "accepted",
                    "reject": "rejected",
                    "rollback": "rolled_back",
                }
                if (
                    expected.get(event["action"]) != run["status"]
                    or event["choice"] != run.get("choice")
                    or event["current"] != run["current_hash"]
                    or (run["status"] != "accepted" and event["generation"] != run["generation"])
                    or (
                        "previous_digest" in event
                        and event["previous_digest"] != digest(run.get("previous"))
                    )
                ):
                    raise ReviewStorageError("评审状态或回滚目标与操作记录不符")
                # Old entries had no separate file-index witness. Their
                # original evidence and permission are still checked below.
                if "evidence_digest" in event and event["evidence_digest"] != digest(
                    run.get("evidence")
                ):
                    run["prior_evidence_digest"] = event["evidence_digest"]
                break
        return run

    def _head(self, db, key):
        tables = {
            name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        row = None
        if "heads" in tables:
            row = db.execute(
                "SELECT generation,current FROM heads WHERE workspace=?", (key,)
            ).fetchone()
        generation, current = (row[0], json.loads(row[1])) if row else (0, None)
        if "review_events" in tables:
            last = db.execute(
                "SELECT entry FROM review_events WHERE workspace=? ORDER BY seq DESC LIMIT 1",
                (key,),
            ).fetchone()
            if last:
                event = json.loads(last[0])
                if generation != event["generation"] or (
                    "head_digest" in event and event["head_digest"] != digest(row)
                ):
                    raise ReviewStorageError("当前版本指针与评审记录不符")
        if current is not None:
            active = self._read(db, current["id"])
            if (
                active["key"] != key
                or active["status"] != "accepted"
                or active["generation"] != generation
                or active.get("choice") != current["choice"]
                or active["current_hash"] != current["hash"]
                or active["current_project"] != current["project"]
            ):
                raise ReviewStorageError("当前版本与已接受工程不符")
        return generation, current

    def _expect(self, db, key, generation):
        current_generation, current = self._head(db, key)
        if current_generation != generation:
            raise StalePlan()
        return current

    def publish(self, run):
        # The transaction becomes visible only after every file has been reread.
        require_write_instruction(run["plan"])
        with self._write() as db:
            guard(run["inputs"])
            run["previous"] = self._expect(db, run["key"], run["generation"])
            db.execute("INSERT INTO reviews VALUES (?,?)", (run["id"], json.dumps(run)))
            self._record(db, run, "saved")
            # Check after staging the event while SQL can still roll back.
            # A report or frozen aperture list can change independently of
            # its paired project, even in the final stages of publication.
            verify_review(run)
            require_write_instruction(run["plan"])
            guard(run["inputs"])
            if self._publication_check:
                self._publication_check(run)
        return run

    def _accepted(self, db, rid, generation, choice):
        if not db:
            raise StalePlan("没有已保存的评审。")
        run = self._read(db, rid)
        current = self._expect(db, run["key"], generation)
        if (
            not current
            or current["id"] != rid
            or current["choice"] != choice
            or run["status"] != "accepted"
            or run["generation"] != generation
        ):
            raise StalePlan("仅能为当前已接受的方案生成编辑副本。")
        _require_current_request(run)
        verified = verify_review(run)
        if "replacement" in run["plan"]:
            from .b5_authorization import require_saved_exchange

            require_saved_exchange(run, choice, verified)
        guard(run["inputs"])
        return run, verified[1][choice]

    def editable_copy(self, rid, generation, choice):
        """Create a writable handoff without ever opening a review file for writing."""
        if type(generation) is not int or generation < 0 or not isinstance(choice, str):
            raise ValueError("请先选择当前已接受的方案")
        with self._connection() as db:
            run, files = self._accepted(db, rid, generation, choice)
        selected = run["candidates"][choice]
        source = local_path(selected["project"])
        parent = output_path(self.path.parent / "editable")
        parent.mkdir(exist_ok=True)
        now = datetime.now().astimezone()
        destination = parent / (now.strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:12])
        index = Path(source.name) / (source.name + ".eprj3")
        with TemporaryDirectory(dir=parent, prefix=".stage-") as temp:
            stage = Path(temp) / "handoff"
            project = stage / source.name
            # Copy only the verified manifest. New files are deliberately writable
            # even when the incoming sheet was read-only on Windows.
            for relative in files:
                src = local_path(source / relative)
                src.relative_to(source)
                dst = project / relative
                dst.parent.mkdir(parents=True, exist_ok=True)
                copyfile(src, dst)
            extras = {
                "enclosure_spec.json": (selected["spec"], selected["spec_hash"]),
                "constraints.json": (
                    source.parent.parent / "constraints.json",
                    run["evidence"]["constraints.json"],
                ),
            }
            if original := run["baseline"]["evidence"].get("original-shell.json"):
                extras["original-shell.json"] = (
                    Path(run["baseline"]["project"]).parent / "original-shell.json",
                    original,
                )
            if "replacement" in run["plan"]:
                info = run["plan"]["replacement"]
                for name in ("old-connector.json", "new-connector.json", *info["attachments"]):
                    if not _local_filename(name):
                        raise StalePlan("换型附件名称无效。")
                    extras[name] = (source.parent.parent / name, run["evidence"][name])
                extras["exchange.json"] = (
                    source.parent / "exchange.json",
                    selected["evidence"]["exchange.json"],
                )
            for name, (path, expected) in extras.items():
                (stage / name).write_bytes(evidence_bytes(path, expected))
            receipt = {
                "created": now.isoformat(timespec="seconds"),
                "review": rid,
                "generation": generation,
                "choice": choice,
                "index": index.as_posix(),
                "hash": selected["hash"],
                "baseline_hash": run["baseline"]["hash"],
                "source_hash": run["inputs"]["source_hash"],
                "shell_hash": run["inputs"]["shell_hash"],
                "attachments": {key: item[1] for key, item in extras.items()},
            }
            (stage / "handoff.json").write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf8"
            )
            verify_project(project, selected["hash"])
            # The copy can be slow. Detect rollback, replacement or a changed
            # source before publishing, without locking the workspace during I/O.
            with self._connection() as db:
                active, _ = self._accepted(db, rid, generation, choice)
                if active != run or output_path(parent) != parent:
                    raise StalePlan()
                install_new_directory(stage, destination)
        return {"project": str(destination / index), "hash": selected["hash"], "files": len(files)}

    def review(self, rid, action, choice=None, generation=None):
        with self._write() as db:
            run = self._read(db, rid)
            if generation is not None and run["generation"] != generation:
                raise StalePlan()
            required = "accepted" if action == "rollback" else "pending"
            if action not in ("accept", "reject", "rollback"):
                raise ValueError("当前版本状态不能执行此操作")
            if run["status"] != required:
                if generation is not None:
                    raise StalePlan("此候选已被其他窗口处理。")
                raise ValueError("当前版本状态不能执行此操作")
            current = self._expect(db, run["key"], run["generation"])
            # Establish the original file-to-row binding before using a path
            # from the selected row. Recheck after staging the decision too.
            verify_record(run)
            restore = None
            if action == "reject":
                run.update(status="rejected")
            else:
                guard(run["inputs"])
                if action == "accept":
                    if choice not in run["candidates"]:
                        raise ValueError("请选择已经回读的可行方案")
                    _require_current_request(run)
                    if "replacement" in run["plan"]:
                        from .b5_authorization import require_saved_exchange

                        require_saved_exchange(run, choice, verify_review(run))
                    selected = run["candidates"][choice]
                    if not current and not run["inputs"]["source"]:
                        db.execute(
                            "INSERT OR IGNORE INTO templates VALUES (?,?)", (run["key"], rid)
                        )
                    target = {
                        "project": selected["project"],
                        "hash": selected["hash"],
                        "id": rid,
                        "choice": choice,
                    }
                    run.update(status="accepted", choice=choice)
                else:
                    if not current or current["id"] != rid:
                        raise StalePlan()
                    target = run["previous"]
                    if target:
                        parent = self._read(db, target["id"])
                        restore = parent
                        parent["generation"] = run["generation"] + 1
                        db.execute(
                            "UPDATE reviews SET data=? WHERE id=?",
                            (json.dumps(parent), target["id"]),
                        )
                    run.update(status="rolled_back")
                run["generation"] += 1
                db.execute(
                    "INSERT OR REPLACE INTO heads VALUES (?,?,?)",
                    (run["key"], run["generation"], json.dumps(target)),
                )
                active = target or run["baseline"]
                if not target and run["inputs"]["source"]:
                    active = {
                        "project": run["inputs"]["source"],
                        "hash": run["inputs"]["source_hash"],
                    }
                elif not target:
                    restore = self._initial(db, run["key"])
                    if restore:
                        active = restore["baseline"]
                run.update(current_project=active["project"], current_hash=active["hash"])
            db.execute("UPDATE reviews SET data=? WHERE id=?", (json.dumps(run), rid))
            self._record(db, run, action)
            if action != "reject":
                self._head(db, run["key"])
                verified = verify_review(run)
                if action == "accept":
                    _require_current_request(run)
                    if "replacement" in run["plan"]:
                        require_saved_exchange(run, choice, verified)
                if restore:
                    verify_record(restore)
                    if target:
                        verify_artifact(restore["candidates"][target["choice"]])
                guard(run["inputs"], current, active)
        return run
