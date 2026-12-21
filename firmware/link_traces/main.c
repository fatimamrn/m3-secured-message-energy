/*
 * Link quality traces (link tests T1 and T2): the delivery of single frames between a
 * sensor node and its gateway node on one channel, at the three TX powers of the radio
 * settings and two frame lengths, over time.
 *
 * Sensor. After a warm-up, sends a probe frame every PERIOD_MS, without ACK request and
 * so without retransmission (CSMA-CA stays on, as in the real stack), cycling through the
 * powers (R1 +3 dBm, R2 and R3 0 dBm, R4 -7 dBm) and the lengths (40 bytes, a sealed
 * small message; the whole frame, 104 bytes, a sealed medium message or a fragment of a
 * large one). Each probe carries the build's channel, its power and length indexes and a
 * sequence number. Every SUMMARY_S seconds it prints, per power and length, the probes
 * handed to the radio and the ones CSMA-CA could not send.
 * Gateway. Listens on the channel and prints every probe received, with its RSSI and LQI.
 *
 * Built with KINDS=1 (kinds test, after step T4): on two links near the receiver's
 * sensitivity at -7 dBm, T3's frames got through more often than T2's probes. The three
 * powers are then three kinds of probes, all at R4's power, taking turns as the powers do:
 * 0 sent as in T2 (the radio woken and its power set for each probe, the fixed pattern of
 * counting bytes), 1 the same with random bytes, as a sealed message carries, 2 random
 * bytes with the radio woken once for a burst of LT_BURST probes sent back to back, as R4
 * sends its batch of 8 messages. Without KINDS=1 nothing changes.
 *
 * Output lines:
 *   sensor  "ts;<build>;start;<period ms>"
 *           "ts;<build>;sum;<seconds>;<sent p0l0>,<busy p0l0>;...;<sent p2l1>,<busy p2l1>"
 *   gateway "tg;ready;<channel>"
 *           "tg;<power>;<length>;<seq>;<rssi dBm>;<lqi>"
 *           "tg;dropped;<count>"  (frames lost in the ring, never expected)
 */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "at86rf2xx_registers.h"
#include "thread.h"
#include "thread_flags.h"
#include "ztimer.h"

#include "msg_params.h"
#include "radio_link.h"

#define SENSOR      MSG_NONCE_SENDER_SENSOR
#define GATEWAY     MSG_NONCE_SENDER_GATEWAY
#define ADDR_LEN    8
#define MAGIC       'T'
#define HDR_LEN     8       /* magic, channel, power, length, sequence (4) */
#define POWERS      3
#define LENGTHS     2

/* radio on the build's channel; prints the channel the chip really uses */
static int start_radio(uint8_t node_id)
{
    if (radio_link_init(node_id, ADDR_LEN) != 0) {
        return -1;
    }
    radio_link_set_state(RADIO_LINK_TRX_OFF);
    if (radio_link_set_channel(LT_CHANNEL) != 0) {
        return -1;
    }
    unsigned ch = radio_link_reg(AT86RF2XX_REG__PHY_CC_CCA) & AT86RF2XX_PHY_CC_CCA_MASK__CHANNEL;
    printf("cfg;%s;channel=%u;room=%u\n", BENCH_BUILD, ch, (unsigned)radio_link_room());
    return ch == LT_CHANNEL ? 0 : -1;
}

#if ROLE_SENSOR

#ifndef LT_KINDS
#define LT_KINDS    0
#endif

#if LT_KINDS
#define LT_BURST    8
/* the three kinds, all at R4's power */
static const int8_t powers[POWERS] = { MSG_RADIO_R4_DBM, MSG_RADIO_R4_DBM, MSG_RADIO_R4_DBM };
static uint8_t burst[LT_BURST][128];
static uint32_t rnd = 0x2545f491u;

