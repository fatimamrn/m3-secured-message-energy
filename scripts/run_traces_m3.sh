#!/usr/bin/env bash
# Link tests T1 and T2: one
# experiment of links between free Grenoble M3 nodes, a sensor sending probes and gateways
# listening to it, each sensor on its own quiet channel:
#  1. links chosen from the alive nodes and their positions (IoT-LAB API), either
#     - pairs (one gateway per sensor), one near each target distance of DISTS (metres),
#       the nodes of different pairs 3 m apart at least; or
#     - groups (GW > 0): NS sensors, each heard by GW gateways placed DMIN to DMAX metres
#       from it, spread over that range; the sensors of different groups SEP metres apart
#       at least; all the gateways of a group listen to its probes on its channel (they
#       share one address and no ACK is asked, so they do not disturb each other);
#     with SAME_Z=1, both ends of a link at the same height (within 0.5 m), so that no
#     floor or ceiling lies between them;
#     or, with LINKS=<pairs_channels.txt of an earlier run>, the links of that run on the
#     same channels (T2 follows the links found by T1), each kept if both its nodes are
#     free and none is in EXCLUDE (so that the links can be split between experiments);
#  2. channel survey on the control nodes (as in part A, scripts/channel_survey.py), not
#     with LINKS;
#  3. firmware/link_traces built in Docker for each channel, sensor and gateway (with
#     LINKS, compared with the firmwares of the earlier run); or, with ELF=<elf folder of
#     an earlier run>, its files, checked against the sha256.txt next to that folder (the
#     same code gives the same binaries; T2 runs the very files of T1);
#  4. the experiment, with the serial output recorded on the frontend by
#     scripts/iotlab_serial_script.sh (IoT-LAB Run Script): gateways flashed first, then
#     the sensors, which send probes until the experiment ends;
#  5. after RUN_S seconds of probes, the experiment stopped, and scripts/fetch_traces_m3.sh
#     (serial output fetched from the frontend and checked, scripts/traces_check.py).
# With DETACH=1 the script ends once the probes flow, and the experiment goes on by itself
# until its planned end (RUN_S seconds of probes plus a 15-minute margin, all recorded):
# the PC can then be turned off, and scripts/fetch_traces_m3.sh <results folder> fetches
# and checks the output after that end. Without DETACH, if the PC goes offline after the
# flashing, the experiment and its recording go on too, until the same planned end.
# With AUTO=1 the PC is not needed when the experiment starts, whenever the scheduler
# starts it: the firmware files and the link list are copied to the frontend (checked),
# the experiment is submitted with scripts/iotlab_traces_script.sh as its Run Script,
# which records the serial output and does step 4 by itself at the start, and the script
# ends at once, printing the planned start and end.
# With KINDS=1 (kinds test, after step T4; with AUTO=1, not with ELF): firmware/link_traces
# built with KINDS=1, three kinds of probes at R4's power instead of the three powers (see
# its main.c); the script config says KINDS=1, so that scripts/fetch_traces_m3.sh names the
# kinds and runs scripts/kinds_check.py.
# Output: results/<date>_traces_m3<SUFFIX>.
# usage: [DISTS="2 8 14 20"] [GW=0 NS=4 DMIN=3 DMAX=8 SEP=10] [SAME_Z=0] [LINKS=<file>]
#        [ELF=<folder>] [RUN_S=1200] [DETACH=0] [AUTO=0] [KINDS=0] [PERIOD_MS=100]
#        [SURVEY_S=180] [EXCLUDE="301"] [SUFFIX=_pilot] scripts/run_traces_m3.sh
set -o pipefail
cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
LINKS=${LINKS:-}
ELF=${ELF:-}
DETACH=${DETACH:-0}
AUTO=${AUTO:-0}
KINDS=${KINDS:-0}
if [ "$KINDS" = 1 ]; then
    [ "$AUTO" = 1 ] || { echo "KINDS=1 runs with AUTO=1"; exit 1; }
    [ -z "$ELF" ] || { echo "KINDS=1 builds its own firmwares: no ELF"; exit 1; }
    BUILD_NAME=kinds
