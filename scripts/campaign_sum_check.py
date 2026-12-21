"""Sum check of the energy campaign: part A minus part B.

Part A measures each configuration as it runs on the sensor (nonce, seal, queue, send;
light rotation every N messages); part B measures the crypto actions alone, the radio
asleep. For one payload class and one radio setting the
radio does the same work whatever the profile: same bytes on the air, same batch. So
    share = E_A(profile) - E_B(encryption with its AEAD) - E_B(light rotation of its AEAD) / N
should be the same for every profile. One cost is in A but in neither B nor the radio: at
each new key the nonce counter is saved to the external flash before its first use
(firmware/common/nonce), once every 100 messages for P3 to P6 and once every 1000 for
P1, P2 and P7 (firmware/campaign_radio/main.c). Checks:
1. profiles with the same N give the same share (gap in uJ and in % of the message);
2. the energy of one counter save, from the two pairs of profiles that differ only by N
   (P3 against P2, both Ascon; P4 against P7, both ChaCha20-Poly1305), which use part B
   only for the light rotation: (A gap - B gap) / (1/100 - 1/1000);
3. the power of the crypto part of a message in A against B, on the nodes measured in
   both parts: energy gap over time gap between two profiles with the same N (AES-128
   against Ascon, AES-256 against Ascon, masked against plain Ascon).
Each difference is paired on the nodes of its part (every node ran every action of its
part), part A minus part B; 95 % interval with Student's t, degrees of freedom from
Welch-Satterthwaite.

usage: python scripts/campaign_sum_check.py <part A merged folder> <part B folder> [--csv out.csv]
"""
import argparse
import csv
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from energy_oml import TRIM, aligned_rows, run_energy  # noqa: E402

# the profiles of firmware/campaign_radio/main.c: AEAD, light rotation every N messages
PROFILES = {"P1": ("AES-128-CCM", 1000), "P2": ("Ascon-AEAD128", 1000),
            "P3": ("Ascon-AEAD128", 100), "P4": ("ChaCha20-Poly1305", 100),
            "P5": ("AES-256-CCM", 100), "P6": ("Ascon-AEAD128 masked", 100),
            "P7": ("ChaCha20-Poly1305", 1000)}
CLASSES = {"small": "16+25", "medium": "80+25", "large": "1224+40"}
SETTINGS = ("R1", "R2", "R3", "R4")
SAVES = 1 / 100 - 1 / 1000      # counter saves per message, N = 100 minus N = 1000
SAME_AEAD = (("P3", "P2"), ("P4", "P7"))
HEAVY = (("P1", "P2"), ("P5", "P3"), ("P6", "P3"))      # for check 3


def per_node(folder):
    """Energy (uJ) and time of one action (us) of every run, by configuration and node."""
    rows, traces, notes = aligned_rows(Path(folder) / "manifest.csv", True, TRIM)
    refused = [n for n in notes if "NOT used" in n]
    if refused:
        sys.exit(f"power steps not used in {folder}:\n" + "\n".join(refused))
    e, t = defaultdict(dict), defaultdict(dict)
    for oml, row in rows:
        tt, pp = traces[oml]
        e[row["config"]][row["node"]] = run_energy(tt, pp, row, TRIM)[2] * 1e6
        t[row["config"]][row["node"]] = float(row["t_op_s"]) * 1e6
    return e, t


def paired(a_nodes, b_nodes):
    """Mean of a part A difference minus a part B difference (each an array over the
    nodes of its part), with its standard error and degrees of freedom."""
    se_a2, se_b2 = a_nodes.var(ddof=1) / len(a_nodes), b_nodes.var(ddof=1) / len(b_nodes)
    se2 = se_a2 + se_b2
    df = se2 ** 2 / (se_a2 ** 2 / (len(a_nodes) - 1) + se_b2 ** 2 / (len(b_nodes) - 1))
    return a_nodes.mean() - b_nodes.mean(), np.sqrt(se2), df


