"""Derived tables computed from the tables in data/ (no power trace needed)."""
import argparse
import csv
import gzip
import io
import math
import re
import sys
from collections import defaultdict
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog  # noqa: E402
from link_cost import CLASS_FRAME, cost, delivery, frames, message, try_success  # noqa: E402
from link_cost import SETTINGS as PROBES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "out"
PART_A = DATA / "part_a_runs.csv"
TRACES = DATA / "link_traces.csv.gz"
STOP = DATA / "stop_power.txt"
CYCLES = DATA / "stop_loop.csv"
SETTINGS = ("R1", "R2", "R3", "R4")
CLASSES = ("small", "medium", "large")
# link quality classes of Srinivasan et al. 2010 on the delivery at 0 dBm
GOOD, BAD = 0.9, 0.1
# the profile used for the link and event tables: its radio part is the same for all
PROFILE = "P2"


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def write_csv(name, rows):
    OUT.mkdir(exist_ok=True)
    path = OUT / f"{name}.csv"
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"  -> {path.relative_to(ROOT)}")


def per_node_table(path):
    """Energy (uJ) and time of one action (us) of every run, by configuration and node,
    from the table of the runs of part A."""
    e, t = defaultdict(dict), defaultdict(dict)
    for r in read_csv(path):
        e[r["config"]][r["run"]] = float(r["energy_uj"])
        t[r["config"]][r["run"]] = float(r["t_op_us"])
    return e, t


# the rules of scripts/catalog.py, fed with the table instead of the power traces
catalog.per_node = per_node_table


def costs():
    return {(r["profile"], r["class"], r["setting"]): r for r in read_csv(DATA / "costs.csv")}


def wake_energy():
    """Energy of one wake-up from STOP that sends messages: mean over the nodes of the parts of
    the complete cycles woken 40 times a second. A bare wake-up costs less (data/wake_fit.txt)."""
    node = defaultdict(list)
    for r in read_csv(CYCLES):
        if r["hz"] == "40" and r["kept"] == "yes":
            node[r["node"]].append(float(r["wake_up_uj"]))
    return float(np.mean([np.mean(v) for v in node.values()]))


def dominance():
    print("== dominance (rules of scripts/catalog.py, two cases for the key length)")
    rows = []
    for case, keys in (("256-bit keys stronger", set(catalog.KEY_256)),
                       ("every key 128-bit", set())):
        catalog.KEY_256 = keys
        sys.argv = ["catalog.py", str(PART_A), str(DATA)]
        out = io.StringIO()
        with redirect_stdout(out):
            catalog.main()
        text = out.getvalue()
        kept = re.search(r"^kept: (.*)$", text, re.M).group(1).split()
        by = defaultdict(list)
        for a, b in re.findall(r"^  (P\d R\d) dominated by (P\d R\d):", text, re.M):
            by[a].append(b)
        print(f"  {case}: {len(kept)} actions kept: {' '.join(kept)}")
        for a in sorted(by):
            print(f"    {a} dominated by {', '.join(by[a])}")
        for p in catalog.PROFILES:
            for s in catalog.SETTINGS:
                a = f"{p} {s}"
                rows.append({"case": case, "action": a, "kept": "no" if a in by else "yes",
                             "dominated_by": " ".join(by.get(a, []))})
    write_csv("dominance", rows)


