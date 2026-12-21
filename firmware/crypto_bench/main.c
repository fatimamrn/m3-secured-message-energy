/*
 * Cycle bench: clock cycles of each crypto operation on the M3, read from the DWT
 * cycle counter (ARM's performance registers, as FELICS-AEAD does). Each
 * operation runs RUNS times and every count is printed; scripts/compiler_check.py
 * takes their median, as eBACS does.
 *
 * Output lines: "cyc;<build>;<operation>;<algorithm>;<message+ad bytes>;c1,c2,..."
 * The same key and nonce are used again on purpose: this firmware only measures time.
 */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "cpu.h"
#include "periph_conf.h"
#include "random.h"
#include "ztimer.h"

#include "aead.h"
#include "msg_params.h"
#include "full_rotation.h"
#include "monocypher-ed25519.h"
#include "ratchet.h"

/* at least 20 measurements per configuration; odd for the median */
#define RUNS        21
#define MAX_MSG     MSG_LARGE_MSG_BYTES
#define MAX_AD      MSG_LARGE_AD_BYTES

static uint32_t cycles[RUNS];
static uint8_t msg[MAX_MSG], ad[MAX_AD], sealed[MAX_MSG + AEAD_TAG_LEN], back[MAX_MSG];

static const struct {
    unsigned msg;
    unsigned ad;
} classes[] = {
    { MSG_SMALL_MSG_BYTES, MSG_SMALL_AD_BYTES },
    { MSG_MEDIUM_MSG_BYTES, MSG_MEDIUM_AD_BYTES },
    { MSG_LARGE_MSG_BYTES, MSG_LARGE_AD_BYTES },
};

static inline uint32_t now(void)
{
    return DWT->CYCCNT;
}

#if BENCH_PAD > 0
/* placement test: BENCH_PAD bytes of no-op code (2 bytes each in Thumb); this file is
 * linked before the Ascon and crypto modules, so their code moves by that much in flash */
#define PAD_STR_(x) #x
#define PAD_STR(x)  PAD_STR_(x)
static __attribute__((noinline)) void pad(void)
{
    __asm__ volatile (".rept " PAD_STR(BENCH_PAD) " / 2\n nop\n .endr");
}
#endif

/* DEMCR.TRCENA powers the DWT, then CYCCNTENA starts the counter (CMSIS core_cm3.h) */
static void dwt_start(void)
{
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CYCCNT = 0;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
}

static void print_runs(const char *op, const char *alg, unsigned msg_len, unsigned ad_len)
{
    printf("cyc;%s;%s;%s;%u+%u;", BENCH_BUILD, op, alg, msg_len, ad_len);
    for (unsigned i = 0; i < RUNS; i++) {
        printf(i ? ",%" PRIu32 : "%" PRIu32, cycles[i]);
    }
    puts("");
}

/* is the counter there, and does it count at the core clock? */
static void dwt_check(void)
{
    uint32_t start;

    printf("dwt;%s;nocyccnt=%u;clock_hz=%lu\n", BENCH_BUILD,
           (DWT->CTRL & DWT_CTRL_NOCYCCNT_Msk) ? 1 : 0, (unsigned long)CLOCK_CORECLOCK);
    start = now();
    ztimer_sleep(ZTIMER_USEC, 10000);
    printf("dwt;%s;sleep_10ms_cycles=%" PRIu32 "\n", BENCH_BUILD, now() - start);
    for (unsigned r = 0; r < RUNS; r++) {
        start = now();
        cycles[r] = now() - start;
    }
    print_runs("empty", "-", 0, 0);
}

static void bench_aead(aead_alg_t alg)
{
    const aead_info_t *info = aead_info(alg);
    uint8_t key[AEAD_MAX_KEY_LEN], nonce[16];
    aead_ctx_t ctx;
    uint32_t start;

    random_bytes(key, sizeof(key));
    random_bytes(nonce, sizeof(nonce));
    for (unsigned r = 0; r < RUNS; r++) {
        start = now();
        aead_init(&ctx, alg, key);
        cycles[r] = now() - start;
    }
    print_runs("init", info->name, 0, 0);

    for (unsigned c = 0; c < ARRAY_SIZE(classes); c++) {
        unsigned m = classes[c].msg, a = classes[c].ad;
        int ok = 1;

        for (unsigned r = 0; r < RUNS; r++) {
            start = now();
            aead_encrypt(&ctx, nonce, ad, a, msg, m, sealed);
            cycles[r] = now() - start;
        }
        print_runs("encrypt", info->name, m, a);
        for (unsigned r = 0; r < RUNS; r++) {
            start = now();
            ok &= aead_decrypt(&ctx, nonce, ad, a, sealed, m + AEAD_TAG_LEN, back) == AEAD_OK;
            cycles[r] = now() - start;
        }
        print_runs("decrypt", info->name, m, a);
        if (!ok || memcmp(back, msg, m) != 0) {
            printf("error;%s;%s;decryption failed\n", BENCH_BUILD, info->name);
        }
    }
    aead_wipe(&ctx);
}

