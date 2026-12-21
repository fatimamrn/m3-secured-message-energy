"""Puts the rounds of the energy campaign's part A together for one analysis.

Each round (scripts/run_campaign_radio_m3.sh) has its own folder with manifest.csv,
campaign_radio.log, pairs.txt and consumption/. This writes, in a new folder: a manifest
whose trace paths point into the round folders, the serial logs and the pair lists one
after the other (each round used new nodes, so node names do not repeat). Then
scripts/energy_oml.py and scripts/campaign_radio_check.py run on that folder as on one
round. A round without any run (its survey failed, as round 3 did) is left out.

usage: python scripts/campaign_radio_merge.py <output folder> <round folder>...
"""
import csv
import sys
from pathlib import Path


def main():
    out, rounds = Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]
    out.mkdir(parents=True, exist_ok=True)
    writer, seen, used = None, set(), 0
    with open(out / "manifest.csv", "w", newline="") as fo, \
            open(out / "campaign_radio.log", "w") as log, open(out / "pairs.txt", "w") as pairs:
        for r in rounds:
            with open(r / "manifest.csv", newline="") as fi:
                reader = csv.DictReader(fi)
                rows = list(reader)
            if not rows:
                print(f"{r.name}: no run, left out")
                continue
            if writer is None:
                writer = csv.DictWriter(fo, fieldnames=reader.fieldnames)
                writer.writeheader()
            nodes = {row["node"] for row in rows}
            if nodes & seen:
                sys.exit(f"{r}: sensor nodes already used in another round: {sorted(nodes & seen)}")
            seen |= nodes
            used += 1
            for row in rows:
                row["oml"] = str(Path("..") / r.name / row["oml"])
                writer.writerow(row)
            log.write((r / "campaign_radio.log").read_text(errors="replace"))
            pairs.write((r / "pairs.txt").read_text())
    print(f"{used} rounds, {len(seen)} sensor nodes, written to {out}")


if __name__ == "__main__":
    main()
