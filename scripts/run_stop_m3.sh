#!/usr/bin/env bash
# Every other energy result here is a power above RIOT's idle (Sleep mode, radio in
# SLEEP). This run measures the board on the same nodes
# with the MCU in STOP mode (firmware/stop_bench): warm-up, then idle parts and STOP parts
# in turn, each STOP part between two idle parts, with the consumption profile of part A.
#  1. firmware/stop_bench built in Docker (-O3, as the other firmwares);
#  2. the experiment, with the consumption profile and scripts/iotlab_serial_script.sh as
#     its Run Script; it is stopped once every node has printed STOP DONE;
#  3. the power traces and the serial output fetched, then scripts/stop_power.py.
# Output: results/<date>_stop_m3.
# usage: NODES="113 153 222 304 333" [WARMUP_S=300 IDLE_S=30 STOP_S=60 RUNS=3]
#        scripts/run_stop_m3.sh
set -o pipefail
cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
NODES=${NODES:?give NODES, such as "113 153 222 304 333"}
WARMUP_S=${WARMUP_S:-300}
IDLE_S=${IDLE_S:-30}
STOP_S=${STOP_S:-60}
RUNS=${RUNS:-3}
OUT=$PWD/results/$(date +%F)_stop_m3
# the login comes from ~/.ssh/config; IoT-LAB error messages hold the account name, so
# they are masked before being shown
FRONTEND=grenoble.iot-lab.info
mask() { sed -E 's#/experiments/[^/ ]+/#/experiments/<login>/#g; s#/users/[^/ ]+/#/users/<login>/#g'; }
[ -e "$OUT" ] && { echo "$OUT exists already"; exit 1; }
ssh -o BatchMode=yes -o ConnectTimeout=20 "$FRONTEND" true || { echo "SSH frontend not reachable"; exit 1; }
docker info > /dev/null 2>&1 || { echo "Docker not running: start Docker Desktop"; exit 1; }
mkdir -p "$OUT"

# 1. the firmware
python scripts/msg_params_header.py > /dev/null
(cd firmware/stop_bench && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 \
    WARMUP_S="$WARMUP_S" IDLE_S="$IDLE_S" STOP_S="$STOP_S" RUNS="$RUNS" BENCH_BUILD=stop \
    clean all > "$OUT/build.log" 2>&1) || { echo "build failed: $OUT/build.log"; exit 1; }
grep -q "'CFLAGS_OPT=-O3'" "$OUT/build.log" || { echo "-O3 not passed"; exit 1; }
cp firmware/stop_bench/bin/iotlab-m3/stop_bench.elf "$OUT/"
(cd "$OUT" && sha256sum stop_bench.elf) > "$OUT/sha256.txt"

# 2. the experiment, stopped once every node is done
RUN_S=$((WARMUP_S + (RUNS + 1) * IDLE_S + RUNS * STOP_S))
MINUTES=$(( (RUN_S + 600 + 59) / 60 ))
LIST="grenoble,m3,$(echo $NODES | tr ' ' '+')"
N=$(echo $NODES | wc -w)
J=$(iotlab-experiment submit -n stop -d "$MINUTES" -l "$LIST,$OUT/stop_bench.elf,profile_consumption" \
    --site-association "grenoble,script=scripts/iotlab_serial_script.sh" 2> >(mask >&2)) || exit 1
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])") || exit 1
echo "$ID" > "$OUT/experiment_id"
printf 'nodes m3-%s\nwarm-up %s s, idle %s s, stop %s s, %s runs\n' "${NODES// /, m3-}" \
    "$WARMUP_S" "$IDLE_S" "$STOP_S" "$RUNS" > "$OUT/summary.txt"
echo "experiment $ID, $MINUTES min at most, about $((RUN_S / 60)) min of measurement"
iotlab-experiment wait -i "$ID" > /dev/null 2> >(mask >&2) || { echo "experiment $ID did not start"; exit 1; }
done_nodes=0
for _ in $(seq 1 $(( (RUN_S + 420) / 20 ))); do
    sleep 20
    done_nodes=$(ssh -o BatchMode=yes "$FRONTEND" "grep -c 'STOP DONE' .iot-lab/$ID/serial_output 2> /dev/null")
    [ "${done_nodes:-0}" -ge "$N" ] && break
done
echo "STOP DONE printed by ${done_nodes:-0} of $N nodes" | tee -a "$OUT/summary.txt"
iotlab-experiment stop -i "$ID" > /dev/null 2> >(mask >&2)
sleep 30

# 3. outputs and analysis
scp -q -o BatchMode=yes "$FRONTEND:.iot-lab/$ID/serial_output" "$OUT/serial.log" || exit 1
ssh -o BatchMode=yes "$FRONTEND" "tar -C .iot-lab/$ID -cf - consumption" | tar -C "$OUT" -xf - || exit 1
python scripts/stop_power.py "$OUT" | tee "$OUT/stop_power.txt"
