"""Board power with the MCU in STOP mode, next to RIOT's idle.

firmware/stop_bench alternates idle parts (RIOT's idle: Sleep mode, radio in SLEEP, the
reference of every other energy result) and STOP parts, each STOP part between two idle
parts. The two levels are far apart, so each trace is cut where the power crosses
half-way between them, and the serial lines only check that each node shows its STOP
parts. Each part loses 5 % of its length at both ends, as in scripts/energy_oml.py. For
each STOP part: the mean power of the idle parts just before and just after it, the mean
power of the STOP part, and the gap between the two. Over the nodes (one mean per node):
mean, standard deviation and 95 % interval with Student's t.

Why the gap matters: an action that runs between two STOP sleeps costs, above STOP, its
energy above Sleep plus gap x T_op. The correction is printed for every configuration of
the cost table (T_op is t_message_us in data/costs.csv).

usage: python scripts/stop_power.py <results/..._stop_m3> [--trim 0.05]
"""
import argparse
import csv
import re
import sys
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from energy_oml import read_oml  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
COSTS = ROOT / "data" / "costs.csv"


def runs_of(mask):
    """(start, end) index pairs of the runs of True in mask, end excluded."""
    edges = np.diff(np.concatenate(([0], mask.astype(int), [0])))
    return list(zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)))


def trimmed_mean(p, start, end, trim):
    cut = int((end - start) * trim)
    sel = p[start + cut:end - cut]
    if len(sel) < 30:
        raise ValueError(f"only {len(sel)} samples in a part")
    return sel.mean()


def node_parts(t, p, idle_s, stop_s, trim):
    """Idle before, STOP, idle after (W) for each STOP part found in one trace."""
    dt = np.median(np.diff(t))
    hi, lo = np.median(p), np.percentile(p, 2)
    low_runs = [(a, b) for a, b in runs_of(p < (hi + lo) / 2) if (b - a) * dt > 0.5 * stop_s]
    n_idle = int(idle_s / dt)
    parts = []
    for i, (a, b) in enumerate(low_runs):
        before_start = max(a - n_idle, low_runs[i - 1][1] if i else 0)
        after_end = min(b + n_idle, low_runs[i + 1][0] if i + 1 < len(low_runs) else len(p))
        parts.append((trimmed_mean(p, before_start, a, trim), trimmed_mean(p, a, b, trim),
                      trimmed_mean(p, b, after_end, trim), (b - a) * dt))
    return parts


def interval(values):
    v = np.asarray(values)
    if len(v) < 2:
        return v.mean(), float("nan"), float("nan")
    sd = v.std(ddof=1)
    return v.mean(), sd, stats.t.ppf(0.975, len(v) - 1) * sd / np.sqrt(len(v))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--trim", type=float, default=0.05)
    args = ap.parse_args()
    out = Path(args.out)
    summary = (out / "summary.txt").read_text()
    idle_s, stop_s, runs = (int(x) for x in
                            re.search(r"idle (\d+) s, stop (\d+) s, (\d+) runs", summary).groups())
    serial = (out / "serial.log").read_text(errors="replace") if (out / "serial.log").exists() else ""

    per_node = {}
    print(f"idle parts of {idle_s} s, STOP parts of {stop_s} s, {runs} per node, trim {args.trim:.0%}")
    for oml in sorted((out / "consumption").glob("m3_*.oml")):
        node = "m3-" + oml.stem.split("_")[1]
        t, p, broken = read_oml(oml)
        parts = node_parts(t, p, idle_s, stop_s, args.trim)
        stops = len(re.findall(rf";{node};sb;[^;]+;stop;", serial))
        note = "" if len(parts) == runs == stops else f"  (serial shows {stops} STOP parts)"
        print(f"{node}: {len(parts)} STOP parts found, {broken} broken lines{note}")
        gaps = []
        for k, (before, stop, after, length) in enumerate(parts, 1):
            gap = (before + after) / 2 - stop
            gaps.append(gap)
            print(f"  part {k}: idle {before * 1e3:7.3f} mW | STOP {stop * 1e3:7.3f} mW for "
                  f"{length:5.1f} s | idle {after * 1e3:7.3f} mW | gap {gap * 1e3:7.3f} mW")
        if parts:
            per_node[node] = (np.mean([(b + a) / 2 for b, _, a, _ in parts]),
                              np.mean([s for _, s, _, _ in parts]), np.mean(gaps))

    if not per_node:
        sys.exit("no STOP part found")
    print(f"\nover {len(per_node)} nodes (one mean per node): mean, SD, 95 % half-width")
    for name, i in (("idle (Sleep)", 0), ("STOP", 1), ("gap idle - STOP", 2)):
        m, sd, hw = interval([v[i] * 1e3 for v in per_node.values()])
        print(f"  {name:16s} {m:8.3f} mW  SD {sd:6.3f}  +/- {hw:6.3f}")

    gap_w = np.mean([v[2] for v in per_node.values()])
    print(f"\nenergy above STOP = energy above Sleep + {gap_w * 1e3:.2f} mW x T_op, medium messages:")
    with open(COSTS) as f:
        for row in csv.DictReader(f):
            if row["class"] != "medium":
                continue
            e = float(row["e_message_uj"])
            extra = gap_w * float(row["t_message_us"])
            print(f"  {row['profile']} {row['setting']}: {e:7.1f} uJ above Sleep, +{extra:6.1f} uJ "
                  f"({extra / e:5.1%}) over T_op {float(row['t_message_us']) / 1e3:6.2f} ms")


if __name__ == "__main__":
    main()
