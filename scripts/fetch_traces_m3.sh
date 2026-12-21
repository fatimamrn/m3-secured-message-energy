#!/usr/bin/env bash
# Link tests T1 to T3: fetches the serial output of a traces
# experiment from the IoT-LAB frontend once the experiment has ended, checks that the copy
# is whole (same SHA-256 as the file on the frontend), and runs the analysis:
# - steps T1 and T2 (scripts/run_traces_m3.sh): traces.log, then scripts/traces_check.py;
#   for the kinds test (KINDS=1 in its scriptconfig), with the names of the three kinds,
#   then scripts/kinds_check.py;
# - step T3 (scripts/run_t3_m3.sh, MODE=campaign in its scriptconfig): campaign_radio.log
#   and the power traces of the sensors (consumption/), the frontend clock measured again
#   against the PC's (clock.txt), then as in part A the manifest
#   (scripts/campaign_manifest.py) and the energy of each loop (scripts/energy_oml.py), and
#   scripts/t3_check.py.
# Called at the end of scripts/run_traces_m3.sh, or by hand for an experiment left to run
# on its own (DETACH=1, AUTO=1, step T3), whose number is in the experiment_id file of its
# results folder.
# usage: scripts/fetch_traces_m3.sh <results folder>
set -o pipefail
[ -n "$1" ] || { echo "usage: scripts/fetch_traces_m3.sh <results folder>"; exit 1; }
OUT=$(realpath "$1") || exit 1
cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate || exit 1
[ -s "$OUT/experiment_id" ] || { echo "no experiment_id in $OUT"; exit 1; }
ID=$(cat "$OUT/experiment_id")
T3=0
grep -q '^MODE=campaign$' "$OUT/scriptconfig" 2> /dev/null && T3=1
# the SSH frontend; the login comes from ~/.ssh/config (Host grenoble.iot-lab.info, User),
# not from ~/.iotlabrc, which holds the account name of the REST API
FRONTEND=grenoble.iot-lab.info
# (the API's error messages hold the account name: not shown)
STATE=$(iotlab-experiment get -i "$ID" -p 2> /dev/null \
    | python3 -c "import json, sys; print(json.load(sys.stdin)['state'])" 2> /dev/null) \
    || { echo "state of experiment $ID not found"; exit 1; }
case "$STATE" in
    Terminated|Stopped|Error) ;;
    Finishing)
        iotlab-experiment wait -i "$ID" --state Terminated,Stopped,Error --step 10 --timeout 900 \
            > /dev/null 2>&1 || { echo "experiment $ID still finishing"; exit 1; }
        STATE=$(iotlab-experiment get -i "$ID" -p 2> /dev/null \
            | python3 -c "import json, sys; print(json.load(sys.stdin)['state'])" 2> /dev/null) ;;
    *) echo "experiment $ID is $STATE: fetch it once it has ended"; exit 1 ;;
esac
REMOTE="~/.iot-lab/$ID/serial_output"
if [ "$T3" = 1 ]; then LOG="$OUT/campaign_radio.log"; else LOG="$OUT/traces.log"; fi
# compressed on the way: a 24-hour log is about 700 MB of text
ssh -o BatchMode=yes "$FRONTEND" "gzip -c $REMOTE" | gunzip > "$LOG" \
    || { echo "fetch failed: get $REMOTE later"; exit 1; }
REMOTE_SUM=$(ssh -o BatchMode=yes "$FRONTEND" "sha256sum $REMOTE" | cut -d' ' -f1)
LOCAL_SUM=$(sha256sum "$LOG" | cut -d' ' -f1)
if [ -z "$REMOTE_SUM" ] || [ "$REMOTE_SUM" != "$LOCAL_SUM" ]; then
    echo "copy not whole: sha256 $LOCAL_SUM here, '$REMOTE_SUM' on the frontend"
    exit 1
fi
# the log of the Run Script, without the experiment's owner (the login is private)
ssh -o BatchMode=yes "$FRONTEND" "cat ~/.iot-lab/$ID/run_script.log" 2> /dev/null \
    | sed -E "s#'$ID/[^']*'#'$ID'#g" > "$OUT/run_script.log"
echo "experiment $ID $STATE; $(basename "$LOG") sha256 $LOCAL_SUM, the same as on the frontend" \
    | tee -a "$OUT/summary.txt"
echo "lines: $(wc -l < "$LOG"), error lines: $(grep -a -c ';error;' "$LOG")" | tee -a "$OUT/summary.txt"
if [ "$T3" = 0 ]; then
    if grep -q '^KINDS=1$' "$OUT/scriptconfig" 2> /dev/null; then
        # kinds test: the three powers are three kinds of probes at -7 dBm
        python scripts/traces_check.py "$OUT" --labels "as T2,random bytes,awake x8" | tee "$OUT/check.txt"
        python scripts/kinds_check.py "$OUT" | tee "$OUT/kinds.txt"
    else
        python scripts/traces_check.py "$OUT" | tee "$OUT/check.txt"
    fi
    exit 0
fi

# step T3: power traces, the clock again, then the analysis of part A and of T3
ssh -o BatchMode=yes "$FRONTEND" "tar -C ~/.iot-lab/$ID -cf - consumption" | tar -C "$OUT" -xf - \
    || { echo "power traces not fetched"; exit 1; }
a=$(date +%s.%N)
f=$(ssh -o BatchMode=yes "$FRONTEND" "date +%s.%N")
b=$(date +%s.%N)
python3 -c "print(f'frontend_minus_pc_s {$f - ($a + $b) / 2:.3f}')" >> "$OUT/clock.txt"
echo "clock (frontend minus PC, at the submission and now): $(cut -d' ' -f2 "$OUT/clock.txt" | paste -sd' ') s" \
    | tee -a "$OUT/summary.txt"
python scripts/campaign_manifest.py "$LOG" "$OUT/clock.txt" "$(cat "$OUT/loops")" cr > "$OUT/manifest.csv" \
    2> "$OUT/nodes_kept.txt"
cat "$OUT/nodes_kept.txt"
python scripts/energy_oml.py "$OUT/manifest.csv" --csv "$OUT/energy.csv" --runs-csv "$OUT/energy_runs.csv" \
    > "$OUT/energy.txt"
grep -E "steps|NOT used" "$OUT/energy.txt" | head -20
python scripts/t3_check.py "$OUT" | tee "$OUT/check.txt"
