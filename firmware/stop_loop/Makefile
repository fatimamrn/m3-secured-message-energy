# A message sent from STOP mode, measured as a whole (sensor side; the gateway
# is firmware/campaign_radio with ROLE=gateway on the same channel)
APPLICATION = stop_loop
BOARD ?= iotlab-m3
RIOTBASE ?= $(HOME)/tools/RIOT
RIOTPROJECT ?= $(abspath $(CURDIR)/../..)

CHANNEL ?= 26
# seconds of the warm-up, of each idle part, of each loop, and of each STOP or woken part
WARMUP_S ?= 300
IDLE_S ?= 10
LOOP_S ?= 30
WAKE_S ?= 40
RUNS ?= 2
# name of this build in the output lines
BENCH_BUILD ?= dev
DOCKER_ENV_VARS += CHANNEL WARMUP_S IDLE_S LOOP_S WAKE_S RUNS BENCH_BUILD
CFLAGS += -DSL_CHANNEL=$(CHANNEL) -DSL_WARMUP_S=$(WARMUP_S) -DSL_IDLE_S=$(IDLE_S)
CFLAGS += -DSL_LOOP_S=$(LOOP_S) -DSL_WAKE_S=$(WAKE_S) -DSL_RUNS=$(RUNS)
CFLAGS += -DBENCH_BUILD='"$(BENCH_BUILD)"'

ASCON_FAST ?= bi32_armv7m
DOCKER_ENV_VARS += ASCON_FAST

EXTERNAL_MODULE_DIRS += $(CURDIR)/../common
USEMODULE += aead ratchet replay radio_link nonce
USEMODULE += random prng_fortuna
USEMODULE += ztimer_msec ztimer_usec core_thread_flags
# the RTT (the RTC counter at 16384 Hz) sets the alarms; its alarm reaches EXTI line 17,
# which main.c turns on so that it can end STOP mode
FEATURES_REQUIRED += periph_rtt periph_pm
# message sizes, radio settings and ids, made by scripts/msg_params_header.py
INCLUDES += -I$(CURDIR)/../common/msg_params
CFLAGS += -DEVENT_THREAD_STACKSIZE_DEFAULT=1024
CFLAGS += '-DTHREAD_STACKSIZE_MAIN=(THREAD_STACKSIZE_DEFAULT + 4096)'
AEAD_ALGS = ascon ascon_masked

# the level of the other firmwares
CFLAGS_OPT ?= -O3
DOCKER_ENV_VARS += CFLAGS_OPT

include $(RIOTBASE)/Makefile.include
