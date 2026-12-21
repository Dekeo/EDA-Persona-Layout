"""Blind two-model vision benchmark on new dual-unit (mm [inch]) mechanical drawings.

Model 1 runs local offline Qwen3-VL 4B. Model 2 is an explicit opt-in cloud vision
provider (--second-provider ... --allow-cloud) tested on the exact same pixels and prompt.
All pre-correction errors and cross-model disagreements are recorded without altering truth.
"""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from eda_persona_layout.boardfit.cases import example_folder
from eda_persona_layout.boardfit.port_drawing import CALLOUTS, Drawing, drawing_pdf
from eda_persona_layout.boardfit.port_records import (
    LandPattern,
    PortRecord,
    Source,
    apply_vision,
    inspect_record,
    millimetres,
)
from eda_persona_layout.boardfit.source_page import SourcePage, render_pdf
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.llm.port_vision import (
    compare_transcriptions,
    read_image,
    transcribe_provider,
)
from eda_persona_layout.llm.settings import AppSettingsManager
from eda_persona_layout.llm.store import ProviderStoreManager


def _fmt_dual(label, val):
    sign = "+" if label in ("D", "P") else ""
    inch = val / 25.4
    return f"{label}  {val:{sign}.2f} [{inch:{sign}.3f}]"


class DualUnitLeaders(Drawing):
    """Unseen tableless layout with real-datasheet mm [inch] dual-unit leader callouts."""

    def scene(self):
        ink, dim, bg = "#1c2d3d", "#0f4c5c", "#f5f8fa"
        numbers = {ref.code: self.numbers.get(key) for key, ref in CALLOUTS.items()}

        def text(x, y, string, size=16, bold=False, color=ink):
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
            yield line(x1, y1, x2, y2, 1.3, dim)
            for x, y, sign in [(x1, y1, 1), (x2, y2, -1)]:
                for d in (-1, 1):
                    dx, dy = (sign * 8, d * 3) if y1 == y2 else (d * 3, sign * 8)
                    yield line(x, y, x + dx, y + dy, 1.3, dim)
            val = numbers[label]
            if val is None:
                return
            yield text(tx, ty, _fmt_dual(label, val), 17, True, dim)

        yield from box(12, 12, 976, 716, "#ffffff")
        yield line(12, 86, 988, 86, 1.5)
        yield text(36, 48, "DATASHEET STUDY   /   " + self.model, 24, True)
        yield text(38, 72, "TOP MOUNT USB-C 6P   /   DUAL UNIT: mm [inch]", 14)
        yield text(585, 50, f"UNIT  mm      TOL.  +/- {self.tolerance:.2f} mm", 20, True)

        # Left: Section A-A (swapped side relative to Leaders to prevent positional memorization)
        yield text(38, 120, "SECTION   A - A   (SIDE)", 15, True)
        yield from box(60, 214, 270, 126)
        yield from box(60, 228, 110, 96, "#ffffff")
        yield from box(78, 340, 280, 12, "#cedbe2")
        yield line(60, 214, 60, 144)
        yield line(330, 214, 330, 144)
        yield line(195, 178, 195, 362)
        yield from dimension(60, 150, 330, 150, "X", 118, 140)
        yield from dimension(60, 198, 195, 198, "L", 70, 189)
        yield line(40, 276, 420, 276)
        yield line(358, 340, 425, 340)
        yield line(330, 214, 425, 214)
        yield from dimension(365, 214, 365, 340, "T", 374, 250)
        yield from dimension(405, 276, 405, 340, "Z", 413, 318)
        yield line(60, 328, 60, 392)
        yield line(78, 340, 78, 392)
        yield from dimension(60, 382, 78, 382, "P", 88, 392)
        yield text(210, 378, "PCB MOUNTING PLANE", 13, True)

        # Right: Front elevation
        yield text(560, 120, "FRONT VIEW   (+Y RIGHT)", 15, True)
        yield from box(575, 214, 280, 126)
        yield from box(610, 228, 226, 96, "#ffffff")
        yield from box(632, 270, 182, 13, ink)
        yield from box(558, 340, 322, 12, "#cedbe2")
        yield line(610, 222, 610, 162)
        yield line(836, 222, 836, 162)
        yield from dimension(610, 170, 836, 170, "W", 650, 160)
        yield line(836, 228, 892, 228)
        yield line(836, 324, 892, 324)
        yield from dimension(880, 228, 880, 324, "H", 890, 282)
        yield line(715, 200, 715, 392)
        yield line(728, 208, 728, 392)
        yield line(665, 384, 775, 384)
        yield from dimension(715, 384, 728, 384, "D", 645, 412)

        # Bottom: Top view + notes
        yield line(36, 444, 964, 444)
        yield text(38, 474, "TOP VIEW   (LAND PATTERN)", 15, True)
        yield from box(90, 498, 236, 152)
        for x in (110, 270):
            for y in (510, 563, 616):
                yield from box(x, y, 36, 22, "#c3d4df")
        yield line(326, 498, 372, 498)
        yield line(326, 650, 372, 650)
        yield from dimension(358, 498, 358, 650, "Y", 372, 582)
        yield text(560, 494, "DIMENSION NOTES", 16, True)
        yield text(560, 526, "Primary unit is mm; brackets show [inch].", 15)
        yield text(560, 556, "Z = port centerline above PCB top surface.", 15)
        yield text(560, 586, "T = overall connector body height above PCB.", 15)
        yield text(560, 616, "D = lateral mouth offset along +Y; omit if unprinted.", 15)
        yield text(560, 646, "L = datum O to mating face; P = beyond board edge.", 15)
        yield line(12, 682, 988, 682)
        yield text(36, 712, "SYNTHETIC DUAL-UNIT BLIND STUDY   /   NOT FOR PRODUCTION", 15, True)


