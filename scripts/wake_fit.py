"""Energy of one wake-up from STOP mode from several wake_bench runs on the same nodes:
a straight line through the power of the woken STOP parts against their
rate, P = P0 + E f, fitted per node by least squares over every woken part of every run.

The slope E is the energy of one wake-up. It does not depend on the plain STOP parts,
whose level moves on some nodes (scripts/wake_power.py). The line's value at f = 0 (P0)
is compared with the plain STOP parts: a gap there means that a STOP woken now and then
costs more than its wake-ups alone. The largest distance of a woken part from the line
shows whether the line holds over the rates. Over the nodes (one value per node): mean,
standard deviation and 95 % interval with Student's t.

usage: python scripts/wake_fit.py <results/..._wake_m3> <results/..._wake_m3_10_40hz> ...
"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stop_power import interval  # noqa: E402
from wake_power import read_run, real_rate  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--trim", type=float, default=0.05)
    args = ap.parse_args()
    points, plain = {}, {}
    for folder in args.runs:
        cfg, nodes = read_run(folder, args.trim)
        for node, e in nodes.items():
            if "plain" not in e:
                print(f"{folder}: {node} left out ({e['found']} STOP parts)")
                continue
            plain.setdefault(node, []).extend(e["plain"])
            for hz in cfg["hz"]:
                points.setdefault(node, []).extend((real_rate(hz), w) for w in e[hz])
    rows = {}
    for node in sorted(points):
        f = np.array([x for x, _ in points[node]])
        w = np.array([y for _, y in points[node]])
        if len(set(np.round(f, 3))) < 3:
            print(f"{node}: fewer than 3 rates, left out")
            continue
        slope, p0 = np.polyfit(f, w, 1)
        resid = w - (p0 + slope * f)
        gap = p0 - np.mean(plain[node])
        rows[node] = (slope * 1e6, p0 * 1e3, np.mean(plain[node]) * 1e3, gap * 1e3,
                      np.max(np.abs(resid)) * 1e3)
        rates = " ".join(f"{r:.0f}" for r in sorted(set(np.round(f))))
        print(f"{node}: rates {rates} Hz, {len(f)} woken parts; E = {rows[node][0]:6.2f} uJ per wake-up; "
              f"P0 {rows[node][1]:7.3f} mW against plain STOP {rows[node][2]:7.3f} mW "
              f"(gap {rows[node][3]:+.3f} mW); largest distance to the line {rows[node][4]:.3f} mW")
    if not rows:
        sys.exit("no node with three rates or more")
    print(f"\nover {len(rows)} nodes (one value per node): mean, SD, 95 % half-width")
    for name, i, unit in (("energy of one wake-up", 0, "uJ"), ("gap P0 - plain STOP", 3, "mW"),
                          ("largest distance to the line", 4, "mW")):
        m_, sd, hw = interval([v[i] for v in rows.values()])
        print(f"  {name:30s} {m_:8.3f} {unit}  SD {sd:6.3f}  +/- {hw:6.3f}")


if __name__ == "__main__":
    main()
