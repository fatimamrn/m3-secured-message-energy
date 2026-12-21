#!/bin/bash
# Run by IoT-LAB on its SSH frontend for the length of an experiment (Run Script feature,
# https://iot-lab.github.io/docs/tools/run-script/): the serial output of all the nodes
# goes into ~/.iot-lab/<experiment id>/serial_output on the frontend, so that the
# recording no longer depends on the PC staying online (round 6 of part A).
# Attached at submit: iotlab-experiment submit ... --site-association grenoble,script=<this file>
readonly OUTFILE="${HOME}/.iot-lab/${EXP_ID}/serial_output"

echo "serial_aggregator for experiment ${EXP_ID}" >&2
serial_aggregator -i "${EXP_ID}" 2> /dev/null 1> "${OUTFILE}"
