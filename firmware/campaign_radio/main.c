/*
 * Energy campaign, part A (the message campaign): the configurations (7 profiles x 3
 * payload classes x 4 radio settings) as they run, on a
 * sensor node, whose power is measured, and its gateway node, on one radio channel.
 *
 * Sensor. Each configuration loops, for each message: next nonce from the nonce module
 * (counter saved to the external flash before use when needed), sealed with the
 * profile's AEAD and the explicit nonce (anti-replay format), queued; when the queue
 * holds the setting's batch (1, 1, 4 or 8), the radio is woken once, sends the batch at
 * the setting's power, and goes back to SLEEP. After every N messages of a key (100 or
 * 1000, from the profile; never more than 1000), the light rotation: HKDF to the
 * next epoch, the AEAD set to the new key, a new key for the nonce counter. One more
 * configuration is the full rotation exchange: start, R1 sent, radio listening until R2
 * comes, finish. The calls are those of part B (firmware/campaign_crypto).
 * At boot: every profile is sealed and opened locally, across a light rotation, and the
 * full rotation is run locally; then the gateway is probed. A warm-up runs the first
 * configuration of the order for WARMUP_S seconds; then the configurations come in an
 * order drawn at random on this pair (RIOT's generator, seeded from the CPU id), each in
 * a loop of LOOP_S seconds between idle parts of IDLE_S seconds (RIOT idle, radio in
 * SLEEP), each idle part serving the loops before and after it. RUNS repeats every
 * configuration (more than one for the radio pilot).
 * Gateway. Listens on the channel with automatic ACKs, puts RFC 4944 fragments back
 * together, opens every message (unmasked Ascon for P6: the same algorithm), follows the
 * light rotations (the counter starts again from zero with each new key), answers each R1
 * with R2, and prints, for each configuration, what it received.
 *
 * Keys, data and long-term Ed25519 keys are fixed test values known to both nodes: only
 * the cost matters.
 *
 * Built with T3=1 (step T3 of the link tests): only P2 at the three payload
 * classes and the four radio settings, on links of every quality. A gateway that never
 * answers the probes at boot, or does not acknowledge the begin or end of a loop, no
 * longer stops the run: a "control" line says so and the loop is measured anyway (on a
 * poor link that is what happens); the gateway's counts of that loop may then be missing.
 *
 * Sensor output lines (when each part starts):
 *   "cr;<build>;order;<position>;<configuration>"
 *   "cr;<build>;warmup"
 *   "cr;<build>;idle;0"
 *   "cr;<build>;load;<k>;<configuration>;<message bytes>;<run>"
 *   "cr;<build>;idle;<k>;<configuration>;<messages>;<loop ms>;<frames>;<no ack>;<busy>;
 *    <lost messages>;<R2 timeouts>;<key>"   (one line)
 *   "cr;<build>;end"
 * then "RADIO CAMPAIGN DONE", or "error;..." lines and "RADIO CAMPAIGN FAIL".
 * With T3=1 also "cr;<build>;control;<b|e>;<configuration number>;<run>;not acknowledged".
 * Gateway output lines:
 *   "gw;ready;<channel>"
 *   "gw;<run>;<configuration>;<opened>;<tag wrong>;<replay>;<other>;<frames>;<mean RSSI>;
 *    <lowest LQI>;<rotations>;<exchanges>;<key>"   (one line, at the end of each loop)
 */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "at86rf2xx_registers.h"
#include "net/ieee802154.h"
#include "random.h"
#include "thread.h"
#include "thread_flags.h"
#include "ztimer.h"

#include "aead.h"
#include "msg_params.h"
#include "full_rotation.h"
#include "monocypher.h"
#include "monocypher-ed25519.h"
#include "radio_link.h"
#include "ratchet.h"
#include "replay.h"
#if ROLE_SENSOR
#include "nonce.h"
#endif

#define SENSOR          MSG_NONCE_SENDER_SENSOR
#define GATEWAY         MSG_NONCE_SENDER_GATEWAY
#define ADDR_LEN        8
#define SEAL_EXTRA      (REPLAY_EXPLICIT_LEN + AEAD_TAG_LEN)
#define MAX_SEALED      (MSG_LARGE_MSG_BYTES + SEAL_EXTRA)
#define CLASSES         3
#define SETTINGS        4
#define PROFILES        7
#define FULL_CONFIG     (PROFILES * CLASSES * SETTINGS)
#define MAX_BATCH       8

