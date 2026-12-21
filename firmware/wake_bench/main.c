/*
 * The cost of one wake-up from STOP mode.
 *
 * firmware/stop_bench measured the board in STOP mode next to RIOT's idle, but not what a
 * wake-up costs: after STOP the CPU runs on the 8 MHz HSI until pm_set() has started the
 * HSE oscillator and the PLL again (stmclk_init_sysclk). Here the node sleeps in STOP and
 * the RTC alarm wakes it HZ_A or HZ_B times a second; each time it takes the time from the
 * RTC counter, sets the next alarm on a fixed grid and goes back to STOP. Next to a plain
 * STOP part of the same run, the extra power divided by the rate is the energy of one
 * wake-up (scripts/wake_power.py).
 *
 * Each run: idle, plain STOP, idle, STOP woken HZ_A times a second, idle, STOP woken HZ_B
 * times a second. Every STOP part sits between two idle parts, so the power trace shows
 * where it starts and ends.
 *
 * Output lines, printed when each part starts or ends:
 *   "wb;<build>;idle;<k>"
 *   "wb;<build>;stop;<k>;<hz>"                  (hz = 0 for the plain STOP part)
 *   "wb;<build>;woke;<k>;<hz>;<wake-ups>;<mean delay, ticks x 100>;<largest delay, ticks>"
 * The delay is the time from the alarm to the CPU being back at 72 MHz with the RTC
 * registers read again, in RTT ticks of 1/16384 s (61 us). Then "WAKE DONE".
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "cpu.h"
#include "irq.h"
#include "periph/pm.h"
#include "periph/rtt.h"
#include "periph_cpu.h"
#include "ztimer.h"

#include "msg_params.h"
#include "radio_link.h"

static volatile bool woken;

static void on_alarm(void *arg)
{
    (void)arg;
    woken = true;
}

/* The RTC alarm also goes to EXTI line 17, the only RTC interrupt that ends STOP mode;
 * RIOT's RTT driver handles the alarm itself on the RTC global interrupt. */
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

/* after STOP the RTC registers must be synchronized again before a read (RSF bit,
 * STM32F1 reference manual RM0008, RTC section); rtt_get_counter() waits for RSF */
static uint32_t counter_now(void)
{
    RTC->CRL &= ~RTC_CRL_RSF;
    return rtt_get_counter();
}

static void stop_until(uint32_t alarm)
{
    woken = false;
    rtt_set_alarm(alarm, on_alarm, NULL);
    /* any other interrupt also ends STOP: go back until the alarm has come */
    while (!woken) {
        unsigned state = irq_disable();
        if (!woken) {
            pm_set(STM32_PM_STOP);
        }
        irq_restore(state);
    }
}

/* STOP for `seconds`: in one go (hz = 0) or woken hz times a second */
static void stop_part(unsigned k, unsigned seconds, unsigned hz)
{
    printf("wb;%s;stop;%u;%u\n", BENCH_BUILD, k, hz);
    /* the UART must finish the line before its clock stops */
    ztimer_sleep(ZTIMER_MSEC, 20);
    uint32_t period = hz ? RTT_FREQUENCY / hz : RTT_FREQUENCY * seconds;
    uint32_t wakeups = hz ? seconds * hz : 1;
    uint32_t alarm = counter_now() + period;
    uint32_t delay_sum = 0, delay_max = 0;
    for (uint32_t i = 0; i < wakeups; i++) {
        stop_until(alarm);
        uint32_t delay = counter_now() - alarm;
        delay_sum += delay;
        if (delay > delay_max) {
            delay_max = delay;
        }
        alarm += period;
    }
    printf("wb;%s;woke;%u;%u;%lu;%lu;%lu\n", BENCH_BUILD, k, hz, (unsigned long)wakeups,
           (unsigned long)(100 * delay_sum / wakeups), (unsigned long)delay_max);
}

static void idle_part(unsigned k)
{
    printf("wb;%s;idle;%u\n", BENCH_BUILD, k);
    ztimer_sleep(ZTIMER_MSEC, WB_IDLE_S * 1000UL);
}

int main(void)
{
    printf("wake bench %s: warm-up %u s, idle %u s, stop %u s, %u and %u Hz, %u runs\n",
           BENCH_BUILD, WB_WARMUP_S, WB_IDLE_S, WB_STOP_S, WB_HZ_A, WB_HZ_B, WB_RUNS);
    if (radio_link_init(MSG_NONCE_SENDER_SENSOR, 8) != 0) {
        puts("radio init failed");
        return 1;
    }
    radio_link_set_state(RADIO_LINK_SLEEP);
    exti17_on();
    ztimer_sleep(ZTIMER_MSEC, WB_WARMUP_S * 1000UL);

    for (unsigned k = 1; k <= WB_RUNS; k++) {
        idle_part(k);
        stop_part(k, WB_STOP_S, 0);
        idle_part(k);
        stop_part(k, WB_STOP_S, WB_HZ_A);
        idle_part(k);
        stop_part(k, WB_STOP_S, WB_HZ_B);
    }
    idle_part(WB_RUNS + 1);
    puts("WAKE DONE");
    return 0;
}
