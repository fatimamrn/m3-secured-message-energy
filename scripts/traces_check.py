"""Checks and traces of the link quality measurement (link tests T1 and T2).

From traces.log (serial output of the nodes, as recorded on the IoT-LAB frontend by
serial_aggregator: "time;node;text") and pairs_channels.txt (one link per line: sensor,
gateway, metres, target, channel; a sensor may be heard by several gateways on its
channel) of a results folder of scripts/run_traces_m3.sh:
- for each link, TX power and frame length: probes handed to the radio by the sensor and
  the ones CSMA-CA could not send (its summaries), probes received by the gateway,
  delivery ratio = received / (sent - not sent), RSSI and LQI of the received probes;
- the same in windows over time (traces.csv), each made of --summaries consecutive
  summaries of the sensor (10 s each by default): a probe's sequence number counts the
  probes sent before it, so the probes sent in a window are those whose number lies
  between the totals of its first and last summaries, whenever they arrive;
- the class of each link at 0 dBm on the whole run (links.csv): intermediate links deliver
  between 10 and 90 % of their frames (Srinivasan et al. 2010, doi:10.1145/1689239.1689246),
  good ones 90 % or more, poor ones 10 % or less; the worse of the two lengths counts;
- restarts and kernel panics. A sensor that restarts counts and numbers its probes from
  zero again, so each of its starts is counted on its own: a probe belongs to the last
  start of its sensor up to 5 s after it (the lines of two nodes may come a few ms out of
  order: in T1 a gateway's first probe came 2 ms before its sensor's start line; a new
  start comes after the 20 s warm-up, so well after the last probe of the start before).
  A gateway that restarts misses the probes sent meanwhile, which count as lost. Panics
  are listed with their time from the first start of a sensor (in T1, three gateways
  panicked at their first boot after flashing, then started again).
The log is read line by line and the probes kept in compact arrays, so that a 24-hour run
(about 15 million lines, T2) fits in memory; a last line without its end of line (the
experiment ended while it was being written) is left out.
Powers: 0 = R1 (+3 dBm), 1 = R2 and R3 (0 dBm), 2 = R4 (-7 dBm); lengths: 0 = 40 bytes
(sealed small message), 1 = 104 bytes (whole frame: sealed medium message, or a fragment
of a large one). In the kinds test (firmware/link_traces built with KINDS=1) the three
powers are three kinds of probes at -7 dBm, named with --labels; the "class at 0 dBm" is
then that of the second kind, and means nothing (scripts/kinds_check.py compares them).

usage: python scripts/traces_check.py <results folder> [--summaries 6] [--labels a,b,c]
"""
import argparse
import csv
import re
from array import array
from collections import defaultdict
from pathlib import Path

import numpy as np

POWERS = ("+3 dBm", "0 dBm", "-7 dBm")
LENGTHS = ("40 B", "104 B")
COMBOS = [(p, l) for p in range(3) for l in range(2)]     # index p * 2 + l
TIME = re.compile(r"^\d+(\.\d+)?$")
START_MARGIN_S = 5.0


def node_id(name):
    return int(name.split("-")[1].split(".")[0])


class Frames:
    """Probes received by one gateway, in arrival order."""

    def __init__(self):
        self.t, self.p, self.l = array("d"), array("b"), array("b")
        self.seq, self.rssi, self.lqi = array("q"), array("h"), array("h")

    def numpy(self):
        cols = (self.t, self.p, self.l, self.seq, self.rssi, self.lqi)
        return tuple(np.frombuffer(c, dtype=c.typecode) if len(c) else np.zeros(0, dtype=c.typecode)
                     for c in cols)


