"""Checks and tables of link test T3: the cost of a message of
P2 on links of every quality.

From a results folder of scripts/run_t3_m3.sh, after scripts/fetch_traces_m3.sh:
pairs_channels.txt (sensor gateway metres metres channel), campaign_radio.log (serial
lines of the sensors and gateways, firmware/campaign_radio built with T3=1),
energy_runs.csv (scripts/energy_oml.py --runs-csv: energy of each loop) and links_t1.csv
(delivery of each link measured by T1, per TX power and frame length):
- for each loop (link, configuration, run): messages, time and energy of one message,
  frames per message, frames still without ACK after the radio's retries, frames that
  CSMA-CA did not send, messages lost, what the gateway opened and saw again (its ACK was
  lost, the sensor's radio sent the frame again), and whether the begin and end of the
  loop were acknowledged (if not, the gateway's counts of that loop are left out);
- the delivery of the link in T1 at the same TX power (R1 +3 dBm, R2 and R3 0 dBm, R4
  -7 dBm, read from firmware/common/msg_params/msg_params.h) and frame length (a small
  message is a 40-byte frame; medium and large ones fill 104-byte frames);
- the mean number of transmissions of a frame. The radio sends a frame at most 5 times
  (RIOT's CONFIG_IEEE802154_DEFAULT_MAX_FRAME_RETRANS = 4 retries, done by the
  AT86RF231, which does not report them). If one try succeeds (frame received and its ACK
  back) with probability p, the share of frames still without ACK is q = (1 - p)^5, so
  p = 1 - q^(1/5) and the mean number of tries is (1 - q) / p: the expected transmission
  count of De Couto et al. (2005), cut at 5 tries. Frames refused by CSMA-CA are not sent
  and not counted. With no frame lost, q < 3 / frames (rule of three, 95 %) only bounds p;
- the cost against the best link of the round: energy and time of one message divided by
  those of the same configuration on the link with the best T1 delivery for it.
Written to t3_loops.csv (one line per loop) and t3_table.csv (the runs of a link and
configuration averaged).

usage: python scripts/t3_check.py <results folder>
"""
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

TIME = re.compile(r"^\d+\.\d+$")
CLASSES = ("small", "medium", "large")
SETTINGS = ("R1", "R2", "R3", "R4")
TRIES = 5
HEADER = Path(__file__).resolve().parent.parent / "firmware/common/msg_params/msg_params.h"


def setting_dbm():
    text = HEADER.read_text()
    return {s: int(re.search(rf"#define MSG_RADIO_{s}_DBM\s+(-?\d+)", text).group(1)) for s in SETTINGS}


def tries(frames, no_ack, busy):
    """Success of one try p and mean tries of a frame; with no frame lost, p's lower bound."""
    sent = frames - busy
    if sent <= 0:
        return float("nan"), float("nan"), float("nan")
    q = min(1.0, no_ack / sent)          # each frame has one outcome, so no_ack <= sent
    if q == 0:
        return float("nan"), float("nan"), 1 - (min(1.0, 3 / sent)) ** (1 / TRIES)
    if q == 1:
        return 0.0, float(TRIES), float("nan")
    p = 1 - q ** (1 / TRIES)
    return p, (1 - q) / p, float("nan")


