"""A message sent from STOP mode, measured as a whole, and what one wake-up costs in it, from
firmware/stop_loop.

measured  (P_woken - P_STOP) x period / messages per wake-up
loop      (P_loop - P_idle) x t_msg, the message above idle
awake     (P_idle - P_STOP) x t_msg, the CPU that cannot sleep during the message
wake-up   (measured - loop - awake) x messages per wake-up

A part is left out when its wake-ups come almost in step with the conversions of the INA226.
"""
import argparse
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from energy_oml import read_oml  # noqa: E402

TICKS = 16384
BATCH = {"R1": 1, "R2": 1, "R3": 4, "R4": 8}
FAST_HZ = 40                    # the parts that give E_wake
MIN_BEATS = 5
SEARCH_S = 6                    # where a power step is looked for around its serial time


def parts_of(serial):
    """Per node: the parts in order, with their serial start and end, and the idle part before each."""
    nodes = defaultdict(list)
    open_part, idle = {}, {}
    for line in Path(serial).read_text(errors="replace").splitlines():
        m = re.match(r"([\d.]+);(m3-\d+);sl;[^;]+;(idle|part|end|done)(?:;(.*))?$", line.strip())
        if not m:
            continue
        t, node, what, rest = float(m.group(1)), m.group(2), m.group(3), (m.group(4) or "").split(";")
        if what == "idle":
            idle[node] = t
        elif what == "part":
            open_part[node] = (t, rest)
        elif what == "end" and node in open_part:
            t0, head = open_part.pop(node)
            msgs, time, frames, noack, busy, lost, late = (int(x) for x in rest[5:12])
            nodes[node].append({"k": int(head[0]), "kind": head[1], "config": head[2], "hz": int(head[3]),
                                "run": int(head[4]), "start": t0, "end": t, "idle_start": idle.get(node, t0 - 5),
                                "messages": msgs, "time": time, "frames": frames, "no_ack": noack, "busy": busy,
                                "lost": lost, "late": late})
    return nodes


def align(t, p, parts):
    """Line (shift, drift) that puts the serial times on the steps of the trace, from the loops and
    the plain STOP parts, whose level is far from idle on one known side."""
    found = []
    idle = np.median(p)
    for q in parts:
        if q["kind"] == "W":
            continue
        inside = p[(t > q["start"] + 3) & (t < q["end"] - 3)]
        if len(inside) < 20:
            continue
        mid, up = (idle + np.median(inside)) / 2, np.median(inside) > idle
        # both steps read from the idle side: first sample past mid after the start, last one before the end
        near = (t >= q["start"] - SEARCH_S) & (t <= q["start"] + SEARCH_S)
        past = p[near] > mid if up else p[near] < mid
        if past.any() and not past[0]:
            found.append((q["start"], t[near][np.argmax(past)] - q["start"]))
        near = (t >= q["end"] - SEARCH_S) & (t <= q["end"] + SEARCH_S)
        past = p[near] > mid if up else p[near] < mid
        if past.any() and not past[-1]:
            found.append((q["end"], t[near][len(past) - 1 - np.argmax(past[::-1])] - q["end"]))
    a = np.array(found)
    keep = np.abs(a[:, 1] - np.median(a[:, 1])) < 0.6
    a = a[keep]
    t0 = a[0, 0]
    drift, shift = np.polyfit(a[:, 0] - t0, a[:, 1], 1)
    left = a[:, 1] - (shift + drift * (a[:, 0] - t0))
    return (t0, shift, drift), len(a), len(found), float(left.max() - left.min())


def level(t, p, start, end, line, trim):
    t0, shift, drift = line
    a, b = (x + shift + drift * (x - t0) for x in (start, end))
    cut = (b - a) * trim
    sel = p[(t >= a + cut) & (t <= b - cut)]
    if len(sel) < 30:
        raise ValueError(f"{len(sel)} samples only")
    return 1e3 * sel.mean()


