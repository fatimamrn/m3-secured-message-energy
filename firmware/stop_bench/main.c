/*
 * Board power in STOP mode, next to RIOT's idle (Sleep mode).
 *
 * Every other energy result here is a power above RIOT's idle: the CPU waits for an interrupt
 * in Sleep mode with its clocks running, and the radio is in SLEEP. A sensor that sleeps
 * a long time between two messages would use STOP mode instead, where the PLL, the HSE
 * oscillator and the clocks of the 1.8 V domain are off. This firmware shows both levels
 * on the same node: idle parts (as in the energy firmwares) and STOP parts alternate,
 * every STOP part between two idle parts. The RTC alarm ends each STOP part.
 *
 * Output lines, printed when each part starts:
 *   "sb;<build>;idle;<k>"   k from 0 to RUNS
 *   "sb;<build>;stop;<k>"   k from 1 to RUNS
 * then "STOP DONE".
 */
#include <stdbool.h>
#include <stdio.h>
#include <time.h>

#include "irq.h"
#include "periph/pm.h"
#include "periph/rtc.h"
#include "periph_cpu.h"
#include "rtc_utils.h"
#include "ztimer.h"

#include "msg_params.h"
#include "radio_link.h"

static volatile bool woken;

static void on_alarm(void *arg)
{
    (void)arg;
    woken = true;
}

/* STOP mode until the RTC alarm; pm_set() puts the 72 MHz clock back when the CPU wakes */
static void stop_for(unsigned seconds)
{
    struct tm t;

    rtc_get_time(&t);
    t.tm_sec += seconds;
    rtc_tm_normalize(&t);
    woken = false;
    rtc_set_alarm(&t, on_alarm, NULL);
    /* any other interrupt also ends STOP: go back until the alarm has come */
    while (!woken) {
        unsigned state = irq_disable();
        if (!woken) {
            pm_set(STM32_PM_STOP);
        }
        irq_restore(state);
    }
}

int main(void)
{
    printf("stop bench %s: warm-up %u s, idle %u s, stop %u s, %u runs\n",
           BENCH_BUILD, SB_WARMUP_S, SB_IDLE_S, SB_STOP_S, SB_RUNS);
    if (radio_link_init(MSG_NONCE_SENDER_SENSOR, 8) != 0) {
        puts("radio init failed");
        return 1;
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
    ztimer_sleep(ZTIMER_MSEC, SB_WARMUP_S * 1000UL);

    for (unsigned k = 1; k <= SB_RUNS; k++) {
        printf("sb;%s;idle;%u\n", BENCH_BUILD, k - 1);
        ztimer_sleep(ZTIMER_MSEC, SB_IDLE_S * 1000UL);
        printf("sb;%s;stop;%u\n", BENCH_BUILD, k);
        /* the UART must finish the line before its clock stops */
        ztimer_sleep(ZTIMER_MSEC, 20);
        stop_for(SB_STOP_S);
    }
    printf("sb;%s;idle;%u\n", BENCH_BUILD, SB_RUNS);
    ztimer_sleep(ZTIMER_MSEC, SB_IDLE_S * 1000UL);
    puts("STOP DONE");
    return 0;
}
