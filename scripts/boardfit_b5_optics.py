"""Render two checksummed local GCT pages and compare page and region readings."""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

from eda_persona_layout.boardfit.b5_drawings import DOCUMENTS
from eda_persona_layout.boardfit.b5_optics import (
    BASE,
    CROPS,
    LABELS,
    QUESTIONS,
    SCALE,
    assess,
    protocol,
    unique,
)
from eda_persona_layout.boardfit.source_page import MAX_FILE_BYTES, raster_info
from eda_persona_layout.boardfit.store import local_path, output_path
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.core.revision_meta import digest, sha256
from eda_persona_layout.llm.local_gguf import offline_model
from eda_persona_layout.llm.port_vision import transcribe_local_fields


def raster(raw, page, box=None):
    binary = shutil.which("pdftoppm")
    if not binary:
        raise ValueError("缺少本机 pdftoppm，未尝试安装或联网")
    argv = [
        str(local_path(binary)),
        "-f",
        str(page),
        "-l",
        str(page),
        "-singlefile",
        "-png",
        "-scale-to",
        str(BASE * (SCALE if box else 1)),
    ]
    if box:
        for flag, n in zip(("-x", "-y", "-W", "-H"), box, strict=True):
            argv.extend([flag, str(n * SCALE)])
    result = subprocess.run(
        [*argv, "-"],
        input=raw,
        capture_output=True,
        timeout=25,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode or not result.stdout:
        raise ValueError("本机图纸页面渲染失败")
    mime, w, h = raster_info(result.stdout)
    if (
        mime != "image/png"
        or (box and (w, h) != (box[2] * SCALE, box[3] * SCALE))
        or (not box and w != BASE)
    ):
        raise ValueError("图纸像素范围与预置视图不符")
    return result.stdout


def prepare(sources):
    images = {}
    for name, regions in CROPS.items():
        original = local_path(sources / (name + ".pdf"))
        if original.parent != sources or original.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("需要已核对的本机归档页")
        raw = original.read_bytes()
        checksum, _, _, page = DOCUMENTS[name]
        if sha256(raw) != checksum:
            raise ValueError("图纸资料与指定版本不符 · " + name)
        full = raster(raw, page)
        for key, region in regions.items():
            images[name, key, "page"] = full
            images[name, key, "crop"] = raster(raw, page, region)
    return images


def freeze(images):
    return {
        "protocol": protocol(),
        "views": {
            "-".join(key): {"sha256": sha256(img), "pixels": list(raster_info(img)[1:])}
            for key, img in images.items()
        },
    }


def infer(images, folder):
    with offline_model("qwen3-vl:4b", vision=True) as model:
        for (name, group, view), image in images.items():
            key = f"{name}-{group}-{view}"
            try:
                observed = transcribe_local_fields(
                    model, image, prompt=QUESTIONS[group], fields=tuple(LABELS[group])
                )
                data = {"pass": True, "observation": observed}
                print(key, observed["values"], observed["seconds"], flush=True)
            except ValueError as exc:
                data = {"pass": False, "error": str(exc)}
                print(key, "failed", flush=True)
            save(folder / (key + ".json"), data)


def run(sources, out, *, verify=False, prepare_only=False):
    if os.environ.get("EDA_PERSONA_OFFLINE_ONLY") != "1":
        raise ValueError("仅供本地离线读取")
    archive = local_path(sources)
    root = local_path(out) if verify else output_path(out)
    if not verify and (root.exists() or root.is_relative_to(archive)):
        raise ValueError("请用归档之外的新目录")
    images = prepare(archive)
    declaration = freeze(images)
    if not verify:
        root.mkdir(parents=True, exist_ok=False)
        save(root / "protocol.json", declaration)
        if prepare_only:
            for key, rasterized in images.items():
                if key[-1] == "crop":
                    with (root / ("-".join(key) + ".png")).open("xb") as saved:
                        saved.write(rasterized)
            return {
                "protocol": digest(declaration),
                "review": "只在本机生成看图用的局部，尚未调用模型",
            }
        infer(images, root)
    return check(root, declaration, verify=verify)


def check(folder, declaration=None, *, verify=True):
    """Replay transcripts without loading either an inference process or a PDF."""
    root = local_path(folder)

    def read(name):
        path = local_path(root / name)
        if path.parent != root or not path.is_file() or path.stat().st_size > 1_000_000:
            raise ValueError("需要同一目录的本机读图回执")
        return json.loads(path.read_bytes(), object_pairs_hook=unique)

    frozen = read("protocol.json")
    if declaration is not None and digest(frozen) != digest(declaration):
        raise ValueError("图纸文件、预置问题或渲染结果与复算不符")
    records = {
        f"{name}-{group}-{view}": read(f"{name}-{group}-{view}.json")
        for name, groups in CROPS.items()
        for group in groups
        for view in ("page", "crop")
    }
    report = assess(frozen, records)
    if verify:
        if digest(read("summary.json")) != digest(report):
            raise ValueError("读图汇总与逐项核对不一致")
    else:
        target = root / "summary.json"
        with target.open("xb") as stream:
            stream.write(
                (json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
            )
    return report


def main():
    cli = argparse.ArgumentParser(
        description="对两个已校验的本机页面做整页与局部抄录对照，不能用作授权"
    )
    cli.add_argument("--sources", type=Path, required=True, help="本机图纸归档")
    cli.add_argument("--out", type=Path, required=True, help="新目录，复验时指定已完成的对照目录")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true", help="重渲染校验逐条答复和统计，不启动模型")
    mode.add_argument(
        "--prepare-only", action="store_true", help="局部预览保存在本机新目录，不加载模型"
    )
    args = cli.parse_args()
    try:
        result = run(args.sources, args.out, verify=args.verify, prepare_only=args.prepare_only)
        print(
            json.dumps(
                {k: v for k, v in result.items() if k not in ("rows", "observations")},
                ensure_ascii=False,
            )
        )
    except (OSError, KeyError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
