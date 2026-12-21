#!/bin/bash
# Run by IoT-LAB on its SSH frontend for the length of a traces experiment (Run Script
# feature, https://iot-lab.github.io/docs/tools/run-script/), so that the experiment sets
# itself up when the scheduler starts it, with no PC needed at that time (link test
# T2). As in scripts/iotlab_serial_script.sh, the serial output of all the nodes goes
# into ~/.iot-lab/<experiment id>/serial_output. Meanwhile, in the background, the steps
# of scripts/run_traces_m3.sh: the gateways flashed, a wait until they are ready, then the
# sensors flashed, and a check a minute later. The firmware files and the link list come
# from the folder that scripts/run_traces_m3.sh (AUTO=1) copied to the frontend, named in
# the script config (TRACES_DIR, from the home directory): elf/ and pairs_channels.txt
# (sensor gateway metres target channel). Each step is written to
# ~/.iot-lab/<experiment id>/run_script.log (stderr), the answers of the flashing to
# TRACES_DIR.
# MODE in the script config says which firmware runs (plain words, as the config may be
# read by a shell): traces (the default, firmware/link_traces, step T2), or campaign
# (firmware/campaign_radio, step T3 of scripts/run_t3_m3.sh), whose sensors end with a
# done line: once every sensor flashed has printed it, the experiment is stopped, so that
# its nodes are given back at once.
# Attached at submit: iotlab-experiment submit ... --site-association
#     grenoble,script=<this file>,scriptconfig=<file holding TRACES_DIR=... and MODE=...>
readonly OUTFILE="${HOME}/.iot-lab/${EXP_ID}/serial_output"
readonly DIR="${HOME}/${TRACES_DIR}"
# lines that show a gateway ready, a sensor started, a gateway hearing, a sensor done
if [ "${MODE:-traces}" = campaign ]; then
    READY=';gw;ready;'
    STARTED=';campaign radio [^;]*: sensor'
    HEARD=''
    DONE='RADIO CAMPAIGN (DONE|FAIL)'
else
    READY=';tg;ready;'
    STARTED=';ts;traces_ch[0-9]*;start;'
    HEARD=';tg;[0-2];[01];'
    DONE=''
fi

log() { echo "$(date -u +%FT%TZ) $*" >&2; }

# was the node $2 flashed, by the answer of iotlab-node in file $1?
flashed() {
    python3 -c "import json, sys; sys.exit(0 if any(a.startswith('m3-$2.') for a in json.load(open('$1')).get('0', [])) else 1)" 2> /dev/null
}

setup() {
    local i s g d t ch ok gw_ok=0 expect=0
    # the recording first: the flashing starts once serial_aggregator has opened the ports
    for i in $(seq 1 60); do
        [ -e "${OUTFILE}" ] && break
        sleep 2
    done
    sleep 15
    while read -r s g d t ch; do
        iotlab-node --flash "${DIR}/elf/gateway_ch${ch}.elf" -i "${EXP_ID}" -l "grenoble,m3,${g}" \
            > "${DIR}/flash_gateway_${g}.json" 2> /dev/null < /dev/null
        if flashed "${DIR}/flash_gateway_${g}.json" "${g}"; then
            gw_ok=$((gw_ok + 1))
        else
            log "gateway m3-${g} not flashed"
        fi
    done < "${DIR}/pairs_channels.txt"
    for i in $(seq 1 60); do
        [ "$(grep -a -c -E "${READY}" "${OUTFILE}")" -ge "${gw_ok}" ] && break
        sleep 2
    done
    log "gateways ready: $(grep -a -c -E "${READY}" "${OUTFILE}") of ${gw_ok} flashed"
    # each sensor flashed once, if at least one of its gateways was
    while read -r s ch; do
        ok=0
        for g in $(awk -v s="${s}" '$1 == s {print $2}' "${DIR}/pairs_channels.txt"); do
            flashed "${DIR}/flash_gateway_${g}.json" "${g}" && ok=1
        done
        [ "${ok}" = 1 ] || continue
        iotlab-node --flash "${DIR}/elf/sensor_ch${ch}.elf" -i "${EXP_ID}" -l "grenoble,m3,${s}" \
            > "${DIR}/flash_sensor_${s}.json" 2> /dev/null < /dev/null
        if flashed "${DIR}/flash_sensor_${s}.json" "${s}"; then
            expect=$((expect + 1))
        else
            log "sensor m3-${s} not flashed"
        fi
    done < <(awk '!seen[$1]++ {print $1, $5}' "${DIR}/pairs_channels.txt")
    log "sensors flashed: ${expect}"
    sleep 60
    if [ -n "${HEARD}" ]; then
        log "probing started: $(grep -a -c -E "${STARTED}" "${OUTFILE}") of ${expect} sensors;" \
            "gateways hearing probes: $(grep -a -E "${HEARD}" "${OUTFILE}" | cut -d';' -f2 | sort -u | wc -l)"
    else
        log "sensors started: $(grep -a -c -E "${STARTED}" "${OUTFILE}") of ${expect}"
    fi
    # campaign: the experiment stopped once every sensor flashed has printed its done line
    if [ -n "${DONE}" ] && [ "${expect}" -gt 0 ]; then
        while [ "$(grep -a -c -E "${DONE}" "${OUTFILE}")" -lt "${expect}" ]; do
            sleep 30
        done
        log "sensors done: $(grep -a -c -E "${DONE}" "${OUTFILE}") of ${expect}; experiment stopped"
        sleep 10
        iotlab-experiment stop -i "${EXP_ID}" > /dev/null 2>&1
    fi
}

log "traces experiment ${EXP_ID} (${MODE:-traces}): serial_aggregator, and the setup from ${TRACES_DIR}"
if [ -z "${TRACES_DIR}" ] || [ ! -s "${DIR}/pairs_channels.txt" ]; then
    log "no link list in '${TRACES_DIR}': serial output recorded, nothing flashed"
else
    setup &
fi
serial_aggregator -i "${EXP_ID}" 2> /dev/null 1> "${OUTFILE}"
