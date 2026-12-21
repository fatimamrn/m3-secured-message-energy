"""Quiet IEEE 802.15.4 channels from an IoT-LAB RSSI survey (energy campaign, part A).

The control node of each M3 measures, without sending, the power its antenna receives on
each channel (IoT-LAB radio monitoring, RSSI mode: an empty channel reads about -91 dBm,
https://iot-lab.github.io/docs/tools/radio-monitoring). A sample counts as busy when it
reaches -70 dBm, the CCA threshold the radio uses (RIOT's default, read back from the
AT86RF231): at that level the radio's CSMA-CA would find the channel
busy and wait, which would change the energy of sending. Channels are ranked by their
share of busy samples over all surveyed nodes, then by mean RSSI; the quietest are kept,
at least 2 apart (10 MHz), so that the pairs of a round do not hear each other.

usage: python scripts/channel_survey.py <folder with radio/*.oml> <number of channels>
  prints one line per channel and, last, the kept channels
"""
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

BUSY_DBM = -70
MIN_GAP = 2


def read_radio(path):
    """(channel, rssi) samples of an IoT-LAB radio .oml file, fields from its schema line,
    and the number of broken lines left out. Some files stored by IoT-LAB
    hold a NUL byte in place of one character (two files per survey, same instant in both);
    a line whose channel or rssi does not read as a number, or whose number of fields is
    wrong, is left out and counted."""
    fields, data, out, broken = None, False, [], 0
    for line in Path(path).read_text(errors="replace").splitlines():
        if line.startswith("schema:") and "radio" in line:
            fields = [f.split(":")[0] for f in line.split()[3:]]
        elif fields and not data and line.strip() == "":
            data = True
        elif data and line.strip():
            values = line.split("\t")[3:]
            try:
                if len(values) != len(fields):
                    raise ValueError
                rec = dict(zip(fields, values))
                out.append((int(rec["channel"]), int(rec["rssi"])))
            except ValueError:
                broken += 1
    return out, broken


def main():
    folder, wanted = Path(sys.argv[1]), int(sys.argv[2])
    rssi = defaultdict(list)
    files = sorted((folder / "radio").glob("*.oml"))
    broken = {}
    for path in files:
        samples, broken[path.name] = read_radio(path)
        for ch, v in samples:
            rssi[ch].append(v)
    print(f"{len(files)} radio files; busy: RSSI >= {BUSY_DBM} dBm")
    if any(broken.values()):
        print("broken lines left out: " + ", ".join(f"{k} {v}" for k, v in broken.items() if v))
    print("channel | samples | busy % | mean dBm | highest dBm")
    stats = []
    for ch in range(11, 27):
        v = np.array(rssi.get(ch, []))
        if len(v) == 0:
            print(f"{ch} | 0 | - | - | -")
            continue
        busy = float((v >= BUSY_DBM).mean())
        stats.append((busy, float(v.mean()), ch))
        print(f"{ch} | {len(v)} | {100 * busy:.3f} | {v.mean():.1f} | {v.max()}")
    kept = []
    for busy, m, ch in sorted(stats):
        if all(abs(ch - k) >= MIN_GAP for k in kept):
            kept.append(ch)
        if len(kept) == wanted:
            break
    if len(kept) < wanted:
        print(f"only {len(kept)} channels at least {MIN_GAP} apart", file=sys.stderr)
        sys.exit(1)
    print("kept: " + " ".join(str(c) for c in kept))


if __name__ == "__main__":
    main()
