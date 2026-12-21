"""Checks of the energy campaign's part B (firmware/campaign_crypto), and its table.

From the manifest (one line per node and action) and energy.csv (scripts/energy_oml.py):
- nodes kept, and every node ran every action once;
- the time of one action on every node: the same binary runs everywhere, so the times
  must agree (the full rotation steps vary a little: interrupts during long calls);
- that time in cycles at 72 MHz against the cycle bench at -O3 (median over its four
  placements, and the range of the four, from scripts/run_bench_m3.sh): the
  code sits elsewhere in this firmware, so the time may fall anywhere in about that range,
  or a little outside it (four placements do not show every placement); a light rotation
  is compared with the bench's HKDF plus the AEAD's key setup, and the full rotation
  start also draws its 32 random bytes here;
- for each action: energy with its 95 % interval (half-width against the +-2 % target),
  power added by the action, time of one action. Written to partB_table.csv.

usage: python scripts/campaign_crypto_check.py <results folder> <cycle bench folder>
"""
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

CPU_HZ = 72e6
STAMP = re.compile(r"^\d+\.\d+;[^;]*;")
KEY16 = ("AES-128-CCM", "Ascon-AEAD128", "Ascon-AEAD128 masked")


def bench_usual(folder):
    """(operation, algorithm, size) -> (median, lowest, highest) over the four placements of
    the run medians, at -O3."""
    med = defaultdict(list)
    for path in sorted(Path(folder).glob("bench_O3_pad*.log")):
        for line in path.read_text(errors="replace").splitlines():
            text = STAMP.sub("", line).strip()
            if text.startswith("cyc;"):
                _, _, op, alg, size, values = text.split(";")
                med[(op, alg, size)].append(float(np.median([int(v) for v in values.split(",")])))
    return {k: np.array([np.median(v), min(v), max(v)]) for k, v in med.items() if len(v) == 4}


def bench_cycles(action, bench):
    """Cycle bench (median, lowest, highest) for an action of part B, or None."""
    m = re.match(r"^(.*) encrypt (\d+\+\d+)$", action)
    if m:
        return bench.get(("encrypt", m.group(1), m.group(2)))
    m = re.match(r"^light rotation (.*)$", action)
    if m:
        alg = m.group(1)
        hkdf = bench.get(("light rotation", "HKDF-SHA256", "16+0" if alg in KEY16 else "32+0"))
        init = bench.get(("init", alg, "0+0"))
        return hkdf + init if hkdf is not None and init is not None else None
    if action == "full rotation sensor start":
        return bench.get(("full rotation, sensor start", "X25519+Ed25519+HKDF", "0+0"))
    if action == "full rotation sensor finish":
        return bench.get(("full rotation, sensor finish", "X25519+Ed25519+HKDF", "0+0"))
    return None


def main():
    folder, bench_folder = Path(sys.argv[1]), sys.argv[2]
    t_op = defaultdict(dict)                 # action -> node -> s
    with open(folder / "manifest.csv", newline="") as f:
        for row in csv.DictReader(f):
            t_op[row["config"]][row["node"]] = float(row["t_op_s"])
    nodes = sorted({n for d in t_op.values() for n in d})
    complete = all(len(d) == len(nodes) for d in t_op.values())
    print(f"{len(nodes)} nodes kept, {len(t_op)} actions; every node has every action: {complete}")

    bench = bench_usual(bench_folder)
    energy = {}
    with open(folder / "energy.csv", newline="") as f:
        for row in csv.DictReader(f):
            energy[row["config"]] = row

    print("\naction | nodes | time of one action us (spread between nodes %) | cycles at 72 MHz | "
          "bench -O3 cycles: median (change %), range of the 4 placements | added power mW | "
          "energy uJ [95 % CI] (half-width %)")
    rows = []
    for action in sorted(t_op):
        t = np.array(list(t_op[action].values()))
        spread = 100 * (t.max() / t.min() - 1)
        cyc = t.mean() * CPU_HZ
        b = bench_cycles(action, bench)
        e = energy.get(action)
        if e is None:
            print(f"{action}: no energy")
            continue
        mean, low, high = (float(e[k]) for k in ("energy_uj_mean", "energy_uj_ci95_low",
                                                   "energy_uj_ci95_high"))
        added = float(e["p_load_mw"]) - float(e["p_idle_mw"])
        half = 100 * (high - low) / 2 / mean
        if b is None:
            change, outside, bench_text = float("nan"), float("nan"), "none"
        else:
            change = 100 * (cyc / b[0] - 1)
            # how far outside the range of the bench placements (0 inside)
            outside = 100 * (cyc / b[2] - 1) if cyc > b[2] else 100 * (cyc / b[1] - 1) if cyc < b[1] else 0.0
            bench_text = f"{b[0]:.0f} ({change:+.2f}), {b[1]:.0f}-{b[2]:.0f}"
        print(f"{action} | {len(t)} | {1e6 * t.mean():.3f} ({spread:.3f}) | {cyc:.0f} | "
              f"{bench_text} | {added:.2f} | {mean:.3f} [{low:.3f}, {high:.3f}] ({half:.2f})")
        rows.append({"action": action, "nodes": len(t), "t_op_us": 1e6 * t.mean(),
                     "t_op_spread_pct": spread, "cycles": cyc,
                     "bench_o3_cycles": None if b is None else b[0],
                     "cycles_vs_bench_pct": change, "outside_bench_range_pct": outside,
                     "p_idle_mw": float(e["p_idle_mw"]),
                     "p_load_mw": float(e["p_load_mw"]), "added_mw": added,
                     "energy_uj_mean": mean, "energy_uj_sd": float(e["energy_uj_sd"]),
                     "energy_uj_ci95_low": low, "energy_uj_ci95_high": high,
                     "ci95_half_width_pct": half, "trim_change": float(e["trim_change"])})

    worst = max(rows, key=lambda r: r["ci95_half_width_pct"])
    print(f"\nwidest 95 % interval: {worst['ci95_half_width_pct']:.2f} % ({worst['action']}); "
          f"target +-2 %: {'met' if worst['ci95_half_width_pct'] <= 2 else 'NOT met'} for every action")
    out = [r for r in rows if r["outside_bench_range_pct"] == r["outside_bench_range_pct"]
           and r["outside_bench_range_pct"] != 0]
    widest = max((abs(r["outside_bench_range_pct"]) for r in out), default=0.0)
    print(f"actions whose time is outside the range of the four bench placements: {len(out)}, "
          f"by {widest:.2f} % at most")
    # suspicious: further outside than the largest placement spread seen at -O3 (6.44 %)
    far = [r for r in out if abs(r["outside_bench_range_pct"]) > 6.44]
    print(f"further outside than the largest placement spread seen at -O3 (6.44 %): {len(far)}"
          + "".join(f"\n  {r['action']}: {r['outside_bench_range_pct']:+.2f} %" for r in far))
    with open(folder / "partB_table.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
