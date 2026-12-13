"""Only fixed, numeric RC decks reach ngspice. Every invocation has a private cwd."""

import csv
import itertools
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import Field, model_validator

from ..core.revision_meta import RevisionError, StrictModel
from .extract import SubcircuitSpec
from .metrics import ac_metrics, transient_metrics


class Sweep(StrictModel):
    start_hz: float = Field(default=1, ge=1e-6, le=1e11)
    stop_hz: float = Field(default=100000, ge=1e-6, le=1e12)
    points_per_decade: int = Field(default=100, ge=2, le=500)
    duration_s: float = Field(default=0.005, ge=1e-8, le=10)
    step_s: float = Field(default=0.000005, ge=1e-12, le=1)
    timeout_s: float = Field(default=15, gt=0, le=60)

    @model_validator(mode="after")
    def limits(self):
        if self.stop_hz <= self.start_hz or not 2 <= self.duration_s / self.step_s <= 20000:
            raise ValueError("请检查扫频上下限和瞬态步数（2 至 20000）。")
        return self


def discover_ngspice() -> str | None:
    configured = os.getenv("NGSPICE_PATH")
    if configured:
        exe = shutil.which(configured)
    else:
        console = shutil.which("ngspice_con") if os.name == "nt" else None
        exe = console or shutil.which("ngspice")
    if not exe or (os.name == "nt" and Path(exe).suffix.lower() != ".exe"):
        return None
    return str(Path(exe).resolve())


def netlist(spec: SubcircuitSpec, sweep: Sweep | None = None) -> str:
    sweep = sweep or Sweep()
    # No identifiers from the design are used as SPICE tokens, even for device names.
    nodes = {"in": spec.input_net, "out": spec.output_net, "0": spec.ground_net}
    lines = [
        "Single-pole RC low-pass",
        "* nodes " + json.dumps(nodes, ensure_ascii=True),
        "Vdrive in 0 DC 1 AC 1 PULSE(0 1 0 1n 1n 20 40)",
        f"R1 in out {spec.r_ohm:.15g}",
        f"C1 out 0 {spec.c_f:.15g} IC=0",
    ]
    if spec.load_ohm is not None:
        lines.append(f"Rload out 0 {spec.load_ohm:.15g}")
    stop = "100k" if sweep.stop_hz == 100000 else f"{sweep.stop_hz:.15g}"
    step = "5u" if sweep.step_s == 5e-6 else f"{sweep.step_s:.15g}"
    duration = "5m" if sweep.duration_s == 0.005 else f"{sweep.duration_s:.15g}"
    lines.extend(
        [
            ".save v(in) v(out)",
            ".dc Vdrive 0 1 1",
            f".ac dec {sweep.points_per_decade} {sweep.start_hz:.15g} {stop}",
            f".tran {step} {duration} 0 {step} uic",
            ".end",
            "",
        ]
    )
    return "\n".join(lines)


def _raw_plots(path):
    """Read ngspice ASCII rawfile plots by variable name, independent of plot order."""
    if not path.is_file() or not 0 < path.stat().st_size <= 32_000_000:
        raise ValueError("空数据或超出限制")
    plots = {}
    for block in re.split(r"(?im)^Title:", path.read_text("ascii"))[1:]:
        header, data = block.lower().split("values:", 1)
        fields, names = header.split("variables:\n", 1)
        info = dict(line.split(":", 1) for line in fields.splitlines() if ":" in line)
        count = int(info["no. points"])
        vectors = [line.split()[1] for line in names.splitlines() if line.strip()]
        if not 0 < count <= 100000 or len(vectors) != int(info["no. variables"]):
            raise ValueError("数据维度错误")
        columns = {name: [] for name in vectors}
        if len(columns) != len(vectors):
            raise ValueError("变量重复")
        tokens = iter(data.split())
        for i in range(count):
            if int(next(tokens, "-1")) != i:
                raise ValueError("数据不完整")
            for name in vectors:
                values = next(tokens, "").split(",")
                if len(values) != (2 if "complex" in info["flags"] else 1):
                    raise ValueError("数据格式错误")
                # The imaginary slot of the real frequency scale is undefined in
                # some ngspice builds. AC voltage phasors use both slots.
                x = (
                    complex(float(values[0]))
                    if name == "frequency"
                    else complex(*map(float, values))
                )
                if not math.isfinite(abs(x)):
                    raise ValueError("非有限数据")
                columns[name].append(x)
        if next(tokens, None) is not None:
            raise ValueError("数据长度不符")
        key = info["plotname"].strip().split()[0]
        plots[key] = columns
    return plots


