"""Pilot of the energy campaign: checks the measuring chain and gives what
sizes the campaign.

Input: a manifest of the energy campaign (scripts/campaign_manifest.py: one action,
several nodes, several runs on each node) and the power traces it names. Output:
- the shift that puts each trace on its own power steps (as scripts/energy_oml.py);
- per run: idle and load power, power added by the action, energy of one action (as
  scripts/energy_oml.py), drift of the idle power (idle2 minus idle1) and of the load
  power (last third minus first third), both as a share of the added power;
- where each power trace steps up and down after that shift, minus the manifest times
  (what is left of the clock error);
- the spread of the energy within one node and between nodes, from the mean squares of
  a one-way random effects model (nodes are a sample of all M3 nodes);
- the energy with shorter loops and idle parts, cut out of the same runs;
- the number of nodes that gives a 95 % confidence interval within 2 % and 5 % of the
  mean, with 1, 2 or 3 runs on each node.
A per-run table goes next to the manifest: pilot_runs.csv for manifest.csv, otherwise
<manifest name>_runs.csv (one manifest per configuration in the radio pilot).

usage: python scripts/energy_pilot.py <manifest.csv>
"""
import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from energy_oml import MIN_SAMPLES, TRIM, aligned_rows, step  # noqa: E402

CPU_HZ = 72e6
LOOPS_S = (30, 60, 120, 240)        # shorter loops, cut out of the runs
IDLES_S = (15, 30)                  # shorter idle parts
TARGETS = (0.02, 0.05)              # half-width of the 95 % interval, share of the mean


def window(t, p, start, end):
    """Power samples between start and end, without TRIM x length at each end."""
    cut = (end - start) * TRIM
    sel = p[(t >= start + cut) & (t <= end - cut)]
    if len(sel) < MIN_SAMPLES:
        raise ValueError(f"only {len(sel)} samples between {start:.1f} and {end:.1f}")
    return sel


def energy(t, p, r, loop_s=None, idle_s=None):
    """Idle power, load power (W) and energy of one action (J) of one run. With loop_s or
    idle_s, only the first loop_s seconds of the loop and the idle_s seconds of each idle
    part next to the loop are used, as if the firmware had been built with these lengths."""
    a0, a1, l0, l1, b0, b1 = (r[k] for k in ("idle1_start", "idle1_end", "load_start",
                                             "load_end", "idle2_start", "idle2_end"))
    if loop_s:
        l1 = min(l1, l0 + loop_s)
    if idle_s:
        a0, b1 = max(a0, a1 - idle_s), min(b1, b0 + idle_s)
    p_idle = np.concatenate([window(t, p, a0, a1), window(t, p, b0, b1)]).mean()
    p_load = window(t, p, l0, l1).mean()
    return p_idle, p_load, (p_load - p_idle) * r["t_op_s"]


def components(groups):
    """Grand mean, within and between node standard deviations of a one-way random effects
    model, from the mean squares (groups: one list of values per node)."""
    groups = [np.asarray(g, dtype=float) for g in groups if len(g)]
    n_i = np.array([len(g) for g in groups])
    big_n, m = n_i.sum(), len(groups)
    grand = np.concatenate(groups).mean()
    ms_between = sum(n * (g.mean() - grand) ** 2 for n, g in zip(n_i, groups)) / (m - 1)
    ms_within = sum(((g - g.mean()) ** 2).sum() for g in groups) / (big_n - m)
    n0 = (big_n - (n_i ** 2).sum() / big_n) / (m - 1)
    s_between2 = max(0.0, (ms_between - ms_within) / n0)
    return grand, np.sqrt(ms_within), np.sqrt(s_between2)


def nodes_needed(mean, s_within, s_between, runs, target):
    """Fewest nodes for a 95 % interval of half-width target x mean, with runs runs on each
    node (Student's t on the node means, nodes - 1 degrees of freedom)."""
    var_node_mean = s_between ** 2 + s_within ** 2 / runs
    for n in range(2, 10001):
        if stats.t.ppf(0.975, n - 1) * np.sqrt(var_node_mean / n) <= target * abs(mean):
            return n
    return None


