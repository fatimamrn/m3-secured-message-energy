"""Actions that another action dominates, from the energy and time measured on the M3.

An action is a crypto profile with a radio setting (7 profiles x 4 settings = 28). Its
costs depend on the payload class. Dominance is Pareto dominance (no worse on every
objective, better on at least one), checked for every payload class, with and without a
physical risk. Action b dominates action a when:
- each security property of b is no lower than that of a, with and without a physical
  risk: key length (K: 256 or 128 bits), forward secrecy (FS: from how often the key
  changes), post-compromise security (PCS: full rotation every 5 minutes or every 24
  hours), protection against power analysis (SCA: the masked Ascon, needed only when
  there is a physical risk) and integrity (I: a 128-bit tag for every profile). They are
  compared one by one, so the order holds whatever positive weight each is given;
- on the paired sensor nodes of part A, the energy of one message of b is not clearly
  higher and its mean time not clearly longer (95 % interval of the difference);
- both use the same TX power: part A measured good links only (pairs 0.85 to 1.12 m),
  so two powers cannot be compared on poorer links;
- the long events of b come no more often: same N, same full rotation period, batch no
  larger;
- in every class b is clearly better on energy or on time, or better on a property;
- b has no known timing leak on the M3 that a lacks: on the Cortex-M3 the 32 x 32 ->
  64-bit multiplications end early depending on their operands (Arm, Cortex-M3 Technical
  Reference Manual r2p0, table 3.1; BearSSL, "Constant-Time Mul"; Franck et al. 2018,
  doi:10.1109/W-FiCloud.2018.00044), and Monocypher's Poly1305 uses them, so it cannot
  stand in for an AEAD without such multiplications.

usage: python scripts/catalog.py <part A merged folder> <cost tables folder>
"""
import argparse
import csv
import sys
from itertools import permutations
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from campaign_sum_check import CLASSES, PROFILES, SETTINGS, per_node  # noqa: E402

KEY_256 = {"ChaCha20-Poly1305", "AES-256-CCM"}
MASKED = {"Ascon-AEAD128 masked"}
# AEADs whose implementation here uses multiplications with an operand-dependent time on
# the Cortex-M3 (Poly1305 in Monocypher); AES and Ascon use none
VARIABLE_TIME = {"ChaCha20-Poly1305"}
# long events, measured on the M3 with firmware/common/nonce: one counter save (us), one
# save that makes FlashDB change sector (us), and saves per sector change
SAVE_US, SECTOR_US, SAVES_PER_SECTOR = 829, 271440, 106


def s_terms(aead, every, full_s, risk):
    """Security properties of a profile, each as a rank; PCS is 1 when the full rotation
    comes every 5 min, 0 when it comes every 24 h."""
    return {"K": 1.0 if aead in KEY_256 else 0.5,
            "FS": 1.0 if full_s == 300 else 0.7 if every == 100 else 0.3,
            "PCS": 1 if full_s == 300 else 0,
            "SCA": 1.0 if (not risk or aead in MASKED) else 0.0,
            "I": 1.0}           # 128-bit tag for every profile


def gap(x, y):
    """Mean of x - y over paired nodes and its 95 % interval (Student's t)."""
    d = x - y
    h = stats.t.ppf(0.975, len(d) - 1) * d.std(ddof=1) / np.sqrt(len(d))
    return d.mean(), d.mean() - h, d.mean() + h


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("part_a")
    parser.add_argument("tables")
    args = parser.parse_args()
    with open(Path(args.tables) / "costs.csv", newline="") as f:
        cost = {(r["profile"], r["class"], r["setting"]): r for r in csv.DictReader(f)}
    ea, ta = per_node(args.part_a)
    nodes = sorted(ea["P1 small R1"])

    actions = [(p, s) for p in PROFILES for s in SETTINGS]
    info = {}
    for p, s in actions:
        r = cost[(p, "small", s)]
        info[(p, s)] = {"aead": r["aead"], "every": int(r["light_rotation_every"]),
                        "full": int(r["full_rotation_every_s"]), "dbm": int(r["tx_dbm"]),
                        "batch": int(r["batch"])}

    def vec(src, p, cls, s):
        return np.array([src[f"{p} {cls} {s}"][n] for n in nodes])

    def dominates(b, a):
        """None, or the energy and time gaps (b - a) per class when b dominates a."""
        ib, ia = info[b], info[a]
        if ib["dbm"] != ia["dbm"] or ib["every"] != ia["every"] or ib["full"] != ia["full"] \
                or ib["batch"] > ia["batch"]:
            return None
        if ib["aead"] in VARIABLE_TIME and ia["aead"] not in VARIABLE_TIME:
            return None
        better_s = False
        for risk in (False, True):
            tb = s_terms(ib["aead"], ib["every"], ib["full"], risk)
            tq = s_terms(ia["aead"], ia["every"], ia["full"], risk)
            if any(tb[k] < tq[k] for k in tb):
                return None
            better_s |= any(tb[k] > tq[k] for k in tb)
        gaps = {}
        for cls in CLASSES:
            de = gap(vec(ea, *b[:1], cls, b[1]), vec(ea, *a[:1], cls, a[1]))
            dt = gap(vec(ta, *b[:1], cls, b[1]), vec(ta, *a[:1], cls, a[1]))
            if de[1] > 0 or dt[1] > 0:               # clearly worse on energy or time
                return None
            if not (de[2] < 0 or dt[2] < 0 or better_s):
                return None
            gaps[cls] = (de, dt)
        return gaps

    dominated = {}
    for b, a in permutations(actions, 2):
        g = dominates(b, a)
        if g is not None:
            dominated.setdefault(a, []).append((b, g))

    kept = [x for x in actions if x not in dominated]
    print(f"{len(actions)} actions, {len(nodes)} sensor nodes; dominated: {len(dominated)}; "
          f"kept: {len(kept)}")
    for a, by in sorted(dominated.items()):
        for b, g in by:
            e = ", ".join(f"{cls} {g[cls][0][0]:+.2f} uJ [{g[cls][0][1]:+.2f}, {g[cls][0][2]:+.2f}]"
                          for cls in CLASSES)
            t = ", ".join(f"{cls} {g[cls][1][0]:+.1f} us" for cls in CLASSES)
            print(f"  {a[0]} {a[1]} dominated by {b[0]} {b[1]}: energy {e}; time {t}")
    print("kept: " + " ".join(f"{p}-{s}" for p, s in kept))


if __name__ == "__main__":
    main()