def _find_browser():
    for candidate in (
        shutil.which("chrome"),
        shutil.which("msedge"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _rasterize(drawing: Drawing) -> bytes:
    if shutil.which("pdftoppm"):
        return render_pdf(drawing_pdf(drawing), 1, jpeg=False)
    browser = _find_browser()
    if not browser:
        raise ValueError("缺少 pdftoppm 与本机 Chrome/Edge，无法光栅化测试图纸")
    with TemporaryDirectory(prefix="boardfit-svg-") as tmp:
        html_path = Path(tmp) / "sheet.html"
        png_path = Path(tmp) / "sheet.png"
        html_path.write_text(
            "<!doctype html><html><body style='margin:0;background:#fff;overflow:hidden'>"
            + drawing.svg()
            + "</body></html>",
            encoding="utf-8",
        )
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--window-size=1000,740",
                f"--screenshot={png_path}",
                html_path.as_uri(),
            ],
            capture_output=True,
            timeout=30,
            check=True,
        )
        return png_path.read_bytes()


def prepare(root: Path):
    examples = [
        DualUnitLeaders(
            "BF-901",
            dict(
                zip(CALLOUTS, (6.48, 2.56, 0.38, 1.62, 4.44, 0.14, 8.88, 7.46, 3.24), strict=True)
            ),
            0.04,
        ),
        DualUnitLeaders(
            "BF-902",
            dict(
                zip(CALLOUTS, (6.36, 2.44, None, 1.58, 4.52, -0.06, 8.96, 7.58, 3.42), strict=True)
            ),
            0.03,
        ),
    ]
    truth = {}
    for i, drawing in enumerate(examples, 1):
        name = f"{i}.png"
        (root / name).write_bytes(_rasterize(drawing))
        (root / f"{i}.svg").write_text(drawing.svg(), encoding="utf-8")
        truth[name] = {
            "model": drawing.model,
            "unit": "mm",
            "tolerance": drawing.tolerance,
            **{f.code: drawing.numbers[k] for k, f in CALLOUTS.items()},
        }
    save(root / "truth.json", truth)
    (root / "dual-unit-views.pdf").write_bytes(drawing_pdf(*examples))
    return truth


