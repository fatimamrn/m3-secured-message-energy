#!/usr/bin/env bash
# Energy campaign, part B (the crypto campaign): firmware/campaign_crypto on NODES free
# Grenoble M3 nodes at once (22 by default: at least 20 valid runs per action, the
# minimum set beforehand, and two spare), the radio asleep, so the
# nodes do not disturb each other; each node runs the 22 crypto actions in its own random
# order. Records the serial ports, fetches the power traces, then makes the manifest, the
# energy of each action (scripts/energy_oml.py) and the checks and table
# (scripts/campaign_crypto_check.py). Output: results/<date>_campaign_crypto_m3<SUFFIX>.
# AES_IMPL picks the AES under CCM: riot (the default) or cm3, the Cortex-M3 assembly of
# firmware/common/aes_cm3; BENCH is the cycle bench the check compares with (the cycles
# folder of scripts/run_bench_m3.sh, with its bench_O3_pad*.log files).
# usage: [NODES=22] [WARMUP_S=300 IDLE_S=30 LOOP_S=120] [SUFFIX=_try] [AES_IMPL=riot]
#        BENCH=results/<date>_bench_m3/cycles scripts/run_campaign_crypto_m3.sh
cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
NODES=${NODES:-22}
WARMUP_S=${WARMUP_S:-300}
IDLE_S=${IDLE_S:-30}
LOOP_S=${LOOP_S:-120}
AES_IMPL=${AES_IMPL:-riot}
ACTIONS=22
OUT=$PWD/results/$(date +%F)_campaign_crypto_m3${SUFFIX}
FRONTEND=grenoble.iot-lab.info
BENCH=${BENCH:?give BENCH, the cycles folder of scripts/run_bench_m3.sh}
mkdir -p "$OUT/elf"

python scripts/msg_params_header.py > /dev/null
(cd firmware/campaign_crypto && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 \
    WARMUP_S="$WARMUP_S" IDLE_S="$IDLE_S" LOOP_S="$LOOP_S" AES_IMPL="$AES_IMPL" BENCH_BUILD=partB \
    clean all > "$OUT/build.log" 2>&1) || { echo "build failed"; exit 1; }
grep -q "'CFLAGS_OPT=-O3'" "$OUT/build.log" || { echo "-O3 did not reach the build"; exit 1; }
grep -q "'AES_IMPL=$AES_IMPL'" "$OUT/build.log" || { echo "AES_IMPL did not reach the build"; exit 1; }
cp firmware/campaign_crypto/bin/iotlab-m3/campaign_crypto.elf "$OUT/elf/"
(cd "$OUT/elf" && sha256sum *.elf) > "$OUT/sha256.txt"

# length of one run: warm-up, ACTIONS + 1 idle parts, ACTIONS loops; booked 10 min longer
RUN_S=$((WARMUP_S + (ACTIONS + 1) * IDLE_S + ACTIONS * LOOP_S))
MINUTES=$(( (RUN_S + 600 + 59) / 60 ))
J=$(iotlab-experiment submit -n partB -d "$MINUTES" \
    -l "$NODES,archi=m3:at86rf231+site=grenoble,,profile_consumption")
echo "$J"
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])")
iotlab-experiment wait -i "$ID" --timeout 900 --cancel-on-timeout || exit 1
iotlab-experiment get -i "$ID" -n > "$OUT/nodes.json"
python3 -c "
import json
for n in json.load(open('$OUT/nodes.json'))['items']:
    print(n['network_address'].split('.')[0])" > "$OUT/nodes.txt"
echo "experiment $ID, $(wc -l < "$OUT/nodes.txt") nodes: $(paste -sd ' ' "$OUT/nodes.txt"), run $RUN_S s" \
    | tee "$OUT/summary.txt"

# frontend time minus PC time (kept; the analysis puts each trace on its power steps)
clock_offset() {
    local a f b
    a=$(date +%s.%N)
    f=$(ssh -o BatchMode=yes "$FRONTEND" "date +%s.%N")
    b=$(date +%s.%N)
    python3 -c "print(f'frontend_minus_pc_s {$f - ($a + $b) / 2:.3f}')" >> "$OUT/clock.txt"
}
: > "$OUT/clock.txt"
clock_offset

LOG="$OUT/campaign_crypto.log"
ssh -o BatchMode=yes "$FRONTEND" "sleep $((RUN_S + 600)) | serial_aggregator -i $ID" > "$LOG" 2> /dev/null &
SSH=$!
sleep 3
iotlab-node --flash "$OUT/elf/campaign_crypto.elf" -i "$ID" > "$OUT/flash.json"
FLASHED=$(python3 -c "import json; print(len(json.load(open('$OUT/flash.json')).get('0', [])))")
echo "flashed: $FLASHED of $(wc -l < "$OUT/nodes.txt")" | tee -a "$OUT/summary.txt"
for i in $(seq 1 $((RUN_S + 300))); do
    [ "$(grep -c -E 'CRYPTO (DONE|FAIL)' "$LOG")" -ge "$FLASHED" ] && break
    sleep 1
done
sleep 3
clock_offset
kill "$SSH" 2> /dev/null; wait "$SSH" 2> /dev/null
ssh -o BatchMode=yes "$FRONTEND" "pkill -u \$USER -f '[s]erial_aggregator -i $ID'" 2> /dev/null
iotlab-experiment stop -i "$ID"
echo "CRYPTO DONE: $(grep -c 'CRYPTO DONE' "$LOG"), CRYPTO FAIL: $(grep -c 'CRYPTO FAIL' "$LOG"), error lines: $(grep -c ';error;' "$LOG")" \
    | tee -a "$OUT/summary.txt"

# power traces of the nodes, written by their control nodes
sleep 20
ssh -o BatchMode=yes "$FRONTEND" "tar -C ~/.iot-lab/$ID -cf - consumption" | tar -C "$OUT" -xf -
python scripts/campaign_manifest.py "$LOG" "$OUT/clock.txt" "$ACTIONS" > "$OUT/manifest.csv" 2> "$OUT/nodes_kept.txt"
cat "$OUT/nodes_kept.txt"
python scripts/energy_oml.py "$OUT/manifest.csv" --csv "$OUT/energy.csv" > "$OUT/energy.txt"
python scripts/campaign_crypto_check.py "$OUT" "$BENCH" | tee "$OUT/check.txt"
