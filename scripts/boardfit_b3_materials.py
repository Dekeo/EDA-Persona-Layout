"""Produce disposable B3 browser-test inputs from synthetic geometry. No network or EDA."""

import argparse
import os
from pathlib import Path

from eda_persona_layout.boardfit.b3_examples import DEMO, demo_pattern, demo_record
from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.port_drawing import CALLOUTS, drawing_pdf
from eda_persona_layout.boardfit.port_records import Source
from eda_persona_layout.boardfit.source_page import SourcePage, render_pdf
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.core.revision_meta import sha256


def prepare(root):
    pdf = drawing_pdf(*DEMO.values())
    target = root / "connectors.pdf"
    target.write_bytes(pdf)
    index = {"synthetic": True, "file": target.name, "sha256": sha256(pdf), "pages": {}}
    for i, (name, drawing) in enumerate(DEMO.items(), 1):
        raw = render_pdf(pdf, i)
        record = demo_record(name)
        page = SourcePage.decode(target.name, pdf, i)
        if sha256(raw) != page.image_hash:
            raise ValueError("同一份本地机械图渲染结果不一致")
        (root / f"{name}.png").write_bytes(raw)
        (root / f"{name}.svg").write_bytes(drawing.svg().encode())
        save(root / f"{name}.json", record.model_dump())
        record.source = Source(
            name=page.name,
            kind="drawing",
            page=i,
            sha256=page.file_hash,
            image_sha256=page.image_hash,
        )
        save(root / f"{name}-linked.json", record.model_dump())
        index["pages"][name] = {
            **page.descriptor(),
            "model": drawing.model,
            "unit": "mm",
            "tolerance": drawing.tolerance,
            "dimensions": {CALLOUTS[k].code: v for k, v in drawing.numbers.items()},
        }
    (root / "shift.jpg").write_bytes(render_pdf(pdf, list(DEMO).index("shift") + 1, jpeg=True))
    save(root / "pattern.json", demo_pattern().model_dump())
    save(root / "inputs.json", index)
    return index


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    if os.getenv("EDA_PERSONA_OFFLINE_ONLY") != "1":
        ap.error("请先打开 EDA_PERSONA_OFFLINE_ONLY")
    dest = example_folder(args.out)
    print(dest, len(prepare(dest)["pages"]), "synthetic PDF pages")