def power(success=try_success, name="tx_power"):
    print("== cheapest radio setting per delivered message on the links of T2 "
          f"({PROFILE}, model of scripts/link_cost.py)")
    cost_table = costs()
    tries = {(r["setting"], r["frame"]): r for r in read_csv(DATA / "radio_try_costs.csv")}
    with gzip.open(TRACES, "rt", newline="") as f:
        lines = list(csv.DictReader(f))
    gap_mw = float(re.search(r"gap idle - STOP\s+([\d.]+) mW", STOP.read_text()).group(1))
    wake_uj = wake_energy()
    # per link-minute and setting: d, the delivery of the whole message, and E / d, its
    # energy per delivered message (infinite when nothing gets through), above RIOT's idle
    # and above STOP. The settings are
    # compared minute by minute: medians taken over different minutes would not compare.
    rows = []
    for cls in CLASSES:
        frame = CLASS_FRAME[cls]
        n = frames(int(cost_table[(PROFILE, cls, "R1")]["sealed_bytes"]))
        per_bin = defaultdict(lambda: {"minutes": 0, "none": 0, "delivery": defaultdict(list),
                                       "cheapest": defaultdict(int), "ratio": defaultdict(list),
                                       "cheapest_stop": defaultdict(int), "ratio_stop": defaultdict(list)})
        for row in lines:
            p0 = delivery(row, "0dBm", frame)
            if math.isnan(p0):
                continue
            quality = "good" if p0 >= GOOD else "bad" if p0 < BAD else "intermediate"
            values, values_stop, delivered = {}, {}, {}
            for s in SETTINGS:
                p = success(row, s, cls)
                if math.isnan(p):
                    break
                c, t = cost_table[(PROFILE, cls, s)], tries[(s, frame)]
                e = cost(float(c["e_message_uj"]), p, n, float(t["e_ok_uj"]), float(t["e_fail_uj"]))
                delivered[s] = message(p, n)[2]
                values[s] = e / delivered[s] if delivered[s] > 0 else math.inf
                e += gap_mw * 1e-3 * cost(float(c["t_message_us"]), p, n, float(t["t_ok_us"]), float(t["t_fail_us"]))
                e += wake_uj / int(c["batch"])
                values_stop[s] = e / delivered[s] if delivered[s] > 0 else math.inf
            if len(values) < len(SETTINGS):
                continue
            b = per_bin[quality]
            b["minutes"] += 1
            for s in SETTINGS:
                b["delivery"][s].append(delivered[s])
            best = min(SETTINGS, key=lambda s: values[s])
            if not math.isfinite(values[best]):
                b["none"] += 1
                continue
            b["cheapest"][best] += 1
            b["cheapest_stop"][min(SETTINGS, key=lambda s: values_stop[s])] += 1
            for s in SETTINGS:
                if math.isfinite(values[s]) and math.isfinite(values["R2"]):
                    b["ratio"][s].append(values[s] / values["R2"])
                    b["ratio_stop"][s].append(values_stop[s] / values_stop["R2"])
        for quality in ("good", "intermediate", "bad"):
            b = per_bin[quality]
            if not b["minutes"]:
                continue
            some = b["minutes"] - b["none"]
            print(f"  {cls:6s} {quality:12s} {b['minutes']:6d} link-minutes; no setting delivers in "
                  f"{b['none'] / b['minutes']:7.2%} of them")
            for s in SETTINGS:
                r, r_stop = b["ratio"][s], b["ratio_stop"][s]
                print(f"  {'':19s} {s}: mean delivery {np.mean(b['delivery'][s]):7.2%}, cheapest in "
                      f"{(b['cheapest'][s] / some if some else 0):6.1%} of the minutes that deliver, "
                      f"E/d over R2's: median {np.median(r) if len(r) >= 30 else float('nan'):5.3f} "
                      f"({len(r)} minutes where both deliver); above STOP {(b['cheapest_stop'][s] / some if some else 0):6.1%} "
                      f"and {np.median(r_stop) if len(r) >= 30 else float('nan'):5.3f}")
                rows.append({"profile": PROFILE, "class": cls, "link_quality_0dBm": quality,
                             "link_minutes": b["minutes"], "no_delivery_share": b["none"] / b["minutes"],
                             "setting": s, "mean_delivery": float(np.mean(b["delivery"][s])),
                             "cheapest_share": b["cheapest"][s] / some if some else "",
                             "minutes_both_deliver_with_r2": len(r),
                             "median_cost_ratio_to_r2": float(np.median(r)) if len(r) >= 30 else "",
                             "cheapest_share_above_stop": b["cheapest_stop"][s] / some if some else "",
                             "median_cost_ratio_to_r2_above_stop": float(np.median(r_stop)) if len(r) >= 30 else ""})
    write_csv(name, rows)