def read_curves(path: Path):
    plots = _raw_plots(path)
    ac, tran, dc = plots["ac"], plots["transient"], plots["dc"]
    frequency, step = [], []
    for f, vin, out in zip(ac["frequency"], ac["v(in)"], ac["v(out)"], strict=True):
        if f.real <= 0 or not vin or not out:
            raise ValueError("无效交流数据")
        ratio = out / vin
        mag = abs(ratio)
        if not math.isfinite(mag):
            raise ValueError("无效增益")
        frequency.append(
            {
                "freq_hz": f.real,
                "mag_db": 20 * math.log10(mag),
                "mag_linear": mag,
                "phase_deg": math.degrees(math.atan2(ratio.imag, ratio.real)),
            }
        )
    for t, vin, out in zip(tran["time"], tran["v(in)"], tran["v(out)"], strict=True):
        step.append({"time_s": t.real, "v_in_v": vin.real, "v_out_v": out.real})
    for rows, key in ((frequency, "freq_hz"), (step, "time_s")):
        if len(rows) < 2 or any(a[key] >= b[key] for a, b in itertools.pairwise(rows)):
            raise ValueError("采样点不足或次序错误")
    initial, final = dc["v(out)"]
    if final.real <= initial.real:
        raise ValueError("无有效阶跃幅度")
    return (
        frequency,
        step,
        ac_metrics(frequency) | transient_metrics(step, initial_v=initial.real, final_v=final.real),
    )


def _invoke(args, cwd, timeout):
    return subprocess.run(
        args,
        cwd=cwd,
        timeout=timeout,
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "SPICE_ASCIIRAWFILE": "1", "LC_ALL": "C"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def save_json(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
    )


def run_batch(
    folder: Path, spec: SubcircuitSpec, sweep: Sweep, *, version=None, request=None
) -> dict:
    """Run one batch in a newly allocated directory, without any fallback signal."""
    if any(folder.iterdir()):
        raise RevisionError("existing_job", "仿真目录必须为空，禁止覆盖或复用旧任务。")
    exe = discover_ngspice()
    info = {"name": "ngspice", "version": version}
    result = {"status": "failed", "exit_code": None, "engine_info": info, "metrics": {}}
    params = {
        "spec": spec.model_dump(mode="json"),
        "sweep": sweep.model_dump(),
        "models": ["ideal_resistor", "ideal_capacitor", "ideal_voltage_source"],
        "engine_info": info,
        "timeout_s": sweep.timeout_s,
        "step": {"from_v": 0, "to_v": 1, "rise_s": 1e-9, "capacitor_initial_v": 0},
    }
    if request is not None:
        params["request"] = request
    deck = netlist(spec, sweep).encode("ascii")
    (folder / "circuit.cir").write_bytes(deck)
    stdout = stderr = b""
    try:
        if not exe:
            result["status"] = "not_run"
            raise RevisionError("missing_engine", "未找到 ngspice，请安装或设置 NGSPICE_PATH。")
        # Some Windows builds still use MAX_PATH even for relative filenames.
        # Execute only the generated bytes, never a deck read back from the project.
        with TemporaryDirectory(prefix="rc-") as scratch:
            cwd = Path(scratch)
            if not version:
                probe = _invoke([exe, "-n", "--version"], cwd, sweep.timeout_s)
                lines = (probe.stdout + probe.stderr).decode(errors="replace").splitlines()
                info["version"] = next(
                    (line.strip(" *") for line in lines if "ngspice" in line.lower()), None
                )
                if probe.returncode or not info["version"]:
                    stdout, stderr = probe.stdout, probe.stderr
                    result["exit_code"] = probe.returncode
                    raise RevisionError("version_failed", "无法读取 ngspice 版本。")
            (cwd / "circuit.cir").write_bytes(deck)
            run = _invoke(
                [exe, "-n", "-b", "-r", "curves.raw", "circuit.cir"], cwd, sweep.timeout_s
            )
            stdout, stderr = run.stdout, run.stderr
            result["exit_code"] = run.returncode
            if run.returncode:
                raise RevisionError(
                    "engine_error", f"ngspice 退出码 {run.returncode}，请检查日志。"
                )
            ac, tran, metrics = read_curves(cwd / "curves.raw")
            shutil.copyfile(cwd / "curves.raw", folder / "curves.raw")
        result["metrics"] = metrics
        for name, rows in (("ac_curve", ac), ("tran_curve", tran)):
            with (folder / f"{name}.csv").open("w", newline="", encoding="ascii") as f:
                writer = csv.DictWriter(f, fieldnames=rows[0])
                writer.writeheader()
                writer.writerows(rows)
        missing = [
            label
            for k, label in (
                ("cutoff_status", "交流截止频率"),
                ("tau_status", "瞬态时间常数"),
                ("v_at_1ms_status", "1 ms 电压"),
            )
            if metrics[k] != "ok"
        ]
        if missing:
            result["status"] = "out_of_range"
            raise RevisionError("out_of_range", "、".join(missing) + "量程不足，请扩大扫描范围。")
        result["status"] = "ok"
    except subprocess.TimeoutExpired as exc:
        stdout, stderr = exc.stdout or b"", exc.stderr or b""
        result.update(status="timeout", code="timeout", error="ngspice 运行超时。")
    except RevisionError as exc:
        result.update(code=exc.code, error=str(exc))
    except OSError as exc:
        result.update(code="engine_io", error=f"ngspice 运行或读写失败 ({exc.errno})。")
    except (ValueError, IndexError, KeyError, OverflowError):
        result.update(code="invalid_data", error="ngspice 返回空数据、残缺或无效波形。")
    (folder / "stdout.log").write_bytes(stdout)
    (folder / "stderr.log").write_bytes(stderr)
    save_json(folder / "params.json", params)
    return result
