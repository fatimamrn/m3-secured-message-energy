#!/usr/bin/env bash
# A message sent from STOP mode, measured as a whole (firmware/stop_loop on the
# sensors, firmware/campaign_radio as the gateways), on pairs about 1 m apart as in part A.
#  1. firmware built in Docker for each channel (-O3, as the other firmwares);
#  2. the experiment, set up on the frontend by scripts/iotlab_traces_script.sh (MODE=campaign)
#     as for step T3: gateways flashed, then the sensors, stopped once every sensor is done;
#  3. after the end, FETCH=1 with the same OUT fetches the serial lines and the power traces and
#     runs scripts/stop_loop.py.
# Output: results/<date>_stop_loop_m3<SUFFIX>.
# usage: PAIRS="205:207:15 98:99:20" [RUNS=2] [WARMUP_S=300 IDLE_S=10 LOOP_S=30 WAKE_S=40]
#        [SUFFIX=_try] scripts/run_stop_loop_m3.sh
#        FETCH=1 OUT=results/<folder> scripts/run_stop_loop_m3.sh
set -o pipefail
cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
# the login comes from ~/.ssh/config
FRONTEND=grenoble.iot-lab.info

if [ "${FETCH:-0}" = 1 ]; then
    OUT=$(realpath "${OUT:?give OUT}") && ID=$(cat "$OUT/experiment_id") || exit 1
    scp -q -o BatchMode=yes "$FRONTEND:.iot-lab/$ID/serial_output" "$OUT/serial.log" || exit 1
    ssh -o BatchMode=yes "$FRONTEND" "tar -C .iot-lab/$ID -cf - consumption" | tar -C "$OUT" -xf - || exit 1
    # the serial lines carry the clock of the frontend, the power traces the real time
    a=$(date +%s.%N); f=$(ssh -o BatchMode=yes "$FRONTEND" "date +%s.%N"); b=$(date +%s.%N)
    python3 -c "print(f'frontend_minus_pc_s {$f - ($a + $b) / 2:.3f}')" > "$OUT/clock.txt"
    python scripts/stop_loop.py "$OUT" | tee "$OUT/stop_loop.txt"
    exit
fi

PAIRS=${PAIRS:?give PAIRS, such as "205:207:15 98:99:20"}
RUNS=${RUNS:-2}
WARMUP_S=${WARMUP_S:-300}
IDLE_S=${IDLE_S:-10}
LOOP_S=${LOOP_S:-30}
WAKE_S=${WAKE_S:-40}
OUT=$PWD/results/$(date +%F)_stop_loop_m3${SUFFIX:-}
# a run stopped before its submission goes on with the firmware already built
[ -e "$OUT/experiment_id" ] && { echo "$OUT exists already"; exit 1; }
ssh -o BatchMode=yes -o ConnectTimeout=20 "$FRONTEND" true || { echo "SSH frontend not reachable"; exit 1; }
docker info > /dev/null 2>&1 || { echo "Docker not running: start Docker Desktop"; exit 1; }
mkdir -p "$OUT/elf"
for item in $PAIRS; do
    IFS=: read -r s g ch <<< "$item"
    echo "$s $g 1 1 $ch"
done > "$OUT/pairs_channels.txt"

python scripts/msg_params_header.py > /dev/null
while read -r s g _ _ ch; do
    [ -s "$OUT/elf/sensor_ch$ch.elf" ] && [ -s "$OUT/elf/gateway_ch$ch.elf" ] && continue
    (cd firmware/stop_loop && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 CHANNEL="$ch" \
        WARMUP_S="$WARMUP_S" IDLE_S="$IDLE_S" LOOP_S="$LOOP_S" WAKE_S="$WAKE_S" RUNS="$RUNS" \
        BENCH_BUILD="sl_ch$ch" clean all > "$OUT/build_sensor_ch$ch.log" 2>&1 < /dev/null) \
        || { echo "build failed: sensor $ch"; exit 1; }
    (cd firmware/campaign_radio && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 ROLE=gateway \
        CHANNEL="$ch" BENCH_BUILD="sl_ch$ch" clean all > "$OUT/build_gateway_ch$ch.log" 2>&1 < /dev/null) \
        || { echo "build failed: gateway $ch"; exit 1; }
    grep -q "'CFLAGS_OPT=-O3'" "$OUT/build_sensor_ch$ch.log" || { echo "-O3 not passed"; exit 1; }
    cp firmware/stop_loop/bin/iotlab-m3/stop_loop.elf "$OUT/elf/sensor_ch$ch.elf"
    cp firmware/campaign_radio/bin/iotlab-m3/campaign_radio.elf "$OUT/elf/gateway_ch$ch.elf"
done < "$OUT/pairs_channels.txt" || exit 1
(cd "$OUT/elf" && sha256sum *.elf) > "$OUT/sha256.txt"

# one run: 2 plain STOP parts, 6 loops and 7 woken parts, an idle part before each
RUN_S=$((WARMUP_S + RUNS * (15 * IDLE_S + 6 * LOOP_S + 9 * WAKE_S) + IDLE_S))
MINUTES=$(( (RUN_S + 600 + 59) / 60 ))
NAME=$(basename "$OUT")
ssh -o BatchMode=yes "$FRONTEND" "mkdir -p traces/$NAME/elf" || exit 1
scp -q -o BatchMode=yes "$OUT"/elf/*.elf "$FRONTEND:traces/$NAME/elf/" || exit 1
scp -q -o BatchMode=yes "$OUT/pairs_channels.txt" "$FRONTEND:traces/$NAME/" || exit 1
ssh -o BatchMode=yes "$FRONTEND" "cd traces/$NAME/elf && sha256sum *.elf" | diff -q - "$OUT/sha256.txt" > /dev/null \
    || { echo "firmware copies on the frontend not the same as here"; exit 1; }
printf 'TRACES_DIR=traces/%s\nMODE=campaign\n' "$NAME" > "$OUT/scriptconfig"
SIDS=$(awk '{print $1}' "$OUT/pairs_channels.txt" | paste -sd+)
GIDS=$(awk '{print $2}' "$OUT/pairs_channels.txt" | paste -sd+)
J=$(iotlab-experiment submit -n stop_loop -d "$MINUTES" -l "grenoble,m3,$SIDS,,profile_consumption" \
    -l "grenoble,m3,$GIDS" \
    --site-association "grenoble,script=scripts/iotlab_traces_script.sh,scriptconfig=$OUT/scriptconfig" 2> /dev/null) \
    || { echo "submission refused"; exit 1; }
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])") || exit 1
echo "$ID" > "$OUT/experiment_id"
printf 'pairs (sensor gateway channel):\n%s\nwarm-up %s s, idle %s s, loop %s s, stop and woken %s s, %s runs\n' \
    "$(awk '{print $1, $2, $5}' "$OUT/pairs_channels.txt")" "$WARMUP_S" "$IDLE_S" "$LOOP_S" "$WAKE_S" "$RUNS" \
    > "$OUT/summary.txt"
echo "experiment $ID, $MINUTES min at most, about $((RUN_S / 60)) min of measurement"
