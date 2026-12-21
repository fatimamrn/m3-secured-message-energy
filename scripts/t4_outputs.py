"""Step T4 of the link tests: what is needed to give a message its cost on links of every
quality, hour by hour, and the check of the cost model of scripts/link_cost.py.

Reads the results of T2 (folder T2 below: traces.csv, links.csv) and of the T3 rounds
(folders T3: t3_loops.csv, manifest.csv), the cost table of part A and the parts of part
B (data/costs.csv, data/costs_parts.csv), and writes to out/:
1. link_traces.csv.gz: the windows of T2 (the 24 links of T1 for 24
   hours, windows of 6 summaries of 10 s, about a minute), one line per link and window,
   the six probe kinds side by side: TX power +3, 0 and -7 dBm (settings R1, R2 and R3,
   R4) and frames of 40 bytes (a sealed small message) and 104 bytes (a sealed medium
   message, or a fragment of a large one); for each, the probes sent (those CSMA-CA
   refused taken out), the probes received and their mean RSSI. Times on the real clock:
   the serial lines carry the frontend's clock, which was 219.3 to 223.7 s behind the
   PC's around T2 (clock.txt of the T3 folders, read before, between and after the
   rounds), so the windows are moved by FRONTEND_MINUS_REAL_S and are right within
   about 2 s; local time of Grenoble (Europe/Paris) and its hour.
2. link_hourly.csv: per link, power, frame length and hour of the day,
   the delivery over the windows of that hour, the spread of the windows (10th, 50th and
   90th percentiles of their delivery) and the mean RSSI.
3. radio_try_costs.csv: the cost of one try (scripts/link_cost.py) for
   each radio setting and frame length, from the T3 loops on perfect links (no frame
   without ACK and a time per message within 0.5 % of the fastest loop of the
   configuration, so no retransmission) and on dead links (every frame without ACK after
   its 5 tries: one frame tried 5 times per message). Each node counts once (the mean of
   its loops), then the mean over the nodes.
   - 40-byte frames (small messages, one frame): perfect E_p = C + e_ok, dead
     E_d = C + 5 e_fail. A failed try waits 864 us for its ACK, a good one gets it in
     544 us; with e_ok = e_fail (the 104-byte frames show them within a few percent),
     e = (E_d - E_p) / 4.
   - 104-byte frames: on a perfect link a large message (13 fragments of 100 or 101
     payload bytes) and a medium one (one frame of 104 bytes) differ by the sealing of
     1224 against 80 bytes (part B, Ascon-AEAD128 of P2) and 12 frames:
     e_ok = (E_large - E_medium - dE_sealing) / 12, on the nodes with perfect loops of
     both classes; on a dead link a medium message costs E_medium - e_ok + 5 e_fail. The
     dead large message (its first fragment tried 5 times) is left to check them.
   Times the same way, with the sealing times of part B. The perfect-link and dead-link
   values of each configuration (energy, time, nodes, loops) go to t3_reference.csv.
4. link_cost_check.csv: the model against the T3 loops,
   (a) on the links in between (some frames without ACK, not all), with each loop's own
       try success p (from its frames without ACK, scripts/t3_check.py) and the T3
       perfect-link values: the model alone. Only loops with at least MIN_NO_ACK frames
       without ACK: below, q is known within more than a third and one burst of losses
       (5 tries failing together, which independent tries make very rare) decides it;
       those loops are listed with their time against the perfect link's;
   (b) on every loop of the two T3 rounds (links of T2), with p from the T2 windows of the
       same link at the same time of day one day before (+-15 min), the cost of each
       window averaged, and the cost table of part A: the model fed with day-old traces.
       Round 1 started when T2 ended, so that time of day falls in T2's first
       hours; p from T2's last 30 minutes, just before round 1, is given too. For the
       loops with few or no frames without ACK, p from T3 is printed as it is (or 1).
The checks are printed (scripts/t4_outputs.py > out/t4_check.txt).

usage: python scripts/t4_outputs.py
"""
import csv
import gzip
import io
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import link_cost as lc  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# results folders of the link tests: T2 from scripts/run_traces_m3.sh, the T3 rounds from
# scripts/run_t3_m3.sh (SUFFIX=_round1, _round2 and _test); set them to your own folders
T2 = ROOT / "results/traces_m3_t2"
T3 = [ROOT / f"results/t3_m3_{name}" for name in ("round1", "round2", "test")]
COSTS = ROOT / "data/costs.csv"
PARTS = ROOT / "data/costs_parts.csv"
HEADER = ROOT / "firmware/common/msg_params/msg_params.h"
OUT_TRACES = ROOT / "out/link_traces.csv.gz"
OUT_HOURLY = ROOT / "out/link_hourly.csv"
OUT_TRIES = ROOT / "out/radio_try_costs.csv"
OUT_CHECK = ROOT / "out/link_cost_check.csv"
OUT_REF = ROOT / "out/t3_reference.csv"

