"""Cost table: the measured cost of each action on the M3.

Two tables, written to an output folder and copied into an archive folder if asked:
- costs.csv, one line per configuration (7 profiles x 3 payload classes x 4 radio
  settings): the energy of one message as part A measured it on the running sensor
  (radio, crypto, light rotations and counter saves included), with its 95 % interval
  over the sensor nodes, the energy per message byte, the time of one message, and the
  idle and load powers. It is split into three parts: crypto = the encryption measured
  alone (part B); rotation = (light rotation of part B + one save of the nonce counter)
  / N; radio = the rest, which also holds the about 4 % more that AES
  and masked Ascon take inside the running firmware (sum check). The crypto comes with
  its placement range: the times seen at the four placements of the cycle bench (-O3) and
  in part B, at part B's power; another firmware places the code elsewhere.
- costs_parts.csv, the costs that are not per message: each crypto action alone (part
  B), the full rotation exchange of the sensor with its radio (part A, at R2's power), the
  save of the nonce counter at each new key (sum check), the idle power of the board.
Full rotations come on a clock, as a period per profile (P7 every 5 minutes, the others
every 24 hours): each adds one full rotation exchange and one counter save (its new key).

usage: python scripts/cost_table.py <part A merged folder> <part B folder>
           <cycle bench folder> <out folder> [--archive <folder>]
"""
import argparse
import csv
import re
import shutil
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from campaign_crypto_check import CPU_HZ, bench_cycles, bench_usual  # noqa: E402
from campaign_sum_check import CLASSES, PROFILES, SETTINGS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# full rotation period of each profile, s: P7 every 5 min, the others every 24 h
FULL_EVERY_S = {p: 300 if p == "P7" else 86400 for p in PROFILES}


def read_csv(path, key):
    with open(path, newline="") as f:
        return {row[key]: row for row in csv.DictReader(f)}


def explicit_nonce_bytes():
    """Explicit nonce sent with each message (firmware/common/replay/replay.h)."""
    text = (ROOT / "firmware/common/replay/replay.h").read_text()
    return int(re.search(r"#define REPLAY_EXPLICIT_LEN\s+(\d+)", text).group(1))


