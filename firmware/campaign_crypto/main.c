/*
 * Energy campaign, part B (the crypto campaign): the energy of
 * each crypto action of the sensor, the radio asleep.
 *
 * Actions (22): encryption with each of the five AEADs on each payload class (15); the
 * light rotation of each AEAD: HKDF ratchet to the next epoch, then the AEAD set to the
 * new key, as the sensor does at a rotation (5); the two steps of the full rotation done
 * by the sensor (2): start (32 random bytes, then R1) and finish (R2 checked, new key).
 * The calls are those of the cycle bench (firmware/crypto_bench).
 *
 * Every action is checked once at boot (AEAD: encrypt then decrypt; light rotation: the
 * AEAD works with the new key; full rotation: both sides find the same key). A warm-up
 * then runs the actions in turn for WARMUP_S seconds, not measured: in the energy pilot
 * the first run after boot drifted most. Then the actions come in an order drawn at
 * random on this node, each in a loop of LOOP_S seconds between idle parts of IDLE_S
 * seconds; each idle part serves the loop before it and the loop after it. Idle means
 * RIOT's idle with the radio in SLEEP, as on the sensor between two messages. A loop
 * reads the clock after batches of calls that last at least 10 ms (one call for the slow
 * actions), so the mean time of one action is the loop time over the number of calls.
 * The last result of each loop is checked.
 *
 * The same key, nonce and data are used again on purpose: only the cost matters, and the
 * computation is the same. The full rotation's finish starts each time from the same
 * saved state and R2, so it does the work of a real finish and must give the same key.
 * RIOT seeds the random generator from the CPU id (luid): enough for an order that
 * differs from node to node and for measuring costs, not for a sensor in use, whose
 * generator must be seeded from a real entropy source.
 *
 * Output lines, printed when each part starts:
 *   "cb;<build>;order;<position>;<action>"   for each action, at boot
 *   "cb;<build>;warmup"
 *   "cb;<build>;idle;0"
 *   "cb;<build>;load;<k>;<action>;<message bytes>"
 *   "cb;<build>;idle;<k>;<action>;<calls>;<loop ms>"
 *   "cb;<build>;end"
 * then "CRYPTO DONE", or "error;..." lines and "CRYPTO FAIL".
 */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "random.h"
#include "ztimer.h"

#include "aead.h"
#include "msg_params.h"
#include "full_rotation.h"
#include "monocypher.h"
#include "monocypher-ed25519.h"
#include "radio_link.h"
#include "ratchet.h"

#define CLASSES         3
#define MAX_ACTIONS     (AEAD_COUNT * CLASSES + AEAD_COUNT + 2)
/* a batch of calls between two clock readings lasts at least this long */
#define BATCH_MS        10

enum { ENCRYPT, LIGHT_ROTATION, FULL_START, FULL_FINISH };

typedef struct {
    char name[48];
    int kind;
    aead_alg_t alg;
    unsigned cls;
} action_t;

static const struct {
    unsigned msg;
    unsigned ad;
} classes[CLASSES] = {
    { MSG_SMALL_MSG_BYTES, MSG_SMALL_AD_BYTES },
    { MSG_MEDIUM_MSG_BYTES, MSG_MEDIUM_AD_BYTES },
    { MSG_LARGE_MSG_BYTES, MSG_LARGE_AD_BYTES },
};

static action_t actions[MAX_ACTIONS];
static unsigned n_actions, order[MAX_ACTIONS], failures;

static uint8_t msg[MSG_LARGE_MSG_BYTES], ad[MSG_LARGE_AD_BYTES], nonce[16];
static uint8_t sealed[MSG_LARGE_MSG_BYTES + AEAD_TAG_LEN], back[MSG_LARGE_MSG_BYTES];
static uint8_t keys[AEAD_COUNT][AEAD_MAX_KEY_LEN];
static uint32_t epochs[AEAD_COUNT];
static aead_ctx_t ctx[AEAD_COUNT];

/* full rotation: long-term keys of the pair, a saved sensor state and the R2 that goes
 * with it, and the key both sides found at boot */
static uint8_t s_sk[64], s_pk[32], g_sk[64], g_pk[32];
static full_rotation_ids_t sensor, gateway;
static full_rotation_t fr_state, fr_saved;
static uint8_t r1[FULL_ROTATION_R1_LEN], r2[FULL_ROTATION_R2_LEN];
static uint8_t fr_key[16], fr_expected[16];
static uint32_t fr_epoch = 1;