static void bench_rotations(void)
{
    uint8_t key[RATCHET_MAX_KEY_LEN], seed[32], rs[32], rg[32];
    uint8_t s_sk[64], s_pk[32], g_sk[64], g_pk[32];
    uint8_t r1[FULL_ROTATION_R1_LEN], r2[FULL_ROTATION_R2_LEN], k_s[16], k_g[16];
    full_rotation_t s;
    uint32_t start, epoch;

    /* light rotation, for 16- and 32-byte keys */
    random_bytes(key, sizeof(key));
    for (unsigned len = 16; len <= 32; len += 16) {
        for (unsigned r = 0; r < RUNS; r++) {
            start = now();
            ratchet_next(key, len, r + 1);
            cycles[r] = now() - start;
        }
        print_runs("light rotation", "HKDF-SHA256", len, 0);
    }

    /* full rotation: long-term Ed25519 keys of the pair, then each step on its own */
    random_bytes(seed, sizeof(seed));
    crypto_ed25519_key_pair(s_sk, s_pk, seed);
    random_bytes(seed, sizeof(seed));
    crypto_ed25519_key_pair(g_sk, g_pk, seed);
    full_rotation_ids_t sensor = { s_sk, s_pk, g_pk }, gateway = { g_sk, s_pk, g_pk };

    for (unsigned r = 0; r < RUNS; r++) {
        random_bytes(rs, sizeof(rs));
        start = now();
        full_rotation_start(&s, &sensor, 2, rs, r1);
        cycles[r] = now() - start;
    }
    print_runs("full rotation, sensor start", "X25519+Ed25519+HKDF", 0, 0);
    for (unsigned r = 0; r < RUNS; r++) {
        random_bytes(rg, sizeof(rg));
        start = now();
        full_rotation_answer(&gateway, 1, r1, rg, r2, k_g, sizeof(k_g), &epoch);
        cycles[r] = now() - start;
    }
    print_runs("full rotation, gateway answer", "X25519+Ed25519+HKDF", 0, 0);
    for (unsigned r = 0; r < RUNS; r++) {
        /* a fresh exchange each time, only the sensor's last step is timed */
        random_bytes(rs, sizeof(rs));
        random_bytes(rg, sizeof(rg));
        full_rotation_start(&s, &sensor, 2, rs, r1);
        full_rotation_answer(&gateway, 1, r1, rg, r2, k_g, sizeof(k_g), &epoch);
        start = now();
        int res = full_rotation_finish(&s, &sensor, r2, k_s, sizeof(k_s));
        cycles[r] = now() - start;
        if (res != FULL_ROTATION_OK || memcmp(k_s, k_g, sizeof(k_s)) != 0) {
            printf("error;%s;full rotation;keys differ\n", BENCH_BUILD);
        }
    }
    print_runs("full rotation, sensor finish", "X25519+Ed25519+HKDF", 0, 0);
    crypto_wipe(s_sk, sizeof(s_sk));
    crypto_wipe(g_sk, sizeof(g_sk));
}

int main(void)
{
#if BENCH_PAD > 0
    pad();
#endif
    printf("crypto bench %s, %u runs per operation\n", BENCH_BUILD, RUNS);
    dwt_start();
    dwt_check();
    random_bytes(msg, sizeof(msg));
    random_bytes(ad, sizeof(ad));
    for (int alg = 0; alg < AEAD_COUNT; alg++) {
        if (aead_available((aead_alg_t)alg)) {
            bench_aead((aead_alg_t)alg);
        }
    }
    bench_rotations();
    puts("BENCH DONE");
    return 0;
}
