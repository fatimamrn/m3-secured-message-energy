"""Energy and delay of one wake-up from STOP mode, from firmware/wake_bench.

Each run of the firmware has three STOP parts, each between two idle parts: plain STOP,
STOP woken HZ_A times a second, STOP woken HZ_B times a second. The STOP parts are found in
the power trace as in scripts/stop_power.py (below half-way between idle and STOP, longer
than half a part) and taken three by three in that order. With the same 5 % trim, the
energy of one wake-up is the extra power of a woken part over the plain STOP part of the
same run, divided by the real rate: the alarms fall on a grid of whole RTT ticks
(16384 per second), so the rate is 16384 / (16384 // hz). Over the nodes (one mean per
node): mean, standard deviation and 95 % interval with Student's t. The serial lines give
the delay from the alarm to the CPU being back at 72 MHz.

The comparison with plain STOP proved fragile: on some nodes the plain STOP
level moves by up to 0.25 mW for seconds at a time, while woken parts stay steady. The
slope between the two woken parts, (P_b - P_a) / (f_b - f_a), does not use the plain STOP
part and is printed too; scripts/wake_fit.py fits all the rates of several runs.

usage: python scripts/wake_power.py <results/..._wake_m3> [--trim 0.05]
"""
import argparse
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from energy_oml import read_oml  # noqa: E402
from stop_power import interval, runs_of, trimmed_mean  # noqa: E402

TICKS = 16384                   # RTT ticks per second on the M3 (RTT_FREQUENCY)


def real_rate(hz):
    """Rate of the alarms, which fall on whole RTT ticks."""
    return TICKS / (TICKS // hz)


def read_run(out, trim=0.05):
    """Settings of a wake_bench run and, per node, the mean power (W) of its STOP parts:
    {node: {"plain": [...], hz_a: [...], hz_b: [...], "lengths": [...], "broken": n,
    "delays": [(hz, wake-ups, mean ticks, largest ticks)], "found": n}}."""
    out = Path(out)
    m = re.search(r"idle (\d+) s, stop (\d+) s, (\d+) and (\d+) Hz, (\d+) runs",
                  (out / "summary.txt").read_text())
    idle_s, stop_s, hz_a, hz_b, runs = (int(x) for x in m.groups())
    serial = (out / "serial.log").read_text(errors="replace") if (out / "serial.log").exists() else ""
    nodes = {}
    for oml in sorted((out / "consumption").glob("m3_*.oml")):
        node = "m3-" + oml.stem.split("_")[1]
        t, p, broken = read_oml(oml)
        dt = np.median(np.diff(t))
        hi, lo = np.median(p), np.percentile(p, 2)
        low = [(a, b) for a, b in runs_of(p < (hi + lo) / 2) if (b - a) * dt > 0.5 * stop_s]
        entry = {"found": len(low), "broken": broken, "lengths": [(b - a) * dt for a, b in low],
                 "delays": [(int(hz), int(n), int(mean) / 100, int(top)) for hz, n, mean, top in
                            re.findall(rf";{node};wb;[^;]+;woke;\d+;(\d+);(\d+);(\d+);(\d+)", serial)]}
        if len(low) == 3 * runs:
            means = [trimmed_mean(p, a, b, trim) for a, b in low]
            entry["plain"], entry[hz_a], entry[hz_b] = means[0::3], means[1::3], means[2::3]
        nodes[node] = entry
    return {"idle_s": idle_s, "stop_s": stop_s, "hz": (hz_a, hz_b), "runs": runs}, nodes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--trim", type=float, default=0.05)
    args = ap.parse_args()
    cfg, nodes = read_run(args.out, args.trim)
    hz_a, hz_b = cfg["hz"]
    fa, fb = real_rate(hz_a), real_rate(hz_b)
    print(f"STOP parts of {cfg['stop_s']} s, woken at {hz_a} Hz ({fa:.4f}) and {hz_b} Hz "
          f"({fb:.4f}), {cfg['runs']} runs per node, trim {args.trim:.0%}")
    per_node = {}
    for node, e in nodes.items():
        if "plain" not in e:
            print(f"{node}: {e['found']} STOP parts found instead of {3 * cfg['runs']}, node left out")
            continue
        print(f"{node}: {e['broken']} broken lines, STOP parts of {min(e['lengths']):.1f} to "
              f"{max(e['lengths']):.1f} s")
        ea, eb, slope = [], [], []
        for k, (stop, wa, wb) in enumerate(zip(e["plain"], e[hz_a], e[hz_b]), 1):
            ea.append((wa - stop) / fa * 1e6)
            eb.append((wb - stop) / fb * 1e6)
            slope.append((wb - wa) / (fb - fa) * 1e6)
            print(f"  run {k}: STOP {stop * 1e3:7.3f} mW | {hz_a} Hz {wa * 1e3:7.3f} mW -> "
                  f"{ea[-1]:6.2f} uJ | {hz_b} Hz {wb * 1e3:7.3f} mW -> {eb[-1]:6.2f} uJ | "
                  f"slope {slope[-1]:6.2f} uJ per wake-up")
        woken = [d for d in e["delays"] if d[0] > 0]
        delay_ms = np.mean([d[2] for d in woken]) / TICKS * 1e3 if woken else float("nan")
        delay_max_ms = max(d[3] for d in woken) / TICKS * 1e3 if woken else float("nan")
        print(f"  delay from the alarm to 72 MHz: mean {delay_ms:.3f} ms, largest {delay_max_ms:.3f} ms "
              f"over {sum(d[1] for d in woken)} wake-ups")
        per_node[node] = (np.mean(ea), np.mean(eb), np.mean(slope), delay_ms, delay_max_ms)

    if not per_node:
        sys.exit("no node with all its STOP parts")
    print(f"\nover {len(per_node)} nodes (one mean per node): mean, SD, 95 % half-width")
    for name, i, unit in ((f"against STOP, {hz_a} Hz", 0, "uJ"), (f"against STOP, {hz_b} Hz", 1, "uJ"),
                          (f"slope {hz_a}-{hz_b} Hz", 2, "uJ"), ("delay to 72 MHz", 3, "ms")):
        m_, sd, hw = interval([v[i] for v in per_node.values()])
        print(f"  {name:20s} {m_:8.3f} {unit}  SD {sd:6.3f}  +/- {hw:6.3f}")
    print(f"  largest delay seen: {max(v[4] for v in per_node.values()):.3f} ms")


if __name__ == "__main__":
    main()