FRONTEND_MINUS_REAL_S = -221.5
LOCAL = ZoneInfo("Europe/Paris")
POWERS = ("+3dBm", "0dBm", "-7dBm")
LENGTHS = ("40B", "104B")
CLASSES = ("small", "medium", "large")
PROFILE = "P2"                  # the profile of the T3 firmware (Ascon-AEAD128)
PERFECT_TIME = 1.005            # a perfect loop is within 0.5 % of the fastest one
SAME_TIME_S = 900               # T2 windows taken around the same time of day
MIN_NO_ACK = 10                 # frames without ACK needed to read p from them (check a)
LAST_S = 1800                   # T2's last minutes, compared too (check b)
DAY_S = 86400
NAN = float("nan")


def finite(x):
    return x == x and abs(x) != float("inf")


def write_csv(path, rows, digits, gz=False):
    """rows of dicts; digits: column -> decimals kept (other floats as they are)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    out = [{k: (round(v, digits[k]) if k in digits and isinstance(v, float) and finite(v) else v)
            for k, v in r.items()} for r in rows]
    if gz:
        # no file name and no time in the gzip header: the same rows give the same bytes
        with open(path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as z, \
                io.TextIOWrapper(z, encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(out)
    else:
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(out)


def check_settings():
    text = HEADER.read_text()
    for s, (power, batch) in lc.SETTINGS.items():
        dbm = int(re.search(rf"#define MSG_RADIO_{s}_DBM\s+(-?\d+)", text).group(1))
        b = int(re.search(rf"#define MSG_RADIO_{s}_BATCH\s+(\d+)", text).group(1))
        name = f"{dbm:+d}dBm" if dbm else "0dBm"
        if (name, b) != (power, batch):
            sys.exit(f"{s}: {name} batch {b} in msg_params.h, {power} batch {batch} in link_cost.py")


# ---------------------------------------------------------------------------- T2 traces
def read_t2():
    links = {}
    with open(T2 / "links.csv", newline="") as f:
        for r in csv.DictReader(f):
            links[(r["sensor"], r["gateway"])] = r
    windows = {}
    with open(T2 / "traces.csv", newline="") as f:
        for r in csv.DictReader(f):
            key = (r["sensor"], r["gateway"], r["window_start"])
            w = windows.setdefault(key, {"sensor": r["sensor"], "gateway": r["gateway"],
                                         "metres": r["metres"], "channel": r["channel"],
                                         "frontend": float(r["window_start"]),
                                         "window_s": float(r["window_s"]), "combos": {}})
            c = (r["power"].replace(" ", ""), r["length"].replace(" ", ""))
            if c in w["combos"] or float(r["window_s"]) != w["window_s"]:
                sys.exit(f"T2 window {key} {c}: twice, or two lengths")
            w["combos"][c] = (int(r["expected"]), int(r["received"]), float(r["rssi_mean"]))
    rows = []
    for w in windows.values():
        if len(w["combos"]) != len(POWERS) * len(LENGTHS):
            sys.exit(f"T2 window of m3-{w['sensor']} m3-{w['gateway']} at {w['frontend']}: "
                     f"{len(w['combos'])} probe kinds")
        t = w["frontend"] - FRONTEND_MINUS_REAL_S
        local = datetime.fromtimestamp(t, tz=LOCAL)
        row = {"sensor": f"m3-{w['sensor']}", "gateway": f"m3-{w['gateway']}", "metres": w["metres"],
               "channel": w["channel"], "class_0dBm": links[(w["sensor"], w["gateway"])]["class_0dBm"],
               "start_unix": t, "start_local": local.isoformat(timespec="seconds"),
               "hour": local.hour, "window_s": w["window_s"]}
        for p in POWERS:
            for ln in LENGTHS:
                sent, got, rssi = w["combos"][(p, ln)]
                row[f"sent_{p}_{ln}"] = sent
                row[f"received_{p}_{ln}"] = got
                row[f"rssi_{p}_{ln}"] = rssi if got else NAN
        rows.append(row)
    rows.sort(key=lambda r: (int(r["sensor"][3:]), int(r["gateway"][3:]), r["start_unix"]))
    return rows, links


def check_traces(rows, links):
    print(f"== 1. link traces: {len(rows)} lines (link x window), {len({(r['sensor'], r['gateway']) for r in rows})} links")
    print(f"times: serial times (frontend clock) {-FRONTEND_MINUS_REAL_S:+.1f} s; first window "
          f"{min(r['start_local'] for r in rows)}, last {max(r['start_local'] for r in rows)} (Europe/Paris)")
    by_link = defaultdict(list)
    for r in rows:
        by_link[(r["sensor"], r["gateway"])].append(r)
    counts = sorted({len(v) for v in by_link.values()})
    gaps = []
    for k, v in by_link.items():
        t = np.array([r["start_unix"] for r in v])
        d = np.diff(t)
        gaps.append((d.max(), k, (d > 1.5 * np.median(d)).sum(), np.median(d)))
    worst = max(gaps)
    print(f"windows per link: {', '.join(map(str, counts))}; median step "
          f"{np.median([g[3] for g in gaps]):.1f} s; longest step {worst[0]:.1f} s ({worst[1][0]} {worst[1][1]}); "
          f"steps longer than 1.5 times the median: {sum(g[2] for g in gaps)}")
    over = sum(1 for r in rows for p in POWERS for ln in LENGTHS if r[f"received_{p}_{ln}"] > r[f"sent_{p}_{ln}"])
    empty = sum(1 for r in rows for p in POWERS for ln in LENGTHS if r[f"sent_{p}_{ln}"] == 0)
    print(f"probe kinds with more received than sent: {over}; with nothing sent: {empty}")
    # totals of the windows against the whole-run delivery of links.csv (the windows leave
    # out the probes after the last whole window)
    diffs = []
    for (s, g), v in by_link.items():
        ref = links[(s[3:], g[3:])]
        for p in POWERS:
            for ln in LENGTHS:
                sent = sum(r[f"sent_{p}_{ln}"] for r in v)
                got = sum(r[f"received_{p}_{ln}"] for r in v)
                diffs.append((abs(100 * got / sent - float(ref[f"delivery_{p}_{ln}"])), s, g, p, ln))
    d = max(diffs)
    print(f"delivery of the windows summed against links.csv (whole run): largest difference "
          f"{d[0]:.3f} points ({d[1]} {d[2]} {d[3]} {d[4]}), mean {np.mean([x[0] for x in diffs]):.4f}")


def hourly(rows):
    acc = defaultdict(lambda: {"sent": 0, "got": 0, "rssi": 0.0, "ratios": []})
    meta = {}
    for r in rows:
        meta[(r["sensor"], r["gateway"])] = (r["metres"], r["channel"])
        for p in POWERS:
            for ln in LENGTHS:
                a = acc[(r["sensor"], r["gateway"], p, ln, r["hour"])]
                sent, got = r[f"sent_{p}_{ln}"], r[f"received_{p}_{ln}"]
                a["sent"] += sent
                a["got"] += got
                if got:
                    a["rssi"] += r[f"rssi_{p}_{ln}"] * got
                if sent:
                    a["ratios"].append(got / sent)
    out = []
    order = lambda k: (int(k[0][3:]), int(k[1][3:]), POWERS.index(k[2]), LENGTHS.index(k[3]), k[4])
    for k in sorted(acc, key=order):
        a = acc[k]
        q = np.percentile(a["ratios"], [10, 50, 90]) * 100 if a["ratios"] else [NAN] * 3
        out.append({"sensor": k[0], "gateway": k[1], "metres": meta[k[:2]][0], "channel": meta[k[:2]][1],
                    "power": k[2], "length": k[3], "hour": k[4], "windows": len(a["ratios"]),
                    "sent": a["sent"], "received": a["got"],
                    "delivery_pct": 100 * a["got"] / a["sent"] if a["sent"] else NAN,
                    "window_p10_pct": float(q[0]), "window_p50_pct": float(q[1]), "window_p90_pct": float(q[2]),
                    "rssi_mean_dbm": a["rssi"] / a["got"] if a["got"] else NAN})
    return out


def check_hourly(out):
    print(f"\n== 2. hourly profile: {len(out)} lines (link x power x length x hour)")
    by = defaultdict(list)
    for r in out:
        by[(r["sensor"], r["gateway"], r["power"], r["length"])].append(r)
    print("links in between (whole-day delivery 5 to 95 %): whole day | lowest hour | highest hour")
    for k, v in by.items():
        sent, got = sum(r["sent"] for r in v), sum(r["received"] for r in v)
        day = 100 * got / sent
        if 5 < day < 95:
            lo = min(v, key=lambda r: r["delivery_pct"])
            hi = max(v, key=lambda r: r["delivery_pct"])
            print(f"{k[0]}->{k[1]} {k[2]} {k[3]}: {day:.1f} % | {lo['hour']:02d}h {lo['delivery_pct']:.1f} % | "
                  f"{hi['hour']:02d}h {hi['delivery_pct']:.1f} %")


# ---------------------------------------------------------------------------- T3 loops
def read_loops():
    loops = []
    for folder in T3:
        man = {}
        with open(folder / "manifest.csv", newline="") as f:
            for m in csv.DictReader(f):
                node, _, run = m["run"].partition("/")          # <node>/<run>, or <node> with one run
                man[(node, m["config"], int(run) if run else 1)] = m
        with open(folder / "t3_loops.csv", newline="") as f:
            for r in csv.DictReader(f):
                m = man.get((r["sensor"], r["config"], int(r["run"])))
                _, cl, st = r["config"].split()
                x = {"round": folder.name.rsplit("_", 1)[1], "sensor": r["sensor"], "gateway": r["gateway"],
                     "config": r["config"], "class": cl, "setting": st, "run": int(r["run"]),
                     "power": r["power"], "frame": r["frame"],
                     "load_start": float(m["load_start"]) if m else NAN,
                     "load_end": float(m["load_end"]) if m else NAN}
                for k in ("messages", "t_op_us", "energy_uj", "frames_per_msg", "no_ack_pct", "busy_pct",
                          "lost_pct", "try_success"):
                    x[k] = float(r[k])
                loops.append(x)
    return loops


def node_mean(xs, key):
    """Mean over the nodes of each node's mean, the nodes, the number of loops."""
    by = defaultdict(list)
    for x in xs:
        by[x["sensor"]].append(x[key])
    if not by:
        return NAN, [], 0
    return float(np.mean([np.mean(v) for v in by.values()])), sorted(by), len(xs)


