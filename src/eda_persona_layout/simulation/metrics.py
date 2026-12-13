"""Measurements on observed samples. Never extrapolate outside a measured interval."""

import itertools
from math import log10, sqrt


def ac_metrics(curve: list[dict]) -> dict:
    a0 = curve[0]["mag_linear"]
    level = a0 / sqrt(2)
    cutoff = None
    for a, b in itertools.pairwise(curve):
        if a["mag_linear"] >= level >= b["mag_linear"] and a["mag_linear"] > b["mag_linear"]:
            t = (level - a["mag_linear"]) / (b["mag_linear"] - a["mag_linear"])
            cutoff = a["freq_hz"] * (b["freq_hz"] / a["freq_hz"]) ** t
            break
    return {
        "gain_low": a0,
        "cutoff_db": 20 * log10(level),
        "cutoff_hz": cutoff,
        "cutoff_status": "ok" if cutoff is not None else "out_of_range",
    }


def transient_metrics(
    curve: list[dict], *, initial_v: float, final_v: float, start_s: float = 0
) -> dict:
    # The final DC level is measured independently. The last transient sample
    # need not have settled, especially with large candidate time constants.
    level = initial_v + (final_v - initial_v) * 0.632
    tau = voltage = None
    for a, b in itertools.pairwise(curve):
        t0, t1 = a["time_s"], b["time_s"]
        v0, v1 = a["v_out_v"], b["v_out_v"]
        if t0 <= start_s + 0.001 <= t1:
            voltage = v0 + (v1 - v0) * (start_s + 0.001 - t0) / (t1 - t0)
        if tau is None and v0 != v1 and (v1 - v0) * (final_v - initial_v) > 0:
            f = (level - v0) / (v1 - v0)
            crossing = t0 + f * (t1 - t0)
            if 0 <= f <= 1 and crossing >= start_s:
                tau = crossing - start_s
    return {
        "tau_s": tau,
        "tau_v": level,
        "tau_status": "ok" if tau is not None else "out_of_range",
        "v_at_1ms": voltage,
        "v_at_1ms_status": "ok" if voltage is not None else "out_of_range",
        "initial_v": initial_v,
        "final_v": final_v,
        "step_start_s": start_s,
    }