# IEEE 802.15 TG6 (body area networks) requirements, as listed in section 2 of the TG6
# submission 15-09-0344-01-0006 (May 2009), from the TG6 technical requirements document
# 15-08-0644-09-0006: medical traffic latency below 125 ms, and fast (below 1 s) channel
# access for alarm messages
MEDICAL_LATENCY_MS, ALARM_ACCESS_MS = 125, 1000


def events():
    print(f"== long events next to a short message (TG6: medical traffic below {MEDICAL_LATENCY_MS} ms, "
          f"alarm channel access below {ALARM_ACCESS_MS} ms)")
    parts = {r["item"]: r for r in read_csv(DATA / "costs_parts.csv")}
    cost_table = costs()
    exchange_us = float(parts["full rotation exchange"]["time_us"])
    rows = []
    for p in catalog.PROFILES:
        c = cost_table[(p, "small", "R2")]
        every, period = int(c["light_rotation_every"]), int(c["full_rotation_every_s"])
        light_us = float(parts[f"light rotation {c['aead']}"]["time_us"])
        msg_us = float(c["t_message_us"])
        sector_every = every * catalog.SAVES_PER_SECTOR
        rows.append({
            "profile": p, "aead": c["aead"], "small_message_ms": msg_us / 1e3,
            "light_rotation_every": every, "light_rotation_ms": light_us / 1e3,
            "counter_save_every": every, "counter_save_ms": catalog.SAVE_US / 1e3,
            "sector_change_every": sector_every,
            "sector_change_ms": catalog.SECTOR_US / 1e3,
            "full_rotation_every_s": period, "full_rotation_ms": exchange_us / 1e3,
            "worst_small_message_ms": (msg_us + light_us + max(catalog.SECTOR_US, exchange_us)) / 1e3,
            "sector_change_over_125_ms": msg_us + catalog.SECTOR_US > MEDICAL_LATENCY_MS * 1e3,
            "full_rotation_over_125_ms": msg_us + exchange_us > MEDICAL_LATENCY_MS * 1e3,
            "worst_over_1_s": msg_us + light_us + max(catalog.SECTOR_US, exchange_us) > ALARM_ACCESS_MS * 1e3,
            "sector_changes_per_day_at_1_msg_s": 86400 / sector_every,
            "full_rotations_per_day": 86400 / period,
            "long_event_seconds_per_day_at_1_msg_s":
                (86400 / sector_every * catalog.SECTOR_US + 86400 / period * exchange_us) / 1e6})
        r = rows[-1]
        print(f"  {p} ({c['aead']}): small message {r['small_message_ms']:.2f} ms; every {every} messages "
              f"a light rotation ({r['light_rotation_ms']:.2f} ms) and a counter save "
              f"({r['counter_save_ms']:.2f} ms); every {sector_every} messages a sector change "
              f"({r['sector_change_ms']:.1f} ms); every {period} s a full rotation "
              f"({r['full_rotation_ms']:.1f} ms). At 1 message/s: {r['sector_changes_per_day_at_1_msg_s']:.2f} "
              f"sector changes and {r['full_rotations_per_day']:.0f} full rotations a day, "
              f"{r['long_event_seconds_per_day_at_1_msg_s']:.1f} s of long events a day. Worst short "
              f"message {r['worst_small_message_ms']:.1f} ms: over {MEDICAL_LATENCY_MS} ms "
              f"{'yes' if r['worst_small_message_ms'] > MEDICAL_LATENCY_MS else 'no'}, over "
              f"{ALARM_ACCESS_MS} ms {'yes' if r['worst_over_1_s'] else 'no'}")
    write_csv("long_events", rows)


