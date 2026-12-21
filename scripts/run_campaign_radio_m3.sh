#!/usr/bin/env bash
# Energy campaign, part A (the message campaign): one round of
# PAIRS sensor-gateway pairs of free Grenoble M3 nodes, 0.5 to 2 m apart inside a pair,
# 5 m at least between pairs, each pair on its own quiet channel:
#  1. pairs chosen from the alive nodes and their positions (IoT-LAB API);
#  2. channel survey: a short experiment where the control nodes of all these nodes
#     measure the RSSI of the 16 channels (profile loaded from config/iotlab/
#     rssi_survey.json, nothing saved on the account); scripts/channel_survey.py keeps the
#     quietest channels, at least 2 apart;
#  3. firmware/campaign_radio built for each pair's channel, sensor and gateway;
#  4. the round: sensors with the consumption profile, gateways flashed first and waited
#     for, then the sensors; serial ports recorded until every sensor is done;
#  5. power traces, manifest, energy (scripts/energy_oml.py), checks and table
#     (scripts/campaign_radio_check.py), and with PILOT=1 the pilot's spread and shorter
#     loops for each configuration (scripts/energy_pilot.py).
# Output: results/<date>_campaign_radio_m3<SUFFIX>.
# Nodes listed in USED (one id per line, if the file exists) are not chosen again, and the
# nodes of this round are added to it: each round of the campaign takes new nodes.
# usage: [PAIRS=4] [PILOT=0] [RUNS=1] [WARMUP_S=300 IDLE_S=30 LOOP_S=120] [SURVEY_S=180]
#        [SUFFIX=_round1] [USED=results/used_nodes.txt] scripts/run_campaign_radio_m3.sh
# a failing step of a pipeline stops the round (channel_survey.py | tee hid a failure in
# round 3 of the campaign)
set -o pipefail
cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
USED=${USED:-/dev/null}
PAIRS=${PAIRS:-4}
PILOT=${PILOT:-0}
RUNS=${RUNS:-1}
WARMUP_S=${WARMUP_S:-300}
IDLE_S=${IDLE_S:-30}
LOOP_S=${LOOP_S:-120}
SURVEY_S=${SURVEY_S:-180}
OUT=$PWD/results/$(date +%F)_campaign_radio_m3${SUFFIX}
# the SSH frontend; the login comes from ~/.ssh/config (Host grenoble.iot-lab.info, User)
FRONTEND=grenoble.iot-lab.info
mkdir -p "$OUT/elf" "$OUT/survey"
[ "$PILOT" = 1 ] && CONFIGS=6 || CONFIGS=85
LOOPS=$((CONFIGS * RUNS))

# 1. pairs
iotlab-status --nodes --site grenoble --archi m3 --state Alive > "$OUT/alive.json"
python3 - "$OUT/alive.json" "$PAIRS" "$USED" > "$OUT/pairs.txt" <<'EOF'
import json, math, sys
used_before = set()
try:
    used_before = {int(x) for x in open(sys.argv[3]).read().split()}
except OSError:
    pass
nodes = []
for n in json.load(open(sys.argv[1]))["items"]:
    try:
        nid = int(n["network_address"].split(".")[0].split("-")[1])
        if nid not in used_before:
            nodes.append((nid, float(n["x"]), float(n["y"]), float(n["z"])))
    except (KeyError, ValueError):
        pass
want, cand = int(sys.argv[2]), []
for i, a in enumerate(nodes):
    for b in nodes[i + 1:]:
        d = math.dist(a[1:], b[1:])
        if 0.5 <= d <= 2.0:
            cand.append((abs(d - 1.0), a, b, d))
chosen, used = [], []
for _, a, b, d in sorted(cand):
    if any(math.dist(p[1:], q[1:]) < 5.0 for p in (a, b) for q in used):
        continue
    chosen.append((a[0], b[0], d))
    used += [a, b]
    if len(chosen) == want:
        break
for s, g, d in chosen:
    print(s, g, round(d, 2))
EOF
[ "$(wc -l < "$OUT/pairs.txt")" -eq "$PAIRS" ] || { echo "not enough pairs"; exit 1; }
[ "$USED" = /dev/null ] || awk '{print $1; print $2}' "$OUT/pairs.txt" >> "$USED"
SIDS=$(awk '{print $1}' "$OUT/pairs.txt" | paste -sd+)
GIDS=$(awk '{print $2}' "$OUT/pairs.txt" | paste -sd+)
echo "pairs (sensor gateway metres):"; cat "$OUT/pairs.txt"