static void add(int kind, aead_alg_t alg, unsigned cls)
{
    action_t *a = &actions[n_actions++];

    a->kind = kind;
    a->alg = alg;
    a->cls = cls;
    switch (kind) {
    case ENCRYPT:
        snprintf(a->name, sizeof(a->name), "%s encrypt %u+%u", aead_info(alg)->name,
                 classes[cls].msg, classes[cls].ad);
        break;
    case LIGHT_ROTATION:
        snprintf(a->name, sizeof(a->name), "light rotation %s", aead_info(alg)->name);
        break;
    case FULL_START:
        snprintf(a->name, sizeof(a->name), "full rotation sensor start");
        break;
    default:
        snprintf(a->name, sizeof(a->name), "full rotation sensor finish");
        break;
    }
}

/* one call of the action; 0 when the library says it went well */
static int run(const action_t *a)
{
    switch (a->kind) {
    case ENCRYPT:
        return aead_encrypt(&ctx[a->alg], nonce, ad, classes[a->cls].ad, msg,
                            classes[a->cls].msg, sealed);
    case LIGHT_ROTATION:
        if (ratchet_next(keys[a->alg], aead_info(a->alg)->key_len, ++epochs[a->alg]) != 0) {
            return -1;
        }
        return aead_init(&ctx[a->alg], a->alg, keys[a->alg]);
    case FULL_START: {
        uint8_t rs[32];

        random_bytes(rs, sizeof(rs));
        int res = full_rotation_start(&fr_state, &sensor, ++fr_epoch, rs, r1);
        crypto_wipe(rs, sizeof(rs));
        return res;
    }
    default:
        fr_state = fr_saved;
        return full_rotation_finish(&fr_state, &sensor, r2, fr_key, sizeof(fr_key));
    }
}

/* encrypts then decrypts one payload class with an AEAD; 1 if the message comes back */
static int round_trip(aead_alg_t alg, unsigned cls)
{
    unsigned m = classes[cls].msg, a = classes[cls].ad;

    return aead_encrypt(&ctx[alg], nonce, ad, a, msg, m, sealed) == AEAD_OK
           && aead_decrypt(&ctx[alg], nonce, ad, a, sealed, m + AEAD_TAG_LEN, back) == AEAD_OK
           && memcmp(back, msg, m) == 0;
}

/* is the last result of the action right? */
static int result_ok(const action_t *a)
{
    unsigned m = classes[a->cls].msg, ad_len = classes[a->cls].ad;

    switch (a->kind) {
    case ENCRYPT:
        return aead_decrypt(&ctx[a->alg], nonce, ad, ad_len, sealed, m + AEAD_TAG_LEN, back)
               == AEAD_OK && memcmp(back, msg, m) == 0;
    case LIGHT_ROTATION:
        return round_trip(a->alg, 0);
    case FULL_START:
        return 1;   /* every call's return code is checked in the loop */
    default:
        return memcmp(fr_key, fr_expected, sizeof(fr_key)) == 0;
    }
}

static void fail(const char *what)
{
    printf("error;%s;%s\n", BENCH_BUILD, what);
    failures++;
}

/* keys, data and the full rotation's saved state, and one check of every action */
static void set_up(void)
{
    uint8_t seed[32], rs[32], rg[32], k_g[16];
    uint32_t epoch;

    random_bytes(msg, sizeof(msg));
    random_bytes(ad, sizeof(ad));
    random_bytes(nonce, sizeof(nonce));
    for (int alg = 0; alg < AEAD_COUNT; alg++) {
        random_bytes(keys[alg], sizeof(keys[alg]));
        if (!aead_available((aead_alg_t)alg)
            || aead_init(&ctx[alg], (aead_alg_t)alg, keys[alg]) != AEAD_OK) {
            fail("AEAD missing or key refused");
            continue;
        }
        for (unsigned c = 0; c < CLASSES; c++) {
            if (!round_trip((aead_alg_t)alg, c)) {
                fail("encrypt then decrypt gave another message");
            }
            add(ENCRYPT, (aead_alg_t)alg, c);
        }
    }
    for (int alg = 0; alg < AEAD_COUNT; alg++) {
        add(LIGHT_ROTATION, (aead_alg_t)alg, 0);
        if (run(&actions[n_actions - 1]) != 0 || !round_trip((aead_alg_t)alg, 0)) {
            fail("AEAD does not work after a light rotation");
        }
    }

    random_bytes(seed, sizeof(seed));
    crypto_ed25519_key_pair(s_sk, s_pk, seed);
    random_bytes(seed, sizeof(seed));
    crypto_ed25519_key_pair(g_sk, g_pk, seed);
    sensor = (full_rotation_ids_t){ s_sk, s_pk, g_pk };
    gateway = (full_rotation_ids_t){ g_sk, s_pk, g_pk };
    random_bytes(rs, sizeof(rs));
    random_bytes(rg, sizeof(rg));
    if (full_rotation_start(&fr_saved, &sensor, fr_epoch, rs, r1) != FULL_ROTATION_OK
        || full_rotation_answer(&gateway, 0, r1, rg, r2, k_g, sizeof(k_g), &epoch)
           != FULL_ROTATION_OK) {
        fail("full rotation start or answer refused");
    }
    add(FULL_START, 0, 0);
    add(FULL_FINISH, 0, 0);
    fr_state = fr_saved;
    if (full_rotation_finish(&fr_state, &sensor, r2, fr_expected, sizeof(fr_expected))
        != FULL_ROTATION_OK || memcmp(fr_expected, k_g, sizeof(k_g)) != 0) {
        fail("full rotation: the two sides do not find the same key");
    }
    if (run(&actions[n_actions - 2]) != FULL_ROTATION_OK
        || run(&actions[n_actions - 1]) != FULL_ROTATION_OK || !result_ok(&actions[n_actions - 1])) {
        fail("full rotation steps of the loop refused or key changed");
    }
    crypto_wipe(seed, sizeof(seed));
    crypto_wipe(rs, sizeof(rs));
    crypto_wipe(rg, sizeof(rg));
}