def shares():
    gap_mw = float(re.search(r"gap idle - STOP\s+([\d.]+) mW", STOP.read_text()).group(1))
    wake_uj = wake_energy()
    print(f"== parts of a message's energy above RIOT's idle and above STOP (gap {gap_mw:.2f} mW, "
          f"{wake_uj:.1f} uJ per wake-up from STOP, one per batch)")
    rows = []
    for (p, cls, s), c in sorted(costs().items()):
        e, t = float(c["e_message_uj"]), float(c["t_message_us"])
        crypto, rot, radio = (float(c[k]) for k in ("e_crypto_uj", "e_rotation_uj", "e_radio_uj"))
        awake = gap_mw * 1e-3 * t        # W x us = uJ
        wake = wake_uj / int(c["batch"])
        stop = e + awake + wake
        rows.append({"profile": p, "class": cls, "setting": s, "e_message_uj": e, "t_message_us": t,
                     "radio_share_above_idle": radio / e, "crypto_share_above_idle": crypto / e,
                     "rotation_share_above_idle": rot / e, "awake_uj": awake, "wake_uj": wake,
                     "e_above_stop_uj": stop, "radio_share_above_stop": radio / stop,
                     "crypto_share_above_stop": crypto / stop, "rotation_share_above_stop": rot / stop,
                     "awake_share_above_stop": awake / stop, "wake_share_above_stop": wake / stop})
    for k in ("radio_share_above_idle", "crypto_share_above_idle", "radio_share_above_stop",
              "awake_share_above_stop", "crypto_share_above_stop", "wake_share_above_stop"):
        v = [r[k] for r in rows]
        lo, hi = min(rows, key=lambda r: r[k]), max(rows, key=lambda r: r[k])
        print(f"  {k:26s} {min(v):6.1%} to {max(v):6.1%} over {len(v)} configurations "
              f"(lowest {lo['profile']} {lo['class']} {lo['setting']}, highest {hi['profile']} {hi['class']} "
              f"{hi['setting']})")
    v = [r["crypto_share_above_stop"] + r["rotation_share_above_stop"] for r in rows]
    print(f"  {'computation with rotation, above STOP':26s} {min(v):6.1%} to {max(v):6.1%}")
    ex = next(r for r in rows if (r["profile"], r["class"], r["setting"]) == ("P2", "medium", "R2"))
    print(f"  P2 medium R2: {ex['e_message_uj']:.1f} uJ above idle, {ex['e_above_stop_uj']:.1f} uJ above "
          f"STOP; radio {ex['radio_share_above_idle']:.1%} -> {ex['radio_share_above_stop']:.1%}, "
          f"CPU awake {ex['awake_share_above_stop']:.1%}, wake-up {ex['wake_share_above_stop']:.1%} above STOP")
    write_csv("stop_shares", rows)


# each radio setting and the next higher transmission power
STEPS_UP = (("R2", "R1"), ("R4", "R2"))


