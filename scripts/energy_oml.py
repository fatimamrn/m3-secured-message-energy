"""Energy of one action from IoT-LAB power traces.

Method: in each run of the energy firmware the node
stays idle, runs the action in a loop without pause, then stays idle again. The idle
parts give the reference power and the loop gives the load power, on the same node and
in the same run. The energy of one action is (P_load - P_idle) x T_op, T_op being the
mean time of one action measured on the node: the delta power method of Gillot et al.
2026 (equation 1). Each part loses 5 % of its length at both ends (start and stop
transients, and the uncertainty on where each part starts); the result is also computed
with half and twice that trim to show that it does not depend on that choice. Over the
runs of one configuration: mean, standard deviation and 95 % confidence interval with
Student's t.

The times of the manifest come from the serial lines, put on the trace clock with an
offset measured over ssh, which is good to about one second (seen in the energy pilot
and in part B). So each trace is first put on its own power steps: the time
between the steps (where the power crosses half-way between idle and loop) and the loop
starts and ends of the manifest. The two clocks also drift, about 0.17 s per hour (part
B), so with at least 4 steps a straight line through these times is used (least
squares), and the median with fewer. Each step is read from its idle side: the first
sample past half-way coming from the idle part, before the loop for its start and after
it for its end, because a loop may pause for a few samples (seen in part A) and an
idle part does not. The line is not used, and said so, if the steps are
fewer than 2 or spread over more than 0.3 s around it (largest minus smallest distance).
The shift, the drift and the spread are printed.

Input: a CSV manifest with one line per run and the header
  config,run,oml,idle1_start,idle1_end,load_start,load_end,idle2_start,idle2_end,t_op_s,bytes
times in seconds on the clock of the power trace (idle2 may be left empty), t_op_s the
mean time of one action in seconds, bytes the message bytes of one action; more columns
(such as the node) are allowed. The interval treats the runs as independent, which holds
with one run per node (several runs on one node: scripts/energy_pilot.py).

With --runs-csv, the energy of each run (each line of the manifest) is also written, for
the analyses that keep the nodes apart (step T3: one link per sensor).

usage: python scripts/energy_oml.py <manifest.csv> [--csv out.csv] [--runs-csv runs.csv]
       [--trim 0.05] [--no-align]
"""
import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy import stats

TRIM = 0.05                     # dropped at each end of each part, unless --trim
MIN_SAMPLES = 30                # at 65.95 ms per sample, about 2 s
TIMES = ("idle1_start", "idle1_end", "load_start", "load_end", "idle2_start", "idle2_end")
STEP_WINDOW_S = 10              # where a step is looked for, around the time it is expected
MAX_STEP_SPREAD_S = 0.3         # about 4 samples: no shift if the steps spread more


def read_oml(path):
    """Time (s), power (W) of an IoT-LAB consumption .oml file; fields from its schema line.
    A line whose time or power does not read as a number, or whose number of fields is wrong,
    is left out (some files stored by IoT-LAB hold a NUL byte in place of one character, seen
    in radio files); their number is returned third."""
    fields, data, rows, broken = None, False, [], 0
    for line in Path(path).read_text(errors="replace").splitlines():
        if line.startswith("schema:") and "consumption" in line:
            fields = [f.split(":")[0] for f in line.split()[3:]]
        elif fields and not data and line.strip() == "":
            data = True
        elif data and line.strip():
            values = line.split("\t")[3:]
            try:
                if len(values) != len(fields):
                    raise ValueError
                rec = dict(zip(fields, values))
                rows.append((int(rec["timestamp_s"]) + int(rec["timestamp_us"]) / 1e6,
                             float(rec["power"])))
            except ValueError:
                broken += 1
    if not rows:
        raise ValueError(f"no consumption sample in {path}")
    arr = np.array(rows)
    return arr[:, 0], arr[:, 1], broken


def part(t, p, start, end, trim):
    """Power samples of one part, without trim x length at each end."""
    cut = (end - start) * trim
    sel = p[(t >= start + cut) & (t <= end - cut)]
    if len(sel) < MIN_SAMPLES:
        raise ValueError(f"only {len(sel)} samples between {start} and {end}")
    return sel


