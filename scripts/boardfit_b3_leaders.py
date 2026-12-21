"""Additional off-table, image-only B3 controls. Do not substitute them for manufacturer data."""

import argparse
import json
import os
from pathlib import Path

from boardfit_b3_vision_stress import score

from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.port_drawing import CALLOUTS, Drawing, drawing_pdf
from eda_persona_layout.boardfit.source_page import SourcePage, render_pdf
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.llm.port_vision import read_image


class Leaders(Drawing):
    """New view layout, with no numeric lookup table. All data are synthetic."""

    def scene(self):
        ink, dim, bg = "#223447", "#143963", "#f3f7f8"
        numbers = {ref.code: self.numbers.get(key) for key, ref in CALLOUTS.items()}

        def text(x, y, string, size=17, bold=False, color=ink):
            return "text", (x, y, string, size, bold), color

        def line(x, y, x2, y2, t=1, color=ink):
            return "line", (x, y, x2, y2, t), color

        def box(x, y, w, h, fill=bg):
            yield "rect", (x, y, w, h), fill
            yield line(x, y, x + w, y, 2)
            yield line(x, y + h, x + w, y + h, 2)
            yield line(x, y, x, y + h, 2)
            yield line(x + w, y, x + w, y + h, 2)

        def dimension(x1, y1, x2, y2, label, tx, ty):
            yield line(x1, y1, x2, y2, 1.25, dim)
            for x, y, sign in [(x1, y1, 1), (x2, y2, -1)]:
                for d in (-1, 1):
                    dx, dy = (sign * 8, d * 3) if y1 == y2 else (d * 3, sign * 8)
                    yield line(x, y, x + dx, y + dy, 1.25, dim)
            val = numbers[label]
            if val is None:
                return
            printed = f"{val:+.2f}" if label in ("D", "P") else f"{val:.2f}"
            yield text(tx, ty, f"{label}  {printed}", 20, True, dim)

        yield from box(13, 13, 974, 714, "#ffffff")
        yield line(13, 90, 987, 90, 1.4)
        yield text(40, 52, "CONNECTOR   /   " + self.model, 25, True)
        yield text(42, 75, "USB TYPE C    /    TOP MOUNT    /    6 CONTACTS", 14)
        yield text(565, 54, f"UNIT  mm          TOL.  +/- {self.tolerance:.2f} mm", 22, True)
        yield text(42, 125, "FRONT ELEVATION", 15, True)
        yield text(522, 125, "SECTION    A - A", 15, True)
        yield from box(55, 222, 290, 125)
        yield from box(92, 236, 237, 95, "#ffffff")
        yield from box(114, 277, 193, 13, ink)
        yield from box(39, 347, 333, 12, "#cedbe2")
        yield line(92, 230, 92, 169)
        yield line(329, 230, 329, 169)
        yield from dimension(92, 176, 329, 176, "W", 173, 166)
        yield line(329, 236, 390, 236)
        yield line(329, 331, 390, 331)
        yield from dimension(377, 236, 377, 331, "H", 390, 290)
        yield line(200, 205, 200, 392)
        yield line(211, 212, 211, 392)
        yield line(155, 385, 247, 385)
        yield from dimension(200, 385, 211, 385, "D", 159, 414)

        yield from box(543, 222, 275, 125)
        yield from box(543, 236, 112, 95, "#ffffff")
        yield from box(561, 347, 284, 12, "#cedbe2")
        yield line(543, 222, 543, 148)
        yield line(818, 222, 818, 148)
        yield line(681, 181, 681, 369)
        yield from dimension(543, 155, 818, 155, "X", 640, 144)
        yield from dimension(543, 206, 681, 206, "L", 570, 197)
        yield line(512, 283, 896, 283)
        yield line(845, 347, 905, 347)
        yield line(818, 222, 906, 222)
        yield from dimension(880, 283, 880, 347, "Z", 893, 322)
        yield from dimension(847, 222, 847, 347, "T", 866, 255)
        yield line(543, 333, 543, 395)
        yield line(561, 347, 561, 395)
        yield from dimension(543, 385, 561, 385, "P", 570, 394)
        yield text(701, 382, "PCB DATUM", 14, True)
        yield line(40, 443, 959, 443)
        yield text(42, 474, "TOP VIEW", 15, True)
        yield from box(94, 499, 240, 157)
        for x in (114, 277):
            for y in (511, 566, 621):
                yield from box(x, y, 37, 23, "#c3d4df")
        yield line(334, 499, 377, 499)
        yield line(334, 656, 377, 656)
        yield from dimension(364, 499, 364, 656, "Y", 381, 586)
        yield text(522, 496, "MECHANICAL NOTES", 17, True)
        yield text(522, 529, "D   Positive toward +Y, viewed from front.", 17)
        yield text(522, 561, "Z   Port centre above mounting plane.", 17)
        yield text(522, 593, "P   Positive beyond the edge of the PCB.", 17)
        yield text(522, 625, "L   Datum O to mating face.", 17)
        yield text(522, 657, "O   Centre of surface mount pattern.", 17)
        yield line(13, 679, 987, 679)
        yield text(40, 710, "SYNTHETIC DIMENSION STUDY    /    NOT FOR PRODUCTION", 16, True)
        yield text(811, 710, "NOT TO SCALE", 15)


SCOPE = "额外合成图，不含数值表格。仅箭头旁有标注。缺标须留空，校正提示只来自测试真值。"


def prepare(root):
    examples = [
        Leaders(
            "BF-831",
            dict(
                zip(CALLOUTS, (6.22, 2.48, 0.42, 1.56, 4.38, 0.12, 8.76, 7.42, 3.16), strict=True)
            ),
            0.04,
        ),
        Leaders(
            "BF-837",
            dict(
                zip(CALLOUTS, (6.57, 2.52, None, 1.64, 4.46, 0.08, 8.92, 7.54, 3.28), strict=True)
            ),
            0.03,
        ),
    ]
    truth = {}
    for i, e in enumerate(examples, 1):
        name = "1.png" if i == 1 else "2.jpg"
        (root / name).write_bytes(render_pdf(drawing_pdf(e), 1, jpeg=i == 2))
        truth[name] = {
            "model": e.model,
            "unit": "mm",
            "tolerance": e.tolerance,
            **{f.code: e.numbers[k] for k, f in CALLOUTS.items()},
        }
    save(root / "truth.json", truth)
    (root / "views.pdf").write_bytes(drawing_pdf(*examples))


def run(root):
    for name in ("1.png", "2.jpg"):
        page = SourcePage.read(root / name)
        result = read_image(page.image)
        save(root / (name + ".json"), result)
        print(name, result["values"], result["total_seconds"], flush=True)
    report = score(root, scope=SCOPE)
    print(json.dumps(report["counts"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    if os.environ.get("EDA_PERSONA_OFFLINE_ONLY") != "1":
        parser.error("请开启离线开关")
    dest = example_folder(args.out)
    prepare(dest)
    if not args.prepare_only:
        run(dest)
