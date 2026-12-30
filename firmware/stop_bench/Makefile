# Power of the board with the MCU in STOP mode, next to RIOT's idle (Sleep mode), which
# is the reference of every other energy result here. The radio is in SLEEP in
# both. Idle parts and STOP parts alternate, each STOP part between two idle parts, and the
# IoT-LAB power trace gives the two levels (scripts/stop_power.py).
APPLICATION = stop_bench
BOARD ?= iotlab-m3
RIOTBASE ?= $(HOME)/tools/RIOT
RIOTPROJECT ?= $(abspath $(CURDIR)/../..)

# seconds of the warm-up (idle), of each idle part and of each STOP part; STOP parts
WARMUP_S ?= 300
IDLE_S ?= 30
STOP_S ?= 60
RUNS ?= 3
# name of this build in the output lines
BENCH_BUILD ?= dev
DOCKER_ENV_VARS += WARMUP_S IDLE_S STOP_S RUNS BENCH_BUILD
CFLAGS += -DSB_WARMUP_S=$(WARMUP_S) -DSB_IDLE_S=$(IDLE_S) -DSB_STOP_S=$(STOP_S)
CFLAGS += -DSB_RUNS=$(RUNS) -DBENCH_BUILD='"$(BENCH_BUILD)"'

EXTERNAL_MODULE_DIRS += $(CURDIR)/../common
# the radio goes to SLEEP, as in the idle parts of the energy firmwares
USEMODULE += radio_link
USEMODULE += ztimer_msec
# the RTC alarm ends each STOP part: on the STM32F1 it reaches the CPU through EXTI line
# 17, which can wake it from STOP (the RTT interrupt cannot)
FEATURES_REQUIRED += periph_rtc periph_pm
USEMODULE += rtc_utils
# message sizes and ids, made by scripts/msg_params_header.py
INCLUDES += -I$(CURDIR)/../common/msg_params
CFLAGS += -DEVENT_THREAD_STACKSIZE_DEFAULT=1024

# the level of the other firmwares
CFLAGS_OPT ?= -O3
DOCKER_ENV_VARS += CFLAGS_OPT

include $(RIOTBASE)/Makefile.include
