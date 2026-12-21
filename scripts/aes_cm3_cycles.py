"""Cycles of AES-CCM with the Cortex-M3 assembly AES next to RIOT's AES, from the logs of
scripts/run_bench_aes_cm3_m3.sh.

Each log line "cyc;<build>;<operation>;<algorithm>;<sizes>;<cycles of each run>" gives
the median of its runs. As in the reference bench (scripts/compiler_check.py), a result
is the median over the four placements. RIOT's AES comes from the reference -O3 bench
(the cycles folder of scripts/run_bench_m3.sh, REFERENCE below); the build of this run
with RIOT's AES at placement 0 must give the same cycles, which checks the node and the run.

usage: python scripts/aes_cm3_cycles.py <results folder of scripts/run_bench_aes_cm3_m3.sh>
"""
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# the cycles folder of scripts/run_bench_m3.sh (its -O3 builds); set it to your own run
REFERENCE = ROOT / "results" / "bench_m3" / "cycles"
LINE = re.compile(r";cyc;([^;]+);([^;]+);([^;]+);([^;]+);([\d,]+)\s*$")
ALGS = ("AES-128-CCM", "AES-256-CCM", "Ascon-AEAD128")


def read(paths):
    """{(build, operation, algorithm, sizes): median cycles}"""
    out = {}
    for path in paths:
        for line in Path(path).read_text(errors="replace").splitlines():
            m = LINE.search(line)
            if m:
                build, op, alg, sizes, runs = m.groups()
                out[(build, op, alg, sizes)] = statistics.median(int(x) for x in runs.split(","))
    return out


def over_pads(cycles, prefix):
    """{(operation, algorithm, sizes): median over the placements of builds `prefix`*}"""
    groups = defaultdict(list)
    for (build, op, alg, sizes), c in cycles.items():
        if build.startswith(prefix):
            groups[(op, alg, sizes)].append(c)
    return {k: (statistics.median(v), len(v)) for k, v in groups.items()}


def main():
    out = Path(sys.argv[1])
    now = read(sorted(out.glob("bench_*.log")))
    ref = read(sorted(REFERENCE.glob("bench_O3_pad*.log")))
    cm3 = over_pads(now, "O3_cm3_pad")
    riot = over_pads(ref, "O3_pad")

    print("check: RIOT's AES at placement 0, this run against the reference run")
    worst = 0.0
    for (build, op, alg, sizes), c in sorted(now.items()):
        if build == "O3_riot_pad0" and alg in ALGS:
            r = ref.get(("O3_pad0", op, alg, sizes))
            if r:
                gap = (c - r) / r
                worst = max(worst, abs(gap))
                print(f"  {op:8s} {alg:14s} {sizes:8s} {c:9.0f} against {r:9.0f} ({gap:+.2%})")
    print(f"  largest gap {worst:.2%}")

    print("\nmedian over the placements (number of placements in brackets)")
    print(f"  {'operation':8s} {'algorithm':14s} {'sizes':8s} {'RIOT AES':>12s} {'CM3 AES':>12s} "
          f"{'speed-up':>9s} {'CM3 / Ascon':>12s}")
    for (op, alg, sizes), (c, n) in sorted(cm3.items()):
        if alg not in ("AES-128-CCM", "AES-256-CCM") or op not in ("init", "encrypt"):
            continue
        r, rn = riot.get((op, alg, sizes), (float("nan"), 0))
        ascon = cm3.get((op, "Ascon-AEAD128", sizes), (float("nan"), 0))[0]
        print(f"  {op:8s} {alg:14s} {sizes:8s} {r:9.0f} ({rn}) {c:9.0f} ({n}) {r / c:8.2f}x "
              f"{c / ascon if op == 'encrypt' else float('nan'):11.2f}")


if __name__ == "__main__":
    main()