def breakeven():
    """The try success under which the next higher transmission power costs less, and the T3 loops that test it."""
    gap_mw = float(re.search(r"gap idle - STOP\s+([\d.]+) mW", STOP.read_text()).group(1))
    wake_uj = wake_energy()
    table = costs()
    tries = {(r["setting"], r["frame"]): r for r in read_csv(DATA / "radio_try_costs.csv")}
    perfect = {(r["class"], r["setting"]): r for r in read_csv(DATA / "clean_link_loops.csv")}

    def above_stop(e, t_us, s):
        return e + gap_mw * 1e-3 * t_us + wake_uj / int(table[(PROFILE, "medium", s)]["batch"])

    def per_delivered(cls, s, p, stop):
        c, t = table[(PROFILE, cls, s)], tries[(s, CLASS_FRAME[cls])]
        n = frames(int(c["sealed_bytes"]))
        e = cost(float(c["e_message_uj"]), p, n, float(t["e_ok_uj"]), float(t["e_fail_uj"]))
        if stop:
            e = above_stop(e, cost(float(c["t_message_us"]), p, n, float(t["t_ok_us"]), float(t["t_fail_us"])), s)
        return e / message(p, n)[2]

    print("== try success under which the next higher power costs less per delivered message "
          f"({PROFILE}, the higher power on a clean link)")
    limit, rows = {}, []
    for low, high in STEPS_UP:
        for cls in CLASSES:
            for stop in (False, True):
                target, a, b = per_delivered(cls, high, 1.0, stop), 0.05, 1.0
                for _ in range(60):
                    mid = (a + b) / 2
                    a, b = (mid, b) if per_delivered(cls, low, mid, stop) > target else (a, mid)
                limit[(low, cls, stop)] = b
            print(f"  {low} against {high}, {cls:6s}: {limit[(low, cls, False)]:.3f} above idle, "
                  f"{limit[(low, cls, True)]:.3f} above STOP")

    write_csv("breakeven_curves", [
        {"lower": low, "higher": high, "class": cls, "account": "above STOP" if stop else "above idle",
         "limit": limit[(low, cls, stop)], "try_success": k / 100,
         "ratio": per_delivered(cls, low, k / 100, stop) / per_delivered(cls, high, 1.0, stop)}
        for low, high in STEPS_UP for cls in CLASSES for stop in (False, True) for k in range(55, 101)])
    print("  measured loops of step T3 where the lower power lost tries (mean of two loops each)")
    loops = defaultdict(list)
    for r in read_csv(DATA / "link_cost_check.csv"):
        _, cls, s = r["config"].split()
        loops[(r["sensor"], r["gateway"], cls, s)].append(r)
    agree = {False: 0, True: 0}
    for low, high in STEPS_UP:
        for s, g in sorted({k[:2] for k in loops}):
            for cls in CLASSES:
                lo, hi = loops[(s, g, cls, low)], loops[(s, g, cls, high)]
                n = frames(int(table[(PROFILE, cls, low)]["sealed_bytes"]))
                clean = float(perfect[(cls, low)]["t_perfect_us"]) / n
                fail = float(tries[(low, CLASS_FRAME[cls])]["t_fail_us"])
                p = np.mean([1 / (1 + max(0, float(r["t_op_us"]) / float(r["frames_per_msg"]) - clean) / fail)
                             for r in lo])
                got = np.mean([1 - float(r["lost_pct"]) / 100 for r in lo])
                # links where the lower power loses tries but delivers, and the higher one delivers
                if not (got > 0.5 and p < 0.97) or np.mean([float(r["lost_pct"]) for r in hi]) > 1:
                    continue
                ratio = {}
                for stop in (False, True):
                    v = [np.mean([(above_stop(float(r["energy_uj"]), float(r["t_op_us"]), x) if stop
                                   else float(r["energy_uj"])) / (1 - float(r["lost_pct"]) / 100) for r in q])
                         for q, x in ((lo, low), (hi, high))]
                    ratio[stop] = v[0] / v[1]
                    agree[stop] += (ratio[stop] > 1) == (p < limit[(low, cls, stop)])
                rows.append({"sensor": s, "gateway": g, "class": cls, "lower": low, "higher": high,
                             "try_success_lower": p, "delivered_lower": got,
                             "limit_above_idle": limit[(low, cls, False)], "ratio_above_idle": ratio[False],
                             "limit_above_stop": limit[(low, cls, True)], "ratio_above_stop": ratio[True]})
                print(f"  {s} to {g}, {cls:6s} {low}: try success {p:.3f}, delivers {got:6.1%}; {low} costs "
                      f"x{ratio[False]:.3f} of {high} above idle (limit {limit[(low, cls, False)]:.3f}), "
                      f"x{ratio[True]:.3f} above STOP (limit {limit[(low, cls, True)]:.3f})")
    print(f"  the threshold names the cheaper setting in {agree[False]} of {len(rows)} cases above idle "
          f"and {agree[True]} of {len(rows)} above STOP")
    write_csv("breakeven", rows)


PART_B_RIOT = DATA / "part_b_riot_aes.csv"
PART_B_CM3 = DATA / "part_b_cm3_aes.csv"
CLASS_SIZES = {"small": "16+25", "medium": "80+25", "large": "1224+40"}
AES_PROFILE = {"AES-128-CCM": "P1", "AES-256-CCM": "P5"}