def main():
    manifest = Path(sys.argv[1])
    pairs, traces, notes = aligned_rows(manifest)
    print("\n".join(notes))
    rows = []
    for oml, row in pairs:
        r = {k: float(row[k]) for k in ("idle1_start", "idle1_end", "load_start",
                                        "load_end", "idle2_start", "idle2_end", "t_op_s")}
        r.update(node=row["node"], run=row["run"], oml=oml)
        rows.append(r)

    runs = []
    for r in rows:
        t, p = traces[r["oml"]]
        p_idle, p_load, e = energy(t, p, r)
        added = p_load - p_idle
        idle1 = window(t, p, r["idle1_start"], r["idle1_end"]).mean()
        idle2 = window(t, p, r["idle2_start"], r["idle2_end"]).mean()
        load = window(t, p, r["load_start"], r["load_end"])
        third = len(load) // 3
        mid = (p_idle + p_load) / 2
        x = {"node": r["node"], "run": r["run"], "p_idle_mw": 1e3 * p_idle,
             "p_load_mw": 1e3 * p_load, "added_mw": 1e3 * added,
             "t_op_us": 1e6 * r["t_op_s"], "cycles": r["t_op_s"] * CPU_HZ,
             "energy_uj": 1e6 * e, "idle_drift": (idle2 - idle1) / added,
             "load_drift": (load[-third:].mean() - load[:third].mean()) / added,
             "step_up_s": step(t, p, r["load_start"], mid, True),
             "step_down_s": step(t, p, r["load_end"], mid, False)}
        for s in LOOPS_S:
            x[f"energy_uj_loop{s}"] = 1e6 * energy(t, p, r, loop_s=s)[2]
        for s in IDLES_S:
            x[f"energy_uj_idle{s}"] = 1e6 * energy(t, p, r, idle_s=s)[2]
        runs.append(x)

    table = "pilot_runs.csv" if manifest.name == "manifest.csv" else f"{manifest.stem}_runs.csv"
    with open(manifest.parent / table, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(runs[0]))
        w.writeheader()
        w.writerows(runs)

    print(f"trim {100 * TRIM:g} % at each end of each part, {len(runs)} runs on "
          f"{len({x['node'] for x in runs})} nodes")
    print("node run | P_idle mW, P_load mW, added mW | uJ | idle drift %, load drift % | "
          "step up s, step down s")
    for x in runs:
        print(f"{x['node']} {x['run']} | {x['p_idle_mw']:.2f}, {x['p_load_mw']:.2f}, "
              f"{x['added_mw']:.2f} | {x['energy_uj']:.4f} | {100 * x['idle_drift']:+.2f}, "
              f"{100 * x['load_drift']:+.2f} | {x['step_up_s']:+.3f}, {x['step_down_s']:+.3f}")

    t_op = np.array([x["t_op_us"] for x in runs])
    cyc = np.array([x["cycles"] for x in runs])
    print(f"\ntime of one action: {t_op.min():.4f} to {t_op.max():.4f} us "
          f"({cyc.min():.1f} to {cyc.max():.1f} cycles at 72 MHz)")
    steps = np.array([[x["step_up_s"], x["step_down_s"]] for x in runs])
    print(f"steps of the power trace minus manifest times, after the shift: "
          f"{np.nanmin(steps):+.3f} to {np.nanmax(steps):+.3f} s, "
          f"{int(np.isnan(steps).sum())} not found")
    for key in ("idle_drift", "load_drift"):
        v = 100 * np.array([x[key] for x in runs])
        print(f"{key.replace('_', ' ')}: {v.min():+.2f} to {v.max():+.2f} % of the added power")

    def spread(key):
        by_node = defaultdict(list)
        for x in runs:
            by_node[x["node"]].append(x[key])
        return components(by_node.values())

    mean, s_w, s_b = spread("energy_uj")
    s_tot = np.hypot(s_w, s_b)
    print(f"\nenergy of one action: mean {mean:.4f} uJ; sd within a node {s_w:.4f} "
          f"({100 * s_w / mean:.2f} %), between nodes {s_b:.4f} ({100 * s_b / mean:.2f} %), "
          f"one run on a new node {s_tot:.4f} ({100 * s_tot / mean:.2f} %)")
    node_means = [np.mean([x["energy_uj"] for x in runs if x["node"] == n])
                  for n in sorted({x["node"] for x in runs})]
    m_nodes, center = len(node_means), np.mean(node_means)
    half = stats.t.ppf(0.975, m_nodes - 1) * np.std(node_means, ddof=1) / np.sqrt(m_nodes)
    print(f"95 % interval over the {m_nodes} node means: [{center - half:.4f}, "
          f"{center + half:.4f}] uJ (+-{100 * half / center:.2f} %)")
    for key in ("p_idle_mw", "added_mw"):
        m, w_, b_ = spread(key)
        print(f"{key}: mean {m:.3f}, sd within a node {w_:.3f}, between nodes {b_:.3f}")

    print("\nshorter parts, cut out of the same runs: mean uJ | sd within, between nodes % | "
          "mean |change| from the full run %")
    for key, label in [(f"energy_uj_loop{s}", f"loop {s} s") for s in LOOPS_S] + \
                      [(f"energy_uj_idle{s}", f"idle {s} s") for s in IDLES_S]:
        m, w_, b_ = spread(key)
        change = np.mean([abs(x[key] - x["energy_uj"]) / x["energy_uj"] for x in runs])
        print(f"{label}: {m:.4f} | {100 * w_ / m:.2f}, {100 * b_ / m:.2f} | {100 * change:.2f}")

    print("\nnodes needed for a 95 % interval within the target (half-width / mean):")
    for k in (1, 2, 3):
        print(f"{k} run(s) per node: " + ", ".join(
            f"{100 * tg:g} % -> {nodes_needed(mean, s_w, s_b, k, tg)}" for tg in TARGETS))


if __name__ == "__main__":
    main()