def run_energy(t, p, row, trim):
    idle = [part(t, p, float(row["idle1_start"]), float(row["idle1_end"]), trim)]
    if row.get("idle2_start"):
        idle.append(part(t, p, float(row["idle2_start"]), float(row["idle2_end"]), trim))
    p_idle = np.concatenate(idle).mean()
    p_load = part(t, p, float(row["load_start"]), float(row["load_end"]), trim).mean()
    return p_idle, p_load, (p_load - p_idle) * float(row["t_op_s"])


def step(t, p, when, mid, upward, before=STEP_WINDOW_S, after=STEP_WINDOW_S, last=False):
    """Time of the first sample past mid (above it if upward) between when - before and
    when + after, minus when (s); nan if the window does not start on the other side.
    With last, the window is read from its end: the time of the first sample of the run past
    mid that ends it, so a short return across mid before (a pause inside the loop) is not
    taken for the step; nan if the window does not end past mid."""
    sel = (t >= when - before) & (t <= when + after)
    past = p[sel] > mid if upward else p[sel] < mid
    if last:
        if not past.any() or past.all() or not past[-1]:
            return float("nan")
        return t[sel][len(past) - np.argmin(past[::-1])] - when
    if not past.any() or past[0]:
        return float("nan")
    return t[sel][np.argmax(past)] - when


def steps(t, p, row, trim):
    """Power steps at the start and at the end of the loop of one run, minus the manifest
    times (s). Each search stays within 90 % of the parts on both sides of the step, and
    within STEP_WINDOW_S, so it never reaches the next step. Both are read from the idle
    side: the loop may pause for a few samples (seen in part A), the idle part does not."""
    p_idle, p_load, _ = run_energy(t, p, row, trim)
    mid, up = (p_idle + p_load) / 2, p_load > p_idle
    l0, l1 = float(row["load_start"]), float(row["load_end"])
    idle1 = l0 - float(row["idle1_start"])
    idle2 = float(row["idle2_end"]) - l1 if row.get("idle2_start") else STEP_WINDOW_S
    w = lambda length: min(STEP_WINDOW_S, 0.9 * length)
    return [step(t, p, l0, mid, up, w(idle1), w(l1 - l0)),
            step(t, p, l1, mid, not up, w(l1 - l0), w(idle2), last=True)]


def trace_shift(t, p, rows, trim):
    """Correction that puts the manifest times of one trace on its power steps, as
    (t0, shift at t0, drift in s per s), with the number of steps found and their spread
    around the correction (largest minus smallest distance); no correction (shift 0) when
    the steps are fewer than 2 or spread over more than MAX_STEP_SPREAD_S."""
    found = []
    for row in rows:
        when = (float(row["load_start"]), float(row["load_end"]))
        found += [(w, s) for w, s in zip(when, steps(t, p, row, trim)) if np.isfinite(s)]
    if len(found) < 2:
        return (0.0, 0.0, 0.0), len(found), float("nan")
    a = np.array(found)
    t0 = a[:, 0].min()
    if len(a) >= 4:
        drift, shift = np.polyfit(a[:, 0] - t0, a[:, 1], 1)
    else:
        drift, shift = 0.0, float(np.median(a[:, 1]))
    res = a[:, 1] - (shift + drift * (a[:, 0] - t0))
    spread = float(res.max() - res.min())
    if spread > MAX_STEP_SPREAD_S:
        return (0.0, 0.0, 0.0), len(a), spread
    return (t0, float(shift), float(drift)), len(a), spread


def shifted(row, corr):
    """Copy of a manifest row with its times corrected by (t0, shift, drift)."""
    t0, shift, drift = corr
    out = dict(row)
    for k in TIMES:
        if row.get(k):
            v = float(row[k])
            out[k] = str(v + shift + drift * (v - t0))
    return out