/* first byte on the air: a sealed message starts with the sender id (bits 00), an RFC
 * 4944 fragment with 11000 or 11100; these start with 01 */
#define T_CONTROL       'C'
#define T_R1            'R'
#define T_R2            'S'

static const struct {
    const char *name;
    aead_alg_t alg;
    uint16_t every;
} profiles[PROFILES] = {
    { "P1", AEAD_AES128_CCM, 1000 },
    { "P2", AEAD_ASCON128, 1000 },
    { "P3", AEAD_ASCON128, 100 },
    { "P4", AEAD_CHACHA20_POLY1305, 100 },
    { "P5", AEAD_AES256_CCM, 100 },
    { "P6", AEAD_ASCON128_MASKED, 100 },
    /* a light rotation at least every 1000 messages; P7's full rotation every 5 minutes
     * comes from the measured exchange */
    { "P7", AEAD_CHACHA20_POLY1305, 1000 },
};

static const struct {
    const char *name;
    unsigned msg;
    unsigned ad;
} classes[CLASSES] = {
    { "small", MSG_SMALL_MSG_BYTES, MSG_SMALL_AD_BYTES },
    { "medium", MSG_MEDIUM_MSG_BYTES, MSG_MEDIUM_AD_BYTES },
    { "large", MSG_LARGE_MSG_BYTES, MSG_LARGE_AD_BYTES },
};

static const struct {
    const char *name;
    int8_t dbm;
    uint8_t batch;
} settings[SETTINGS] = {
    { "R1", MSG_RADIO_R1_DBM, MSG_RADIO_R1_BATCH },
    { "R2", MSG_RADIO_R2_DBM, MSG_RADIO_R2_BATCH },
    { "R3", MSG_RADIO_R3_DBM, MSG_RADIO_R3_BATCH },
    { "R4", MSG_RADIO_R4_DBM, MSG_RADIO_R4_BATCH },
};

static const uint8_t test_key[AEAD_MAX_KEY_LEN] = {
    0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f,
    0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f
};
static uint8_t ad[MSG_LARGE_AD_BYTES], plain[MSG_LARGE_MSG_BYTES];
static uint8_t s_sk[64], s_pk[32], g_sk[64], g_pk[32];

static unsigned cfg_profile(unsigned c) { return c / (CLASSES * SETTINGS); }
static unsigned cfg_class(unsigned c) { return (c / SETTINGS) % CLASSES; }
static unsigned cfg_setting(unsigned c) { return c % SETTINGS; }

static void cfg_name(unsigned c, char *buf, size_t len)
{
    if (c == FULL_CONFIG) {
        snprintf(buf, len, "full rotation exchange");
    }
    else {
        snprintf(buf, len, "%s %s %s", profiles[cfg_profile(c)].name,
                 classes[cfg_class(c)].name, settings[cfg_setting(c)].name);
    }
}

/* the algorithm a node uses for a profile: the gateway opens P6's messages with the
 * unmasked Ascon, which gives the same output */
static aead_alg_t node_alg(unsigned p)
{
#if ROLE_SENSOR
    return profiles[p].alg;
#else
    return profiles[p].alg == AEAD_ASCON128_MASKED ? AEAD_ASCON128 : profiles[p].alg;
#endif
}

/* key of a profile: epoch 0 is the test key, then the HKDF ratchet, on both nodes */
typedef struct {
    uint8_t key[AEAD_MAX_KEY_LEN];
    uint32_t epoch;
    aead_ctx_t ctx;
} keyring_t;

static int start_key(keyring_t *k, unsigned p)
{
    memcpy(k->key, test_key, sizeof(k->key));
    k->epoch = 0;
    return aead_init(&k->ctx, node_alg(p), k->key);
}

static int next_epoch(keyring_t *k, unsigned p)
{
    if (ratchet_next(k->key, aead_info(profiles[p].alg)->key_len, ++k->epoch) != 0) {
        return -1;
    }
    return aead_init(&k->ctx, node_alg(p), k->key);
}

