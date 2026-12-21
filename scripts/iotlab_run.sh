#!/usr/bin/env bash
# Runs firmwares one after the other on one free Grenoble M3: flash, record the serial
# port until a line matches the done pattern, next one. The node is freed at the end.
# usage: scripts/iotlab_run.sh <output folder> <done pattern> <firmware.elf>...
OUT=$1
DONE=$2
shift 2
FRONTEND=grenoble.iot-lab.info
mkdir -p "$OUT"

J=$(iotlab-experiment submit -n run -d 40 -l "1,archi=m3:at86rf231+site=grenoble,$1")
echo "$J"
ID=$(echo "$J" | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])")
iotlab-experiment wait -i "$ID" --timeout 600 --cancel-on-timeout || exit 1
iotlab-experiment get -i "$ID" -n > "$OUT/nodes.json"

# a serial_aggregator left running on the frontend keeps the node's serial port, so the
# next one gets nothing: stop ours before each capture ([s] keeps pkill off its own shell)
stop_aggregator() {
    ssh -o BatchMode=yes "$FRONTEND" "pkill -u \$USER -f '[s]erial_aggregator -i $ID'" 2> /dev/null
    sleep 2
}

# The first firmware is already running when the experiment starts, so the end of that
# run can reach the capture: only a done line after a boot banner printed after the
# flash command counts (without this check, the first log of a cycle bench was once
# cut). $1: log, $2: lines before the flash.
done_after_flash() {
    tail -n +$(($2 + 1)) "$1" | awk -v pat="$DONE" \
        'index($0, "main(): This is RIOT!") {boot = 1; next} boot && $0 ~ pat {found = 1} END {exit !found}'
}

: > "$OUT/summary.txt"
for elf in "$@"; do
    name=$(basename "$elf" .elf)
    stop_aggregator
    # serial_aggregator stops when its input ends, so sleep keeps it open
    ssh -o BatchMode=yes "$FRONTEND" "sleep 330 | serial_aggregator -i $ID" > "$OUT/$name.log" 2> /dev/null &
    SSH=$!
    sleep 3
    before=$(wc -l < "$OUT/$name.log")
    iotlab-node --flash "$elf" -i "$ID" > "$OUT/flash_$name.json"
    for i in $(seq 1 300); do
        done_after_flash "$OUT/$name.log" "$before" && break
        sleep 1
    done
    sleep 2
    kill "$SSH" 2> /dev/null; wait "$SSH" 2> /dev/null
    echo "$name: $(grep -c -E "$DONE" "$OUT/$name.log") done line, $(wc -l < "$OUT/$name.log") lines" \
        | tee -a "$OUT/summary.txt"
done
stop_aggregator
iotlab-experiment stop -i "$ID"
echo "experiment $ID" >> "$OUT/summary.txt"
