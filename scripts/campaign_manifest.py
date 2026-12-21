"""Manifest for scripts/energy_oml.py from the serial log of an energy campaign firmware.

Part B (firmware/campaign_crypto, lines "cb;...", end "CRYPTO DONE") and part A
(firmware/campaign_radio, sensor lines "cr;...", end "RADIO CAMPAIGN DONE"). Each measured
node prints, when each part starts: "idle;0", then for each loop k
"load;k;<action>;<message bytes>[;<run>]" and "idle;k;<action>;<calls>;<loop ms>[;...]",
then "end", and the done line. The idle part before loop k ends where its loop starts,
and the idle part after it ends where the next loop starts (or at "end"): each idle part
serves the two loops around it. Times: serial lines (frontend clock) minus the
frontend-minus-PC offset of clock.txt; scripts/energy_oml.py then puts each trace on its
own power steps. A node is kept only if it printed the done line, no error line, and
every loop of its order once (each node draws its own order). One manifest line per kept
node and loop; with several runs of an action on a node (radio pilot), the run column is
<node>/<run>. The power trace of node m3-12 is consumption/m3_12.oml.

usage: python scripts/campaign_manifest.py <serial log> <clock.txt> <number of loops> [cb|cr]
  writes the manifest on stdout and one line per node on stderr
"""
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean

TIME = re.compile(r"^\d+\.\d+$")
DONE = {"cb": "CRYPTO DONE", "cr": "RADIO CAMPAIGN DONE"}


def main():
    log, clock, n_loops = sys.argv[1], sys.argv[2], int(sys.argv[3])
    prefix = sys.argv[4] if len(sys.argv) > 4 else "cb"
    offset = mean(float(line.split()[1]) for line in Path(clock).read_text().splitlines())
    nodes = defaultdict(lambda: {"idle": {}, "load": {}, "calls": {}, "end": None,
                                 "done": False, "errors": [], "order": {}})
    for line in Path(log).read_text(errors="replace").splitlines():
        f = line.strip().split(";")
        if len(f) < 3 or not TIME.match(f[0]):
            continue
        # serial line time on the frontend clock, put on the trace (PC) clock
        t, n, text = float(f[0]) - offset, nodes[f[1]], f[2:]
        if text[0] == prefix and len(text) >= 3:
            kind = text[2]
            if kind == "order":
                n["order"][int(text[3])] = (text[4], text[5] if len(text) > 5 else "1")
            elif kind == "idle" and len(text) == 4:
                n["idle"][0] = t
            elif kind == "idle":
                n["idle"][int(text[3])] = t
                n["calls"][int(text[3])] = (int(text[5]), int(text[6]))
            elif kind == "load":
                run = text[6] if len(text) > 6 else "1"
                n["load"][int(text[3])] = (t, text[4], int(text[5]), run)
            elif kind == "end":
                n["end"] = t
        elif text[0] == "error":
            n["errors"].append(";".join(text))
        elif text[0].startswith(DONE[prefix]):
            n["done"] = True

    print("config,run,oml,idle1_start,idle1_end,load_start,load_end,idle2_start,idle2_end,"
          "t_op_s,bytes,node")
    for node, n in sorted(nodes.items()):
        if not n["load"] and not n["order"]:
            continue                        # not a measured node (a gateway)
        ks = list(range(1, n_loops + 1))
        loops = [(n["load"][k][1], n["load"][k][3]) for k in ks if k in n["load"]]
        problems = []
        if not n["done"]:
            problems.append("no done line")
        if n["errors"]:
            problems.append(f"{len(n['errors'])} error lines")
        if any(k not in n["load"] or k not in n["idle"] for k in ks) or 0 not in n["idle"] \
                or n["end"] is None:
            problems.append("parts missing")
        if len(set(loops)) != n_loops or sorted(loops) != sorted(n["order"].values()):
            problems.append("not every loop once")
        if problems:
            print(f"{node}: left out ({', '.join(problems)})", file=sys.stderr)
            continue
        oml = f"consumption/{node.replace('-', '_')}.oml"
        several = len({r for _, r in loops}) > 1
        for k in ks:
            t_load, name, nbytes, run = n["load"][k]
            calls, ms = n["calls"][k]
            idle2_end = n["load"][k + 1][0] if k < n_loops else n["end"]
            label = f"{node}/{run}" if several else node
            print(f"{name},{label},{oml},{n['idle'][k - 1]:.6f},{t_load:.6f},{t_load:.6f},"
                  f"{n['idle'][k]:.6f},{n['idle'][k]:.6f},{idle2_end:.6f},"
                  f"{ms / 1000 / calls:.9f},{nbytes},{node}")
        print(f"{node}: kept, {n_loops} loops", file=sys.stderr)


if __name__ == "__main__":
    main()