static void test_values(void)
{
    uint8_t seed[32];

    for (unsigned i = 0; i < sizeof(ad); i++) {
        ad[i] = (uint8_t)(0xa0 + i);
    }
    for (unsigned i = 0; i < sizeof(plain); i++) {
        plain[i] = (uint8_t)i;
    }
    memset(seed, 0x5a, sizeof(seed));
    crypto_ed25519_key_pair(s_sk, s_pk, seed);
    memset(seed, 0xa5, sizeof(seed));
    crypto_ed25519_key_pair(g_sk, g_pk, seed);
}

/* radio on the build's channel; prints the channel and power the chip really uses */
static int start_radio(uint8_t node_id)
{
    if (radio_link_init(node_id, ADDR_LEN) != 0) {
        return -1;
    }
    radio_link_set_state(RADIO_LINK_TRX_OFF);
    if (radio_link_set_channel(CR_CHANNEL) != 0) {
        return -1;
    }
    unsigned ch = radio_link_reg(AT86RF2XX_REG__PHY_CC_CCA) & AT86RF2XX_PHY_CC_CCA_MASK__CHANNEL;
    printf("cfg;%s;channel=%u;room=%u\n", BENCH_BUILD, ch, (unsigned)radio_link_room());
    return ch == CR_CHANNEL ? 0 : -1;
}

#if ROLE_SENSOR

#define BATCH_MS        10
#define FLAG_R2         (1u << 0)
#define R2_TIMEOUT_MS   1000
#define PROBES          120
#define CONTROL_TRIES   20
#define MAX_RUNS        8
#define MAX_LOOPS       ((FULL_CONFIG + 1) * MAX_RUNS)

static nonce_t nonce;
static uint32_t key_id, fr_epoch;
static keyring_t ring;
static uint8_t queue[MAX_BATCH][MAX_SEALED];
static uint8_t r2_buf[FULL_ROTATION_R2_LEN], last_key[4];
static volatile int r2_ready;
static thread_t *main_thread;
static unsigned failures;
static uint16_t loops[MAX_LOOPS][2];    /* configuration, run */
static unsigned n_loops;

static void fail(const char *what)
{
    printf("error;%s;%s\n", BENCH_BUILD, what);
    failures++;
}

