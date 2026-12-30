#!/usr/bin/env bash
# Energy campaign, part A (the message campaign): rounds of PAIRS pairs, one after the other
# (scripts/run_campaign_radio_m3.sh), each on new nodes (one shared list of used nodes),
# until TARGET sensor nodes have done every configuration without error (at least 20
# measurements per configuration, set beforehand), at most MAX_ROUNDS rounds; a pair whose
# node fails (the radio pilot lost m3-301) is made up by the next rounds. Then all rounds
# put together (scripts/campaign_radio_merge.py) for the energy, checks and table. Each
# round uses 2 x PAIRS nodes for about 3.7 hours (IoT-LAB terms: their limits concern all
# the nodes of a site, or large experiments, which go to nights and weekends).
# Output: results/<date>_campaign_radio_m3_round<i> and <date>_campaign_radio_m3_all.
# usage: [TARGET=20] [PAIRS=4] [MAX_ROUNDS=8] scripts/run_campaign_radio_rounds.sh


cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
TARGET=${TARGET:-20}
PAIRS=${PAIRS:-4}
MAX_ROUNDS=${MAX_ROUNDS:-8}
DAY=$(date +%F)
USED=$PWD/results/${DAY}_campaign_radio_used_nodes.txt
touch "$USED"
FOLDERS=()
kept=0
i=0
while [ "$kept" -lt "$TARGET" ] && [ "$i" -lt "$MAX_ROUNDS" ]; do
    i=$((i + 1))
    echo "=== round $i, $kept of $TARGET sensor nodes kept so far, $(date)"
    PAIRS=$PAIRS USED=$USED SUFFIX=_round$i scripts/run_campaign_radio_m3.sh \
        > "$PWD/results/${DAY}_campaign_radio_m3_round$i.out" 2>&1
    # the round's folder carries the date the round started (it may be after midnight)
    F=$(ls -d "$PWD"/results/*_campaign_radio_m3_round"$i" 2> /dev/null | tail -n 1)
    [ -n "$F" ] && [ -f "$F/nodes_kept.txt" ] || { echo "round $i: no result"; continue; }
    n=$(grep -c ': kept,' "$F/nodes_kept.txt")
    kept=$((kept + n))
    echo "round $i: $n sensor nodes kept; $(grep 'RADIO CAMPAIGN DONE' "$F/summary.txt")"
    FOLDERS+=("$F")
done
echo "=== $kept sensor nodes kept in $i rounds, $(date)"
ALL=$PWD/results/${DAY}_campaign_radio_m3_all
python scripts/campaign_radio_merge.py "$ALL" "${FOLDERS[@]}" || exit 1
python scripts/energy_oml.py "$ALL/manifest.csv" --csv "$ALL/energy.csv" > "$ALL/energy.txt"
python scripts/campaign_radio_check.py "$ALL" | tee "$ALL/check.txt"
