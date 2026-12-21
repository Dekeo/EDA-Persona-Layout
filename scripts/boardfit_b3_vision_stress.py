"""Independent image-only stress checks for sign, layout and absent dimensions."""

import argparse
import json
import os
from pathlib import Path

from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.port_drawing import CALLOUTS, Drawing, drawing_pdf
from eda_persona_layout.boardfit.port_records import millimetres
from eda_persona_layout.boardfit.source_page import SourcePage, render_pdf
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.llm.port_vision import read_image


class Shuffled(Drawing):
    def labels(self):
        source = list(super().labels())
        for position, which in enumerate((6, 0, 4, 8, 2, 1, 3, 7, 5)):
            key, callout, _, _ = source[which]
            yield key, callout, *source[position][2:]


def prepare(root):
    pages = [
        Shuffled(
            "BF-738",
            dict(
                zip(CALLOUTS, (6.20, 2.44, -0.47, 1.55, 4.31, -0.08, 8.62, 7.60, 3.14), strict=True)
            ),
            0.04,
        ),
        Drawing(
            "BF-741",
            dict(
                zip(CALLOUTS, (6.61, 2.51, None, None, 4.47, 0.02, 8.90, 7.45, 3.22), strict=True)
            ),
            0.05,
        ),
        Shuffled(
            "BF-745",
            dict(
                zip(CALLOUTS, (5.86, 2.38, 0.68, 1.81, 4.19, 0.13, 8.61, 7.52, 3.51), strict=True)
            ),
            0.07,
        ),
    ]
    truth = {}
    for i, sheet in enumerate(pages, 1):
        ext = "jpg" if i == 3 else "png"
        name = f"{i}.{ext}"
        (root / name).write_bytes(render_pdf(drawing_pdf(sheet), 1, jpeg=i == 3))
        truth[name] = {
            "model": sheet.model,
            "unit": "mm",
            "tolerance": sheet.tolerance,
            **{v.code: sheet.numbers[k] for k, v in CALLOUTS.items()},
        }
    save(root / "truth.json", truth)
    (root / "stress.pdf").write_bytes(drawing_pdf(*pages))


def transcribe(root):
    # Separate calls have no previous messages. Only a byte buffer is passed.
    for filename in ("1.png", "2.png", "3.jpg"):
        image = SourcePage.read(root / filename)
        raw = read_image(image.image)
        save(root / (filename + ".json"), raw)
        print(filename, raw["image_sha256"], raw["total_seconds"], flush=True)


def score(root, *, scope=None):
    rows = []
    truth = json.loads((root / "truth.json").read_bytes())
    for filename, answers in truth.items():
        reply = json.loads((root / (filename + ".json")).read_bytes())
        if reply["image_sha256"] != SourcePage.read(root / filename).image_hash:
            raise ValueError("模型输入的图片摘要不匹配")
        for key, target in answers.items():
            raw = reply["values"][key]
            if target is None:
                status = "abstained" if raw.lower() in ("", "n/a", "na", "—", "-") else "invented"
            elif not raw.strip():
                status = "missing"
            elif key in ("model", "unit"):
                status = "hit" if raw == target else "misread"
            else:
                try:
                    measured = millimetres(
                        raw, reply["values"]["unit"], tolerance=key == "tolerance"
                    )
                    status = "hit" if abs(measured - target) < 1e-7 else "misread"
                except ValueError:
                    status = "misread"
            rows.append(
                {
                    "file": filename,
                    "field": key,
                    "raw": raw,
                    "truth": target,
                    "status": status,
                    "correction": target if status in ("missing", "misread") else None,
                    "needs_manual_check": True,
                }
            )
    result = {
        "counts": {
            key: sum(r["status"] == key for r in rows)
            for key in ("hit", "misread", "missing", "abstained", "invented")
        },
        "fields": rows,
        "scope": scope
        or "合成标注顺序打乱、缺标 N/A 和 JPG 压缩。缺标的正确留空单列，不计入尺寸命中。校正值为夹具提示，未经人工确认。",
    }
    save(root / "vision-stress.json", result)
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        ap.error("请在本机离线运行")
    root = example_folder(args.out)
    print(root, flush=True)
    prepare(root)
    transcribe(root)
    print(score(root)["counts"])