def try_costs(loops, table, parts):
    n = {cl: lc.frames(int(table[(cl, "R1")]["sealed_bytes"])) for cl in CLASSES}
    fastest = defaultdict(lambda: float("inf"))
    for x in loops:
        if x["no_ack_pct"] == 0:
            fastest[x["config"]] = min(fastest[x["config"]], x["t_op_us"])
    perfect = [x for x in loops if x["no_ack_pct"] == 0 and x["busy_pct"] == 0 and finite(x["energy_uj"])
               and x["frames_per_msg"] == n[x["class"]] and x["t_op_us"] <= PERFECT_TIME * fastest[x["config"]]]
    dead = [x for x in loops if x["no_ack_pct"] == 100 and x["lost_pct"] == 100 and x["busy_pct"] == 0
            and x["frames_per_msg"] == 1 and finite(x["energy_uj"])]
    sealing = {cl: (float(table[(cl, "R1")]["e_crypto_uj"]),
                    float(parts[f"Ascon-AEAD128 encrypt {table[(cl, 'R1')]['message_bytes']}+"
                                f"{table[(cl, 'R1')]['ad_bytes']}"]["time_us"])) for cl in CLASSES}
    if any(table[(cl, s)]["aead"] != "Ascon-AEAD128" for cl in CLASSES for s in lc.SETTINGS):
        sys.exit(f"{PROFILE} is not Ascon-AEAD128 in the cost table")
    print(f"\n== 3. cost of one try: frames per message {n}; perfect loops {len(perfect)} "
          f"(no frame without ACK, time within {100 * (PERFECT_TIME - 1):.1f} % of the fastest), dead loops {len(dead)}")
    print(f"sealing in part B: medium {sealing['medium'][0]:.2f} uJ {sealing['medium'][1]:.1f} us, "
          f"large {sealing['large'][0]:.2f} uJ {sealing['large'][1]:.1f} us")
    ref = {}                    # (class, setting) -> perfect and dead means
    for cl in CLASSES:
        for s in lc.SETTINGS:
            cfg = f"{PROFILE} {cl} {s}"
            p = [x for x in perfect if x["config"] == cfg]
            d = [x for x in dead if x["config"] == cfg]
            ref[(cl, s)] = {"E_p": node_mean(p, "energy_uj"), "t_p": node_mean(p, "t_op_us"),
                            "E_d": node_mean(d, "energy_uj"), "t_d": node_mean(d, "t_op_us")}
    print("configuration | perfect: nodes (loops), energy uJ, time us | dead: nodes (loops), energy uJ, time us")
    for (cl, s), r in ref.items():
        print(f"{PROFILE} {cl} {s} | {' '.join(r['E_p'][1])} ({r['E_p'][2]}), {r['E_p'][0]:.1f}, {r['t_p'][0]:.0f} | "
              f"{' '.join(r['E_d'][1]) or '-'} ({r['E_d'][2]}), {r['E_d'][0]:.1f}, {r['t_d'][0]:.0f}")
    def per_node(cfg, key):
        by = defaultdict(list)
        for x in perfect:
            if x["config"] == cfg:
                by[x["sensor"]].append(x[key])
        return {k: float(np.mean(v)) for k, v in by.items()}

    rows, checks = [], []
    for s, (power, batch) in lc.SETTINGS.items():
        sm, md, lg = ref[("small", s)], ref[("medium", s)], ref[("large", s)]
        e40 = (sm["E_d"][0] - sm["E_p"][0]) / (lc.TRIES - n["small"])
        t40 = (sm["t_d"][0] - sm["t_p"][0]) / (lc.TRIES - n["small"])
        # large minus medium on the same nodes (those with perfect loops of both classes)
        val = {(cl, key): per_node(f"{PROFILE} {cl} {s}", key) for cl in ("medium", "large")
               for key in ("energy_uj", "t_op_us")}
        both = sorted(set(val[("medium", "energy_uj")]) & set(val[("large", "energy_uj")]))
        mean = lambda cl, key: float(np.mean([val[(cl, key)][k] for k in both]))
        k = n["large"] - n["medium"]
        e_ok = (mean("large", "energy_uj") - mean("medium", "energy_uj")
                - (sealing["large"][0] - sealing["medium"][0])) / k
        t_ok = (mean("large", "t_op_us") - mean("medium", "t_op_us") - (sealing["large"][1] - sealing["medium"][1])) / k
        e_fail = (md["E_d"][0] - mean("medium", "energy_uj") + n["medium"] * e_ok) / lc.TRIES
        t_fail = (md["t_d"][0] - mean("medium", "t_op_us") + n["medium"] * t_ok) / lc.TRIES
        common = {"setting": s, "power": power, "batch": batch}
        rows.append({**common, "frame": "40B", "e_ok_uj": e40, "e_fail_uj": e40, "t_ok_us": t40, "t_fail_us": t40,
                     "perfect_nodes": " ".join(sm["E_p"][1]), "dead_nodes": " ".join(sm["E_d"][1]),
                     "from": "small messages: (dead - perfect) / 4, a failed try taken as costly as a good one"})
        rows.append({**common, "frame": "104B", "e_ok_uj": e_ok, "e_fail_uj": e_fail, "t_ok_us": t_ok,
                     "t_fail_us": t_fail, "perfect_nodes": " ".join(both), "dead_nodes": " ".join(md["E_d"][1]),
                     "from": "perfect large - medium - sealing over 12 frames, same nodes; dead medium"})
        # the dead large message, not used above
        e_pred = lc.cost(mean("large", "energy_uj"), 0.0, n["large"], e_ok, e_fail)
        t_pred = lc.cost(mean("large", "t_op_us"), 0.0, n["large"], t_ok, t_fail)
        checks.append((s, lg["E_d"][0], e_pred, lg["t_d"][0], t_pred, " ".join(lg["E_d"][1])))
    print("\nsetting | frame | e_ok uJ | e_fail uJ | t_ok us | t_fail us")
    for r in rows:
        print(f"{r['setting']} | {r['frame']} | {r['e_ok_uj']:.1f} | {r['e_fail_uj']:.1f} | {r['t_ok_us']:.0f} | "
              f"{r['t_fail_us']:.0f}")
    print("\ncheck on the dead large message (not used in the fit): measured | model")
    for s, e, ep, t, tp, nodes in checks:
        print(f"{PROFILE} large {s} ({nodes}): energy {e:.1f} | {ep:.1f} uJ ({100 * (ep - e) / e:+.1f} %); "
              f"time {t:.0f} | {tp:.0f} us ({100 * (tp - t) / t:+.1f} %)")
    return rows, ref, n