def aes():
    """AES under CCM with the Cortex-M3 assembly (part B run again with AES_IMPL=cm3) in
    place of RIOT's AES: the encryption measured again, the messages of P1 and P5 with the
    difference of the encryption taken off (a message is the sum of its parts, checked by
    scripts/campaign_sum_check.py), and the dominance again with the same rules."""
    print("== AES under CCM: RIOT's AES against the Cortex-M3 assembly (part B, energy of one encryption)")
    riot = {r["config"]: r for r in read_csv(PART_B_RIOT)}
    cm3 = {r["config"]: r for r in read_csv(PART_B_CM3)}
    rows, delta = [], {}
    for config in sorted(set(riot) & set(cm3)):
        a, b = riot[config], cm3[config]
        ea, eb = float(a["energy_uj_mean"]), float(b["energy_uj_mean"])
        ta, tb = float(a["t_op_us"]), float(b["t_op_us"])
        rows.append({"config": config, "riot_uj": ea, "cm3_uj": eb,
                     "cm3_ci95_low_uj": float(b["energy_uj_ci95_low"]),
                     "cm3_ci95_high_uj": float(b["energy_uj_ci95_high"]),
                     "riot_us": ta, "cm3_us": tb, "runs_cm3": b["runs"]})
        tag = "AES changed" if config.startswith("AES-") and "encrypt" in config else "control"
        print(f"  {config:40s} {ea:9.2f} -> {eb:9.2f} uJ ({eb / ea - 1:+7.2%}), "
              f"{ta:9.1f} -> {tb:9.1f} us  [{tag}]")
        m = re.match(r"(AES-\d+-CCM) encrypt (\S+)", config)
        if m:
            delta[(m.group(1), m.group(2))] = (ea - eb, ta - tb)
    print("  ratio to Ascon-AEAD128, computation alone:")
    for alg in AES_PROFILE:
        for cls, sizes in CLASS_SIZES.items():
            for name, table in (("RIOT", riot), ("CM3", cm3)):
                e = float(table[f"{alg} encrypt {sizes}"]["energy_uj_mean"])
                asc = float(table[f"Ascon-AEAD128 encrypt {sizes}"]["energy_uj_mean"])
                print(f"    {alg} {sizes:8s} {name:4s}: {e / asc:5.2f}")
    write_csv("aes_cm3_partB", rows)

    # message costs of P1 and P5 with the faster AES. The 95 % interval of a message adds
    # the uncertainty of the two encryption means (independent campaigns) to that of part
    # A; the values this campaign did not measure (power during the loop, placements of
    # the code) are left empty.
    costs_rows = []
    for (p, cls, s), c in sorted(costs().items()):
        r = dict(c)
        r["aes_impl"] = "riot"
        if c["aead"] in AES_PROFILE:
            config = f"{c['aead']} encrypt {CLASS_SIZES[cls]}"
            de, dt = delta[(c["aead"], CLASS_SIZES[cls])]
            half = math.sqrt(sum((float(t["energy_uj_ci95_high"]) - float(t["energy_uj_mean"])) ** 2
                                 for t in (riot[config], cm3[config]))
                             + (float(c["e_message_ci95_high_uj"]) - float(c["e_message_uj"])) ** 2)
            e = float(c["e_message_uj"]) - de
            r.update({"aes_impl": "cm3", "e_message_uj": e, "e_message_ci95_low_uj": e - half,
                      "e_message_ci95_high_uj": e + half, "ci95_half_width_pct": 100 * half / e,
                      "e_per_message_byte_uj": e / int(c["message_bytes"]),
                      "t_message_us": float(c["t_message_us"]) - dt,
                      "e_crypto_uj": float(c["e_crypto_uj"]) - de, "e_crypto_placement_low_uj": "",
                      "e_crypto_placement_high_uj": "", "p_load_mw": ""})
        costs_rows.append(r)
    write_csv("costs_aes_cm3", costs_rows)

    # dominance with the same rules, the paired part A values of P1 and P5 moved by the
    # difference of the encryption
    real_per_node = per_node_table

    def per_node_cm3(folder):
        ea, ta = real_per_node(folder)
        for alg, p in AES_PROFILE.items():
            for cls, sizes in CLASS_SIZES.items():
                de, dt = delta[(alg, sizes)]
                for s in SETTINGS:
                    key = f"{p} {cls} {s}"
                    ea[key] = {n: v - de for n, v in ea[key].items()}
                    ta[key] = {n: v - dt for n, v in ta[key].items()}
        return ea, ta

    catalog.per_node = per_node_cm3
    try:
        print("== dominance with the Cortex-M3 AES")
        dom_rows = []
        for case, keys in (("256-bit keys stronger", {"ChaCha20-Poly1305", "AES-256-CCM"}),
                           ("every key 128-bit", set())):
            catalog.KEY_256 = keys
            sys.argv = ["catalog.py", str(PART_A), str(DATA)]
            out = io.StringIO()
            with redirect_stdout(out):
                catalog.main()
            text = out.getvalue()
            kept = re.search(r"^kept: (.*)$", text, re.M).group(1).split()
            by = defaultdict(list)
            for a, b in re.findall(r"^  (P\d R\d) dominated by (P\d R\d):", text, re.M):
                by[a].append(b)
            print(f"  {case}: {len(kept)} actions kept: {' '.join(kept)}")
            for a in sorted(by):
                print(f"    {a} dominated by {', '.join(by[a])}")
            for p in catalog.PROFILES:
                for s in catalog.SETTINGS:
                    a = f"{p} {s}"
                    dom_rows.append({"case": case, "action": a, "kept": "no" if a in by else "yes",
                                     "dominated_by": " ".join(by.get(a, []))})
        write_csv("dominance_aes_cm3", dom_rows)
    finally:
        catalog.per_node = real_per_node


