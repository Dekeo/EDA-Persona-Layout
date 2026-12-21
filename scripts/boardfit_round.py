"""Tie a local rehearsal to its generators and on-disk group evidence."""

import json
from pathlib import Path

from eda_persona_layout.boardfit.store import _linked, file_hash, local_path
from eda_persona_layout.core.revision_meta import digest

GROUPS = ("examples", "stress", "controls", "recovery", "browser", "language")
MODELS = ("model", "model-ui", "model-language")


def generators():
    folder = Path(__file__).resolve().parent
    return digest(
        {
            p.name: file_hash(p)
            for p in sorted(folder.glob("boardfit_*"))
            if p.suffix in {".py", ".cjs"}
            and p.stem not in {"boardfit_report", "boardfit_evidence", "boardfit_offline_check"}
        }
    )


def group_digest(folder):
    """Detect a substituted file, changed screenshot or stale SQLite decision."""
    folder = local_path(folder)
    paths = {}
    pending = [folder]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            if _linked(path):
                raise ValueError("不接受链接、目录联接或占位文件作为验收证据")
            if path.is_dir():
                pending.append(path)
            elif path.is_file():
                paths[path.relative_to(folder).as_posix()] = file_hash(path)
    if not paths:
        raise ValueError("彩排目录没有证据")
    return {"files": len(paths), "digest": digest(paths)}


def verify_round(root, source, *, final):
    root = local_path(root)
    data = json.loads(local_path(root / "round.json").read_bytes())
    if data.get("phase") not in ({"passed"} if final else {"render", "passed"}):
        raise ValueError("此轮彩排尚未完整结束")
    if data["source"] != source or data["generators"] != generators():
        raise ValueError("源文件、测试或案例生成程序已变更，不能复用旧彩排")
    expected = [*GROUPS, *(MODELS if data["model"] else ())]
    if data["phase"] == "passed":
        expected += ["report", "offline"]
        offline = local_path(root / "logs/offline.json")
        if file_hash(offline) != data["offline_digest"]:
            raise ValueError("离线浏览器结果已变更")
        proof = json.loads(offline.read_bytes())
        if not proof["passed"] or not proof["offline"] or proof["network"] or proof["errors"]:
            raise ValueError("离线入口操作存在错误或外部请求")
        if initial := proof.get("entry_sha256"):
            home = root / "验收入口.html"
            archive = root / "验收-独立彩排.html"
            if file_hash(local_path(home)) != initial and (
                not archive.is_file() or file_hash(local_path(archive)) != initial
            ):
                raise ValueError("独立彩排的首页与离线浏览器记录不符")
    if list(data["steps"]) != expected:
        raise ValueError("彩排步骤不完整")
    for name, step in data["steps"].items():
        log = local_path(root / "logs" / (name + ".txt"))
        if step["return_code"] or step["log_digest"] != file_hash(log):
            raise ValueError(f"彩排步骤 {name} 失败或记录已变更")
        if name in GROUPS + MODELS and step["evidence"] != group_digest(root / name):
            raise ValueError(f"彩排工程或截图已变更 {name}")
    return data