# 2. channel survey on the control nodes of all these nodes
J=$(iotlab-experiment submit -n survey -d 10 -l "grenoble,m3,$SIDS+$GIDS")
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])")
iotlab-experiment wait -i "$ID" --timeout 900 --cancel-on-timeout || exit 1
iotlab-node --profile-load config/iotlab/rssi_survey.json -i "$ID" > "$OUT/survey/profile.json"
sleep "$SURVEY_S"
iotlab-experiment stop -i "$ID"
sleep 30
ssh -o BatchMode=yes "$FRONTEND" "tar -C ~/.iot-lab/$ID -cf - radio" | tar -C "$OUT/survey" -xf -
echo "survey experiment $ID" > "$OUT/summary.txt"
# a node that refused the profile does not answer (m3-301 in the radio pilot could not be
# flashed either): its pair is left out of this round; it stays in USED, so it is not
# chosen again
mv "$OUT/pairs.txt" "$OUT/pairs_chosen.txt"
python3 - "$OUT/survey/profile.json" "$OUT/pairs_chosen.txt" > "$OUT/pairs.txt" 2>> "$OUT/summary.txt" <<'EOF'
import json, sys
bad = {a.split(".")[0] for a in json.load(open(sys.argv[1])).get("1", [])}
for line in open(sys.argv[2]):
    s, g, d = line.split()
    if f"m3-{s}" in bad or f"m3-{g}" in bad:
        print(f"pair {s} {g} left out: a node refused the survey profile", file=sys.stderr)
    else:
        print(line.strip())
EOF
NOK=$(wc -l < "$OUT/pairs.txt")
[ "$NOK" -ge 1 ] || { echo "no pair left"; exit 1; }
SIDS=$(awk '{print $1}' "$OUT/pairs.txt" | paste -sd+)
GIDS=$(awk '{print $2}' "$OUT/pairs.txt" | paste -sd+)
python scripts/channel_survey.py "$OUT/survey" "$NOK" | tee "$OUT/survey.txt" || exit 1
read -r -a CHANNELS <<< "$(tail -n 1 "$OUT/survey.txt" | sed 's/^kept: //')"
paste "$OUT/pairs.txt" <(printf '%s\n' "${CHANNELS[@]}") > "$OUT/pairs_channels.txt"

# 3. firmwares, one sensor and one gateway per channel
python scripts/msg_params_header.py > /dev/null
for ch in "${CHANNELS[@]}"; do
    for role in gateway sensor; do
        (cd firmware/campaign_radio && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 \
            ROLE=$role CHANNEL="$ch" PILOT="$PILOT" RUNS="$RUNS" WARMUP_S="$WARMUP_S" \
            IDLE_S="$IDLE_S" LOOP_S="$LOOP_S" BENCH_BUILD="partA_ch$ch" clean all \
            > "$OUT/build_${role}_ch$ch.log" 2>&1) || { echo "build failed: $role $ch"; exit 1; }
        grep -q "'CFLAGS_OPT=-O3'" "$OUT/build_${role}_ch$ch.log" || { echo "-O3 not passed"; exit 1; }
        cp firmware/campaign_radio/bin/iotlab-m3/campaign_radio.elf "$OUT/elf/${role}_ch$ch.elf"
    done
done
(cd "$OUT/elf" && sha256sum *.elf) > "$OUT/sha256.txt"

# 4. the round; its length: warm-up in whole loops, idle parts, loops, plus start-up
WARM=$(( (WARMUP_S + LOOP_S - 1) / LOOP_S * LOOP_S ))
RUN_S=$((WARM + (LOOPS + 1) * IDLE_S + LOOPS * LOOP_S + 120))
MINUTES=$(( (RUN_S + 900 + 59) / 60 ))
J=$(iotlab-experiment submit -n partA -d "$MINUTES" -l "grenoble,m3,$SIDS,,profile_consumption" \
    -l "grenoble,m3,$GIDS")
echo "$J"
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])")
iotlab-experiment wait -i "$ID" --timeout 900 --cancel-on-timeout || exit 1
iotlab-experiment get -i "$ID" -n > "$OUT/nodes.json"
echo "round experiment $ID, $LOOPS loops per pair, run $RUN_S s" | tee -a "$OUT/summary.txt"