static void loop(unsigned k, const action_t *a)
{
    uint32_t calls = 0, batch = 1, start, t0, t1, elapsed;
    int bad = 0;

    printf("cb;%s;load;%u;%s;%u\n", BENCH_BUILD, k, a->name,
           a->kind == ENCRYPT ? classes[a->cls].msg : 0);
    /* keeps the clock running between the readings, as ztimer.h asks */
    ztimer_acquire(ZTIMER_MSEC);
    start = ztimer_now(ZTIMER_MSEC);
    do {
        t0 = ztimer_now(ZTIMER_MSEC);
        for (uint32_t i = 0; i < batch; i++) {
            bad |= (run(a) != 0);
        }
        calls += batch;
        t1 = ztimer_now(ZTIMER_MSEC);
        elapsed = t1 - start;
        if (t1 - t0 < BATCH_MS && batch < (1UL << 16)) {
            batch *= 2;
        }
    } while (elapsed < CB_LOOP_S * 1000UL);
    ztimer_release(ZTIMER_MSEC);
    printf("cb;%s;idle;%u;%s;%" PRIu32 ";%" PRIu32 "\n", BENCH_BUILD, k, a->name, calls, elapsed);
    if (bad || !result_ok(a)) {
        printf("error;%s;%s;wrong result in the loop\n", BENCH_BUILD, a->name);
        failures++;
    }
    ztimer_sleep(ZTIMER_MSEC, CB_IDLE_S * 1000UL);
}

int main(void)
{
    if (radio_link_init(MSG_NONCE_SENDER_SENSOR, 8) != 0) {
        puts("error;radio init failed");
        puts("CRYPTO FAIL");
        return 1;
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
    printf("campaign crypto %s: warm-up %u s, idle %u s, loop %u s\n", BENCH_BUILD,
           CB_WARMUP_S, CB_IDLE_S, CB_LOOP_S);
    set_up();
    if (failures || n_actions != MAX_ACTIONS) {
        printf("error;%s;%u actions set up, %u expected\n", BENCH_BUILD, n_actions, MAX_ACTIONS);
        puts("CRYPTO FAIL");
        return 1;
    }

    /* Fisher-Yates shuffle with RIOT's generator */
    for (unsigned i = 0; i < n_actions; i++) {
        order[i] = i;
    }
    for (unsigned i = n_actions - 1; i > 0; i--) {
        unsigned j = random_uint32_range(0, i + 1), t = order[i];
        order[i] = order[j];
        order[j] = t;
    }
    for (unsigned i = 0; i < n_actions; i++) {
        printf("cb;%s;order;%u;%s\n", BENCH_BUILD, i + 1, actions[order[i]].name);
    }

    printf("cb;%s;warmup\n", BENCH_BUILD);
    ztimer_acquire(ZTIMER_MSEC);
    uint32_t start = ztimer_now(ZTIMER_MSEC);
    for (unsigned i = 0; ztimer_now(ZTIMER_MSEC) - start < CB_WARMUP_S * 1000UL; i++) {
        run(&actions[i % n_actions]);
    }
    ztimer_release(ZTIMER_MSEC);

    printf("cb;%s;idle;0\n", BENCH_BUILD);
    ztimer_sleep(ZTIMER_MSEC, CB_IDLE_S * 1000UL);
    for (unsigned k = 0; k < n_actions; k++) {
        loop(k + 1, &actions[order[k]]);
    }
    printf("cb;%s;end\n", BENCH_BUILD);
    puts(failures ? "CRYPTO FAIL" : "CRYPTO DONE");
    return 0;
}