else
    BUILD_NAME=traces
fi
[ -z "$LINKS" ] || [ -s "$LINKS" ] || { echo "LINKS file $LINKS not found"; exit 1; }
[ -z "$ELF" ] || [ -s "$(dirname "$ELF")/sha256.txt" ] || { echo "no sha256.txt next to $ELF"; exit 1; }
DISTS=${DISTS:-"2 8 14 20"}
GW=${GW:-0}
NS=${NS:-4}
DMIN=${DMIN:-3}
DMAX=${DMAX:-8}
SEP=${SEP:-10}
RUN_S=${RUN_S:-1200}
PERIOD_MS=${PERIOD_MS:-100}
WARMUP_S=${WARMUP_S:-20}
SURVEY_S=${SURVEY_S:-180}
EXCLUDE=${EXCLUDE:-"301"}
SAME_Z=${SAME_Z:-0}
OUT=$PWD/results/$(date +%F)_traces_m3${SUFFIX}
# the SSH frontend; the login comes from ~/.ssh/config (Host grenoble.iot-lab.info, User),
# not from ~/.iotlabrc, which holds the account name of the REST API
FRONTEND=grenoble.iot-lab.info
ssh -o BatchMode=yes -o ConnectTimeout=20 "$FRONTEND" true || { echo "SSH frontend not reachable"; exit 1; }
# the firmwares are built in Docker, which must be running
[ -n "$ELF" ] || docker info > /dev/null 2>&1 || { echo "Docker not running: start Docker Desktop"; exit 1; }
mkdir -p "$OUT/elf"

# 1. links: those of an earlier run (LINKS), or pairs near the target distances, or groups
# of gateways around each sensor
iotlab-status --nodes --site grenoble --archi m3 --state Alive > "$OUT/alive.json" || exit 1
if [ -n "$LINKS" ]; then
# the links of the earlier run on their channels, each kept if both its nodes are free and
# none of them is in EXCLUDE
python3 - "$OUT/alive.json" "$LINKS" "$EXCLUDE" > "$OUT/pairs_channels.txt" 2> "$OUT/links_left_out.txt" <<'EOF'
import json, sys
alive = set()
for n in json.load(open(sys.argv[1]))["items"]:
    try:
        alive.add(int(n["network_address"].split(".")[0].split("-")[1]))
    except (KeyError, ValueError):
        pass
exclude = {int(x) for x in sys.argv[3].split()}
for line in open(sys.argv[2]):
    if line.strip():
        s, g = (int(x) for x in line.split()[:2])
        if s in exclude or g in exclude:
            print(f"link {s} {g} left out: a node in EXCLUDE", file=sys.stderr)
        elif s in alive and g in alive:
            print(line.strip())
        else:
            print(f"link {s} {g} left out: a node is not free", file=sys.stderr)
EOF
[ $? -eq 0 ] || { echo "links of $LINKS not read"; exit 1; }
echo "links of $LINKS" > "$OUT/summary.txt"
tee -a "$OUT/summary.txt" < "$OUT/links_left_out.txt"
else
mkdir -p "$OUT/survey"
python3 - "$OUT/alive.json" "$DISTS" "$EXCLUDE" "$SAME_Z" "$GW" "$NS" "$DMIN" "$DMAX" "$SEP" \
    > "$OUT/pairs.txt" <<'EOF'
import json, math, sys
exclude = {int(x) for x in sys.argv[3].split()}
same_z = sys.argv[4] == "1"
gw, ns, dmin, dmax, sep = int(sys.argv[5]), int(sys.argv[6]), *map(float, sys.argv[7:10])
nodes = []
for n in json.load(open(sys.argv[1]))["items"]:
    try:
        nid = int(n["network_address"].split(".")[0].split("-")[1])
        if nid not in exclude:
            nodes.append((nid, float(n["x"]), float(n["y"]), float(n["z"])))
    except (KeyError, ValueError):
        pass
