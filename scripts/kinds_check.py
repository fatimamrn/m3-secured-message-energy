"""Kinds test (after step T4 of the link tests): does the way a probe is sent change its delivery on
links near the receiver's sensitivity?

On the two links of m3-129 at -7 dBm, T3's frames got through more often than T2's probes
(try success 0.58 to 0.85 against a delivery of 0.43 to 0.76, also just before T3;
scripts/t4_outputs.py). The kinds test (firmware/link_traces built with
KINDS=1, scripts/run_traces_m3.sh with KINDS=1) sends three kinds of probes at -7 dBm,
taking turns within each 0.6 s cycle: "as T2" (the radio woken and its power set for each
probe, a fixed pattern of counting bytes), "random bytes" (the same with random bytes, as
a sealed message carries) and "awake x8" (random bytes, the radio woken once for 8 probes
sent back to back, as R4 sends its batch of 8 messages). From the traces.csv of
scripts/traces_check.py --labels "as T2,random bytes,awake x8", for each link and length:
- the delivery of each kind over the whole run;
- the difference between two kinds window by window (each window holds the three kinds,
  so the hour is the same for them), its mean and 95 % interval over the windows (t
  interval; the windows follow each other, so the interval is a little too narrow);
- T2's delivery at -7 dBm at the same time of day (out/link_traces.csv.gz of scripts/t4_outputs.py),
  to see whether the link is as it was then.
Rule fixed before the run, on the 104-byte frames of each
link, "awake x8" against "as T2": the way of sending matters if the mean difference is 0.05
or more in size and its interval does not hold 0; it does not if the interval lies within
-0.05 to +0.05; otherwise the test cannot tell. "random bytes" against "as T2" says whether the
content matters, "awake x8" against "random bytes" whether waking the radio does.

usage: python scripts/kinds_check.py <results folder>
"""
import csv
import gzip
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
T2_TRACES = ROOT / "out/link_traces.csv.gz"
KINDS = ("as T2", "random bytes", "awake x8")
LENGTHS = ("40 B", "104 B")
PAIRS = ((1, 0, "content (random bytes - as T2)"), (2, 1, "waking (awake x8 - random bytes)"),
         (2, 0, "both (awake x8 - as T2)"))
# frontend minus real clock after the T3 rounds (their clock.txt: -223.5 and -223.7 s),
# just before the kinds test; only used to find the same time of day in T2, so a few seconds do not matter
FRONTEND_MINUS_REAL_S = -223.6
SAME_TIME_S = 1800
LOCAL = ZoneInfo("Europe/Paris")
EFFECT = 0.05


def time_of_day(t):
    d = datetime.fromtimestamp(t, tz=LOCAL)
    return d.hour * 3600 + d.minute * 60 + d.second


def main():
    folder = Path(sys.argv[1])
    win = defaultdict(dict)             # (sensor, gateway, length, window start) -> kind -> (expected, received)
    meta = {}
    with open(folder / "traces.csv", newline="") as f:
        for r in csv.DictReader(f):
            if r["power"] not in KINDS:
                sys.exit(f"kind {r['power']!r} unknown: traces_check.py --labels \"{','.join(KINDS)}\"?")
            key = (f"m3-{r['sensor']}", f"m3-{r['gateway']}", r["length"], float(r["window_start"]))
            win[key][KINDS.index(r["power"])] = (int(r["expected"]), int(r["received"]))
            meta[key[:2]] = (r["metres"], r["channel"])
    t2 = defaultdict(list)
    if T2_TRACES.exists():
        with gzip.open(T2_TRACES, "rt", newline="") as f:
            for r in csv.DictReader(f):
                t2[(r["sensor"], r["gateway"])].append(r)

    for link in sorted(meta):
        times = [k[3] - FRONTEND_MINUS_REAL_S for k in win if k[:2] == link]
        lo, hi = min(times), max(times)
        print(f"== {link[0]} -> {link[1]} ({meta[link][0]} m, channel {meta[link][1]}): "
              f"{datetime.fromtimestamp(lo, tz=LOCAL):%d/%m %H:%M} to {datetime.fromtimestamp(hi, tz=LOCAL):%H:%M}")
        tod_lo, tod_hi = time_of_day(lo) - SAME_TIME_S, time_of_day(hi) + SAME_TIME_S
        for length in LENGTHS:
            keys = sorted(k for k in win if k[:2] == link and k[2] == length)
            total = [[0, 0] for _ in KINDS]
            for k in keys:
                for i, (e, g) in win[k].items():
                    total[i][0] += e
                    total[i][1] += g
            deliv = [g / e if e else float("nan") for e, g in total]
            ln = length.replace(" ", "")
            same = [r for r in t2.get(link, []) if tod_lo <= time_of_day(float(r["start_unix"])) <= tod_hi]
            sent = sum(int(r[f"sent_-7dBm_{ln}"]) for r in same)
            got = sum(int(r[f"received_-7dBm_{ln}"]) for r in same)
            t2_text = f"{got / sent:.3f} ({len(same)} windows)" if sent else "none"
            print(f"{length}: windows {len(keys)}; delivery " + ", ".join(
                f"{KINDS[i]} {deliv[i]:.3f} ({total[i][0]} sent)" for i in range(len(KINDS)))
                  + f"; T2 at -7 dBm at the same time of day: {t2_text}")
            for b, a, name in PAIRS:
                d = np.array([win[k][b][1] / win[k][b][0] - win[k][a][1] / win[k][a][0] for k in keys
                              if a in win[k] and b in win[k] and win[k][a][0] and win[k][b][0]])
                if len(d) < 2:
                    print(f"  {name}: too few windows")
                    continue
                half = stats.t.ppf(0.975, len(d) - 1) * d.std(ddof=1) / np.sqrt(len(d))
                m = d.mean()
                text = f"  {name}: {m:+.3f} (95 % interval {m - half:+.3f} to {m + half:+.3f}, {len(d)} windows)"
                if b == 2 and a == 0 and length == "104 B":
                    if abs(m) >= EFFECT and (m - half > 0 or m + half < 0):
                        verdict = "the way of sending matters"
                    elif -EFFECT < m - half and m + half < EFFECT:
                        verdict = "the way of sending does not matter"
                    else:
                        verdict = "the test cannot tell"
                    text += f" -> {verdict}"
                print(text)


if __name__ == "__main__":
    main()