clock_offset() {
    local a f b
    a=$(date +%s.%N)
    f=$(ssh -o BatchMode=yes "$FRONTEND" "date +%s.%N")
    b=$(date +%s.%N)
    python3 -c "print(f'frontend_minus_pc_s {$f - ($a + $b) / 2:.3f}')" >> "$OUT/clock.txt"
}
: > "$OUT/clock.txt"
clock_offset

LOG="$OUT/campaign_radio.log"
ssh -o BatchMode=yes "$FRONTEND" "sleep $((RUN_S + 900)) | serial_aggregator -i $ID" > "$LOG" 2> /dev/null &
SSH=$!
sleep 3
# 1 if IoT-LAB lists the node among the ones flashed (key "0" of its answer)
flashed() {
    python3 -c "import json, sys; sys.exit(0 if any(a.startswith('m3-$2.') for a in json.load(open('$1')).get('0', [])) else 1)"
}
GW_OK=0
while read -r s g d ch; do
    iotlab-node --flash "$OUT/elf/gateway_ch$ch.elf" -i "$ID" -l "grenoble,m3,$g" \
        > "$OUT/flash_gateway_$g.json" < /dev/null
    flashed "$OUT/flash_gateway_$g.json" "$g" && GW_OK=$((GW_OK + 1)) \
        || echo "gateway m3-$g not flashed" | tee -a "$OUT/summary.txt"
done < "$OUT/pairs_channels.txt"
for i in $(seq 1 120); do
    [ "$(grep -c ';gw;ready;' "$LOG")" -ge "$GW_OK" ] && break
    sleep 1
done
echo "gateways ready: $(grep -c ';gw;ready;' "$LOG") of $GW_OK flashed" | tee -a "$OUT/summary.txt"
# a sensor is flashed only if its gateway was; the round waits for the sensors flashed
EXPECT=0
while read -r s g d ch; do
    flashed "$OUT/flash_gateway_$g.json" "$g" || continue
    iotlab-node --flash "$OUT/elf/sensor_ch$ch.elf" -i "$ID" -l "grenoble,m3,$s" \
        > "$OUT/flash_sensor_$s.json" < /dev/null
    flashed "$OUT/flash_sensor_$s.json" "$s" && EXPECT=$((EXPECT + 1)) \
        || echo "sensor m3-$s not flashed" | tee -a "$OUT/summary.txt"
done < "$OUT/pairs_channels.txt"
echo "sensors running: $EXPECT of $NOK pairs" | tee -a "$OUT/summary.txt"
for i in $(seq 1 $((RUN_S + 600))); do
    [ "$(grep -c -E 'RADIO CAMPAIGN (DONE|FAIL)' "$LOG")" -ge "$EXPECT" ] && break
    sleep 1
done
sleep 5
clock_offset
kill "$SSH" 2> /dev/null; wait "$SSH" 2> /dev/null
ssh -o BatchMode=yes "$FRONTEND" "pkill -u \$(id -un) -f '[s]erial_aggregator -i $ID'" 2> /dev/null
iotlab-experiment stop -i "$ID"
echo "RADIO CAMPAIGN DONE: $(grep -c 'RADIO CAMPAIGN DONE' "$LOG"), FAIL: $(grep -c 'RADIO CAMPAIGN FAIL' "$LOG"), error lines: $(grep -c ';error;' "$LOG")" \
    | tee -a "$OUT/summary.txt"

# 5. analysis
sleep 20
ssh -o BatchMode=yes "$FRONTEND" "tar -C ~/.iot-lab/$ID -cf - consumption" | tar -C "$OUT" -xf -
python scripts/campaign_manifest.py "$LOG" "$OUT/clock.txt" "$LOOPS" cr > "$OUT/manifest.csv" 2> "$OUT/nodes_kept.txt"
cat "$OUT/nodes_kept.txt"
python scripts/energy_oml.py "$OUT/manifest.csv" --csv "$OUT/energy.csv" > "$OUT/energy.txt"
python scripts/campaign_radio_check.py "$OUT" | tee "$OUT/check.txt"
if [ "$PILOT" = 1 ]; then
    # one manifest per configuration, next to the traces it names
    cut -d, -f1 "$OUT/manifest.csv" | tail -n +2 | sort -u | while read -r cfg; do
        f="$OUT/pilot_$(echo "$cfg" | tr ' ' '_').csv"
        { head -n 1 "$OUT/manifest.csv"; grep "^$cfg," "$OUT/manifest.csv"; } > "$f"
        echo "== $cfg"
        python scripts/energy_pilot.py "$f" | sed -n '/^time of one action/,$p'
    done | tee "$OUT/pilot.txt"
fi
