"""Which optimization level for the firmware? Cycle bench at -Os, -O2 and -O3 on the M3.

RIOT builds the whole firmware with one level (CFLAGS_OPT, -Os by default on Cortex-M);
the masked Ascon module keeps -Os in every build (its Makefile). Each level is built with
several paddings ahead of the crypto code, since placement alone moves cycle counts by up
to 12.48 % on the M3. The usual cost of an operation at a level
is the median, over the placements, of the medians of its runs (eBACS reports medians).
Rule fixed before the measurement:
  1. a level replaces -Os only if its usual cost is below that of -Os for every operation;
  2. if -O2 and -O3 both do, -O3 is kept only if its usual cost is below that of -O2 for
     every operation, otherwise -O2 (GCC: -O2 does nearly all the optimizations that do
     not trade space for speed);
  3. otherwise -Os stays, and the gains and losses are reported.
Comparing the slowest placement of one level with the fastest of the other cannot see a
gain smaller than the placement spread (12.48 % for ChaCha20-Poly1305 on 16 bytes): that
stricter test is printed too, as a check of how robust each gain is.
Operations: encryption and decryption of the five AEADs at the three sizes, the light
rotation and the three steps of the full rotation. Key setup is shown apart: it runs
once per key, at rotations.

Also printed: the change of each operation against -Os (usual costs), the placement
spread of each level and the build sizes.

usage: python scripts/compiler_check.py <results folder>
  needs the serial logs bench_<level>_pad<n>.log, and sizes.txt
"""
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

STAMP = re.compile(r"^\d+\.\d+;[^;]*;")  # serial_aggregator: "time;node;text"
LEVELS = ["Os", "O2", "O3"]
RULE_OPS = ("encrypt", "decrypt", "light rotation", "full rotation, sensor start",
            "full rotation, sensor finish", "full rotation, gateway answer")


def lines(path):
    for line in Path(path).read_text(errors="replace").splitlines():
        yield STAMP.sub("", line).strip()


def main():
    folder = Path(sys.argv[1])
    med = defaultdict(dict)         # (level, op, alg, size) -> {pad: median cycles}
    errors = []
    for path in sorted(folder.glob("bench_*_pad*.log")):
        for text in lines(path):
            if text.startswith("error;"):
                errors.append(f"{path.name}: {text}")
            if not text.startswith("cyc;"):
                continue
            _, build, op, alg, size, values = text.split(";")
            level, pad = build.rsplit("_pad", 1)
            med[(level, op, alg, size)][int(pad)] = float(np.median(
                [int(v) for v in values.split(",")]))
    pads = sorted({p for d in med.values() for p in d})
    keys = sorted({k[1:] for k in med})
    print(f"levels {LEVELS}, paddings {pads}; error lines: {len(errors)}")
    for e in errors:
        print(f"  {e}")

    def complete(level, key):
        d = med.get((level,) + key)
        return d if d and len(d) == len(pads) else None

    def usual(level, key):
        """Median over the placements of the run medians, or None if a placement is missing."""
        d = complete(level, key)
        return float(np.median(list(d.values()))) if d else None

    def lower(a, b, key):
        """True if the usual cost of level a is below that of level b (the rule)."""
        ua, ub = usual(a, key), usual(b, key)
        return None if ua is None or ub is None else ua < ub

    def faster(a, b, key):
        """True if level a is faster than level b at every pair of placements (the check)."""
        da, db = complete(a, key), complete(b, key)
        if da is None or db is None:
            return None
        return max(da.values()) < min(db.values())

    print("\nmedian cycles over the placements, and change against -Os")
    print("operation | algorithm | size | Os | O2 (change) | O3 (change)")
    for key in keys:
        row = []
        base = complete("Os", key)
        for level in LEVELS:
            d = complete(level, key)
            if d is None:
                row.append("missing")
                continue
            m = float(np.median(list(d.values())))
            row.append(f"{m:.0f}" if level == "Os" or base is None else
                       f"{m:.0f} ({100 * (m / np.median(list(base.values())) - 1):+.1f} %)")
        print(f"{key[0]} | {key[1]} | {key[2]} | " + " | ".join(row))

    print("\nplacement spread per level: slowest over fastest median - 1, worst operation")
    for level in LEVELS:
        worst = max(((max(d.values()) / min(d.values()) - 1, k[1:]) for k, d in med.items()
                     if k[0] == level and k[1] in RULE_OPS and len(d) == len(pads)),
                    default=(float("nan"), None))
        print(f"  {level}: {100 * worst[0]:.2f} % ({worst[1]})")

    rule_keys = [k for k in keys if k[0] in RULE_OPS]

    def compare(a, b):
        """Prints how a compares with b; True if a's usual cost is lower for every operation."""
        res = [lower(a, b, k) for k in rule_keys]
        strict = [faster(a, b, k) for k in rule_keys]
        print(f"\n{a} against {b}: usual cost lower for {sum(r is True for r in res)} of "
              f"{len(rule_keys)} operations; faster at every pair of placements for "
              f"{sum(s is True for s in strict)}")
        for k, r, s in zip(rule_keys, res, strict):
            if r is not True or s is not True:
                da, db = complete(a, k), complete(b, k)
                span = (f"{a} {min(da.values()):.0f}-{max(da.values()):.0f}, "
                        f"{b} {min(db.values()):.0f}-{max(db.values()):.0f}") if da and db else "missing"
                what = "usual cost NOT lower" if r is not True else "lower, within the placement spread"
                print(f"  {what}: {k[0]} {k[1]} {k[2]} ({span})")
        return all(r is True for r in res)

    qualifies = {level: compare(level, "Os") for level in ("O2", "O3")}
    if qualifies["O2"] and qualifies["O3"]:
        choice = "O3" if compare("O3", "O2") else "O2"
    else:
        choice = "O3" if qualifies["O3"] else "O2" if qualifies["O2"] else "Os"
    print(f"=> level kept by the rule: -{choice}")

    print("\nkey setup (not in the rule), median cycles over the placements:")
    for key in keys:
        if key[0] == "init":
            vals = [complete(level, key) for level in LEVELS]
            print(f"  {key[1]}: " + ", ".join(
                f"{level} {np.median(list(v.values())):.0f}" if v else f"{level} missing"
                for level, v in zip(LEVELS, vals)))

    sizes = folder / "sizes.txt"
    if sizes.exists():
        print("\nbuild sizes (text, data, bss) without padding:")
        for line in sizes.read_text().splitlines():
            if line.split()[0].endswith("_pad0"):
                print(f"  {line}")


if __name__ == "__main__":
    main()
