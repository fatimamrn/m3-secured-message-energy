"""Checks of the energy campaign's part A (firmware/campaign_radio), and its table.

From the serial log (sensors and gateways), pairs.txt (sensor, gateway, channel, distance)
and energy.csv (scripts/energy_oml.py):
- for every measured loop of every pair, what the sensor sent against what its gateway
  opened: messages delivered (opened / sent), wrong tags (must be 0: the gateway follows
  the keys), light rotations seen by the gateway against the ones expected from the
  sensor's message count, and for the full rotation exchange, the exchanges on both sides
  and the same new key (first 4 bytes, test keys);
- link quality: mean RSSI and lowest LQI seen by the gateway, frames
  without ACK and CSMA-CA failures seen by the sensor;
- for each configuration: energy of one message (or one exchange) with its 95 %
  interval, power added, time of one message, delivery. Written to partA_table.csv.

usage: python scripts/campaign_radio_check.py <results folder>
"""
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

TIME = re.compile(r"^\d+\.\d+$")
EVERY = {"P1": 1000, "P2": 1000, "P3": 100, "P4": 100, "P5": 100, "P6": 100, "P7": 1000}


def main():
    folder = Path(sys.argv[1])
    gateway_of = {}
    for line in (folder / "pairs.txt").read_text().splitlines():
        sensor, gateway = line.split()[:2]
        gateway_of[f"m3-{sensor}"] = f"m3-{gateway}"

    runs = defaultdict(dict)        # sensor node -> k -> run
    sent = {}                       # (sensor, name, run) -> numbers
    got = {}                        # (gateway, name, run) -> numbers
    for line in (folder / "campaign_radio.log").read_text(errors="replace").splitlines():
        f = line.strip().split(";")
        if len(f) < 4 or not TIME.match(f[0]):
            continue
        node, text = f[1], f[2:]
        if text[0] == "cr" and len(text) >= 7 and text[2] == "load":
            runs[node][int(text[3])] = int(text[6])
        elif text[0] == "cr" and len(text) >= 13 and text[2] == "idle":
            k = int(text[3])
            sent[(node, text[4], runs[node].get(k))] = {
                "msgs": int(text[5]), "ms": int(text[6]), "frames": int(text[7]),
                "no_ack": int(text[8]), "busy": int(text[9]), "lost": int(text[10]),
                "timeouts": int(text[11]), "key": text[12]}
        elif text[0] == "gw" and len(text) >= 13 and text[1].isdigit():
            got[(node, text[2], int(text[1]))] = {
                "opened": int(text[3]), "tag": int(text[4]), "replay": int(text[5]),
                "other": int(text[6]), "frames": int(text[7]), "rssi": int(text[8]),
                "lqi": int(text[9]), "rotations": int(text[10]), "exchanges": int(text[11]),
                "key": text[12]}

    problems, per_config = [], defaultdict(list)
    for (sensor, name, run), s in sorted(sent.items()):
        g = got.get((gateway_of.get(sensor), name, run))
        if g is None:
            problems.append(f"{sensor} {name} run {run}: no gateway line")
            continue
        if name == "full rotation exchange":
            ok = g["exchanges"] >= s["msgs"] and s["key"] == g["key"]
            delivered = s["msgs"] / (s["msgs"] + s["lost"] + s["timeouts"]) if s["msgs"] else 0.0
            if not ok:
                problems.append(f"{sensor} {name} run {run}: exchanges {s['msgs']} against "
                                f"{g['exchanges']}, keys {s['key']} and {g['key']}")
        else:
            expected_rot = max(0, (s["msgs"] - 1) // EVERY[name.split()[0]])
            delivered = g["opened"] / s["msgs"] if s["msgs"] else 0.0
            if g["tag"] or abs(g["rotations"] - expected_rot) > 1:
                problems.append(f"{sensor} {name} run {run}: wrong tags {g['tag']}, rotations "
                                f"{g['rotations']} against {expected_rot}")
        per_config[name].append({"delivered": delivered, "rssi": g["rssi"], "lqi": g["lqi"],
                                 "no_ack": s["no_ack"], "busy": s["busy"],
                                 "frames": s["frames"], "lost": s["lost"]})
    print(f"loops checked: {len(sent)}; problems: {len(problems)}")
    for p in problems:
        print(f"  {p}")

    energy = {}
    if (folder / "energy.csv").exists():
        with open(folder / "energy.csv", newline="") as f:
            energy = {row["config"]: row for row in csv.DictReader(f)}
    print("\nconfiguration | loops | delivered % (lowest) | mean RSSI dBm | lowest LQI | frames "
          "without ACK % | CSMA failures % | time of one message us | added power mW | "
          "energy uJ [95 % CI] (half-width %)")
    rows = []
    for name in sorted(per_config):
        v = per_config[name]
        d = np.array([x["delivered"] for x in v])
        frames = sum(x["frames"] for x in v)
        no_ack = 100 * sum(x["no_ack"] for x in v) / frames if frames else float("nan")
        busy = 100 * sum(x["busy"] for x in v) / frames if frames else float("nan")
        e = energy.get(name)
        row = {"configuration": name, "loops": len(v), "delivered_pct": 100 * d.mean(),
               "delivered_lowest_pct": 100 * d.min(),
               "rssi_dbm": float(np.mean([x["rssi"] for x in v])),
               "lqi_lowest": min(x["lqi"] for x in v), "no_ack_pct": no_ack, "busy_pct": busy}
        text = ""
        if e:
            mean, low, high = (float(e[k]) for k in ("energy_uj_mean", "energy_uj_ci95_low",
                                                       "energy_uj_ci95_high"))
            row.update({"t_op_us": float(e["t_op_us"]),
                        "added_mw": float(e["p_load_mw"]) - float(e["p_idle_mw"]),
                        "energy_uj_mean": mean, "energy_uj_ci95_low": low,
                        "energy_uj_ci95_high": high,
                        "ci95_half_width_pct": 100 * (high - low) / 2 / mean})
            text = (f" | {row['t_op_us']:.1f} | {row['added_mw']:.2f} | {mean:.2f} "
                    f"[{low:.2f}, {high:.2f}] ({row['ci95_half_width_pct']:.2f})")
        print(f"{name} | {len(v)} | {row['delivered_pct']:.3f} ({row['delivered_lowest_pct']:.3f}) | "
              f"{row['rssi_dbm']:.1f} | {row['lqi_lowest']} | {no_ack:.3f} | {busy:.3f}{text}")
        rows.append(row)
    if rows:
        keys = sorted({k for r in rows for k in r}, key=lambda k: list(rows[0]).index(k)
                      if k in rows[0] else 99)
        with open(folder / "partA_table.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    main()