if gw > 0:
    # groups: a sensor and gw gateways dmin to dmax metres from it, one near each of gw
    # targets spread over that range; the sensor with the most candidates first
    targets = [dmin + (j + 0.5) * (dmax - dmin) / gw for j in range(gw)]
    used, sensors, links = set(), [], []
    for _ in range(ns):
        best = None
        for s in nodes:
            if s[0] in used or any(math.dist(s[1:], o[1:]) < sep for o in sensors):
                continue
            cand = [g for g in nodes if g[0] not in used and g[0] != s[0]
                    and dmin <= math.dist(s[1:], g[1:]) <= dmax
                    and (not same_z or abs(s[3] - g[3]) <= 0.5)]
            if len(cand) >= gw and (best is None or len(cand) > len(best[1])):
                best = (s, cand)
        if best is None:
            print(f"no sensor with {gw} gateways {dmin} to {dmax} m away", file=sys.stderr)
            sys.exit(1)
        s, cand = best
        used.add(s[0])
        sensors.append(s)
        for t in targets:
            g = min((c for c in cand if c[0] not in used), key=lambda c: abs(math.dist(s[1:], c[1:]) - t))
            used.add(g[0])
            links.append((s[0], g[0], round(math.dist(s[1:], g[1:]), 2), round(t, 2)))
    for link in links:
        print(*link)
    sys.exit(0)
chosen = []
for target in (float(x) for x in sys.argv[2].split()):
    best = None
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            if same_z and abs(a[3] - b[3]) > 0.5:
                continue
            if any(math.dist(p[1:], q[1:]) < 3.0 for p in (a, b) for c in chosen for q in c[:2]):
                continue
            d = math.dist(a[1:], b[1:])
            if abs(d - target) <= 0.25 * target and (best is None or abs(d - target) < best[0]):
                best = (abs(d - target), a, b, d)
    if best is None:
        print(f"no pair near {target} m", file=sys.stderr)
        sys.exit(1)
    chosen.append((best[1], best[2], best[3], target))
for a, b, d, target in chosen:
    print(a[0], b[0], round(d, 2), target)
EOF
[ $? -eq 0 ] || { echo "links not found"; exit 1; }
# a sensor may appear on several lines (groups): each node once in the lists
SIDS=$(awk '!seen[$1]++ {print $1}' "$OUT/pairs.txt" | paste -sd+)
GIDS=$(awk '{print $2}' "$OUT/pairs.txt" | paste -sd+)
echo "links (sensor gateway metres target):"; cat "$OUT/pairs.txt"

# 2. channel survey on the control nodes of all these nodes (as in part A)
J=$(iotlab-experiment submit -n survey -d 10 -l "grenoble,m3,$SIDS+$GIDS") || exit 1
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])") || exit 1
iotlab-experiment wait -i "$ID" --timeout 900 --cancel-on-timeout || exit 1
iotlab-node --profile-load config/iotlab/rssi_survey.json -i "$ID" > "$OUT/survey/profile.json"
sleep "$SURVEY_S"
iotlab-experiment stop -i "$ID"
sleep 30
ssh -o BatchMode=yes "$FRONTEND" "tar -C ~/.iot-lab/$ID -cf - radio" | tar -C "$OUT/survey" -xf - || exit 1
echo "survey experiment $ID" > "$OUT/summary.txt"
mv "$OUT/pairs.txt" "$OUT/pairs_chosen.txt"
python3 - "$OUT/survey/profile.json" "$OUT/pairs_chosen.txt" > "$OUT/pairs.txt" 2>> "$OUT/summary.txt" <<'EOF'
import json, sys
bad = {a.split(".")[0] for a in json.load(open(sys.argv[1])).get("1", [])}
for line in open(sys.argv[2]):
    s, g = line.split()[:2]
    if f"m3-{s}" in bad or f"m3-{g}" in bad:
        print(f"link {s} {g} left out: a node refused the survey profile", file=sys.stderr)
    else:
        print(line.strip())