def beats(t, hz, seconds):
    """How many times the wake-ups drift past the pairs of conversions of the INA226 (4 per sample)
    during a part. A period of n and a half pairs is safe: two wake-ups in a row cover both halves."""
    pair = (t[-1] - t[0]) / (len(t) - 1) / 4
    x = (TICKS // hz) / TICKS / pair
    return abs(x - round(x)) * hz * seconds


def interval(v):
    v = np.array(v, float)
    hw = stats.t.ppf(0.975, len(v) - 1) * v.std(ddof=1) / np.sqrt(len(v)) if len(v) > 1 else float("nan")
    return v.mean(), v.std(ddof=1) if len(v) > 1 else float("nan"), hw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--trim", type=float, default=0.05)
    ap.add_argument("--csv")
    args = ap.parse_args()
    out = Path(args.out)
    nodes = parts_of(out / "serial.log")
    offset = float((out / "clock.txt").read_text().split()[1])      # frontend minus real time, s
    for q in (q for parts in nodes.values() for q in parts):
        for k in ("start", "end", "idle_start"):
            q[k] -= offset
    rows = []
    for node, parts in sorted(nodes.items(), key=lambda x: int(x[0][3:])):
        t, p, broken = read_oml(out / "consumption" / f"{node.replace('-', '_')}.oml")
        line, n, seen, spread = align(t, p, parts)
        lost = sum(q["lost"] + q["no_ack"] + q["busy"] for q in parts)
        print(f"{node}: {len(parts)} parts, {broken} broken lines, shift {line[1]:+.3f} s, drift {3600 * line[2]:+.3f} s/h "
              f"from {n} of {seen} steps, spread {spread:.3f} s; frames without ACK, busy or lost: {lost}; "
              f"late alarms: {sum(q['late'] for q in parts)}")
        for q in parts:
            q["p"] = level(t, p, q["start"], q["end"], line, args.trim)
            q["p_idle"] = level(t, p, q["idle_start"], q["start"], line, 0.1)
        for run in sorted({q["run"] for q in parts}):
            mine = [q for q in parts if q["run"] == run]
            stop = np.mean([q["p"] for q in mine if q["kind"] == "S"])
            idle = np.mean([q["p_idle"] for q in mine])
            loops = {q["config"]: q for q in mine if q["kind"] == "L"}
            for q in (q for q in mine if q["kind"] == "W"):
                ref, b = loops[q["config"]], BATCH[q["config"].split()[-1]]
                t_msg = ref["time"] / ref["messages"]                       # ms
                loop = (ref["p"] - ref["p_idle"]) * t_msg                   # mW x ms = uJ
                awake = (idle - stop) * t_msg
                measured = (q["p"] - stop) * 1e3 * (TICKS // q["hz"]) / TICKS / b
                n_beats = beats(t, q["hz"], q["end"] - q["start"])
                rows.append({"node": node, "run": run, "config": q["config"], "hz": q["hz"], "messages_per_wake_up": b,
                             "p_stop_mw": stop, "p_idle_mw": idle, "p_woken_mw": q["p"], "t_loop_ms": t_msg,
                             "t_from_stop_ms": q["time"] / 1e3 / q["messages"], "measured_uj": measured,
                             "loop_uj": loop, "awake_uj": awake, "wake_up_uj": b * (measured - loop - awake),
                             "beats": n_beats, "kept": "yes" if n_beats >= MIN_BEATS else "no",
                             "lost": q["lost"] + ref["lost"]})
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows({k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()} for r in rows)
    out_of = sorted({(r["node"], r["hz"], float(round(r["beats"], 1))) for r in rows if r["kept"] == "no"})
    print(f"left out, wake-ups almost in step with the power monitor: {out_of or 'none'}")
    rows = [r for r in rows if r["kept"] == "yes"]

    def per_node(sel, value):
        d = defaultdict(list)
        for r in sel:
            d[r["node"]].append(value(r))
        return {n: float(np.mean(v)) for n, v in d.items()}

    e, sd, hw = interval(list(per_node([r for r in rows if r["hz"] == FAST_HZ], lambda r: r["wake_up_uj"]).values()))
    print(f"\nenergy of one wake-up that sends messages  {e:.3f} uJ  SD {sd:.3f}  +/- {hw:.3f} "
          f"(parts at {FAST_HZ} per second, {len(nodes)} nodes)")
    gap = interval(list(per_node(rows, lambda r: r["p_idle_mw"] - r["p_stop_mw"]).values()))
    print(f"gap idle - STOP on these nodes             {gap[0]:.3f} mW  +/- {gap[2]:.3f}")
    print("\nmessage from STOP | nodes | measured uJ (95 % half-width) | loop + awake + E_wake / b, uJ | measured over sum, % "
          "(95 % half-width; lowest to highest node) | wake-up in this part, uJ | message from STOP and in the loop, ms")
    for key in dict.fromkeys((r["config"], r["hz"]) for r in rows):
        sel = [r for r in rows if (r["config"], r["hz"]) == key]
        total = lambda r: r["loop_uj"] + r["awake_uj"] + e / r["messages_per_wake_up"]      # noqa: E731
        m = interval(list(per_node(sel, lambda r: r["measured_uj"]).values()))
        s = np.mean(list(per_node(sel, total).values()))
        d = list(per_node(sel, lambda r: 100 * (r["measured_uj"] / total(r) - 1)).values())
        w = interval(list(per_node(sel, lambda r: r["wake_up_uj"]).values()))
        long, short = (np.mean(list(per_node(sel, lambda r: r[k]).values())) for k in ("t_from_stop_ms", "t_loop_ms"))
        print(f"{key[0]} at {key[1]} per s | {len(d)} | {m[0]:.1f} ({m[2]:.1f}) | {s:.1f} | {np.mean(d):+.2f} "
              f"({interval(d)[2]:.2f}; {min(d):+.2f} to {max(d):+.2f}) | {w[0]:.1f} ({w[2]:.1f}) | {long:.3f} {short:.3f}")


if __name__ == "__main__":
    main()
