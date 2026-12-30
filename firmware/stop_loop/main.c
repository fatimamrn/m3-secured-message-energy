/*
 * A message sent from STOP mode, measured as a whole.
 *
 * The sensor sleeps in STOP, the RTC alarm wakes it on a fixed grid, it seals the messages of
 * one radio batch, wakes the radio, sends them, puts the radio back to SLEEP and returns to
 * STOP. The extra power over plain STOP, divided by the rate, is the cost of a message above
 * STOP. The same node also runs the loop of the same messages, to compare with the sum of the
 * terms measured apart (scripts/stop_loop.py).
 *
 * The gateway is firmware/campaign_radio built with ROLE=gateway.
 */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "cpu.h"
#include "irq.h"
#include "periph/pm.h"
#include "periph/rtt.h"
#include "periph_cpu.h"
#include "ztimer.h"

#include "aead.h"
#include "msg_params.h"
#include "nonce.h"
#include "radio_link.h"
#include "ratchet.h"
#include "replay.h"

#define SENSOR          MSG_NONCE_SENDER_SENSOR
#define GATEWAY         MSG_NONCE_SENDER_GATEWAY
#define SEAL_EXTRA      (REPLAY_EXPLICIT_LEN + AEAD_TAG_LEN)
#define MAX_SEALED      (MSG_LARGE_MSG_BYTES + SEAL_EXTRA)
#define MAX_BATCH       8
#define T_CONTROL       'C'

/* numbers of firmware/campaign_radio: profile x 12 + class x 4 + setting */
enum { P2 = 1, P6 = 5 };
enum { SMALL, MEDIUM, LARGE };
enum { R1, R2, R3, R4 };

static const struct {
    unsigned msg;
    unsigned ad;
    const char *name;
} classes[] = {
    { MSG_SMALL_MSG_BYTES, MSG_SMALL_AD_BYTES, "small" },
    { MSG_MEDIUM_MSG_BYTES, MSG_MEDIUM_AD_BYTES, "medium" },
    { MSG_LARGE_MSG_BYTES, MSG_LARGE_AD_BYTES, "large" },
};
static const struct {
    int8_t dbm;
    uint8_t batch;
} settings[] = {
    { MSG_RADIO_R1_DBM, MSG_RADIO_R1_BATCH }, { MSG_RADIO_R2_DBM, MSG_RADIO_R2_BATCH },
    { MSG_RADIO_R3_DBM, MSG_RADIO_R3_BATCH }, { MSG_RADIO_R4_DBM, MSG_RADIO_R4_BATCH },
};

typedef struct {
    char kind;                  /* S, L or W */
    uint8_t p, cl, s, hz;
} part_t;

/* each woken part comes after the loop of the same messages; plain STOP opens and closes a run */
static const part_t parts[] = {
    { 'S', 0, 0, 0, 0 },
    { 'L', P2, MEDIUM, R2, 0 }, { 'W', P2, MEDIUM, R2, 40 }, { 'W', P2, MEDIUM, R2, 10 },
    { 'L', P2, SMALL, R2, 0 },  { 'W', P2, SMALL, R2, 40 },
    { 'L', P2, LARGE, R2, 0 },  { 'W', P2, LARGE, R2, 8 },
    { 'L', P2, MEDIUM, R1, 0 }, { 'W', P2, MEDIUM, R1, 40 },
    { 'L', P2, MEDIUM, R4, 0 }, { 'W', P2, MEDIUM, R4, 5 },
    { 'L', P6, MEDIUM, R2, 0 }, { 'W', P6, MEDIUM, R2, 40 },
    { 'S', 0, 0, 0, 0 },
};

static const uint8_t test_key[AEAD_MAX_KEY_LEN] = {
    0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f,
    0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f
};
static uint8_t ad[MSG_LARGE_AD_BYTES], plain[MSG_LARGE_MSG_BYTES];
static uint8_t queue[MAX_BATCH][MAX_SEALED];
static uint8_t key[AEAD_MAX_KEY_LEN];
static uint32_t epoch, key_id;
static aead_ctx_t ctx;
static nonce_t nonce;
static unsigned failures;
static volatile bool woken;

typedef struct {
    uint32_t done, time;
    radio_link_stats_t st;
    unsigned lost, late;
} result_t;

static void fail(const char *what)
{
    printf("error;%s;%s\n", BENCH_BUILD, what);
    failures++;
}

static aead_alg_t alg_of(unsigned p)
{
    return p == P6 ? AEAD_ASCON128_MASKED : AEAD_ASCON128;
}

static unsigned every_of(unsigned p)
{
    return p == P6 ? 100 : 1000;
}

