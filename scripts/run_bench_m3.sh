#!/usr/bin/env bash
# Cycle bench on a real M3 (DWT cycle counter): firmware/crypto_bench built with RIOT's
# CFLAGS_OPT at -Os, -O2 and -O3 (the masked Ascon stays at -Os, its Makefile), each level
# with four paddings ahead of the crypto code, since the placement of the code alone moves
# the cycle counts; then scripts/compiler_check.py compares the levels. The builds run one
# after the other on one free Grenoble M3.
# Output: results/<date>_bench_m3/cycles, the cycle bench folder read by
# scripts/run_campaign_crypto_m3.sh, scripts/cost_table.py and scripts/aes_cm3_cycles.py.
# usage: scripts/run_bench_m3.sh


cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
OUT=$PWD/results/$(date +%F)_bench_m3
LEVELS=(-Os -O2 -O3)
PADS=(0 2 6 10)
AES="crypto_aes_precalculated crypto_aes_unroll"
C=$OUT/cycles
mkdir -p "$C/elf"

# build in a firmware folder; stop if it fails or if the level did not reach the container
build() {
    local dir=$1 log=$2 lv=$3
    shift 3
    (cd "$dir" && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT="$lv" "$@" clean all \
        > "$log" 2>&1) || { echo "build failed: $log"; exit 1; }
    grep -q "'CFLAGS_OPT=$lv'" "$log" || { echo "$lv not passed: $log"; exit 1; }
}
size_line() {
    grep -A1 "^ *text" "$1" | tail -n 1 | awk '{print $1, $2, $3}'
}

python scripts/msg_params_header.py > /dev/null
: > "$C/sizes.txt"
: > "$C/placement.txt"
for lv in "${LEVELS[@]}"; do
    for pad in "${PADS[@]}"; do
        name=${lv#-}_pad$pad
        build firmware/crypto_bench "$C/build_$name.log" "$lv" ASCON_FAST=bi32_armv7m \
            AES_OPTIONS="$AES" BENCH_PAD="$pad" BENCH_BUILD="$name"
        cp firmware/crypto_bench/bin/iotlab-m3/crypto_bench.elf "$C/elf/bench_$name.elf"
        echo "$name $(size_line "$C/build_$name.log")" >> "$C/sizes.txt"
        # where the measured code lands, from the link map
        echo "$name $(grep -E '^ +0x[0-9a-f]+ +(aes_encrypt|crypto_aead_encrypt)$' \
            firmware/crypto_bench/bin/iotlab-m3/crypto_bench.map | awk '{print $2 "=" $1}' \
            | tr '\n' ' ')" >> "$C/placement.txt"
        echo "built $name"
    done
done
(cd "$C/elf" && sha256sum *.elf) > "$C/sha256.txt"

scripts/iotlab_run.sh "$C" "BENCH DONE" "$C"/elf/*.elf > "$C/run.txt" 2>&1
python scripts/compiler_check.py "$C" | tee "$C/check.txt"