def aligned_rows(manifest, align=True, trim=TRIM):
    """Manifest rows with their times put on the steps of their trace, the traces and one
    line per trace about the shift."""
    by_trace = defaultdict(list)
    with open(manifest, newline="") as f:
        for row in csv.DictReader(f):
            by_trace[Path(manifest).parent / row["oml"]].append(row)
    rows, traces, notes = [], {}, []
    for oml, group in by_trace.items():
        t, p, broken = read_oml(oml)
        traces[oml] = t, p
        if broken:
            notes.append(f"{oml.name}: {broken} broken lines left out")
        if align:
            corr, n, spread = trace_shift(t, p, group, trim)
            state = ("NOT used (fewer than 2 steps)" if n < 2 else
                     "NOT used (steps disagree)" if spread > MAX_STEP_SPREAD_S else "used")
            notes.append(f"{oml.name}: shift {corr[1]:+.3f} s, drift {3600 * corr[2]:+.3f} s per "
                         f"hour, from {n} steps, spread {spread:.3f} s, {state}")
        else:
            corr = (0.0, 0.0, 0.0)
        rows += [(oml, shifted(row, corr)) for row in group]
    return rows, traces, notes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest")
    parser.add_argument("--csv")
    parser.add_argument("--runs-csv")
    parser.add_argument("--trim", type=float, default=TRIM)
    parser.add_argument("--no-align", action="store_true")
    args = parser.parse_args()
    checks = (args.trim / 2, args.trim * 2)     # the result must not depend on the trim

    rows, traces, notes = aligned_rows(args.manifest, not args.no_align, args.trim)
    if not rows:
        sys.exit(f"no run in {args.manifest}")
    per_config = defaultdict(list)
    for oml, row in rows:
        t, p = traces[oml]
        p_idle, p_load, e_op = run_energy(t, p, row, args.trim)
        others = [run_energy(t, p, row, x)[2] for x in checks]
        per_config[row["config"]].append({
            "run": row["run"], "p_idle": p_idle, "p_load": p_load, "e_op": e_op,
            "trim_change": max(abs(o - e_op) for o in others) / abs(e_op) if e_op else 0.0,
            "bytes": int(row["bytes"]), "t_op": float(row["t_op_s"]),
        })

    if args.no_align:
        print("times of the manifest used as they are (--no-align)")
    if notes:
        print("\n".join(notes))
    out = []
    print(f"trim {100 * args.trim:g} % at each end of each part")
    print(f"config: runs | P_idle mW, P_load mW | time of one action us | energy of one action uJ: "
          f"mean, sd, 95 % CI | uJ per byte | largest change with a {100 * checks[0]:g} % or "
          f"{100 * checks[1]:g} % trim")
    for config, runs in per_config.items():
        e = np.array([r["e_op"] for r in runs]) * 1e6
        n = len(e)
        sd = e.std(ddof=1) if n > 1 else float("nan")
        half = stats.t.ppf(0.975, n - 1) * sd / np.sqrt(n) if n > 1 else float("nan")
        p_idle = np.mean([r["p_idle"] for r in runs]) * 1e3
        p_load = np.mean([r["p_load"] for r in runs]) * 1e3
        t_op = np.mean([r["t_op"] for r in runs]) * 1e6
        per_byte = e.mean() / runs[0]["bytes"] if runs[0]["bytes"] else float("nan")
        trim_change = max(r["trim_change"] for r in runs)
        print(f"{config}: {n} | {p_idle:.3f}, {p_load:.3f} | {t_op:.3f} | {e.mean():.3f}, {sd:.3f}, "
              f"[{e.mean() - half:.3f}, {e.mean() + half:.3f}] | {per_byte:.4f} | "
              f"{100 * trim_change:.2f} %")
        out.append({"config": config, "runs": n, "p_idle_mw": p_idle, "p_load_mw": p_load,
                    "t_op_us": t_op, "energy_uj_mean": e.mean(), "energy_uj_sd": sd,
                    "energy_uj_ci95_low": e.mean() - half, "energy_uj_ci95_high": e.mean() + half,
                    "energy_mj_per_packet": e.mean() / 1e3, "energy_uj_per_byte": per_byte,
                    "trim_change": trim_change})
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0]))
            w.writeheader()
            w.writerows(out)
    if args.runs_csv:
        with open(args.runs_csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["config", "run", "p_idle_mw", "p_load_mw", "t_op_us",
                                              "energy_uj", "trim_change"], lineterminator="\n")
            w.writeheader()
            for config, runs in per_config.items():
                for r in runs:
                    w.writerow({"config": config, "run": r["run"], "p_idle_mw": r["p_idle"] * 1e3,
                                "p_load_mw": r["p_load"] * 1e3, "t_op_us": r["t_op"] * 1e6,
                                "energy_uj": r["e_op"] * 1e6, "trim_change": r["trim_change"]})


if __name__ == "__main__":
    main()