def interval(mean, se, df, scale=1.0):
    h = stats.t.ppf(0.975, df) * se
    return mean * scale, (mean - h) * scale, (mean + h) * scale


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("part_a")
    parser.add_argument("part_b")
    parser.add_argument("--csv")
    args = parser.parse_args()
    ea, ta = per_node(args.part_a)
    eb, tb = per_node(args.part_b)
    a_nodes = sorted(set.intersection(*(set(ea[f"{p} {c} {s}"]) for p in PROFILES
                                        for c in CLASSES for s in SETTINGS)))
    b_nodes = sorted(set.intersection(*(set(v) for v in eb.values())))

    def a_vec(p, cls, s, nodes=a_nodes, src=ea):
        return np.array([src[f"{p} {cls} {s}"][n] for n in nodes])

    def b_vec(p, cls, nodes=b_nodes, src=eb):
        """Crypto of one message of profile p in part B: encryption + light rotation / N."""
        alg, every = PROFILES[p]
        return np.array([src[f"{alg} encrypt {CLASSES[cls]}"][n]
                         + src[f"light rotation {alg}"][n] / every for n in nodes])

    print(f"part A: {len(a_nodes)} sensor nodes; part B: {len(b_nodes)} nodes; trim "
          f"{100 * TRIM:g} %")

    # 1. same N, same share
    pairs, rows = [], []
    for cls in CLASSES:
        for s in SETTINGS:
            share = {p: a_vec(p, cls, s).mean() - b_vec(p, cls).mean() for p in PROFILES}
            for p, q in combinations(PROFILES, 2):
                if PROFILES[p][1] == PROFILES[q][1]:
                    d = interval(*paired(a_vec(p, cls, s) - a_vec(q, cls, s),
                                         b_vec(p, cls) - b_vec(q, cls)))
                    message = max(a_vec(p, cls, s).mean(), a_vec(q, cls, s).mean())
                    pairs.append((f"{cls} {s}", p, q, d, 100 * abs(d[0]) / message))
            rows.append({"class": cls, "setting": s,
                         **{f"share_{p}_uj": share[p] for p in PROFILES}})
    light = [x for x in pairs if {x[1], x[2]} <= {"P2", "P3", "P4", "P7"}]
    heavy = [x for x in pairs if x not in light]
    print("\n1. profiles with the same N: share of one minus share of the other")
    for name, group in (("Ascon or ChaCha20 against each other", light),
                        ("one of them AES or masked Ascon", heavy)):
        out0 = sum(not x[3][1] <= 0 <= x[3][2] for x in group)
        worst = max(group, key=lambda x: x[4])
        print(f"   {name}: {len(group)} pairs, {out0} with an interval without 0 "
              f"({0.05 * len(group):.1f} expected by chance alone); largest gap "
              f"{worst[3][0]:+.3f} uJ = {worst[4]:.2f} % of the message ({worst[0]}, "
              f"{worst[1]} - {worst[2]})")

    # 2. one counter save, from the pairs with the same AEAD
    print("\n2. one save of the nonce counter, (A gap - B gap) / (1/100 - 1/1000), pairs "
          "with the same AEAD")
    for label, classes in (("small and medium, 8 cells", ("small", "medium")),
                           ("large, 4 cells", ("large",))):
        a_gap = np.mean([a_vec(p, c, s) - a_vec(q, c, s) for c in classes for s in SETTINGS
                         for p, q in SAME_AEAD], axis=0)
        b_gap = np.mean([b_vec(p, c) - b_vec(q, c) for c in classes for s in SETTINGS
                         for p, q in SAME_AEAD], axis=0)
        save = interval(*paired(a_gap, b_gap), 1 / SAVES)
        print(f"   {label}: {save[0]:.0f} uJ [{save[1]:.0f}, {save[2]:.0f}]")
        cells = [interval(*paired(a_vec(p, c, s) - a_vec(q, c, s), b_vec(p, c) - b_vec(q, c)),
                          1 / SAVES) for c in classes for s in SETTINGS for p, q in SAME_AEAD]
        print(f"     each cell and pair: {min(x[0] for x in cells):.0f} to "
              f"{max(x[0] for x in cells):.0f} uJ")
        for row in rows:
            if row["class"] in classes:
                row["counter_save_uj"], row["counter_save_ci95_low_uj"], \
                    row["counter_save_ci95_high_uj"] = save

    # 3. crypto power in A against B, on the nodes of both parts
    both = sorted(set(a_nodes) & set(b_nodes))
    print(f"\n3. power of the crypto gap, A over B (energy gap over time gap, mean of the 4 "
          f"settings), on the {len(both)} nodes of both parts: {', '.join(both)}")
    for p, q in HEAVY:
        for cls in CLASSES:
            ratio = []
            for n in both:
                pa = np.mean([(ea[f"{p} {cls} {s}"][n] - ea[f"{q} {cls} {s}"][n])
                              / (ta[f"{p} {cls} {s}"][n] - ta[f"{q} {cls} {s}"][n])
                              for s in SETTINGS])
                ka, kb = (f"{PROFILES[x][0]} encrypt {CLASSES[cls]}" for x in (p, q))
                pb = (eb[ka][n] - eb[kb][n]) / (tb[ka][n] - tb[kb][n])
                ratio.append(pa / pb)
            dt_a = np.mean([np.mean(a_vec(p, cls, s, src=ta) - a_vec(q, cls, s, src=ta))
                            for s in SETTINGS])
            dt_b = np.mean([tb[ka][n] - tb[kb][n] for n in b_nodes])
            print(f"   {p} - {q} {cls}: {np.mean(ratio):.3f} ({min(ratio):.3f} to "
                  f"{max(ratio):.3f}); time gap A over B, all nodes: {dt_a / dt_b:.3f}")

    print("\nclass setting | radio share uJ: N = 1000 (P1 P2 P7) | N = 100 (P3 P4 P5 P6)")
    for row in rows:
        print(f"{row['class']} {row['setting']} | "
              + " ".join(f"{row[f'share_{p}_uj']:.2f}" for p in ("P1", "P2", "P7")) + " | "
              + " ".join(f"{row[f'share_{p}_uj']:.2f}" for p in ("P3", "P4", "P5", "P6")))
    print("\nsame N, share of the first profile minus the second, uJ [95 % CI], % of the message")
    for name, p, q, d, pct in pairs:
        print(f"{name} | {p} - {q} | {d[0]:+.3f} [{d[1]:+.3f}, {d[2]:+.3f}] | {pct:.2f} %")
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    main()