EOF
# one channel per sensor (a group shares its sensor's channel)
NOK=$(awk '!seen[$1]++' "$OUT/pairs.txt" | wc -l)
[ "$NOK" -ge 1 ] || { echo "no link left"; exit 1; }
SIDS=$(awk '!seen[$1]++ {print $1}' "$OUT/pairs.txt" | paste -sd+)
GIDS=$(awk '{print $2}' "$OUT/pairs.txt" | paste -sd+)
python scripts/channel_survey.py "$OUT/survey" "$NOK" | tee "$OUT/survey.txt" || exit 1
read -r -a CHANNELS <<< "$(tail -n 1 "$OUT/survey.txt" | sed 's/^kept: //')"
[ "${#CHANNELS[@]}" -ge "$NOK" ] || { echo "only ${#CHANNELS[@]} quiet channels for $NOK sensors"; exit 1; }
awk -v list="${CHANNELS[*]}" 'BEGIN {split(list, ch, " ")} !($1 in k) {k[$1] = ++n} {print $0, ch[k[$1]]}' \
    "$OUT/pairs.txt" > "$OUT/pairs_channels.txt"
fi
# the nodes and channels of the links kept, each sensor on its own channel
NOK=$(awk '!seen[$1]++' "$OUT/pairs_channels.txt" | wc -l)
[ "$NOK" -ge 1 ] || { echo "no link left"; exit 1; }
SIDS=$(awk '!seen[$1]++ {print $1}' "$OUT/pairs_channels.txt" | paste -sd+)
GIDS=$(awk '{print $2}' "$OUT/pairs_channels.txt" | paste -sd+)
read -r -a CHANNELS <<< "$(awk '!seen[$1]++ {print $5}' "$OUT/pairs_channels.txt" | paste -sd' ')"
echo "links (sensor gateway metres target channel):"; cat "$OUT/pairs_channels.txt"

# 3. firmwares, one sensor and one gateway per channel: built, or those of an earlier run
if [ -n "$ELF" ]; then
    for ch in "${CHANNELS[@]}"; do
        for role in gateway sensor; do
            cp "$ELF/${role}_ch$ch.elf" "$OUT/elf/" || { echo "no ${role}_ch$ch.elf in $ELF"; exit 1; }
        done
    done
    (cd "$OUT/elf" && sha256sum *.elf) > "$OUT/sha256.txt"
    if grep -vxF -f "$(dirname "$ELF")/sha256.txt" "$OUT/sha256.txt"; then
        echo "firmwares not as listed in $(dirname "$ELF")/sha256.txt"
        exit 1
    fi
    echo "firmwares of $ELF, as listed in its sha256.txt" | tee -a "$OUT/summary.txt"
else
    python scripts/msg_params_header.py > /dev/null
    for ch in "${CHANNELS[@]}"; do
        for role in gateway sensor; do
            (cd firmware/link_traces && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 \
                ROLE=$role CHANNEL="$ch" PERIOD_MS="$PERIOD_MS" WARMUP_S="$WARMUP_S" KINDS="$KINDS" \
                BENCH_BUILD="${BUILD_NAME}_ch$ch" clean all > "$OUT/build_${role}_ch$ch.log" 2>&1) \
                || { echo "build failed: $role $ch"; exit 1; }
            cp firmware/link_traces/bin/iotlab-m3/link_traces.elf "$OUT/elf/${role}_ch$ch.elf"
        done
    done
    (cd "$OUT/elf" && sha256sum *.elf) > "$OUT/sha256.txt"
fi
# with LINKS, the firmwares of the earlier run (the same code and build give the same bytes)
BEFORE="$(dirname "$LINKS")/sha256.txt"
if [ -n "$LINKS" ] && [ -s "$BEFORE" ]; then
    if grep -vxF -f "$BEFORE" "$OUT/sha256.txt" > "$OUT/sha256_changed.txt"; then
        echo "firmwares not the same as in $(dirname "$LINKS"):" | tee -a "$OUT/summary.txt"
        tee -a "$OUT/summary.txt" < "$OUT/sha256_changed.txt"
    else
        echo "firmwares the same as in $(dirname "$LINKS") (sha256)" | tee -a "$OUT/summary.txt"
    fi