# ---------------------------------------------------------------------------- checks
def model_checks(loops, rows_t2, tries, ref, n, table):
    cost = {(r["setting"], r["frame"]): r for r in tries}
    by_link = defaultdict(list)
    for r in rows_t2:
        by_link[(r["sensor"], r["gateway"])].append(r)
    t2_end = max(r["start_unix"] + r["window_s"] for r in rows_t2)
    out = []
    for x in loops:
        c = cost[(x["setting"], x["frame"])]
        nf = n[x["class"]]
        r = {k: x[k] for k in ("round", "sensor", "gateway", "config", "run", "no_ack_pct", "frames_per_msg",
                               "lost_pct", "t_op_us", "energy_uj")}
        r["frames_no_ack"] = round(x["no_ack_pct"] / 100 * x["frames_per_msg"] * x["messages"])
        # (a) the loop's own p, links in between with enough frames without ACK
        p = x["try_success"] if 0 < x["no_ack_pct"] < 100 and r["frames_no_ack"] >= MIN_NO_ACK else NAN
        if finite(p):
            f, _, ok = lc.message(p, nf)
            e = lc.cost(ref[(x["class"], x["setting"])]["E_p"][0], p, nf, c["e_ok_uj"], c["e_fail_uj"])
            t = lc.cost(ref[(x["class"], x["setting"])]["t_p"][0], p, nf, c["t_ok_us"], c["t_fail_us"])
        else:
            f = ok = e = t = NAN
        r.update({"p_own": p, "frames_model": f, "acked_model_pct": 100 * ok, "t_model_own_us": t,
                  "e_model_own_uj": e, "t_err_own_pct": 100 * (t - x["t_op_us"]) / x["t_op_us"],
                  "e_err_own_pct": 100 * (e - x["energy_uj"]) / x["energy_uj"]})
        # (b) T2 at the same time of day one day before, part A's cost table
        ws = [w for w in by_link.get((x["sensor"], x["gateway"]), [])
              if x["load_start"] - DAY_S - SAME_TIME_S <= w["start_unix"] < x["load_end"] - DAY_S + SAME_TIME_S]
        ps = [lc.try_success(w, x["setting"], x["class"]) for w in ws]
        ps = [v for v in ps if finite(v)]
        if ps:
            perfect = table[(x["class"], x["setting"])]
            e2 = float(np.mean([lc.cost(float(perfect["e_message_uj"]), v, nf, c["e_ok_uj"], c["e_fail_uj"])
                                for v in ps]))
            t2 = float(np.mean([lc.cost(float(perfect["t_message_us"]), v, nf, c["t_ok_us"], c["t_fail_us"])
                                for v in ps]))
            p2 = float(np.mean(ps))
        else:
            e2 = t2 = p2 = NAN
        # T2's last 30 minutes, just before round 1
        last = [lc.try_success(w, x["setting"], x["class"]) for w in by_link.get((x["sensor"], x["gateway"]), [])
                if w["start_unix"] >= t2_end - LAST_S]
        last = [v for v in last if finite(v)]
        r.update({"t2_windows": len(ps), "p_t2": p2, "p_t2_last30": float(np.mean(last)) if last else NAN,
                  "t_model_t2_us": t2, "e_model_t2_uj": e2,
                  "t_err_t2_pct": 100 * (t2 - x["t_op_us"]) / x["t_op_us"],
                  "e_err_t2_pct": 100 * (e2 - x["energy_uj"]) / x["energy_uj"]})
        out.append(r)

    print(f"\n== 4a. model with each loop's own p (links in between, at least {MIN_NO_ACK} frames without ACK, "
          "T3 perfect-link values)")
    print("link | configuration run | frames without ACK (%) | p | frames/msg measured, model | acked % measured, "
          "model | time us measured, model (err %) | energy uJ measured, model (err %)")
    a = [r for r in out if finite(r["p_own"])]
    for r in a:
        print(f"{r['sensor']}->{r['gateway']} | {r['config']} {r['run']} | {r['frames_no_ack']} ({r['no_ack_pct']:.2f}) | "
              f"{r['p_own']:.3f} | {r['frames_per_msg']:.2f}, {r['frames_model']:.2f} | {100 - r['lost_pct']:.1f}, "
              f"{r['acked_model_pct']:.1f} | {r['t_op_us']:.0f}, {r['t_model_own_us']:.0f} ({r['t_err_own_pct']:+.1f}) | "
              f"{r['energy_uj']:.1f}, {r['e_model_own_uj']:.1f} ({r['e_err_own_pct']:+.1f})")
    if a:
        te = np.array([r["t_err_own_pct"] for r in a])
        ee = np.array([r["e_err_own_pct"] for r in a if finite(r["e_err_own_pct"])])
        print(f"{len(a)} loops: time error mean of absolute values {np.abs(te).mean():.1f} % (largest {te[np.abs(te).argmax()]:+.1f} %); "
              f"energy {np.abs(ee).mean():.1f} % (largest {ee[np.abs(ee).argmax()]:+.1f} %)")
    few = [(r, x) for r, x in zip(out, loops) if 0 < r["no_ack_pct"] < 100 and r["frames_no_ack"] < MIN_NO_ACK]
    if few:
        print(f"left out: {len(few)} loops with 1 to {MIN_NO_ACK - 1} frames without ACK; time per message against "
              "the perfect link's, and the time the model gives with p read from those few frames:")
        for r, x in few:
            c, rf = cost[(x["setting"], x["frame"])], ref[(x["class"], x["setting"])]
            t = lc.cost(rf["t_p"][0], x["try_success"], n[x["class"]], c["t_ok_us"], c["t_fail_us"])
            print(f"  {r['sensor']}->{r['gateway']} {r['config']} {r['run']}: {r['frames_no_ack']} of "
                  f"{x['frames_per_msg'] * x['messages']:.0f} frames, p {x['try_success']:.3f}; time "
                  f"{100 * (x['t_op_us'] / rf['t_p'][0] - 1):+.1f} % from the perfect link's, model "
                  f"{100 * (t / x['t_op_us'] - 1):+.1f} % from the measured time")

    print("\n== 4b. model with p from T2 at the same time of day one day before (+-15 min), part A's costs")
    gap = [100 * (float(table[k]["e_message_uj"]) / v["E_p"][0] - 1) for k, v in ref.items()]
    print(f"energy of the cost table (23 nodes of part A) against the T3 perfect-link nodes: {min(gap):+.1f} to "
          f"{max(gap):+.1f} % per configuration")
    b = [r for r in out if r["t2_windows"]]
    kinds = {"perfect": lambda r: r["no_ack_pct"] == 0, "in between": lambda r: 0 < r["no_ack_pct"] < 100,
             "dead": lambda r: r["no_ack_pct"] == 100}
    for name, test in kinds.items():
        v = [r for r in b if test(r) and finite(r["e_err_t2_pct"])]
        if v:
            ee = np.array([r["e_err_t2_pct"] for r in v])
            te = np.array([r["t_err_t2_pct"] for r in v])
            print(f"loops on links {name} in T3: {len(v)}; energy error mean of absolute values {np.abs(ee).mean():.1f} % "
                  f"(largest {ee[np.abs(ee).argmax()]:+.1f} %), time {np.abs(te).mean():.1f} % "
                  f"(largest {te[np.abs(te).argmax()]:+.1f} %)")
    print("per link: loops | energy error, lowest to highest | time error, lowest to highest")
    links = defaultdict(list)
    for r in b:
        links[(r["sensor"], r["gateway"])].append(r)
    for (s, g), v in links.items():
        ee = [r["e_err_t2_pct"] for r in v]
        te = [r["t_err_t2_pct"] for r in v]
        print(f"{s}->{g}: {len(v)} | {min(ee):+.1f} to {max(ee):+.1f} % | {min(te):+.1f} to {max(te):+.1f} %")
    print("loops on links in between, or off by more than 10 %: link | configuration run | frames without ACK | "
          "p from T3 | p from T2, same time one day before (windows) | p from T2's last 30 min | energy uJ measured, "
          "model (err %)")
    for r, x in zip(out, loops):
        if r["t2_windows"] and (0 < r["no_ack_pct"] < 100 or abs(r["e_err_t2_pct"]) > 10):
            p3 = x["try_success"] if 0 < x["no_ack_pct"] < 100 else (1.0 if x["no_ack_pct"] == 0 else 0.0)
            print(f"{r['sensor']}->{r['gateway']} | {r['config']} {r['run']} | {r['frames_no_ack']} | {p3:.3f} | "
                  f"{r['p_t2']:.3f} ({r['t2_windows']}) | {r['p_t2_last30']:.3f} | "
                  f"{r['energy_uj']:.1f}, {r['e_model_t2_uj']:.1f} ({r['e_err_t2_pct']:+.1f})")
    return out