def every_ack(row, setting, cls):
    """Success of one try if every ACK came back: the forward delivery alone."""
    return delivery(row, PROBES[setting][0], CLASS_FRAME[cls])


def acks():
    """The probes of the traces ask for no ACK, so the cost model takes the delivery of 40-byte
    probes at 0 dBm in its place. The T3 loops give the real one, for messages of one frame."""
    print("== delivery of the ACKs in the T3 loops, against the stand-in of the cost model")
    probes, loops = defaultdict(lambda: np.zeros(2)), defaultdict(lambda: np.zeros(3))
    with gzip.open(TRACES, "rt", newline="") as f:
        for r in csv.DictReader(f):
            probes[r["sensor"], r["gateway"]] += [float(r["received_0dBm_40B"]), float(r["sent_0dBm_40B"])]
    for r in read_csv(DATA / "ack_counts.csv"):
        loops[r["sensor"], r["gateway"]] += [1, int(r["frames_received"]), int(r["acks_back"])]
    rows = []
    for link, (n, received, back) in sorted(loops.items()):
        got, sent = probes[link]
        rows.append({"sensor": link[0], "gateway": link[1], "loops": int(n), "frames_received": int(received),
                     "acks_back": int(back), "ack_delivery": back / received, "stand_in": got / sent})
        print(f"  {link[0]} to {link[1]}: {n:.0f} loops, {received:.0f} frames received, {back / received:.2%} of "
              f"the ACKs came back; stand-in {got / sent:.2%}")
    write_csv("acks", rows)
    print("every ACK taken as received:")
    power(every_ack, "tx_power_every_ack")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["dominance", "power", "events", "shares", "breakeven", "aes", "acks", "all"])
    what = ap.parse_args().what
    for name, fn in (("dominance", dominance), ("power", power), ("events", events), ("shares", shares),
                     ("breakeven", breakeven), ("aes", aes), ("acks", acks)):
        if what in (name, "all"):
            fn()


if __name__ == "__main__":
    main()
