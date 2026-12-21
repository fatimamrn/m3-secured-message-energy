"""Robustness checks of the merged part A of the energy campaign.

The interval of each configuration (scripts/energy_oml.py) treats the sensor nodes as
independent, one run per node. The nodes were measured in rounds of 3 or 4 pairs, which
share the time of day, the channels and the clock offset of their round. This script
shows whether that matters, and whether the trim does:
- trim: mean energy of each configuration with half and twice the trim, the steps being
  found once with the trim used, as energy_oml.py does for each run;
- rounds: one-way analysis of variance of the node energies by round, for each
  configuration (NIST/SEMATECH e-Handbook, section 7.4.3); the intraclass correlation of
  the one-way model (n0, the mean round size for unequal rounds), the design effect
  1 + (n0 - 1) x ICC (Kish 1965) and the half-width it would give; and the interval from
  the round means alone (rounds as the unit, Student's t), the most cautious view.

usage: python scripts/campaign_radio_stats.py <merged folder> [--trim 0.05]
"""
import argparse
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from energy_oml import TRIM, aligned_rows, run_energy  # noqa: E402


def half_width(values):
    """Half-width of the 95 % interval of the mean, in % of the mean."""
    v = np.asarray(values)
    return 100 * stats.t.ppf(0.975, len(v) - 1) * v.std(ddof=1) / np.sqrt(len(v)) / v.mean()


def round_effect(groups):
    """p of the one-way analysis of variance, intraclass correlation (0 when negative),
    design effect, for a list of arrays (one per round)."""
    n, k = sum(len(g) for g in groups), len(groups)
    p = stats.f_oneway(*groups).pvalue
    grand = np.concatenate(groups).mean()
    msb = sum(len(g) * (g.mean() - grand) ** 2 for g in groups) / (k - 1)
    msw = sum(((g - g.mean()) ** 2).sum() for g in groups) / (n - k)
    n0 = (n - sum(len(g) ** 2 for g in groups) / n) / (k - 1)
    icc = max(0.0, (msb - msw) / (msb + (n0 - 1) * msw))
    return p, icc, 1 + (n0 - 1) * icc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--trim", type=float, default=TRIM)
    args = parser.parse_args()
    trims = (args.trim, args.trim / 2, args.trim * 2)

    rows, traces, _ = aligned_rows(Path(args.folder) / "manifest.csv", True, args.trim)
    # energy (uJ) of each run at the three trims, by configuration and by round
    energy = defaultdict(lambda: defaultdict(list))
    for oml, row in rows:
        t, p = traces[oml]
        rnd = Path(row["oml"]).parent.parent.name or "one round"
        energy[row["config"]][rnd].append([run_energy(t, p, row, x)[2] * 1e6 for x in trims])

    out = []
    for config, by_round in energy.items():
        runs = np.array([e for r in by_round.values() for e in r])
        main_e = runs[:, 0]
        change = [100 * (runs[:, i].mean() - main_e.mean()) / main_e.mean() for i in (1, 2)]
        half = half_width(main_e)
        groups = [np.array(r)[:, 0] for r in by_round.values()]
        if len(groups) < 2:
            sys.exit("one round only: nothing to compare")
        p, icc, deff = round_effect(groups)
        half_rounds = half_width([g.mean() for g in groups])
        out.append({"config": config, "change": change, "trim_vs_half": max(map(abs, change)) / half,
                    "p": p, "icc": icc, "deff": deff, "half": half,
                    "half_deff": half * np.sqrt(deff), "half_rounds": half_rounds})

    sizes = [len(r) for r in next(iter(energy.values())).values()]
    print(f"{sum(sizes)} sensor nodes in {len(sizes)} rounds ({', '.join(map(str, sizes))}), "
          f"{len(out)} configurations, trim {100 * args.trim:g} %")
    for i, x in enumerate(trims[1:]):
        c = [o["change"][i] for o in out]
        print(f"trim {100 * x:g} %: configuration means change by {min(c):+.3f} to {max(c):+.3f} %")
    print(f"largest change with the trim, against the half-width of the interval: "
          f"{100 * max(o['trim_vs_half'] for o in out):.0f} %")
    print(f"rounds, one-way analysis of variance: p < 0.05 for {sum(o['p'] < 0.05 for o in out)} "
          f"of {len(out)} configurations ({0.05 * len(out):.1f} expected by chance alone), "
          f"p < 0.01 for {sum(o['p'] < 0.01 for o in out)}")
    icc = sorted(o["icc"] for o in out)
    print(f"intraclass correlation: median {np.median(icc):.3f}, largest {icc[-1]:.3f}")
    for key, label in (("half", "over the nodes"), ("half_deff", "with the design effect"),
                       ("half_rounds", "from the round means")):
        h = [o[key] for o in out]
        print(f"half-width {label}: median {np.median(h):.2f} %, largest {max(h):.2f} %, "
              f"above 2 %: {sum(x > 2 for x in h)}")
    print()
    print("configuration | p | ICC | design effect | half-width % over the nodes, with the "
          "design effect, from the round means | change % with half, twice the trim")
    for o in sorted(out, key=lambda o: o["p"]):
        print(f"{o['config']} | {o['p']:.3f} | {o['icc']:.3f} | {o['deff']:.2f} | {o['half']:.2f}, "
              f"{o['half_deff']:.2f}, {o['half_rounds']:.2f} | {o['change'][0]:+.3f}, "
              f"{o['change'][1]:+.3f}")


if __name__ == "__main__":
    main()