/* xorshift32 (Marsaglia 2003): bytes that look like ciphertext */
static void fill_random(uint8_t *b, size_t from, size_t to)
{
    for (size_t i = from; i < to; i++) {
        rnd ^= rnd << 13;
        rnd ^= rnd >> 17;
        rnd ^= rnd << 5;
        b[i] = (uint8_t)(rnd >> 24);
    }
}
#else
/* TX powers of R1, R2 and R3 (the same), R4 */
static const int8_t powers[POWERS] = { MSG_RADIO_R1_DBM, MSG_RADIO_R2_DBM, MSG_RADIO_R4_DBM };
#endif

int main(void)
{
    static uint8_t frame[128];
    size_t lengths[LENGTHS];
    unsigned sent[POWERS][LENGTHS] = { { 0 } }, busy[POWERS][LENGTHS] = { { 0 } };
    uint32_t seq = 0;

#if LT_KINDS
    printf("link traces %s: sensor, channel %u, period %u ms, kinds test at %d dBm: as T2, "
           "random bytes, radio awake for %u\n", BENCH_BUILD, LT_CHANNEL, LT_PERIOD_MS,
           MSG_RADIO_R4_DBM, LT_BURST);
#else
    printf("link traces %s: sensor, channel %u, period %u ms\n", BENCH_BUILD, LT_CHANNEL,
           LT_PERIOD_MS);
#endif
    if (start_radio(SENSOR) != 0) {
        puts("error;radio or channel refused");
        return 1;
    }
    /* sealed small message: 8-byte explicit nonce + 16-byte message + 16-byte tag; the
     * room of a frame is known once the radio is set up */
    lengths[0] = 8 + MSG_SMALL_MSG_BYTES + MSG_TAG_BYTES;
    lengths[1] = radio_link_room();
    if (lengths[1] > sizeof(frame) || lengths[0] > lengths[1]) {
        printf("error;frame lengths %u and %u refused\n", (unsigned)lengths[0],
               (unsigned)lengths[1]);
        return 1;
    }
    for (size_t i = 0; i < sizeof(frame); i++) {
        frame[i] = (uint8_t)i;
    }
    ztimer_sleep(ZTIMER_MSEC, LT_WARMUP_S * 1000UL);
    printf("ts;%s;start;%u\n", BENCH_BUILD, LT_PERIOD_MS);

    ztimer_acquire(ZTIMER_MSEC);
    uint32_t start = ztimer_now(ZTIMER_MSEC), wake = start, last_sum = start;
    for (;;) {
        for (unsigned p = 0; p < POWERS; p++) {
            for (unsigned l = 0; l < LENGTHS; l++) {
#if LT_KINDS
                unsigned n = (p == 2) ? LT_BURST : 1;
                /* the frames are made before the radio wakes, as T2 writes its header and
                 * T3 seals its batch, so that every kind waits as long for its sending */
                for (unsigned k = 0; k < n; k++) {
                    uint8_t *f = burst[k];
                    if (p == 0) {
                        for (size_t i = HDR_LEN; i < lengths[l]; i++) {
                            f[i] = (uint8_t)i;
                        }
                    }
                    else {
                        fill_random(f, HDR_LEN, lengths[l]);
                    }
                    f[0] = MAGIC;
                    f[1] = LT_CHANNEL;
                    f[2] = (uint8_t)p;
                    f[3] = (uint8_t)l;
                    f[4] = (uint8_t)(seq >> 24);
                    f[5] = (uint8_t)(seq >> 16);
                    f[6] = (uint8_t)(seq >> 8);
                    f[7] = (uint8_t)seq;
                    seq++;
                }
                /* the power is set with the transceiver off, as the HAL asks */
                radio_link_set_state(RADIO_LINK_TRX_OFF);
                if (radio_link_set_power(powers[p]) != 0) {
                    puts("error;TX power refused");
                }
                for (unsigned k = 0; k < n; k++) {
                    radio_link_stats_t st = { 0 };
                    sent[p][l]++;
                    if (radio_link_send_noack(GATEWAY, burst[k], lengths[l], &st) != 0) {
                        busy[p][l]++;
                    }
                }
                radio_link_set_state(RADIO_LINK_SLEEP);
#else
                radio_link_stats_t st = { 0 };
                frame[0] = MAGIC;
                frame[1] = LT_CHANNEL;
                frame[2] = (uint8_t)p;
                frame[3] = (uint8_t)l;
                frame[4] = (uint8_t)(seq >> 24);
                frame[5] = (uint8_t)(seq >> 16);
                frame[6] = (uint8_t)(seq >> 8);
                frame[7] = (uint8_t)seq;
                seq++;
                /* the power is set with the transceiver off, as the HAL asks */
                radio_link_set_state(RADIO_LINK_TRX_OFF);
                if (radio_link_set_power(powers[p]) != 0) {
                    puts("error;TX power refused");
                }
                sent[p][l]++;
                if (radio_link_send_noack(GATEWAY, frame, lengths[l], &st) != 0) {
                    busy[p][l]++;
                }
                radio_link_set_state(RADIO_LINK_SLEEP);
#endif
                /* fixed period, whatever the time CSMA-CA took */
                ztimer_periodic_wakeup(ZTIMER_MSEC, &wake, LT_PERIOD_MS);
            }
        }
        uint32_t now = ztimer_now(ZTIMER_MSEC);
        if (now - last_sum >= LT_SUMMARY_S * 1000UL) {
            last_sum = now;
            printf("ts;%s;sum;%" PRIu32, BENCH_BUILD, (now - start) / 1000);
            for (unsigned p = 0; p < POWERS; p++) {
                for (unsigned l = 0; l < LENGTHS; l++) {
                    printf(";%u,%u", sent[p][l], busy[p][l]);
                }
            }
            puts("");
        }
    }
    return 0;
}

