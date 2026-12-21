"""Run two independent image-only transcriptions against withheld connector dimensions."""

import argparse
import json
import os
from pathlib import Path
from time import perf_counter

from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.port_drawing import CALLOUTS, Drawing, drawing_pdf
from eda_persona_layout.boardfit.port_records import millimetres
from eda_persona_layout.boardfit.source_page import SourcePage
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.llm.port_vision import read_image


def prepare(root):
    def page(numbers, tol):
        return Drawing("BF-690", dict(zip(CALLOUTS, numbers, strict=True)), tol)

    sheets = [
        page([6.52, 2.48, 0.27, 1.58, 4.42, 0.04, 8.84, 7.36, 3.26], 0.02),
        page([6.34, 2.76, -0.18, 2.16, 4.56, -0.06, 9.12, 7.52, 3.78], 0.05),
    ]
    truth = {}
    for i, sheet in enumerate(sheets, 1):
        result = SourcePage.decode("sheet.pdf", drawing_pdf(sheet))
        (root / f"{i}.png").write_bytes(result.image)
        truth[str(i)] = {
            "model": sheet.model,
            "unit": "mm",
            "tolerance": sheet.tolerance,
            **{v.code: sheet.numbers[k] for k, v in CALLOUTS.items()},
        }
    save(root / "truth.json", truth)
    (root / "drawings.pdf").write_bytes(drawing_pdf(*sheets))


def run(root):
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        raise ValueError("请先打开 EDA_PERSONA_OFFLINE_ONLY")
    # The runner receives pixels alone. No names, plans, data tables, OCR text,
    # exemplars, box coordinates or previous conversations are sent to the model.
    for n in (1, 2):
        sheet = SourcePage.read(root / f"{n}.png")
        result = read_image(sheet.image)
        save(root / f"raw-{n}.json", result)


def score(root):
    truth = json.loads((root / "truth.json").read_bytes())
    notes = []
    before = None
    for i, expected in truth.items():
        data = json.loads((root / f"raw-{i}.json").read_bytes())
        values = data["values"]
        if data["image_sha256"] != SourcePage.read(root / f"{i}.png").image_hash:
            raise ValueError("输入图片与识别记录不一致")
        if before and (
            before["prompt"] != data["prompt"]
            or before["schema"] != data["schema"]
            or before["image_sha256"] == data["image_sha256"]
        ):
            raise ValueError("盲测需固定提示词和格式且两张图片不同")
        for field, answer in expected.items():
            raw = values.get(field, "")
            if field in ("unit", "model"):
                measured = raw
                correct = measured == answer
            else:
                try:
                    measured = millimetres(
                        raw, values.get("unit", ""), tolerance=field == "tolerance"
                    )
                    correct = abs(measured - answer) < 1e-7
                except ValueError:
                    measured = None
                    correct = False
            notes.append(
                {
                    "image": i,
                    "key": field,
                    "raw": raw,
                    "normalized": measured,
                    "expected": answer,
                    "status": "hit" if correct else "missing" if not raw else "misread",
                    "manual_correction": None if correct else answer,
                    "changed": bool(before and before["values"].get(field) != raw),
                }
            )
        before = data
    report = {
        "counts": {s: sum(n["status"] == s for n in notes) for s in ("hit", "missing", "misread")},
        "changed_on_second": [n["key"] for n in notes if n["changed"]],
        "expected_changes": [k for k, v in truth["1"].items() if truth["2"][k] != v],
        "rows": notes,
        "manual": "校正列仅是测试夹具按原图提供的建议值。未代替使用者确认。",
        "scope": "同一合成机械图，仅修改十个数值，尺寸和公差按 mm 归一。未测真实手册泛化能力。",
    }
    save(root / "blind.json", report)
    return report


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    root = example_folder(args.out)
    started = perf_counter()
    print(root, flush=True)
    prepare(root)
    run(root)
    result = score(root)
    print(result["counts"], result["changed_on_second"], round(perf_counter() - started, 2))
