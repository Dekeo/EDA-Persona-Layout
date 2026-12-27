"""Exercise B5 through an installed headless Chromium, on loopback and file://."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from threading import Thread

from eda_persona_layout.boardfit.b5_reference import panel_measurement, shoulder_measurement
from eda_persona_layout.boardfit.b5_survey_view import load_catalogue
from eda_persona_layout.boardfit.store import file_hash, local_path, output_path
from eda_persona_layout.boardfit.verification import save
from eda_persona_layout.llm.local_gguf import offline_model
from eda_persona_layout.web.server import B5_ASSETS, STATIC, create_server

ROOT = Path(__file__).resolve().parents[1]


def probes(survey):
    catalogue = load_catalogue(survey)
    ref = catalogue["panel"]
    bounds = ref["nominal"]["critical_low_mm"], ref["nominal"]["critical_high_mm"]
    samples = {i / 100 for i in range(380, 961)}
    samples.update(round(v + d, 8) for v in bounds for d in [-0.01, -0.001, 0, 0.001, 0.01])
    values = []
    for z in sorted(samples):
        m = panel_measurement(ref["conditions"], z)
        values.append(
            {
                "z": z,
                "remaining": m["remaining_mm"],
                "corner": m["corner_mm"],
                "mold": m["overmold_corner_mm"],
                "clear": m["clear"],
            }
        )
    offset_rows = []
    for direct, profile in enumerate((ref, ref["direct_axis"])):
        for z in (3.8, 4.8, 6.5, profile["nominal"]["centered_mm"], 7.0, 8.55, 9.6):
            for tick in range(-250, 251):
                m = panel_measurement(profile["conditions"], z, tick / 100)
                offset_rows.append(
                    [
                        direct,
                        z,
                        tick / 100,
                        m["clear"],
                        m["remaining_mm"],
                        m["overmold_corner_mm"],
                        m["overmold_side_mm"],
                        m["lateral_limit_mm"],
                        m["critical_low_mm"],
                        m["critical_high_mm"],
                    ]
                )
    return {
        "panel": {"data": ref, "values": values},
        "offsets": offset_rows,
        "shoulders": [shoulder_measurement(ref["conditions"], k / 100) for k in range(-100, 101)],
        "full": catalogue["full"],
        "count": len(catalogue["items"]),
        "status_counts": catalogue["summary"].get("status_counts"),
    }


@contextmanager
def running(out, survey, model=None):
    with create_server(
        port=0,
        output_root=out,
        offline_models=True,
        boardfit_survey=survey,
        boardfit_model=model,
        b5_only=True,
    ) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/?case=B5"
        finally:
            server.shutdown()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("本轮回环工作台未正常关闭")


def run(out, url, evidence, *flags):
    out.mkdir(exist_ok=False)
    save(out / "expected.json", evidence)
    node = shutil.which("node")
    if not node:
        raise ValueError("请使用已有的本机 Node.js")
    script = local_path(Path(__file__).with_suffix(".cjs"))
    env = {
        **os.environ,
        "NO_PROXY": "127.0.0.1,localhost,::1",
        "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
        "PLAYWRIGHT_DISABLE_OPEN": "1",
    }
    with (out / "output.txt").open("xb") as log:
        child = subprocess.run(
            [local_path(node), script, url, out, *flags],
            check=False,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=420,
        )
    receipt = out / "browser.json"
    if child.returncode or not receipt.is_file():
        raise ValueError(f"浏览器操作未通过，请查看 {out.name}/output.txt")
    record = json.loads(receipt.read_bytes())
    if not record["passed"] or record["errors"] or record["denied"]:
        raise ValueError("浏览器异常、外部请求或验证记录不完整")
    return record


def exercise(root, survey=None, page=None, *, model="mock", matrix=False, report_only=False):
    if os.environ.get("EDA_PERSONA_OFFLINE_ONLY") != "1":
        raise ValueError("请先设置 EDA_PERSONA_OFFLINE_ONLY=1")
    if report_only and not page:
        raise ValueError("--report-only 需要 --page")
    out = output_path(root)
    out.mkdir(parents=True, exist_ok=False)
    expected = probes(survey)
    flags = ["--matrix"] if matrix else []
    result = {
        "sources": {name: file_hash(STATIC / name) for name, _ in B5_ASSETS.values()},
        "sessions": {},
    }
    sessions = result["sessions"]
    if page:
        entry = local_path(page)
        result["entry_sha256"] = file_hash(entry)
        sessions["report"] = run(out / "report", entry.as_uri(), expected, *flags)
    if not report_only:
        with offline_model(model) as offline, running(out / "app", survey, offline) as url:
            sessions["first"] = run(
                out / "first", url, {**expected, "model": bool(offline)}, *flags
            )
        with running(out / "app", survey) as new_url:
            sessions["restart"] = run(
                out / "restart",
                new_url,
                {**expected, "saved": sessions["first"]["saved"]},
                "--resume",
            )
    if any(file_hash(STATIC / k) != v for k, v in result["sources"].items()):
        raise ValueError("浏览器操作期间页面源码发生变化，请重跑")
    result["summary"] = {
        name: {
            "checks": len(record["checks"]),
            "screens": len(record["captures"]),
            "browser": record["browser"],
            "errors": len(record["errors"]),
            "external": len(record["denied"]),
            "viewports": len(record.get("viewports", [])),
            "panel": record.get("intervals"),
            "panel_offsets": record.get("offsets"),
            "shoulders": record.get("shoulders"),
            "registration": record.get("registration"),
            "shortlist": record.get("shortlist"),
            "spans": record.get("spans"),
            "travel": record.get("travel"),
            "protection": record.get("protection"),
            "optics": record.get("optics"),
            "fixed_views": len(record.get("mounts", [])),
            "opened_links": len(record.get("links", [])),
        }
        for name, record in sessions.items()
    }
    save(out / "browser-check.json", result)
    return result["summary"]


def main():
    parser = argparse.ArgumentParser(description="本机 B5 浏览器操作。只使用本地已安装的组件。")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--page", type=Path, help="对照验收入口.html")
    parser.add_argument("--survey", type=Path)
    parser.add_argument("--matrix", action="store_true", help="另核对 13 种视口中的各个可用页面")
    parser.add_argument("--model", default="mock", help="mock 或已安装的本地 GGUF")
    parser.add_argument("--report-only", action="store_true", help="只检查双击验收页，不启动工作台")
    args = parser.parse_args()
    if Path(sys.prefix).resolve() != (ROOT / ".venv").resolve():
        parser.error("本项目请从项目 .venv 运行")
    try:
        result = exercise(
            args.out,
            args.survey,
            args.page,
            model=args.model,
            matrix=args.matrix,
            report_only=args.report_only,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
