"""Create a local teaching board or recheck a saved project without writing it.

From the repository root, with the project interpreter, run
    python -B -m scripts.boardfit_b8_pads build --out <new-directory>
    python -B -m scripts.boardfit_b8_pads verify --project <directory-or-index> --json
Only the fictional teaching definition can pass this command's fixture gate.
"""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from eda_persona_layout.boardfit.physical_evidence import inspect_physical
from eda_persona_layout.boardfit.store import (
    local_path,
    output_path,
    project_files,
    verify_readback,
)
from eda_persona_layout.boardfit.teaching_fixture import teaching_board
from eda_persona_layout.core.revision_meta import digest
from eda_persona_layout.eda.eprj3 import Eprj3IO, install_new_directory


def verify_project(path):
    """Read and hash a specific project only, with no native client or inference."""
    root = Eprj3IO.project_root(local_path(path))
    index = root / (root.name + ".eprj3")
    if not root.is_dir() or not local_path(index).is_file():
        raise ValueError("请指定独立的本机工程目录或同名 .eprj3 索引。")
    before = project_files(root)
    board = Eprj3IO.read(root)
    verify_readback(board, before)
    consumed = {p.as_posix() for p in board._eprj3_source.read_hashes}
    for name in sorted(before.keys() - consumed):
        if Path(name).suffix.casefold() in {".eprj3", ".ecfg", ".esch2", ".epcb2"}:
            raise ValueError(f"发现额外文档 {name}，当前只能核验独立单页单板工程。")
    result = inspect_physical(board)
    if before != project_files(root):
        raise ValueError("核验期间工程发生变化，请重新读取静态副本。")
    return {**result, "saved": False, "project": str(root), "project_sha256": digest(before)}


def _fresh(path):
    dest = output_path(path)
    if os.path.lexists(dest):
        raise FileExistsError(f"目标目录已存在，拒绝覆盖 {dest}")
    for parent in dest.parents:
        # Also protect relocated project folders whose index retains its old name.
        if (
            (parent / "pcb").is_dir()
            and (parent / "sch").is_dir()
            and next(parent.glob("*.eprj3"), None) is not None
        ):
            raise ValueError(f"不能在外来 EDA 工程目录内创建教学板 {parent}")
    return dest


def build_fixture(path, *, angle=90, layer="top"):
    """Stage the new fixture next to its destination. Never edit a supplied project."""
    dest = _fresh(path)
    board = teaching_board(angle=angle, layer=layer)
    board.project_name = dest.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if _fresh(dest) != dest:
        raise ValueError("输出位置已改变")
    with TemporaryDirectory(dir=dest.parent, prefix=".boardfit-teaching-") as temp:
        root = Eprj3IO.write(board, Path(temp), create_only=True)
        result = verify_project(root)
        if result["status"] != "verified_fixture":
            raise ValueError(
                "教学板回读未通过 " + " / ".join(result["errors"] or result["pending"])
            )
        if _fresh(dest) != dest or digest(project_files(root)) != result["project_sha256"]:
            raise ValueError("输出目录或工程内容在核验后已改变")
        install_new_directory(root, dest)
    return {**result, "project": str(dest), "saved": True}


def _display(result):
    print("教学封装与盘上证据核验。实物料号、原生 DRC 和装配均未验。")
    if "project" in result:
        label = "已新建" if result["saved"] else "只读复核"
        print(label, result["project"])
        print("工程 SHA256", result["project_sha256"])
    for text in result["errors"]:
        print("未通过", text)
    if result["status"] == "verified_fixture":
        print("教学定义、图纸、连通和净距均通过本地核验。")
    if counts := result.get("counts"):
        for key, name in (
            ("logical", "逻辑端点"),
            ("pads", "金属焊盘"),
            ("unconnected", "非机械未接"),
            ("mechanical", "机械件"),
            ("ep", "EP"),
            ("pending", "待核"),
        ):
            print(name, counts[key] if counts[key] is not None else "未核")
    for item in result.get("pending", []):
        print("待核", item)


def _degrees(text):
    value = float(text)
    if not 0 <= value < 360:
        raise argparse.ArgumentTypeError("角度须在 0 至 360° 之间，不含 360°。")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="本机教学焊盘对照。返回 0 为教学核验通过，3 为缺证，1 为冲突或操作失败。"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("build", help="在新目录生成虚构器件教学板，已存在的目录一律拒绝")
    create.add_argument("--out", required=True, help="尚不存在的本机工程目录")
    create.add_argument("--angle", type=_degrees, default=90, help="X1 逆时针角度，默认 90°")
    create.add_argument("--layer", choices=("top", "bottom"), default="top")
    verify = commands.add_parser("verify", help="只读重验已有工程，绝不保存")
    verify.add_argument("--project", required=True, help="本机工程目录或同名 .eprj3 索引")
    for command in (verify, create):
        command.add_argument("--json", action="store_true", help="向标准输出写详细 JSON 证据")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            result = build_fixture(args.out, angle=args.angle, layer=args.layer)
        else:
            result = verify_project(args.project)
    except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        result = {
            "status": "conflict",
            "errors": [str(exc)],
            "saved": False,
            "physical_verified": False,
        }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    else:
        _display(result)
    return {"verified_fixture": 0, "pending": 3}.get(result["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
