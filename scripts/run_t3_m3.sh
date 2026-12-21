#!/usr/bin/env bash
# Link test T3: the cost of a
# message on links of every quality. Part A measured good links only (pairs about 1 m
# apart); here the same firmware, firmware/campaign_radio built with T3=1 (P2 at the
# three payload classes and the four radio settings, the real stack with the radio's ACKs
# and retransmissions, loops measured even when the gateway does not answer), runs on
# links found by T1, one gateway per sensor at a time (a sensor must have one gateway
# answering its frames) and each sensor on its channel of T1. One round = one experiment:
#  1. the pairs of PAIRS ("sensor:gateway" items), with their distance and channel from
#     LINKS (pairs_channels.txt of T1); a pair whose node is Suspected, Absent or Dead is
#     left out, a Busy node is kept (the experiment then waits for it, as when T2 still
#     holds the nodes);
#  2. firmware/campaign_radio built for each channel, sensor and gateway, with T3=1;
#  3. the firmware files and the pair list copied to the frontend (checked), and the
#     experiment submitted with the consumption profile on the sensors (as in part A) and
#     scripts/iotlab_traces_script.sh as its Run Script (MODE=campaign): when IoT-LAB starts
#     it, the script records the serial output, flashes the gateways then the sensors, and
#     stops the experiment once every sensor has printed its done line. The PC may be off.
#  4. the frontend clock against the PC's (clock.txt, as in part A); after the end,
#     scripts/fetch_traces_m3.sh measures it again, fetches the outputs and runs the
#     analysis (manifest, energy, scripts/t3_check.py).
# The length of the experiment is that of part A: warm-up in whole loops, the idle parts,
# 12 x RUNS loops, plus 2 minutes, and 15 minutes of margin for the setup.
# Output: results/<date>_<KIND>_m3<SUFFIX>.
# Also used for the zoom on one packet in the article: the same loops, short,
# on good links, with KIND=packet and PROFILE=profile_packet, a consumption profile at
# IoT-LAB's fastest sampling: period 332 us, average 1, a point every 0.664 ms instead of
# 66 ms (the API refuses less than 664 us for period x average x 2).
# usage: PAIRS="271:283 129:152 164:141 33:39" [RUNS=2] [WARMUP_S=300 IDLE_S=30 LOOP_S=120]
#        LINKS=results/<date>_traces_m3_t1/pairs_channels.txt [SUFFIX=_round1]
#        [PROFILE=profile_consumption] [KIND=t3] scripts/run_t3_m3.sh
set -o pipefail
cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
PAIRS=${PAIRS:?give PAIRS, such as "271:283 129:152 164:141 33:39"}
LINKS=${LINKS:?give LINKS, the pairs_channels.txt of the T1 run}
RUNS=${RUNS:-2}
WARMUP_S=${WARMUP_S:-300}
IDLE_S=${IDLE_S:-30}
LOOP_S=${LOOP_S:-120}
# the consumption profile of the sensors (part A's by default) and the name of the run
PROFILE=${PROFILE:-profile_consumption}
KIND=${KIND:-t3}
OUT=$PWD/results/$(date +%F)_${KIND}_m3${SUFFIX}
# the SSH frontend; the login comes from ~/.ssh/config (Host grenoble.iot-lab.info, User),
# not from ~/.iotlabrc, which holds the account name of the REST API
FRONTEND=grenoble.iot-lab.info
[ -s "$LINKS" ] || { echo "LINKS file $LINKS not found"; exit 1; }
[ -e "$OUT" ] && { echo "$OUT exists already"; exit 1; }
ssh -o BatchMode=yes -o ConnectTimeout=20 "$FRONTEND" true || { echo "SSH frontend not reachable"; exit 1; }
docker info > /dev/null 2>&1 || { echo "Docker not running: start Docker Desktop"; exit 1; }
mkdir -p "$OUT/elf"

# 1. the pairs: distance and channel from the link list, nodes out of service left out
iotlab-status --nodes --site grenoble --archi m3 > "$OUT/nodes_state.json" || exit 1
python3 - "$OUT/nodes_state.json" "$LINKS" "$PAIRS" > "$OUT/pairs_channels.txt" \
    2> "$OUT/pairs_left_out.txt" <<'EOF'
import json, sys
state = {}
for n in json.load(open(sys.argv[1]))["items"]:
    try:
        state[int(n["network_address"].split(".")[0].split("-")[1])] = n["state"]
    except (KeyError, ValueError):
        pass
links = {}
for line in open(sys.argv[2]):
    if line.strip():
        s, g, d, t, ch = line.split()
        links[(int(s), int(g))] = (d, ch)
sensors, channels = set(), set()
for item in sys.argv[3].split():
    s, g = (int(x) for x in item.split(":"))
    if (s, g) not in links:
        print(f"pair {s} {g} left out: not in the link list", file=sys.stderr)
        continue
    d, ch = links[(s, g)]
    if s in sensors or ch in channels:
        print(f"pair {s} {g} left out: one gateway per sensor, one sensor per channel", file=sys.stderr)
        continue
    bad = [n for n in (s, g) if state.get(n) not in ("Alive", "Busy")]
    if bad:
        print(f"pair {s} {g} left out: " + ", ".join(f"m3-{n} {state.get(n, 'unknown')}" for n in bad),
              file=sys.stderr)
        continue
    sensors.add(s)
    channels.add(ch)
    print(s, g, d, d, ch)