static void set_power(int8_t dbm)
{
    radio_link_set_state(RADIO_LINK_TRX_OFF);
    if (radio_link_set_power(dbm) != 0) {
        fail("TX power refused");
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
}

/* configuration begin or end, sent until the gateway's radio acknowledges it */
static int control(char op, unsigned c, unsigned run)
{
    uint8_t m[4] = { T_CONTROL, (uint8_t)op, (uint8_t)c, (uint8_t)run };
    radio_link_stats_t st = { 0 };
    int res = -1;

    radio_link_set_state(RADIO_LINK_TRX_OFF);
    for (int i = 0; i < CONTROL_TRIES && res != 0; i++) {
        res = radio_link_send(GATEWAY, m, sizeof(m), &st);
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
    return res;
}

/* the next message of a profile: nonce (saved first when needed), sealed; then the light
 * rotation when the key has sealed its N messages */
static int seal(unsigned p, unsigned cl, uint8_t *out, uint32_t *sealed)
{
    uint8_t n[REPLAY_MAX_NONCE];
    int res = nonce_next(&nonce, n, aead_info(profiles[p].alg)->nonce_len);

    if (res == NONCE_OK) {
        res = replay_seal(&ring.ctx, n, ad, classes[cl].ad, plain, classes[cl].msg, out);
    }
    if (++*sealed % profiles[p].every == 0
        && (next_epoch(&ring, p) != AEAD_OK || nonce_new_key(&nonce, ++key_id) != NONCE_OK)) {
        res = -1;
    }
    return res;
}

static void on_r2(const uint8_t *p, size_t len, int16_t rssi, uint8_t lqi)
{
    (void)rssi;
    (void)lqi;
    if (len == 1 + FULL_ROTATION_R2_LEN && p[0] == T_R2 && !r2_ready) {
        memcpy(r2_buf, p + 1, FULL_ROTATION_R2_LEN);
        r2_ready = 1;
        thread_flags_set(main_thread, FLAG_R2);
    }
}

typedef struct {
    uint32_t done, ms;
    radio_link_stats_t st;
    unsigned lost, timeouts;
} loop_result_t;

static void message_loop(unsigned c, loop_result_t *r)
{
    unsigned p = cfg_profile(c), cl = cfg_class(c), s = cfg_setting(c);
    unsigned k = settings[s].batch, len = classes[cl].msg + SEAL_EXTRA;
    uint32_t batches = 1, start, t0, t1;
    int bad = (start_key(&ring, p) != AEAD_OK || nonce_new_key(&nonce, ++key_id) != NONCE_OK);

    ztimer_acquire(ZTIMER_MSEC);
    start = ztimer_now(ZTIMER_MSEC);
    do {
        t0 = ztimer_now(ZTIMER_MSEC);
        for (uint32_t b = 0; b < batches; b++) {
            /* each message is sealed when it comes, the radio queues it */
            for (unsigned i = 0; i < k; i++) {
                bad |= (seal(p, cl, queue[i], &r->done) != 0);
            }
            /* one wake-up for the whole batch, then back to SLEEP */
            radio_link_set_state(RADIO_LINK_TRX_OFF);
            for (unsigned i = 0; i < k; i++) {
                r->lost += (radio_link_send(GATEWAY, queue[i], len, &r->st) != 0);
            }
            radio_link_set_state(RADIO_LINK_SLEEP);
        }
        t1 = ztimer_now(ZTIMER_MSEC);
        r->ms = t1 - start;
        if (t1 - t0 < BATCH_MS && batches < 1024) {
            batches *= 2;
        }
    } while (r->ms < CR_LOOP_S * 1000UL);
    ztimer_release(ZTIMER_MSEC);
    if (bad) {
        fail("nonce, sealing or light rotation refused in the loop");
    }
}

static void exchange_loop(loop_result_t *r)
{
    full_rotation_ids_t ids = { s_sk, s_pk, g_pk };
    full_rotation_t fr;
    uint8_t r1[1 + FULL_ROTATION_R1_LEN], rs[32], newkey[16];
    ztimer_t timeout = { 0 };
    uint32_t start;

    ztimer_acquire(ZTIMER_MSEC);
    start = ztimer_now(ZTIMER_MSEC);
    do {
        random_bytes(rs, sizeof(rs));
        r1[0] = T_R1;
        int res = full_rotation_start(&fr, &ids, ++fr_epoch, rs, r1 + 1);
        crypto_wipe(rs, sizeof(rs));
        if (res != FULL_ROTATION_OK) {
            fail("full rotation start refused");
            break;
        }
        r2_ready = 0;
        thread_flags_clear(FLAG_R2 | THREAD_FLAG_TIMEOUT);
        radio_link_set_state(RADIO_LINK_TRX_OFF);
        if (radio_link_send(GATEWAY, r1, sizeof(r1), &r->st) != 0) {
            r->lost++;
            radio_link_set_state(RADIO_LINK_SLEEP);
            full_rotation_abort(&fr);
            continue;
        }
        /* listening until R2: the gateway computes its answer meanwhile */
        radio_link_listen(on_r2);
        ztimer_set_timeout_flag(ZTIMER_MSEC, &timeout, R2_TIMEOUT_MS);
        thread_flags_t f = thread_flags_wait_any(FLAG_R2 | THREAD_FLAG_TIMEOUT);
        ztimer_remove(ZTIMER_MSEC, &timeout);
        radio_link_set_state(RADIO_LINK_SLEEP);
        if (!(f & FLAG_R2)) {
            r->timeouts++;
            full_rotation_abort(&fr);
            continue;
        }
        if (full_rotation_finish(&fr, &ids, r2_buf, newkey, sizeof(newkey)) != FULL_ROTATION_OK) {
            fail("full rotation finish refused");
            break;
        }
        memcpy(last_key, newkey, sizeof(last_key));
        crypto_wipe(newkey, sizeof(newkey));
        r->done++;
    } while ((r->ms = ztimer_now(ZTIMER_MSEC) - start) < CR_LOOP_S * 1000UL);
    ztimer_release(ZTIMER_MSEC);
}

static void run_config(unsigned c, unsigned run, loop_result_t *r)
{
    memset(r, 0, sizeof(*r));
    set_power(c == FULL_CONFIG ? MSG_RADIO_R2_DBM : settings[cfg_setting(c)].dbm);
    if (control('b', c, run) != 0) {
#if defined(CR_T3) && CR_T3
        printf("cr;%s;control;b;%u;%u;not acknowledged\n", BENCH_BUILD, c, run);
#else
        fail("gateway did not acknowledge the configuration");
#endif
    }
    if (c == FULL_CONFIG) {
        exchange_loop(r);
    }
    else {
        message_loop(c, r);
    }
    if (control('e', c, run) != 0) {
#if defined(CR_T3) && CR_T3
        printf("cr;%s;control;e;%u;%u;not acknowledged\n", BENCH_BUILD, c, run);
#else
        fail("gateway did not acknowledge the end of the configuration");
#endif
    }
}

/* every profile sealed and opened locally across a light rotation, and the full
 * rotation run locally with both key pairs */
static void self_check(void)
{
    keyring_t sk, gk;
    replay_t w;
    uint8_t out[MAX_SEALED], back[MSG_LARGE_MSG_BYTES], n[REPLAY_MAX_NONCE];

    for (unsigned p = 0; p < PROFILES; p++) {
        aead_alg_t alg = profiles[p].alg;
        size_t nlen = aead_info(alg)->nonce_len;
        if (start_key(&sk, p) != AEAD_OK || start_key(&gk, p) != AEAD_OK) {
            fail("AEAD of a profile missing");
            continue;
        }
        for (unsigned e = 0; e < 2; e++) {
            replay_reset(&w);
            for (unsigned cl = 0; cl < CLASSES; cl++) {
                memset(n, 0, sizeof(n));
                n[nlen - 5] = SENSOR;
                n[nlen - 1] = (uint8_t)cl;
                unsigned len = classes[cl].msg + SEAL_EXTRA;
                if (replay_seal(&sk.ctx, n, ad, classes[cl].ad, plain, classes[cl].msg, out) != 0
                    || replay_open(&w, &gk.ctx, SENSOR, ad, classes[cl].ad, out, len, back) != REPLAY_OK
                    || memcmp(back, plain, classes[cl].msg) != 0) {
                    fail("seal then open gave another message");
                }
            }
            /* both nodes take the next epoch on their own */
            if (next_epoch(&sk, p) != AEAD_OK || next_epoch(&gk, p) != AEAD_OK) {
                fail("light rotation refused");
            }
        }
    }

    full_rotation_ids_t s_ids = { s_sk, s_pk, g_pk }, g_ids = { g_sk, s_pk, g_pk };
    full_rotation_t fr;
    uint8_t r1[FULL_ROTATION_R1_LEN], r2[FULL_ROTATION_R2_LEN], rs[32], rg[32], k_s[16], k_g[16];
    uint32_t e;
    random_bytes(rs, sizeof(rs));
    random_bytes(rg, sizeof(rg));
    if (full_rotation_start(&fr, &s_ids, 1, rs, r1) != FULL_ROTATION_OK
        || full_rotation_answer(&g_ids, 0, r1, rg, r2, k_g, sizeof(k_g), &e) != FULL_ROTATION_OK
        || full_rotation_finish(&fr, &s_ids, r2, k_s, sizeof(k_s)) != FULL_ROTATION_OK
        || memcmp(k_s, k_g, sizeof(k_s)) != 0) {
        fail("full rotation: the two sides do not find the same key");
    }
}

/* a short frame until the gateway's radio acknowledges it */
static int wait_gateway(void)
{
    static const uint8_t probe[] = { T_CONTROL, 'p', 0, 0 };
    radio_link_stats_t st = { 0 };

    for (int i = 1; i <= PROBES; i++) {
        radio_link_set_state(RADIO_LINK_TRX_OFF);
        int res = radio_link_send(GATEWAY, probe, sizeof(probe), &st);
        radio_link_set_state(RADIO_LINK_SLEEP);
        if (res == 0) {
            return i;
        }
        ztimer_sleep(ZTIMER_MSEC, 500);
    }
    return -1;
}

int main(void)
{
    char name[40];
    loop_result_t r;

    main_thread = thread_get_active();
    printf("campaign radio %s: sensor, channel %u, warm-up %u s, idle %u s, loop %u s, %u runs\n",
           BENCH_BUILD, CR_CHANNEL, CR_WARMUP_S, CR_IDLE_S, CR_LOOP_S, CR_RUNS);
    test_values();
    if (start_radio(SENSOR) != 0) {
        puts("error;radio or channel refused");
        puts("RADIO CAMPAIGN FAIL");
        return 1;
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
    int res = nonce_init(&nonce, SENSOR);
    if (res != NONCE_OK && res != NONCE_ERR_NO_KEY) {
        fail("nonce store");
    }
    key_id = nonce.key_id;
    self_check();
    int probes = wait_gateway();
    printf("cr;%s;link;%d\n", BENCH_BUILD, probes);
#if !(defined(CR_T3) && CR_T3)
    if (probes < 0) {
        fail("gateway never acknowledged");
    }
#endif
    if (failures) {
        puts("RADIO CAMPAIGN FAIL");
        return 1;
    }

    /* every configuration of the build, RUNS times, in an order drawn at random */
#if defined(CR_T3) && CR_T3
    /* step T3: P2 (profile 1) at the three classes and the four settings */
    static unsigned list[CLASSES * SETTINGS];
    for (unsigned c = 0; c < CLASSES * SETTINGS; c++) {
        list[c] = 1 * CLASSES * SETTINGS + c;
    }
#elif CR_PILOT
    static const unsigned list[] = { 1 * 12 + 0 * 4 + 0, 1 * 12 + 0 * 4 + 3, 1 * 12 + 2 * 4 + 0,
                                     1 * 12 + 2 * 4 + 3, 4 * 12 + 2 * 4 + 1, FULL_CONFIG };
#else
    static unsigned list[FULL_CONFIG + 1];
    for (unsigned c = 0; c <= FULL_CONFIG; c++) {
        list[c] = c;
    }
#endif
    for (unsigned run = 1; run <= CR_RUNS && run <= MAX_RUNS; run++) {
        for (unsigned i = 0; i < ARRAY_SIZE(list); i++) {
            loops[n_loops][0] = (uint16_t)list[i];
            loops[n_loops++][1] = (uint16_t)run;
        }
    }
    for (unsigned i = n_loops - 1; i > 0; i--) {
        unsigned j = random_uint32_range(0, i + 1);
        uint16_t t0 = loops[i][0], t1 = loops[i][1];
        loops[i][0] = loops[j][0];
        loops[i][1] = loops[j][1];
        loops[j][0] = t0;
        loops[j][1] = t1;
    }
    for (unsigned i = 0; i < n_loops; i++) {
        cfg_name(loops[i][0], name, sizeof(name));
        printf("cr;%s;order;%u;%s;%u\n", BENCH_BUILD, i + 1, name, loops[i][1]);
    }

    printf("cr;%s;warmup\n", BENCH_BUILD);
    {
        /* the first configuration of the order, run 0, not measured, until WARMUP_S
         * seconds have passed (whole loops, each begun and ended with the gateway) */
        ztimer_acquire(ZTIMER_MSEC);
        uint32_t start = ztimer_now(ZTIMER_MSEC);
        ztimer_release(ZTIMER_MSEC);
        uint32_t now;
        do {
            run_config(loops[0][0], 0, &r);
            ztimer_acquire(ZTIMER_MSEC);
            now = ztimer_now(ZTIMER_MSEC);
            ztimer_release(ZTIMER_MSEC);
        } while (now - start < CR_WARMUP_S * 1000UL);
    }

    printf("cr;%s;idle;0\n", BENCH_BUILD);
    ztimer_sleep(ZTIMER_MSEC, CR_IDLE_S * 1000UL);
    for (unsigned i = 0; i < n_loops; i++) {
        unsigned c = loops[i][0], run = loops[i][1];
        cfg_name(c, name, sizeof(name));
        printf("cr;%s;load;%u;%s;%u;%u\n", BENCH_BUILD, i + 1, name,
               c == FULL_CONFIG ? 0 : classes[cfg_class(c)].msg, run);
        run_config(c, run, &r);
        printf("cr;%s;idle;%u;%s;%" PRIu32 ";%" PRIu32 ";%u;%u;%u;%u;%u;%02x%02x%02x%02x\n",
               BENCH_BUILD, i + 1, name, r.done, r.ms, r.st.frames, r.st.no_ack, r.st.busy,
               r.lost, r.timeouts, last_key[0], last_key[1], last_key[2], last_key[3]);
        ztimer_sleep(ZTIMER_MSEC, CR_IDLE_S * 1000UL);
    }
    printf("cr;%s;end\n", BENCH_BUILD);
    puts(failures ? "RADIO CAMPAIGN FAIL" : "RADIO CAMPAIGN DONE");
    return 0;
}

#else /* gateway */

#define FLAG_FRAME      (1u << 0)
#define SLOTS           32

/* frames go from the radio's event thread to main through this ring */
static struct {
    uint8_t data[IEEE802154_FRAME_LEN_MAX];
    uint8_t len;
    uint8_t lqi;
    int16_t rssi;
} slots[SLOTS];
static volatile unsigned head, tail, dropped;
static thread_t *main_thread;

static uint8_t buf[MAX_SEALED], out[MSG_LARGE_MSG_BYTES];
static keyring_t ring;
static replay_t window;
static uint32_t fr_epoch;

/* the configuration being received */
static struct {
    int active;
    unsigned c, run, p, cl;
    uint32_t opened, tag, replay, other, frames, rotations, exchanges, last_ctr;
    int has_ctr;
    int32_t rssi_sum;
    uint8_t lqi_min;
    uint8_t key[4];
} cur;

/* message being put back together; one bit per 8-byte unit received (RFC 4944 offsets) */
static struct {
    unsigned size, tag, units;
    int active;
    uint8_t seen[(RADIO_LINK_MAX_MSG + 1) / 64 + 1];
} rx;

static void on_frame(const uint8_t *payload, size_t len, int16_t rssi, uint8_t lqi)
{
    unsigned h = head;

    if (h - tail >= SLOTS || len > sizeof(slots[0].data)) {
        dropped++;
        return;
    }
    memcpy(slots[h % SLOTS].data, payload, len);
    slots[h % SLOTS].len = len;
    slots[h % SLOTS].rssi = rssi;
    slots[h % SLOTS].lqi = lqi;
    head = h + 1;
    thread_flags_set(main_thread, FLAG_FRAME);
}

static void begin(unsigned c, unsigned run)
{
    memset(&cur, 0, sizeof(cur));
    cur.active = 1;
    cur.c = c;
    cur.run = run;
    cur.lqi_min = 255;
    if (c < FULL_CONFIG) {
        cur.p = cfg_profile(c);
        cur.cl = cfg_class(c);
        start_key(&ring, cur.p);
        replay_reset(&window);
    }
    rx.active = 0;
}

static void end(void)
{
    char name[40];

    if (!cur.active) {
        return;
    }
    cfg_name(cur.c, name, sizeof(name));
    printf("gw;%u;%s;%" PRIu32 ";%" PRIu32 ";%" PRIu32 ";%" PRIu32 ";%" PRIu32 ";%ld;%u;%" PRIu32
           ";%" PRIu32 ";%02x%02x%02x%02x\n", cur.run, name, cur.opened, cur.tag, cur.replay,
           cur.other, cur.frames, cur.frames ? (long)(cur.rssi_sum / (int32_t)cur.frames) : 0L,
           cur.lqi_min, cur.rotations, cur.exchanges, cur.key[0], cur.key[1], cur.key[2],
           cur.key[3]);
    cur.active = 0;
}

/* a whole sealed message of the current configuration */
static void deliver(unsigned len)
{
    if (!cur.active || cur.c >= FULL_CONFIG) {
        cur.other++;
        return;
    }
    uint32_t ctr = ((uint32_t)buf[4] << 24) | ((uint32_t)buf[5] << 16)
                   | ((uint32_t)buf[6] << 8) | buf[7];
    /* the counter starts again from zero with each new key: the next epoch */
    if (cur.has_ctr && ctr < cur.last_ctr) {
        next_epoch(&ring, cur.p);
        replay_reset(&window);
        cur.rotations++;
    }
    cur.last_ctr = ctr;
    cur.has_ctr = 1;
    if (len != classes[cur.cl].msg + SEAL_EXTRA) {
        cur.other++;
        return;
    }
    int r = replay_open(&window, &ring.ctx, SENSOR, ad, classes[cur.cl].ad, buf, len, out);
    if (r == REPLAY_OK && memcmp(out, plain, classes[cur.cl].msg) == 0) {
        cur.opened++;
    }
    else if (r == REPLAY_ERR_TAG) {
        cur.tag++;
    }
    else if (r == REPLAY_ERR_OLD || r == REPLAY_ERR_SEEN) {
        cur.replay++;
    }
    else {
        cur.other++;
    }
}

static void answer(const uint8_t *r1)
{
    full_rotation_ids_t ids = { g_sk, s_pk, g_pk };
    uint8_t r2[1 + FULL_ROTATION_R2_LEN], rg[32], k[16];
    radio_link_stats_t st = { 0 };
    uint32_t e;

    random_bytes(rg, sizeof(rg));
    r2[0] = T_R2;
    if (full_rotation_answer(&ids, fr_epoch, r1, rg, r2 + 1, k, sizeof(k), &e)
        != FULL_ROTATION_OK) {
        cur.other++;
        return;
    }
    fr_epoch = e;
    radio_link_send(SENSOR, r2, sizeof(r2), &st);
    radio_link_listen(on_frame);
    cur.exchanges++;
    memcpy(cur.key, k, sizeof(cur.key));
    crypto_wipe(k, sizeof(k));
}

static void handle(const uint8_t *p, unsigned len, int16_t rssi, uint8_t lqi)
{
    if (len == 0) {
        return;
    }
    cur.frames++;
    cur.rssi_sum += rssi;
    cur.lqi_min = (lqi < cur.lqi_min) ? lqi : cur.lqi_min;
    if (p[0] == T_CONTROL && len == 4) {
        if (p[1] == 'b') {
            end();
            begin(p[2], p[3]);
        }
        else if (p[1] == 'e' && cur.active && cur.c == p[2] && cur.run == p[3]) {
            end();
        }
        return;
    }
    if (p[0] == T_R1 && len == 1 + FULL_ROTATION_R1_LEN) {
        answer(p + 1);
        return;
    }
    if ((p[0] & 0xc0) == 0x00) {
        if (len <= sizeof(buf)) {
            memcpy(buf, p, len);
            deliver(len);
        }
        return;
    }
    unsigned type = p[0] & 0xf8, hdr = (type == RADIO_LINK_FRAG1) ? RADIO_LINK_FRAG1_LEN
                                     : RADIO_LINK_FRAGN_LEN;
    if ((type != RADIO_LINK_FRAG1 && type != RADIO_LINK_FRAGN) || len <= hdr) {
        cur.other++;
        return;
    }
    unsigned size = ((p[0] & 0x07u) << 8) | p[1], tag = ((unsigned)p[2] << 8) | p[3];
    unsigned off = (type == RADIO_LINK_FRAG1) ? 0 : p[4] * 8u, n = len - hdr;
    if (size > sizeof(buf) || off + n > size) {
        cur.other++;
        return;
    }
    if (!rx.active || rx.tag != tag || rx.size != size) {
        rx.active = 1;
        rx.size = size;
        rx.tag = tag;
        rx.units = 0;
        memset(rx.seen, 0, sizeof(rx.seen));
    }
    /* a fragment sent again because its ACK was lost lands on the same bytes and units */
    memcpy(buf + off, p + hdr, n);
    for (unsigned u = off / 8; u <= (off + n - 1) / 8; u++) {
        if (!(rx.seen[u / 8] & (1u << (u % 8)))) {
            rx.seen[u / 8] |= (uint8_t)(1u << (u % 8));
            rx.units++;
        }
    }
    if (rx.units == (rx.size + 7) / 8) {
        deliver(rx.size);
        rx.active = 0;
    }
}

int main(void)
{
    main_thread = thread_get_active();
    test_values();
    if (start_radio(GATEWAY) != 0) {
        puts("error;radio or channel refused");
        return 1;
    }
    radio_link_listen(on_frame);
    printf("gw;ready;%u\n", CR_CHANNEL);
    for (;;) {
        thread_flags_wait_any(FLAG_FRAME);
        while (tail != head) {
            unsigned t = tail % SLOTS;
            handle(slots[t].data, slots[t].len, slots[t].rssi, slots[t].lqi);
            tail = tail + 1;
        }
        if (dropped) {
            printf("gw;dropped;%u\n", dropped);
            dropped = 0;
        }
    }
    return 0;
}

#endif