def main():
    check_settings()
    table = {}
    with open(COSTS, newline="") as f:
        for r in csv.DictReader(f):
            if r["profile"] == PROFILE:
                table[(r["class"], r["setting"])] = r
    with open(PARTS, newline="") as f:
        parts = {r["item"]: r for r in csv.DictReader(f)}

    rows, links = read_t2()
    check_traces(rows, links)
    digits = {"start_unix": 1, **{f"rssi_{p}_{ln}": 1 for p in POWERS for ln in LENGTHS}}
    write_csv(OUT_TRACES, rows, digits, gz=True)
    hours = hourly(rows)
    check_hourly(hours)
    write_csv(OUT_HOURLY, hours, {k: 2 for k in ("delivery_pct", "window_p10_pct", "window_p50_pct",
                                                 "window_p90_pct", "rssi_mean_dbm")})
    loops = read_loops()
    tries, ref, n = try_costs(loops, table, parts)
    write_csv(OUT_TRIES, tries, {"e_ok_uj": 2, "e_fail_uj": 2, "t_ok_us": 1, "t_fail_us": 1})
    write_csv(OUT_REF, [{"config": f"{PROFILE} {cl} {s}", "class": cl, "setting": s, "frames": n[cl],
                         "perfect_nodes": " ".join(r["E_p"][1]), "perfect_loops": r["E_p"][2],
                         "e_perfect_uj": r["E_p"][0], "t_perfect_us": r["t_p"][0],
                         "dead_nodes": " ".join(r["E_d"][1]), "dead_loops": r["E_d"][2],
                         "e_dead_uj": r["E_d"][0], "t_dead_us": r["t_d"][0]}
                        for (cl, s), r in ref.items()],
              {"e_perfect_uj": 2, "t_perfect_us": 1, "e_dead_uj": 2, "t_dead_us": 1})
    out = model_checks(loops, rows, tries, ref, n, table)
    write_csv(OUT_CHECK, out, {**{k: 2 for k in out[0] if k.endswith(("_pct", "_us", "_uj")) or k == "frames_model"},
                               **{k: 4 for k in ("p_own", "p_t2", "no_ack_pct", "lost_pct")}})
    print("\nwritten: " + ", ".join(str(p.relative_to(ROOT)) for p in (OUT_TRACES, OUT_HOURLY, OUT_TRIES, OUT_REF,
                                                                         OUT_CHECK)))


if __name__ == "__main__":
    main()