EOF
[ $? -eq 0 ] || { echo "pairs not read"; exit 1; }
echo "pairs of $PAIRS, distances and channels from $LINKS" > "$OUT/summary.txt"
tee -a "$OUT/summary.txt" < "$OUT/pairs_left_out.txt"
NOK=$(wc -l < "$OUT/pairs_channels.txt")
[ "$NOK" -ge 1 ] || { echo "no pair left"; exit 1; }
SIDS=$(awk '{print $1}' "$OUT/pairs_channels.txt" | paste -sd+)
GIDS=$(awk '{print $2}' "$OUT/pairs_channels.txt" | paste -sd+)
read -r -a CHANNELS <<< "$(awk '{print $5}' "$OUT/pairs_channels.txt" | paste -sd' ')"
# as part A names them: sensor gateway metres channel
awk '{print $1, $2, $3, $5}' "$OUT/pairs_channels.txt" > "$OUT/pairs.txt"
cp "$(dirname "$LINKS")/links.csv" "$OUT/links_t1.csv" 2> /dev/null
echo "pairs (sensor gateway metres channel):"; cat "$OUT/pairs.txt"

# 2. firmwares, one sensor and one gateway per channel
python scripts/msg_params_header.py > /dev/null
for ch in "${CHANNELS[@]}"; do
    for role in gateway sensor; do
        (cd firmware/campaign_radio && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 T3=1 \
            ROLE=$role CHANNEL="$ch" RUNS="$RUNS" WARMUP_S="$WARMUP_S" IDLE_S="$IDLE_S" \
            LOOP_S="$LOOP_S" BENCH_BUILD="t3_ch$ch" clean all > "$OUT/build_${role}_ch$ch.log" 2>&1) \
            || { echo "build failed: $role $ch"; exit 1; }
        grep -q "'CFLAGS_OPT=-O3'" "$OUT/build_${role}_ch$ch.log" || { echo "-O3 not passed"; exit 1; }
        grep -q "'T3=1'" "$OUT/build_${role}_ch$ch.log" || { echo "T3=1 not passed"; exit 1; }
        cp firmware/campaign_radio/bin/iotlab-m3/campaign_radio.elf "$OUT/elf/${role}_ch$ch.elf"
    done
done
(cd "$OUT/elf" && sha256sum *.elf) > "$OUT/sha256.txt"

# 3. files on the frontend, checked, and the experiment, set up there when it starts
LOOPS=$((12 * RUNS))
WARM=$(( (WARMUP_S + LOOP_S - 1) / LOOP_S * LOOP_S ))
RUN_S=$((WARM + (LOOPS + 1) * IDLE_S + LOOPS * LOOP_S + 120))
MINUTES=$(( (RUN_S + 900 + 59) / 60 ))
echo "$LOOPS" > "$OUT/loops"
NAME=$(basename "$OUT")
ssh -o BatchMode=yes "$FRONTEND" "mkdir -p traces/$NAME/elf" || exit 1
scp -q -o BatchMode=yes "$OUT"/elf/*.elf "$FRONTEND:traces/$NAME/elf/" || exit 1
scp -q -o BatchMode=yes "$OUT/pairs_channels.txt" "$FRONTEND:traces/$NAME/" || exit 1
ssh -o BatchMode=yes "$FRONTEND" "cd traces/$NAME/elf && sha256sum *.elf" | diff -q - "$OUT/sha256.txt" > /dev/null \
    || { echo "firmware copies on the frontend not the same as here"; exit 1; }
printf 'TRACES_DIR=traces/%s\nMODE=campaign\n' "$NAME" > "$OUT/scriptconfig"
J=$(iotlab-experiment submit -n "$KIND" -d "$MINUTES" -l "grenoble,m3,$SIDS,,$PROFILE" \
    -l "grenoble,m3,$GIDS" \
    --site-association "grenoble,script=scripts/iotlab_traces_script.sh,scriptconfig=$OUT/scriptconfig") \
    || exit 1
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])") || exit 1
echo "$ID" > "$OUT/experiment_id"

# 4. frontend clock against the PC's: serial lines carry the frontend's time, power traces
# the real time (part A: the frontend drifts about 4 s a day)
: > "$OUT/clock.txt"
a=$(date +%s.%N)
f=$(ssh -o BatchMode=yes "$FRONTEND" "date +%s.%N")
b=$(date +%s.%N)
python3 -c "print(f'frontend_minus_pc_s {$f - ($a + $b) / 2:.3f}')" >> "$OUT/clock.txt"
sleep 30
PLAN=$(iotlab-experiment get -i "$ID" -p 2> /dev/null | python3 -c "
import datetime, json, sys
e = json.load(sys.stdin)
d = e['scheduled_date'] if e['start_date'].startswith('1970') else e['start_date']
if d.startswith('1970'):
    print(e['state'] + ', start not planned yet')
else:
    start = datetime.datetime.fromisoformat(d.replace('Z', '+00:00')).astimezone()
    end = start + datetime.timedelta(minutes=e['submitted_duration'])
    f = '%A %d/%m/%Y %H:%M %Z'
    print(e['state'] + ', start ' + start.strftime(f) + ', end at the latest ' + end.strftime(f))" 2> /dev/null)
echo "$KIND experiment $ID, $LOOPS loops per pair, $MINUTES min at most, set up by itself on the frontend: ${PLAN:-dates not read}" \
    | tee -a "$OUT/summary.txt"
echo "the PC can be turned off; after the end: scripts/fetch_traces_m3.sh $OUT" | tee -a "$OUT/summary.txt"