def score_model(root: Path, results: dict[str, dict], truth: dict) -> dict:
    rows = []
    gate_checks = {}
    for filename, answers in truth.items():
        reply = results[filename]
        page = SourcePage.read(root / filename)
        if reply["image_sha256"] != page.image_hash:
            raise ValueError("模型输入的图片摘要不匹配")
        blank = PortRecord(
            model=answers["model"],
            drawing_model="",
            unit="",
            source=Source(
                name=filename,
                page=1,
                sha256=page.file_hash,
                image_sha256=page.image_hash,
                kind="drawing",
            ),
            pattern=LandPattern(
                name="",
                evidence="",
                mount="",
                datum="",
                face="",
                pads=[],
                shields=None,
                locators=None,
                slots=None,
                confirmed=False,
            ),
            fields={},
            confirmed=False,
        )
        insp = inspect_record(apply_vision(blank, reply))
        gate_checks[filename] = {
            "issue_count": len(insp["issues"]),
            "geometry_alerts": [
                it["message"]
                for it in insp["issues"]
                if any(
                    tag in it["message"]
                    for tag in ("Z + H/2", "低于安装面", "双单位标注不一致", "W、D、Y")
                )
            ],
        }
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
                    status = "hit" if abs(measured - target) < 1e-6 else "misread"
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
    return {
        "counts": {
            key: sum(r["status"] == key for r in rows)
            for key in ("hit", "misread", "missing", "abstained", "invented")
        },
        "gate_checks": gate_checks,
        "fields": rows,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--prepare-only", action="store_true")
    ap.add_argument("--second-provider", default=None)
    ap.add_argument("--second-model", default=None)
    ap.add_argument("--allow-cloud", action="store_true")
    args = ap.parse_args()

    dest = example_folder(args.out)
    truth = prepare(dest)
    if args.prepare_only:
        print("Prepared:", dest)
        return

    local_results = {}
    for filename in truth:
        page = SourcePage.read(dest / filename)
        res = read_image(page.image)
        save(dest / f"local-{filename}.json", res)
        local_results[filename] = res
        print("LOCAL", filename, res["values"], res["total_seconds"], flush=True)

    summary = {
        "scope": "新布局无表格双单位 mm [inch] 合成机械图盲测。仅发送像素和通用提示词，记录校正前原始错误。",
        "local_model": score_model(dest, local_results, truth),
    }

    if args.second_provider:
        if not args.allow_cloud:
            raise SystemExit("调用第二云端视觉模型必须显式传 --allow-cloud")
        store = ProviderStoreManager().load()
        cfg = store.profiles.get(args.second_provider)
        if cfg is None:
            raise SystemExit(f"未找到供应商配置：{args.second_provider}")
        if args.second_model:
            cfg = cfg.model_copy(update={"model": args.second_model})
        cfg.reasoning_effort = AppSettingsManager().load().reasoning_effort
        cloud_results = {}
        comparisons = {}
        for filename in truth:
            page = SourcePage.read(dest / filename)
            res = transcribe_provider(cfg, page.image, allow_cloud=True)
            save(dest / f"cloud-{filename}.json", res)
            cloud_results[filename] = res
            comparisons[filename] = compare_transcriptions(local_results[filename], res)
            print("CLOUD", filename, res["values"], res["total_seconds"], flush=True)
        summary["second_model"] = {
            "vendor": cfg.redact(cfg.vendor),
            "model": cfg.redact(cfg.model),
            **score_model(dest, cloud_results, truth),
        }
        summary["cross_model_comparison"] = comparisons

    save(dest / "dual-vision-report.json", summary)
    print(json.dumps(summary["local_model"]["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