static int start_key(unsigned p)
{
    memcpy(key, test_key, sizeof(key));
    epoch = 0;
    return aead_init(&ctx, alg_of(p), key);
}

/* the next message: nonce (saved first when needed), sealed, then the light rotation when the
 * key has sealed its N messages, as in firmware/campaign_radio */
static int seal(unsigned p, unsigned cl, uint8_t *out, uint32_t *sealed)
{
    uint8_t n[REPLAY_MAX_NONCE];
    int res = nonce_next(&nonce, n, aead_info(alg_of(p))->nonce_len);

    if (res == NONCE_OK) {
        res = replay_seal(&ctx, n, ad, classes[cl].ad, plain, classes[cl].msg, out);
    }
    if (++*sealed % every_of(p) == 0) {
        if (ratchet_next(key, aead_info(alg_of(p))->key_len, ++epoch) != 0
            || aead_init(&ctx, alg_of(p), key) != AEAD_OK
            || nonce_new_key(&nonce, ++key_id) != NONCE_OK) {
            res = -1;
        }
    }
    return res;
}

static int send_batch(const part_t *x, result_t *r)
{
    unsigned k = settings[x->s].batch, len = classes[x->cl].msg + SEAL_EXTRA;
    int bad = 0;

    for (unsigned i = 0; i < k; i++) {
        bad |= (seal(x->p, x->cl, queue[i], &r->done) != 0);
    }
    radio_link_set_state(RADIO_LINK_TRX_OFF);
    for (unsigned i = 0; i < k; i++) {
        r->lost += (radio_link_send(GATEWAY, queue[i], len, &r->st) != 0);
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
    return bad;
}

static int control(char op, const part_t *x, unsigned run)
{
    uint8_t m[4] = { T_CONTROL, (uint8_t)op, (uint8_t)(x->p * 12 + x->cl * 4 + x->s), (uint8_t)run };
    radio_link_stats_t st = { 0 };
    int res = -1;

    radio_link_set_state(RADIO_LINK_TRX_OFF);
    for (int i = 0; i < 20 && res != 0; i++) {
        res = radio_link_send(GATEWAY, m, sizeof(m), &st);
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
    return res;
}

/* STOP mode until the RTC alarm: the code of firmware/wake_bench */
static void on_alarm(void *arg)
{
    (void)arg;
    woken = true;
}

void isr_rtc_alarm(void)
{
    EXTI->PR = EXTI_PR_PR17;
    cortexm_isr_end();
}

static void exti17_on(void)
{
    EXTI->FTSR &= ~EXTI_FTSR_TR17;
    EXTI->RTSR |= EXTI_RTSR_TR17;
    EXTI->IMR |= EXTI_IMR_MR17;
    EXTI->PR = EXTI_PR_PR17;
    NVIC_EnableIRQ(RTC_Alarm_IRQn);
}

static uint32_t counter_now(void)
{
    RTC->CRL &= ~RTC_CRL_RSF;
    return rtt_get_counter();
}

static void stop_until(uint32_t alarm)
{
    woken = false;
    rtt_set_alarm(alarm, on_alarm, NULL);
    while (!woken) {
        unsigned state = irq_disable();
        if (!woken) {
            pm_set(STM32_PM_STOP);
        }
        irq_restore(state);
    }
}

static void loop_part(const part_t *x, result_t *r, unsigned seconds)
{
    ztimer_acquire(ZTIMER_MSEC);
    uint32_t start = ztimer_now(ZTIMER_MSEC);
    int bad = 0;
    do {
        for (unsigned i = 0; i < 4; i++) {
            bad |= send_batch(x, r);
        }
        r->time = ztimer_now(ZTIMER_MSEC) - start;
    } while (r->time < seconds * 1000UL);
    ztimer_release(ZTIMER_MSEC);
    if (bad) {
        fail("sealing refused in a loop");
    }
}

static void woken_part(const part_t *x, result_t *r)
{
    uint32_t period = RTT_FREQUENCY / x->hz, wakeups = SL_WAKE_S * x->hz;
    uint32_t period_us = (uint32_t)((uint64_t)period * 1000000 / RTT_FREQUENCY);
    int bad = 0;

    ztimer_acquire(ZTIMER_USEC);
    uint32_t alarm = counter_now() + period;
    for (uint32_t i = 0; i < wakeups; i++) {
        stop_until(alarm);
        uint32_t t0 = ztimer_now(ZTIMER_USEC);
        bad |= send_batch(x, r);
        uint32_t awake = ztimer_now(ZTIMER_USEC) - t0;
        r->time += awake;
        alarm += period;
        if (awake + 2000 > period_us) {
            /* the next alarm may already be past (a rotation, a flash sector): new grid */
            alarm = counter_now() + period;
            r->late++;
        }
    }
    ztimer_release(ZTIMER_USEC);
    if (bad) {
        fail("sealing refused in a woken part");
    }
}

static void run_part(unsigned k, unsigned run, const part_t *x)
{
    result_t r = { 0 };
    char name[24];

    snprintf(name, sizeof(name), "%s %s R%u", x->p == P6 ? "P6" : "P2", classes[x->cl].name, x->s + 1u);
    printf("sl;%s;idle;%u\n", BENCH_BUILD, k);
    ztimer_sleep(ZTIMER_MSEC, SL_IDLE_S * 1000UL);
    if (x->kind != 'S') {
        radio_link_set_state(RADIO_LINK_TRX_OFF);
        if (radio_link_set_power(settings[x->s].dbm) != 0) {
            fail("TX power refused");
        }
        radio_link_set_state(RADIO_LINK_SLEEP);
        if (start_key(x->p) != AEAD_OK || nonce_new_key(&nonce, ++key_id) != NONCE_OK) {
            fail("key refused");
        }
        if (control('b', x, run) != 0) {
            fail("begin not acknowledged");
        }
    }
    printf("sl;%s;part;%u;%c;%s;%u;%u\n", BENCH_BUILD, k, x->kind, x->kind == 'S' ? "-" : name, x->hz, run);
    /* the UART must finish the line before its clock stops */
    ztimer_sleep(ZTIMER_MSEC, 20);
    if (x->kind == 'L') {
        loop_part(x, &r, SL_LOOP_S);
    }
    else if (x->kind == 'W') {
        woken_part(x, &r);
    }
    else {
        stop_until(counter_now() + RTT_FREQUENCY * SL_WAKE_S);
    }
    printf("sl;%s;end;%u;%c;%s;%u;%u;%" PRIu32 ";%" PRIu32 ";%u;%u;%u;%u;%u\n", BENCH_BUILD, k, x->kind,
           x->kind == 'S' ? "-" : name, x->hz, run, r.done, r.time, r.st.frames, r.st.no_ack, r.st.busy,
           r.lost, r.late);
    if (x->kind != 'S' && control('e', x, run) != 0) {
        fail("end not acknowledged");
    }
}

int main(void)
{
    printf("campaign radio %s: sensor, channel %u, warm-up %u s, idle %u s, loop %u s, woken %u s, %u runs\n",
           BENCH_BUILD, SL_CHANNEL, SL_WARMUP_S, SL_IDLE_S, SL_LOOP_S, SL_WAKE_S, SL_RUNS);
    for (unsigned i = 0; i < sizeof(ad); i++) {
        ad[i] = (uint8_t)(0xa0 + i);
    }
    for (unsigned i = 0; i < sizeof(plain); i++) {
        plain[i] = (uint8_t)i;
    }
    if (radio_link_init(SENSOR, 8) != 0) {
        fail("radio");
    }
    radio_link_set_state(RADIO_LINK_TRX_OFF);
    if (radio_link_set_channel(SL_CHANNEL) != 0) {
        fail("channel");
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
    int res = nonce_init(&nonce, SENSOR);
    if (res != NONCE_OK && res != NONCE_ERR_NO_KEY) {
        fail("nonce store");
    }
    key_id = nonce.key_id;
    exti17_on();

    static const part_t first = { 'L', P2, MEDIUM, R2, 0 };
    int there = -1;
    for (int i = 0; i < 60 && there != 0; i++) {
        there = control('p', &first, 0);
        if (there != 0) {
            ztimer_sleep(ZTIMER_MSEC, 500);
        }
    }
    if (there != 0) {
        fail("gateway never acknowledged");
    }
    if (failures) {
        puts("RADIO CAMPAIGN FAIL");
        return 1;
    }

    printf("sl;%s;warmup\n", BENCH_BUILD);
    result_t w = { 0 };
    if (start_key(P2) != AEAD_OK || nonce_new_key(&nonce, ++key_id) != NONCE_OK) {
        fail("key refused");
    }
    control('b', &first, 0);
    loop_part(&first, &w, SL_WARMUP_S);
    control('e', &first, 0);

    unsigned k = 0;
    for (unsigned run = 1; run <= SL_RUNS; run++) {
        for (unsigned i = 0; i < ARRAY_SIZE(parts); i++) {
            run_part(++k, run, &parts[i]);
        }
    }
    printf("sl;%s;idle;%u\n", BENCH_BUILD, k + 1);
    ztimer_sleep(ZTIMER_MSEC, SL_IDLE_S * 1000UL);
    printf("sl;%s;done\n", BENCH_BUILD);
    puts(failures ? "RADIO CAMPAIGN FAIL" : "RADIO CAMPAIGN DONE");
    return 0;
}
