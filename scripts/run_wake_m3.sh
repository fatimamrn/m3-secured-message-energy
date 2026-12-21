#!/usr/bin/env bash
# The cost of one wake-up from STOP mode, which scripts/run_stop_m3.sh left
# out (firmware/wake_bench: plain STOP parts and STOP parts woken HZ_A and HZ_B times a
# second by the RTC alarm, each between two idle parts), with the consumption profile of
# part A on the nodes of the STOP run.
#  1. firmware/wake_bench built in Docker (-O3, as the other firmwares);
#  2. the experiment, with the consumption profile and scripts/iotlab_serial_script.sh as
#     its Run Script; it is stopped once every node has printed WAKE DONE;
#  3. the power traces and the serial output fetched, then scripts/wake_power.py.
# If the PC is off at the end, the experiment ends by itself and its files stay on the
# frontend, to be fetched later.
# Output: results/<date>_wake_m3<SUFFIX>.
# usage: NODES="105 109 123 131 231" [WARMUP_S=300 IDLE_S=10 STOP_S=40 HZ_A=5 HZ_B=20 RUNS=3]
#        [SUFFIX=_10_40hz] scripts/run_wake_m3.sh
set -o pipefail
cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
NODES=${NODES:?give NODES, such as "105 109 123 131 231"}
WARMUP_S=${WARMUP_S:-300}
IDLE_S=${IDLE_S:-10}
STOP_S=${STOP_S:-40}
HZ_A=${HZ_A:-5}
HZ_B=${HZ_B:-20}
RUNS=${RUNS:-3}
OUT=$PWD/results/$(date +%F)_wake_m3${SUFFIX:-}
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
(cd firmware/wake_bench && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 \
    WARMUP_S="$WARMUP_S" IDLE_S="$IDLE_S" STOP_S="$STOP_S" HZ_A="$HZ_A" HZ_B="$HZ_B" RUNS="$RUNS" \
    BENCH_BUILD=wake clean all > "$OUT/build.log" 2>&1) || { echo "build failed: $OUT/build.log"; exit 1; }
grep -q "'CFLAGS_OPT=-O3'" "$OUT/build.log" || { echo "-O3 not passed"; exit 1; }
cp firmware/wake_bench/bin/iotlab-m3/wake_bench.elf "$OUT/"
(cd "$OUT" && sha256sum wake_bench.elf) > "$OUT/sha256.txt"

# 2. the experiment, stopped once every node is done
RUN_S=$((WARMUP_S + RUNS * 3 * (IDLE_S + STOP_S) + IDLE_S))
MINUTES=$(( (RUN_S + 600 + 59) / 60 ))
LIST="grenoble,m3,$(echo $NODES | tr ' ' '+')"
N=$(echo $NODES | wc -w)
J=$(iotlab-experiment submit -n wake -d "$MINUTES" -l "$LIST,$OUT/wake_bench.elf,profile_consumption" \
    --site-association "grenoble,script=scripts/iotlab_serial_script.sh" 2> >(mask >&2)) || exit 1
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])") || exit 1
echo "$ID" > "$OUT/experiment_id"
printf 'nodes m3-%s\nwarm-up %s s, idle %s s, stop %s s, %s and %s Hz, %s runs\n' "${NODES// /, m3-}" \
    "$WARMUP_S" "$IDLE_S" "$STOP_S" "$HZ_A" "$HZ_B" "$RUNS" > "$OUT/summary.txt"
echo "experiment $ID, $MINUTES min at most, about $((RUN_S / 60)) min of measurement"
iotlab-experiment wait -i "$ID" > /dev/null 2> >(mask >&2) || { echo "experiment $ID did not start"; exit 1; }
done_nodes=0
for _ in $(seq 1 $(( (RUN_S + 420) / 20 ))); do
    sleep 20
    done_nodes=$(ssh -o BatchMode=yes "$FRONTEND" "grep -c 'WAKE DONE' .iot-lab/$ID/serial_output 2> /dev/null")
    [ "${done_nodes:-0}" -ge "$N" ] && break
done
echo "WAKE DONE printed by ${done_nodes:-0} of $N nodes" | tee -a "$OUT/summary.txt"
iotlab-experiment stop -i "$ID" > /dev/null 2> >(mask >&2)
sleep 30

# 3. outputs and analysis
scp -q -o BatchMode=yes "$FRONTEND:.iot-lab/$ID/serial_output" "$OUT/serial.log" || exit 1
ssh -o BatchMode=yes "$FRONTEND" "tar -C .iot-lab/$ID -cf - consumption" | tar -C "$OUT" -xf - || exit 1
python scripts/wake_power.py "$OUT" | tee "$OUT/wake_power.txt"