def main():
    folder = Path(sys.argv[1])
    dbm = setting_dbm()
    pairs = {}                                          # sensor node -> (gateway node, metres, channel)
    for line in (folder / "pairs_channels.txt").read_text().splitlines():
        if line.strip():
            s, g, d, _t, ch = line.split()
            pairs[f"m3-{s}"] = (f"m3-{g}", float(d), int(ch))
    t1 = {}
    if (folder / "links_t1.csv").exists():
        with open(folder / "links_t1.csv", newline="") as f:
            for row in csv.DictReader(f):
                t1[(f"m3-{row['sensor']}", f"m3-{row['gateway']}")] = row

    runs = defaultdict(dict)        # sensor -> k -> (config, run)
    sent, got, control = {}, {}, defaultdict(list)
    for line in (folder / "campaign_radio.log").read_text(errors="replace").splitlines():
        f = line.strip().split(";")
        if len(f) < 4 or not TIME.match(f[0]):
            continue
        node, text = f[1], f[2:]
        try:
            if text[0] == "cr" and len(text) >= 7 and text[2] == "load":
                runs[node][int(text[3])] = (text[4], int(text[6]))
            elif text[0] == "cr" and len(text) >= 13 and text[2] == "idle":
                config, run = runs[node].get(int(text[3]), (text[4], None))
                sent[(node, text[4], run)] = {
                    "msgs": int(text[5]), "ms": int(text[6]), "frames": int(text[7]),
                    "no_ack": int(text[8]), "busy": int(text[9]), "lost": int(text[10])}
            elif text[0] == "cr" and len(text) >= 7 and text[2] == "control":
                c = int(text[4])
                name = f"P2 {CLASSES[(c // len(SETTINGS)) % len(CLASSES)]} {SETTINGS[c % len(SETTINGS)]}"
                control[(node, name, int(text[5]))].append(text[3])
            elif text[0] == "gw" and len(text) >= 13 and text[1].isdigit():
                got[(node, text[2], int(text[1]))] = {
                    "opened": int(text[3]), "tag": int(text[4]), "replay": int(text[5]),
                    "frames": int(text[7]), "rssi": int(text[8]), "lqi": int(text[9])}
        except (ValueError, IndexError):
            pass
    energy = {}
    if (folder / "energy_runs.csv").exists():
        with open(folder / "energy_runs.csv", newline="") as f:
            for row in csv.DictReader(f):
                node, _, run = row["run"].partition("/")
                energy[(node, row["config"], int(run) if run else 1)] = float(row["energy_uj"])

    loops = []
    for (sensor, config, run), s in sorted(sent.items(), key=lambda x: (x[0][0], x[0][1], x[0][2] or 0)):
        if not run or sensor not in pairs:
            continue                                     # warm-up (run 0) or not a pair of the list
        gateway, metres, ch = pairs[sensor]
        _, cl, st = config.split()
        length = "40B" if cl == "small" else "104B"
        power = f"{dbm[st]:+d}dBm" if dbm[st] else "0dBm"
        link = t1.get((sensor, gateway), {})
        prr = float(link.get(f"delivery_{power}_{length}", "nan"))
        unacked = control.get((sensor, config, run), [])
        g = got.get((gateway, config, run)) if not unacked else None
        p, mean_tries, p_low = tries(s["frames"], s["no_ack"], s["busy"])
        msgs = s["msgs"]
        loops.append({
            "sensor": sensor, "gateway": gateway, "metres": metres, "channel": ch, "config": config,
            "run": run, "power": power, "frame": length, "t1_delivery_pct": prr,
            "messages": msgs, "t_op_us": 1000 * s["ms"] / msgs if msgs else float("nan"),
            "energy_uj": energy.get((sensor, config, run), float("nan")),
            "frames_per_msg": s["frames"] / msgs if msgs else float("nan"),
            "no_ack_pct": 100 * s["no_ack"] / s["frames"] if s["frames"] else float("nan"),
            "busy_pct": 100 * s["busy"] / s["frames"] if s["frames"] else float("nan"),
            "lost_pct": 100 * s["lost"] / msgs if msgs else float("nan"),
            "try_success": p, "try_success_low": p_low, "mean_tries": mean_tries,
            "gw_delivered_pct": 100 * g["opened"] / msgs if g and msgs else float("nan"),
            "gw_frames_again_pct": 100 * g["replay"] / g["opened"] if g and g["opened"] else float("nan"),
            "gw_wrong_tags": g["tag"] if g else float("nan"),
            "gw_rssi_dbm": g["rssi"] if g and g["frames"] else float("nan"),
            "gw_lqi_lowest": g["lqi"] if g and g["frames"] else float("nan"),
            "control_unacked": "+".join(unacked)})

    # cost against the best link of the round for the same configuration (best T1 delivery,
    # then fewest frames without ACK)
    by_config = defaultdict(list)
    for x in loops:
        by_config[x["config"]].append(x)
    for config, xs in by_config.items():
        def rank(x):
            prr = x["t1_delivery_pct"] if x["t1_delivery_pct"] == x["t1_delivery_pct"] else -1
            return (prr, -(x["no_ack_pct"] if x["no_ack_pct"] == x["no_ack_pct"] else 100))
        ref_sensor = max(xs, key=rank)["sensor"]
        ref = [x for x in xs if x["sensor"] == ref_sensor]
        e_ref = np.nanmean([x["energy_uj"] for x in ref]) if ref else float("nan")
        t_ref = np.nanmean([x["t_op_us"] for x in ref]) if ref else float("nan")
        for x in xs:
            x["reference"] = f"{ref_sensor}->{pairs[ref_sensor][0]}"
            x["energy_ratio"] = x["energy_uj"] / e_ref if e_ref == e_ref and e_ref else float("nan")
            x["time_ratio"] = x["t_op_us"] / t_ref if t_ref == t_ref and t_ref else float("nan")

    print(f"pairs {len(pairs)}, loops {len(loops)}, loops with the begin or end not acknowledged "
          f"{sum(1 for x in loops if x['control_unacked'])}, gateway wrong tags "
          f"{int(np.nansum([x['gw_wrong_tags'] for x in loops]))}, loops without energy "
          f"{sum(1 for x in loops if x['energy_uj'] != x['energy_uj'])}")
    print("\nlink | configuration | runs | T1 delivery % | energy uJ (x best) | time us (x best) | "
          "frames/msg | no ACK % | busy % | lost % | try success | mean tries | gateway opened % | "
          "frames again %")
    table = []
    groups = defaultdict(list)
    for x in loops:
        groups[(x["sensor"], x["gateway"], x["config"])].append(x)
    order = {c: i for i, c in enumerate(f"P2 {cl} {st}" for cl in CLASSES for st in SETTINGS)}
    for (sensor, gateway, config), xs in sorted(groups.items(), key=lambda k: (k[0][0], order.get(k[0][2], 99))):
        mean = lambda key: float(np.nanmean([x[key] for x in xs])) if any(x[key] == x[key] for x in xs) \
            else float("nan")
        row = {"sensor": sensor, "gateway": gateway, "metres": xs[0]["metres"], "config": config,
               "runs": len(xs), "t1_delivery_pct": xs[0]["t1_delivery_pct"],
               **{k: mean(k) for k in ("energy_uj", "energy_ratio", "t_op_us", "time_ratio",
                                       "frames_per_msg", "no_ack_pct", "busy_pct", "lost_pct",
                                       "try_success", "mean_tries", "gw_delivered_pct",
                                       "gw_frames_again_pct")},
               "try_success_low": min((x["try_success_low"] for x in xs if x["try_success_low"] == x["try_success_low"]),
                                      default=float("nan"))}
        table.append(row)
        p = (f"{row['try_success']:.3f}" if row["try_success"] == row["try_success"]
             else f">= {row['try_success_low']:.3f}")
        print(f"{sensor}->{gateway} {row['metres']:.1f} m | {config} | {row['runs']} | "
              f"{row['t1_delivery_pct']:.1f} | {row['energy_uj']:.1f} ({row['energy_ratio']:.2f}) | "
              f"{row['t_op_us']:.0f} ({row['time_ratio']:.2f}) | {row['frames_per_msg']:.2f} | "
              f"{row['no_ack_pct']:.2f} | {row['busy_pct']:.2f} | {row['lost_pct']:.2f} | {p} | "
              f"{row['mean_tries']:.2f} | {row['gw_delivered_pct']:.1f} | {row['gw_frames_again_pct']:.2f}")
    for name, rows in (("t3_loops.csv", loops), ("t3_table.csv", table)):
        if rows:
            with open(folder / name, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
                w.writeheader()
                w.writerows(rows)


if __name__ == "__main__":
    main()