#else /* gateway */

#define FLAG_FRAME  (1u << 0)
#define SLOTS       32

/* probes go from the radio's event thread to main through this ring */
static struct {
    uint8_t p, l;
    uint32_t seq;
    int16_t rssi;
    uint8_t lqi;
} slots[SLOTS];
static volatile unsigned head, tail, dropped;
static thread_t *main_thread;

static void on_frame(const uint8_t *f, size_t len, int16_t rssi, uint8_t lqi)
{
    unsigned h = head;

    if (len < HDR_LEN || f[0] != MAGIC || f[1] != LT_CHANNEL || f[2] >= POWERS
        || f[3] >= LENGTHS) {
        return;
    }
    if (h - tail >= SLOTS) {
        dropped++;
        return;
    }
    slots[h % SLOTS].p = f[2];
    slots[h % SLOTS].l = f[3];
    slots[h % SLOTS].seq = ((uint32_t)f[4] << 24) | ((uint32_t)f[5] << 16)
                           | ((uint32_t)f[6] << 8) | f[7];
    slots[h % SLOTS].rssi = rssi;
    slots[h % SLOTS].lqi = lqi;
    head = h + 1;
    thread_flags_set(main_thread, FLAG_FRAME);
}

int main(void)
{
    main_thread = thread_get_active();
    printf("link traces %s: gateway, channel %u\n", BENCH_BUILD, LT_CHANNEL);
    if (start_radio(GATEWAY) != 0) {
        puts("error;radio or channel refused");
        return 1;
    }
    radio_link_listen(on_frame);
    printf("tg;ready;%u\n", LT_CHANNEL);
    for (;;) {
        thread_flags_wait_any(FLAG_FRAME);
        while (tail != head) {
            unsigned t = tail % SLOTS;
            printf("tg;%u;%u;%" PRIu32 ";%d;%u\n", slots[t].p, slots[t].l, slots[t].seq,
                   slots[t].rssi, slots[t].lqi);
            tail = tail + 1;
        }
        if (dropped) {
            printf("tg;dropped;%u\n", dropped);
            dropped = 0;
        }
    }
    return 0;
}

#endif