fi

# 4. the experiment, its serial output recorded on the frontend
MINUTES=$(( (RUN_S + WARMUP_S + 900 + 59) / 60 ))
if [ "$AUTO" = 1 ]; then
    # set up by itself on the frontend when it starts: the files it needs copied there
    NAME=$(basename "$OUT")
    ssh -o BatchMode=yes "$FRONTEND" "mkdir -p traces/$NAME/elf" || exit 1
    scp -q -o BatchMode=yes "$OUT"/elf/*.elf "$FRONTEND:traces/$NAME/elf/" || exit 1
    scp -q -o BatchMode=yes "$OUT/pairs_channels.txt" "$FRONTEND:traces/$NAME/" || exit 1
    ssh -o BatchMode=yes "$FRONTEND" "cd traces/$NAME/elf && sha256sum *.elf" | diff -q - "$OUT/sha256.txt" > /dev/null \
        || { echo "firmware copies on the frontend not the same as here"; exit 1; }
    echo "TRACES_DIR=traces/$NAME" > "$OUT/scriptconfig"
    [ "$KINDS" = 1 ] && echo "KINDS=1" >> "$OUT/scriptconfig"
    J=$(iotlab-experiment submit -n traces -d "$MINUTES" -l "grenoble,m3,$SIDS+$GIDS" \
        --site-association "grenoble,script=scripts/iotlab_traces_script.sh,scriptconfig=$OUT/scriptconfig") \
        || exit 1
    ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])") || exit 1
    echo "$ID" > "$OUT/experiment_id"
    sleep 30
    PLAN=$(iotlab-experiment get -i "$ID" -p 2> /dev/null | python3 -c "
import datetime, json, sys
e = json.load(sys.stdin)
d = e['scheduled_date'] if e['start_date'].startswith('1970') else e['start_date']
start = datetime.datetime.fromisoformat(d.replace('Z', '+00:00')).astimezone()
end = start + datetime.timedelta(minutes=e['submitted_duration'])
f = '%A %d/%m/%Y %H:%M %Z'
print(e['state'] + ', start ' + start.strftime(f) + ', end ' + end.strftime(f))" 2> /dev/null)
    echo "traces experiment $ID, $MINUTES min, set up by itself on the frontend: ${PLAN:-dates not read}" \
        | tee -a "$OUT/summary.txt"
    echo "the PC can be turned off; after the end: scripts/fetch_traces_m3.sh $OUT" | tee -a "$OUT/summary.txt"
    exit 0
fi
J=$(iotlab-experiment submit -n traces -d "$MINUTES" -l "grenoble,m3,$SIDS+$GIDS" \
    --site-association "grenoble,script=scripts/iotlab_serial_script.sh") || exit 1
echo "$J"
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])") || exit 1
echo "$ID" > "$OUT/experiment_id"
iotlab-experiment wait -i "$ID" --timeout 900 --cancel-on-timeout || exit 1
iotlab-experiment get -i "$ID" -n > "$OUT/nodes.json"
echo "traces experiment $ID, $MINUTES min" | tee -a "$OUT/summary.txt"
REMOTE="~/.iot-lab/$ID/serial_output"
# lines of the frontend file holding $1 (0 if none, or if the frontend does not answer)
count() { ssh -o BatchMode=yes "$FRONTEND" "grep -c -- '$1' $REMOTE || true" 2> /dev/null || echo 0; }
for i in $(seq 1 60); do
    ssh -o BatchMode=yes "$FRONTEND" "test -e $REMOTE" 2> /dev/null && break
    sleep 2
done
iotlab-experiment script -i "$ID" --status > "$OUT/run_script_status.json"
flashed() {
    python3 -c "import json, sys; sys.exit(0 if any(a.startswith('m3-$2.') for a in json.load(open('$1')).get('0', [])) else 1)"
}
GW_OK=0
while read -r s g d t ch; do
    iotlab-node --flash "$OUT/elf/gateway_ch$ch.elf" -i "$ID" -l "grenoble,m3,$g" \
        > "$OUT/flash_gateway_$g.json" < /dev/null
    flashed "$OUT/flash_gateway_$g.json" "$g" && GW_OK=$((GW_OK + 1)) \
        || echo "gateway m3-$g not flashed" | tee -a "$OUT/summary.txt"
done < "$OUT/pairs_channels.txt"
for i in $(seq 1 60); do
    [ "$(count ';tg;ready;')" -ge "$GW_OK" ] && break
    sleep 2
done
echo "gateways ready: $(count ';tg;ready;') of $GW_OK flashed" | tee -a "$OUT/summary.txt"
# each sensor flashed once, if at least one of its gateways was
EXPECT=0
while read -r s ch; do
    ok=0
    for g in $(awk -v s="$s" '$1 == s {print $2}' "$OUT/pairs_channels.txt"); do
        flashed "$OUT/flash_gateway_$g.json" "$g" && ok=1
    done
    [ "$ok" = 1 ] || continue
    iotlab-node --flash "$OUT/elf/sensor_ch$ch.elf" -i "$ID" -l "grenoble,m3,$s" \
        > "$OUT/flash_sensor_$s.json" < /dev/null
    flashed "$OUT/flash_sensor_$s.json" "$s" && EXPECT=$((EXPECT + 1)) \
        || echo "sensor m3-$s not flashed" | tee -a "$OUT/summary.txt"
done < <(awk '!seen[$1]++ {print $1, $5}' "$OUT/pairs_channels.txt")
echo "sensors running: $EXPECT of $NOK" | tee -a "$OUT/summary.txt"
sleep $((WARMUP_S + 30))
STARTED=$(count ';ts;traces_ch[0-9]*;start;')
echo "probing started: $STARTED of $EXPECT sensors" | tee -a "$OUT/summary.txt"
if [ "$STARTED" -lt "$EXPECT" ]; then
    ssh -o BatchMode=yes "$FRONTEND" "grep -- ';error;' $REMOTE" | tee -a "$OUT/summary.txt"
fi
# no probe at all: nothing to wait for, the nodes are given back at once
if [ "$STARTED" -eq 0 ]; then
    iotlab-experiment stop -i "$ID"
    echo "no sensor started: experiment stopped" | tee -a "$OUT/summary.txt"
    exit 1
fi
# the gateways that heard probes so far (in T1, 19 links of 24 heard at +3 dBm), and the
# summaries of the sensors (one every 10 s)
HEARD=$(ssh -o BatchMode=yes "$FRONTEND" \
    "grep -a -E ';tg;[0-2];[01];' $REMOTE | cut -d';' -f2 | sort -u | wc -l" 2> /dev/null)
echo "gateways hearing probes: ${HEARD:-?} of $GW_OK; sensor summaries: $(count ';ts;traces_ch[0-9]*;sum;')" \
    | tee -a "$OUT/summary.txt"
if [ "$DETACH" = 1 ]; then
    END=$(iotlab-experiment get -i "$ID" -p 2> /dev/null | python3 -c "
import datetime, json, sys
e = json.load(sys.stdin)
start = datetime.datetime.fromisoformat(e['start_date'].replace('Z', '+00:00'))
end = start + datetime.timedelta(minutes=e['submitted_duration'])
print(end.astimezone().strftime('%A %d/%m/%Y %H:%M %Z'))" 2> /dev/null)
    echo "experiment $ID goes on by itself until ${END:-its planned end}: the PC can be turned off" \
        | tee -a "$OUT/summary.txt"
    echo "after that: scripts/fetch_traces_m3.sh $OUT" | tee -a "$OUT/summary.txt"
    exit 0
fi
sleep "$RUN_S"
iotlab-experiment stop -i "$ID"
sleep 20

# 5. output and checks
scripts/fetch_traces_m3.sh "$OUT"
