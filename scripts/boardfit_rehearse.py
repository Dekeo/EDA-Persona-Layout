"""Run the complete BoardFit demonstration from one unused local directory."""

import argparse
import os
import shutil
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from boardfit_round import GROUPS, MODELS, generators, group_digest, verify_round
from boardfit_validate import BIN, REPO, footprint, run, stamp

from eda_persona_layout.boardfit.store import file_hash, local_path, output_path
from eda_persona_layout.boardfit.verification import save


def checkpoint(root, data):
    with NamedTemporaryFile(dir=root, delete=False) as f:
        name = Path(f.name)
    save(name, data)
    os.replace(name, root / "round.json")


def playwright_path():
    paths = [
        REPO / "node_modules",
        *[Path(p) for p in os.getenv("NODE_PATH", "").split(os.pathsep) if p],
        Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules",
    ]
    for entry in paths:
        folder = local_path(entry, must_exist=False)
        if (folder / "playwright/package.json").is_file():
            return folder
    raise ValueError("需要已安装的本机 Playwright。可通过 NODE_PATH 指定模块目录。")


def rehearse(out, model):
    if Path(sys.prefix).resolve() != (REPO / ".venv").resolve():
        raise RuntimeError("请使用项目 .venv")
    node = shutil.which("node")
    if not node:
        raise ValueError("缺少本机 Node.js，无法进行 Chrome 操作验证")
    node = local_path(node)
    modules = playwright_path()
    root = output_path(out)
    root.mkdir(parents=True, exist_ok=False)
    (root / "logs").mkdir()
    stage = {
        "started": stamp(),
        "source": footprint(),
        "generators": generators(),
        "model": model,
        "steps": {},
        "phase": "started",
    }
    checkpoint(root, stage)
    examples = [BIN / "eda-persona", "boardfit", "--case", "all", "--out"]
    browser = [node, "scripts/boardfit_browser.cjs"]
    language = [sys.executable, "scripts/boardfit_language.py", "--out"]
    argv = {
        "examples": [*examples, root / "examples"],
        "stress": [sys.executable, "scripts/boardfit_stress.py", "--out", root / "stress"],
        "controls": [sys.executable, "scripts/boardfit_controls.py", "--out", root / "controls"],
        "recovery": [sys.executable, "scripts/boardfit_recovery.py", "--out", root / "recovery"],
        "browser": [*browser, root / "browser"],
        "language": [*language, root / "language"],
        "model": [*examples, root / "model", "--local-model", model],
        "model-ui": [*browser, root / "model-ui", "--model", model],
        "model-language": [*language, root / "model-language", "--local-model", model],
        "report": [sys.executable, "scripts/boardfit_report.py", "--root", root, "--round", "."],
        "offline": [node, "scripts/boardfit_offline_check.cjs", root],
    }
    steps = [*GROUPS, *(MODELS if model else ()), "report", "offline"]
    for name in steps:
        print(stamp(), name, flush=True)
        stage["phase"] = "render" if name == "report" else name
        checkpoint(root, stage)
        log = root / "logs" / (name + ".txt")
        with TemporaryDirectory(dir=root / "logs") as temp:
            code, seconds = run(argv[name], log, temp=Path(temp), node_path=modules)
        row = {"return_code": code, "seconds": seconds, "log_digest": file_hash(log)}
        stage["steps"][name] = row
        if stage["source"] != footprint() or stage["generators"] != generators():
            stage["phase"] = "changed"
            checkpoint(root, stage)
            raise ValueError("本轮执行期间代码发生变更，结果仅作调试记录")
        if code:
            stage["phase"] = "failed"
            checkpoint(root, stage)
            raise RuntimeError(f"彩排 {name} 未通过，请查看 logs/{name}.txt")
        if name in GROUPS + MODELS:
            row["evidence"] = group_digest(root / name)
        checkpoint(root, stage)
    stage.update(
        phase="passed", finished=stamp(), offline_digest=file_hash(root / "logs/offline.json")
    )
    checkpoint(root, stage)
    verify_round(root, footprint(), final=True)
    print(root / "验收入口.html", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--local-model", choices=["qwen3-vl:4b"], default=None)
    opts = parser.parse_args()
    rehearse(opts.out, opts.local_model)
