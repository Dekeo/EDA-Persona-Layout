"""Read-only consistency check of one local acceptance page and its recorded round.

No new regressions, rendering, model or editor invocations. An unrelated run added
outside the round after delivery must not invalidate these particular results.
"""

import argparse
import json
import re
from pathlib import Path

from boardfit_report import footprint
from boardfit_round import verify_round

from eda_persona_layout.boardfit.store import file_hash, local_path
from eda_persona_layout.core.revision_meta import digest, sha256

ASSETS = (
    "evidence.js",
    "copper.js",
    "dimensions.js",
    "dimensions.css",
    "report.css",
    "report.js",
    "source.json",
)
PREFIX = "window.boardfitEvidence="


def _inside(root, name):
    if (
        not isinstance(name, str)
        or not name
        or name.startswith("/")
        or "\\" in name
        or ":" in name
        or ".." in name.split("/")
    ):
        raise ValueError("非本轮相对路径")
    path = local_path(root / name, must_exist=False)
    path.relative_to(root)
    if not path.is_file():
        raise ValueError(f"缺少 {name}")
    return path


def _read(root, name):
    return json.loads(_inside(root, name).read_bytes())


def _same_files(root, items):
    for name, expected in items.items():
        if file_hash(_inside(root, name)) != expected:
            raise ValueError(f"文件摘要已变化 {name}")


def page_data(root):
    home = _inside(root, "验收入口.html")
    record = _read(root, "logs/offline.json")
    # A regression added to the standalone directory has a new entry but
    # must leave the original browser record referenced by round.json intact.
    if (
        record.get("entry_sha256") != file_hash(home)
        and (root / "round.json").is_file()
        and (root / "logs/offline-merged.json").is_file()
    ):
        record = _read(root, "logs/offline-merged.json")
    if (
        not record["passed"]
        or not record["offline"]
        or record["network"]
        or record["errors"]
        or record.get("entry_sha256") != file_hash(home)
    ):
        raise ValueError("首页与本轮离线操作记录不一致，请检查验收入口.html 和 logs/offline.json")
    versions = set(re.findall(r'"assets/([a-f0-9]{20})/', home.read_text(encoding="utf8")))
    if len(versions) != 1:
        raise ValueError("入口缺少唯一的本地资源版本")
    version = versions.pop()
    files = {n: _inside(root, f"assets/{version}/{n}").read_bytes() for n in ASSETS}
    if digest({name: sha256(raw) for name, raw in files.items()})[:20] != version:
        raise ValueError("验收页数据、图形脚本或样式与页面版本不符")
    text = files["evidence.js"].decode("utf8")
    if not text.startswith(PREFIX) or not text.endswith(";\n"):
        raise ValueError("回读数据不完整")
    # Parse only the JSON payload. Never evaluate JavaScript from disk.
    return json.loads(text[len(PREFIX) : -2])


def check(root):
    root = local_path(root)
    info = page_data(root)
    if not info.get("round"):
        raise ValueError("该页没有一轮完整彩排的记录")
    current = footprint()
    if current != info["hash"]:
        raise ValueError("当前代码或测试与验收版本不符，请按快照时间区分结果")
    prefix = info["prefix"]
    folder = _inside(root, prefix + "round.json").parent
    run = verify_round(folder, current, final=True)
    saved = info["round"]
    if prefix or saved.get("phase") == "passed":
        if run != saved:
            raise ValueError("本轮进度记录与页面不符")
    else:
        # Inside a standalone round the embedded record was captured just
        # before its last two steps (the page itself and the browser check).
        pending = {k: v for k, v in run.items() if k not in {"finished", "offline_digest"}}
        pending["phase"] = "render"
        pending["steps"] = {k: v for k, v in run["steps"].items() if k not in {"report", "offline"}}
        if pending != saved:
            raise ValueError("独立彩排的原始步骤或时间与页面不符")
    checks = info.get("checks")
    if checks:
        tag = checks["tag"]
        if not re.fullmatch(r"[\w-]+", tag):
            raise ValueError("回归标签无效")
        tests = checks["pytest"].pop("rows")
        if (
            checks["footprint"] != current
            or not checks["source_unchanged"]
            or checks != _read(root, f"logs/{tag}/checks.json")
            or (info.get("final") and checks != _read(root, "checks.json"))
        ):
            raise ValueError("完整回归记录已变化")
        _same_files(root, checks["files"])
        if _read(root, checks["pytest"]["file"])["tests"] != tests:
            raise ValueError("逐项测试记录与页面不符")
        expected = [
            r
            for r in _read(root, checks["official"]["file"])["files"]
            if r["scope"] == "delivery" and r["file"].startswith(prefix)
        ]
        if not expected or expected != info["roundFiles"]:
            raise ValueError("本轮官方格式登记与页面不符")
    _same_files(root, info.get("attachments", {}))
    return {
        "folder": prefix or "./",
        "steps": len(run["steps"]),
        "files": sum(v.get("evidence", {}).get("files", 0) for v in run["steps"].values()),
        "tests": len(tests) if checks else None,
        "source": current,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("outputs/boardfit"))
    args = parser.parse_args()
    try:
        result = check(args.root)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print("未通过本地复核。" + str(exc))
        return 1
    print(
        "本轮证据与验收快照一致。",
        result["folder"],
        result["steps"],
        "步，",
        result["files"],
        "份分组文件。",
    )
    if result["tests"] is not None:
        print("已核对", result["tests"], "条测试记录。")
    print("仅复核本轮既有文件，未执行新的 ERC、DRC 或实物验证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
