#!/usr/bin/env bash
# The cycles of AES-CCM with the Cortex-M3 assembly AES (firmware/common/aes_cm3,
# AES_IMPL=cm3) on a real M3. The builds are those of the -O3 reference bench
# (scripts/run_bench_m3.sh): bi32_armv7m Ascon,
# RIOT's AES options precalculated and unroll, the same four placements (BENCH_PAD 0, 2,
# 6, 10), with only the AES under CCM changed. One more build keeps RIOT's AES at
# placement 0, to check that this run gives the reference cycles again.
# Output: results/<date>_bench_aes_cm3_m3.
# usage: scripts/run_bench_aes_cm3_m3.sh


cd "$(dirname "$(readlink -f "$0")")/.." && source .venv/bin/activate
OUT=$PWD/results/$(date +%F)_bench_aes_cm3_m3
AES="crypto_aes_precalculated crypto_aes_unroll"
[ -e "$OUT" ] && { echo "$OUT exists already"; exit 1; }
docker info > /dev/null 2>&1 || { echo "Docker not running: start Docker Desktop"; exit 1; }
mkdir -p "$OUT/elf"

python scripts/msg_params_header.py > /dev/null
build() {  # name, AES under CCM, placement
    (cd firmware/crypto_bench && BUILD_IN_DOCKER=1 make BOARD=iotlab-m3 CFLAGS_OPT=-O3 \
        ASCON_FAST=bi32_armv7m AES_OPTIONS="$AES" AES_IMPL="$2" BENCH_PAD="$3" BENCH_BUILD="$1" \
        clean all > "$OUT/build_$1.log" 2>&1) || { echo "build failed: $1"; exit 1; }
    grep -q "'CFLAGS_OPT=-O3'" "$OUT/build_$1.log" || { echo "-O3 not passed: $1"; exit 1; }
    grep -q "'AES_IMPL=$2'" "$OUT/build_$1.log" || { echo "AES_IMPL=$2 not passed: $1"; exit 1; }
    cp firmware/crypto_bench/bin/iotlab-m3/crypto_bench.elf "$OUT/elf/bench_$1.elf"
    echo "built $1"
}
for pad in 0 2 6 10; do
    build "O3_cm3_pad$pad" cm3 "$pad"
done
build O3_riot_pad0 riot 0
(cd "$OUT/elf" && sha256sum *.elf) > "$OUT/sha256.txt"

scripts/iotlab_run.sh "$OUT" "BENCH DONE" "$OUT"/elf/bench_*.elf > "$OUT/run.txt" 2>&1
python scripts/aes_cm3_cycles.py "$OUT" | tee "$OUT/cycles.txt"