def placement(action, part_b, bench):
    """Energy range (uJ) of a part B action over the placements seen: the four placements
    of the cycle bench and part B's own, at part B's power (energy scales with time)."""
    row = part_b[action]
    cyc = float(row["t_op_us"]) * 1e-6 * CPU_HZ
    b = bench_cycles(action, bench)
    if b is None:
        return float("nan"), float("nan")
    e = float(row["energy_uj_mean"])
    return e * min(b[1] / cyc, 1.0), e * max(b[2] / cyc, 1.0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("part_a")
    parser.add_argument("part_b")
    parser.add_argument("bench")
    parser.add_argument("out")
    parser.add_argument("--archive")
    args = parser.parse_args()
    a_dir, b_dir = Path(args.part_a), Path(args.part_b)

    cfg = yaml.safe_load((ROOT / "config/default.yaml").read_text())["messages"]
    energy_a = read_csv(a_dir / "energy.csv", "config")
    table_a = read_csv(a_dir / "partA_table.csv", "configuration")
    save_row = read_csv(a_dir / "sum_check.csv", "class")["small"]    # small and medium cells
    part_b = read_csv(b_dir / "partB_table.csv", "action")
    bench = bench_usual(args.bench)
    nonce = explicit_nonce_bytes()
    save = [float(save_row[k]) for k in ("counter_save_uj", "counter_save_ci95_low_uj",
                                         "counter_save_ci95_high_uj")]

    rows = []
    for p, (alg, every) in PROFILES.items():
        for cls, sizes in CLASSES.items():
            payload = cfg["payload"][cls]
            enc = f"{alg} encrypt {sizes}"
            e_crypto = float(part_b[enc]["energy_uj_mean"])
            low, high = placement(enc, part_b, bench)
            e_rot = (float(part_b[f"light rotation {alg}"]["energy_uj_mean"]) + save[0]) / every
            for s in SETTINGS:
                name = f"{p} {cls} {s}"
                a, t = energy_a[name], table_a[name]
                e = float(a["energy_uj_mean"])
                rows.append({
                    "profile": p, "aead": alg, "light_rotation_every": every,
                    "full_rotation_every_s": FULL_EVERY_S[p], "class": cls,
                    "message_bytes": payload["message"], "ad_bytes": payload["ad"],
                    "sealed_bytes": nonce + payload["message"] + cfg["tag_bytes"],
                    "setting": s, "tx_dbm": cfg["radio_dbm"][s], "batch": cfg["batching"][s],
                    "nodes": int(a["runs"]),
                    "e_message_uj": e, "e_message_sd_uj": float(a["energy_uj_sd"]),
                    "e_message_ci95_low_uj": float(a["energy_uj_ci95_low"]),
                    "e_message_ci95_high_uj": float(a["energy_uj_ci95_high"]),
                    "ci95_half_width_pct": float(t["ci95_half_width_pct"]),
                    "e_per_message_byte_uj": e / payload["message"],
                    "t_message_us": float(a["t_op_us"]),
                    "p_idle_mw": float(a["p_idle_mw"]), "p_load_mw": float(a["p_load_mw"]),
                    "e_crypto_uj": e_crypto, "e_crypto_placement_low_uj": low,
                    "e_crypto_placement_high_uj": high,
                    "e_rotation_uj": e_rot, "e_radio_uj": e - e_crypto - e_rot,
                    "delivered_pct": float(t["delivered_pct"]), "rssi_dbm": float(t["rssi_dbm"])})

    parts = []
    for action, row in sorted(part_b.items()):
        low, high = placement(action, part_b, bench)
        kind = ("encryption" if " encrypt " in action else "light rotation"
                if action.startswith("light rotation") else "full rotation step")
        parts.append({
            "item": action, "kind": kind, "nodes": int(row["nodes"]),
            "energy_uj": float(row["energy_uj_mean"]), "energy_sd_uj": float(row["energy_uj_sd"]),
            "energy_ci95_low_uj": float(row["energy_uj_ci95_low"]),
            "energy_ci95_high_uj": float(row["energy_uj_ci95_high"]),
            "placement_low_uj": low, "placement_high_uj": high,
            "time_us": float(row["t_op_us"]), "cycles": float(row["cycles"]),
            "p_idle_mw": float(row["p_idle_mw"]), "p_load_mw": float(row["p_load_mw"]),
            "note": "measured alone, radio asleep; inside the part A firmware AES and masked "
                    "Ascon took about 4 % more (sum check)" if kind == "encryption" else
                    "HKDF ratchet to the next epoch, then the AEAD set to the new key"
                    if kind == "light rotation" else "sensor side, crypto only"})
    ex = energy_a["full rotation exchange"]
    parts.append({
        "item": "full rotation exchange", "kind": "full rotation", "nodes": int(ex["runs"]),
        "energy_uj": float(ex["energy_uj_mean"]), "energy_sd_uj": float(ex["energy_uj_sd"]),
        "energy_ci95_low_uj": float(ex["energy_uj_ci95_low"]),
        "energy_ci95_high_uj": float(ex["energy_uj_ci95_high"]),
        "placement_low_uj": float("nan"), "placement_high_uj": float("nan"),
        "time_us": float(ex["t_op_us"]), "cycles": float("nan"),
        "p_idle_mw": float(ex["p_idle_mw"]), "p_load_mw": float(ex["p_load_mw"]),
        "note": f"sensor side with its radio at R2's power ({cfg['radio_dbm']['R2']} dBm): "
                "start, R1 sent, listening until R2, finish; add one counter save for its new key"})
    parts.append({
        "item": "nonce counter save", "kind": "counter save", "nodes": int(ex["runs"]),
        "energy_uj": save[0], "energy_sd_uj": float("nan"), "energy_ci95_low_uj": save[1],
        "energy_ci95_high_uj": save[2], "placement_low_uj": float("nan"),
        "placement_high_uj": float("nan"), "time_us": float("nan"), "cycles": float("nan"),
        "p_idle_mw": float("nan"), "p_load_mw": float("nan"),
        "note": "one save to the external flash at each new key, from part A minus part B "
                "(small and medium cells of scripts/campaign_sum_check.py); a save takes 0.82 ms, "
                "and one in about 106 takes 271 ms when FlashDB changes sector"})
    idle = [float(r["p_idle_mw"]) for r in energy_a.values()]
    parts.append({
        "item": "board idle power", "kind": "idle", "nodes": int(ex["runs"]),
        "energy_uj": float("nan"), "energy_sd_uj": float("nan"),
        "energy_ci95_low_uj": float("nan"), "energy_ci95_high_uj": float("nan"),
        "placement_low_uj": float("nan"), "placement_high_uj": float("nan"),
        "time_us": float("nan"), "cycles": float("nan"),
        "p_idle_mw": sum(idle) / len(idle), "p_load_mw": float("nan"),
        "note": "M3 board between messages: RIOT idle (light sleep), radio in SLEEP; mean of "
                "the idle parts of part A; every energy in these tables is added to it"})

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in (("costs.csv", rows), ("costs_parts.csv", parts)):
        with open(out / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(data)
        if args.archive:
            Path(args.archive).mkdir(parents=True, exist_ok=True)
            shutil.copy2(out / name, Path(args.archive) / name)
    half = [r["ci95_half_width_pct"] for r in rows]
    print(f"costs.csv: {len(rows)} configurations, {rows[0]['nodes']} sensor nodes each; "
          f"95 % half-width {min(half):.2f} to {max(half):.2f} %")
    print(f"costs_parts.csv: {len(parts)} items; counter save {save[0]:.0f} uJ "
          f"[{save[1]:.0f}, {save[2]:.0f}]")
    gap = max(abs(r["e_crypto_uj"] + r["e_rotation_uj"] + r["e_radio_uj"] - r["e_message_uj"])
              for r in rows)
    print(f"crypto + rotation + radio against the measured message: {gap:.2e} uJ at most")


if __name__ == "__main__":
    main()