def main():
    global POWERS
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--summaries", type=int, default=6)
    parser.add_argument("--labels", help="three names, comma-separated, for the three probe kinds "
                        "of the kinds test (firmware/link_traces built with KINDS=1) instead of the powers")
    args = parser.parse_args()
    if args.labels:
        POWERS = tuple(x.strip() for x in args.labels.split(","))
        if len(POWERS) != 3 or not all(POWERS):
            parser.error("--labels needs three names")
    folder = Path(args.folder)
    span = args.summaries

    # one link per line; a sensor may be heard by several gateways, a gateway hears one sensor
    links = {}                                  # gateway -> (sensor, metres, target, channel)
    for line in (folder / "pairs_channels.txt").read_text().split("\n"):
        if line.strip():
            s, g, d, t, ch = line.split()
            links[int(g)] = (int(s), float(d), float(t), int(ch))
    sensors = {s for s, *_rest in links.values()}

    starts = {}                 # sensor -> [[time probing started, [(time, {combo: (sent, busy)})]]]
    frames = {}                 # gateway -> Frames
    banners = defaultdict(list)                 # node -> times of its boot banner
    panics = defaultdict(list)                  # node -> times of its kernel panics
    ready, dropped, errors, broken, cut, orphan = set(), 0, [], 0, 0, 0
    ids = {}
    with open(folder / "traces.log", encoding="utf-8", errors="replace") as log:
        for line in log:
            if not line.endswith("\n"):
                cut += 1
                continue
            f = line.strip().split(";", 2)
            if len(f) < 3 or not TIME.match(f[0]) or not f[1].startswith("m3-"):
                continue
            node = ids.get(f[1])
            if node is None:
                node = ids[f[1]] = node_id(f[1])
            t, text = float(f[0]), f[2].split(";")
            if text[0] == "error":
                errors.append(f"m3-{node}: {';'.join(text)}")
                continue
            if "link traces " in f[2]:
                banners[node].append(t)
            elif "kernel panic" in f[2]:
                panics[node].append(t)
            try:
                if text[0] == "ts" and node in sensors:
                    if text[2] == "start":
                        starts.setdefault(node, []).append([t, []])
                    elif text[2] == "sum" and len(text) == 4 + len(COMBOS):
                        counts = [tuple(int(x) for x in c.split(",")) for c in text[4:]]
                        if any(len(c) != 2 for c in counts):
                            raise ValueError
                        if node in starts:
                            starts[node][-1][1].append((t, dict(zip(COMBOS, counts))))
                        else:
                            orphan += 1
                elif text[0] == "tg" and node in links:
                    if text[1] == "ready":
                        ready.add(node)
                    elif text[1] == "dropped":
                        dropped += int(text[2])
                    elif len(text) == 6:
                        p, l, seq, rssi, lqi = (int(x) for x in text[1:])
                        if not (0 <= p < 3 and 0 <= l < 2 and 0 <= seq < 2 ** 32
                                and -32768 <= rssi < 32768 and 0 <= lqi < 256):
                            raise ValueError
                        fr = frames.get(node)
                        if fr is None:
                            fr = frames[node] = Frames()
                        fr.t.append(t)
                        fr.p.append(p)
                        fr.l.append(l)
                        fr.seq.append(seq)
                        fr.rssi.append(rssi)
                        fr.lqi.append(lqi)
            except (ValueError, IndexError):
                broken += 1

    # each probe given to the last start of its sensor up to START_MARGIN_S after it
    # (-1: before the first start, left out)
    empty = Frames().numpy()
    probes, early = {}, 0
    for g, (s, *_rest) in links.items():
        t, p, l, seq, rssi, lqi = frames[g].numpy() if g in frames else empty
        if s in starts:
            edges = np.array([b[0] for b in starts[s]]) - START_MARGIN_S
            run = np.searchsorted(edges, t, side="right") - 1
        else:
            run = np.full(len(t), -1)
        early += int(np.sum(run < 0))
        probes[g] = (run, p, l, seq, rssi, lqi)

    print(f"links {len(links)}, sensors {len(sensors)}, gateways ready {len(ready)}, sensors "
          f"started {len(starts)}, lines left out as broken {broken}, frames dropped in a "
          f"gateway ring {dropped}, error lines {len(errors)}")
    for e in errors[:10]:
        print("  " + e)
    # restarts after the probes started, and panics, in seconds from the first start
    first = min((b[0][0] for b in starts.values()), default=0.0)
    ref = {s: b[0][0] for s, b in starts.items()}
    ref.update({g: starts[s][0][0] for g, (s, *_rest) in links.items() if s in starts})
    late = sorted((x, n) for n, b in banners.items() if n in ref for x in b if x > ref[n])
    print("restarts after the probes started: "
          + ("; ".join(f"m3-{n} ({'sensor' if n in sensors else 'gateway'}) at {x - first:+.0f} s"
                       for x, n in late) or "none"))
    print("kernel panics (from the first start): "
          + ("; ".join(f"m3-{n} at {x - first:+.0f} s" for x, n in sorted((x, n) for n, b in panics.items()
                                                                       for x in b)) or "none"))
    again = {s: len(b) for s, b in starts.items() if len(b) > 1}
    if again:
        print("sensors started more than once, each start counted on its own: "
              + ", ".join(f"m3-{s} {k} starts" for s, k in sorted(again.items())))
    print(f"left out: probes before their sensor's first start {early}, summaries before any "
          f"start {orphan}, last line cut {cut}")

    print("\nlink (sensor gateway, metres, channel) | power | length | sent | not sent (CSMA) | "
          "received | delivery % | RSSI dBm mean (sd, lowest, highest) | LQI mean (lowest) | "
          "repeated seq")
    rows = []
    for g, (s, d, target, ch) in sorted(links.items(), key=lambda x: (x[1][2], x[1][1], x[0])):
        runs = [(i, b[1]) for i, b in enumerate(starts.get(s, [])) if b[1]]
        if not runs:
            print(f"m3-{s} m3-{g}: no summary from the sensor")
            continue
        run, p, l, seq, rssi, lqi = probes[g]
        # for each start, the probes sent before its last summary, by sequence number: the
        # arrival times come from two nodes' serial lines and may be a few ms out of order
        keep = np.zeros(len(seq), dtype=bool)
        sent = {c: 0 for c in COMBOS}
        busy = {c: 0 for c in COMBOS}
        unique = {c: 0 for c in COMBOS}
        for i, sums in runs:
            last = sums[-1][1]
            total = sum(n for n, _ in last.values())
            mine = (run == i) & (seq < total)
            keep |= mine
            for c in COMBOS:
                sent[c] += last[c][0]
                busy[c] += last[c][1]
                unique[c] += len(np.unique(seq[mine & (p == c[0]) & (l == c[1])]))
        for c in COMBOS:
            got = keep & (p == c[0]) & (l == c[1])
            n_got, n_unique = int(got.sum()), unique[c]
            r = rssi[got].astype(float)
            q = lqi[got].astype(float)
            ratio = 100 * n_unique / (sent[c] - busy[c]) if sent[c] > busy[c] else float("nan")
            print(f"m3-{s} m3-{g} {d:.1f} m ch{ch} | {POWERS[c[0]]} | {LENGTHS[c[1]]} | {sent[c]} | "
                  f"{busy[c]} | {n_unique} | {ratio:.2f} | "
                  + (f"{r.mean():.1f} ({r.std():.1f}, {r.min():.0f}, {r.max():.0f}) | "
                     f"{q.mean():.0f} ({q.min():.0f})" if n_got else "- | -")
                  + f" | {n_got - n_unique}")
            rows.append((s, g, d, ch, c[0], c[1], sent[c], busy[c], n_unique, ratio))

    # windows over time: groups of consecutive summaries of one start, the probes of a window
    # found by their sequence numbers (total sent at its first summary, up to the total at its
    # last), each probe counted once, at its first arrival
    out = []
    nc = len(COMBOS)
    for g, (s, d, target, ch) in sorted(links.items(), key=lambda x: (x[1][0], x[0])):
        run, p, l, seq, rssi, lqi = probes[g]
        for i, (t_start, sums) in enumerate(starts.get(s, [])):
            marks = [(t_start, {c: (0, 0) for c in COMBOS})] + sums
            nw = len(range(0, len(marks) - span, span))
            if not sums or nw == 0:
                continue
            totals = np.array([sum(n for n, _ in c.values()) for _, c in marks], dtype=np.int64)
            mine = run == i
            numbers, at = np.unique(seq[mine], return_index=True)
            combo = p[mine][at].astype(np.int64) * 2 + l[mine][at]
            window = np.searchsorted(totals[0:nw * span + 1:span], numbers, side="right") - 1
            inside = (window >= 0) & (window < nw)
            key = window[inside] * nc + combo[inside]
            count = np.bincount(key, minlength=nw * nc)
            rsum = np.bincount(key, weights=rssi[mine][at][inside].astype(float), minlength=nw * nc)
            for j in range(nw):
                (t0, c0), (t1, c1) = marks[j * span], marks[(j + 1) * span]
                for ci, (pp, ll) in enumerate(COMBOS):
                    expected = (c1[(pp, ll)][0] - c1[(pp, ll)][1]) - (c0[(pp, ll)][0] - c0[(pp, ll)][1])
                    n = int(count[j * nc + ci])
                    out.append({"sensor": s, "gateway": g, "metres": d, "channel": ch,
                                "power": POWERS[pp], "length": LENGTHS[ll], "window_start": t0,
                                "window_s": round(t1 - t0, 1), "expected": expected,
                                "received": n,
                                "delivery": n / expected if expected > 0 else float("nan"),
                                "rssi_mean": float(rsum[j * nc + ci] / n) if n else float("nan")})
    if out:
        with open(folder / "traces.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(out)
        ratios = [r["delivery"] for r in out if r["delivery"] == r["delivery"]]
        print(f"\ntraces.csv: {len(out)} windows of {span} summaries; delivery per "
              f"window from {100 * min(ratios):.1f} to {100 * max(ratios):.1f} %")
    over = [r for r in rows if r[9] == r[9] and r[9] > 100.0]
    print(f"delivery above 100 % (counting error): {len(over)}")

    # link classes on the whole run: intermediate links deliver between 10 and 90 % of
    # their frames (Srinivasan et al. 2010); here good is 90 % or more, poor 10 % or less
    def kind(ratio):
        return "?" if ratio != ratio else "good" if ratio >= 90 else "poor" if ratio <= 10 else "intermediate"
    table = defaultdict(dict)
    for s, g, d, ch, p, l, sent, busy, got, ratio in rows:
        table[(s, g, d, ch)][(p, l)] = ratio
    print("\nlink classes (delivery % on the whole run, 40 B / 104 B frames)")
    print("link (sensor gateway, metres, channel) | " + " | ".join(POWERS) + " | class at 0 dBm")
    classes = []
    for (s, g, d, ch), r in sorted(table.items(), key=lambda x: (x[0][0], x[0][2])):
        cells = [f"{r[(p, 0)]:.1f} / {r[(p, 1)]:.1f}" for p in range(3)]
        k = kind(min(r[(1, 0)], r[(1, 1)]))
        print(f"m3-{s} m3-{g} {d:.1f} m ch{ch} | " + " | ".join(cells) + f" | {k}")
        classes.append({"sensor": s, "gateway": g, "metres": d, "channel": ch,
                        **{f"delivery_{POWERS[p].replace(' ', '')}_{LENGTHS[l].replace(' ', '')}": r[(p, l)]
                           for p, l in COMBOS},
                        "class_0dBm": k})
    if classes:
        with open(folder / "links.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(classes[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(classes)
        n = defaultdict(int)
        for c in classes:
            n[c["class_0dBm"]] += 1
        print("links at 0 dBm: " + ", ".join(f"{k} {v}" for k, v in sorted(n.items())))


if __name__ == "__main__":
    main()
