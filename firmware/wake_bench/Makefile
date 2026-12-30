# The cost of one wake-up from STOP mode (the clocks starting again), which
# firmware/stop_bench left out. The node sleeps in STOP and is woken by the RTC alarm
# HZ_A or HZ_B times a second, then goes straight back to STOP; next to plain STOP parts,
# the extra power over the rate gives the energy of one wake-up
# (scripts/wake_power.py). The radio is in SLEEP all along.



APPLICATION = wake_bench
BOARD ?= iotlab-m3
RIOTBASE ?= $(HOME)/tools/RIOT
RIOTPROJECT ?= $(abspath $(CURDIR)/../..)

# seconds of the warm-up (idle), of each idle part and of each STOP part; the two wake-up
# rates; the number of runs (one plain STOP part and one part at each rate per run)
WARMUP_S ?= 300
IDLE_S ?= 10
STOP_S ?= 40
HZ_A ?= 5
HZ_B ?= 20
RUNS ?= 3
# name of this build in the output lines
BENCH_BUILD ?= dev
DOCKER_ENV_VARS += WARMUP_S IDLE_S STOP_S HZ_A HZ_B RUNS BENCH_BUILD
CFLAGS += -DWB_WARMUP_S=$(WARMUP_S) -DWB_IDLE_S=$(IDLE_S) -DWB_STOP_S=$(STOP_S)
CFLAGS += -DWB_HZ_A=$(HZ_A) -DWB_HZ_B=$(HZ_B) -DWB_RUNS=$(RUNS) -DBENCH_BUILD='"$(BENCH_BUILD)"'

EXTERNAL_MODULE_DIRS += $(CURDIR)/../common
# the radio goes to SLEEP, as in the idle parts of the energy firmwares
USEMODULE += radio_link

USEMODULE += ztimer_msec
# the RTT (the RTC counter at 16384 Hz) sets alarms finer than a second; its alarm also
# reaches EXTI line 17, which main.c turns on so that it can end STOP mode
FEATURES_REQUIRED += periph_rtt periph_pm
# message sizes and ids, made by scripts/msg_params_header.py
INCLUDES += -I$(CURDIR)/../common/msg_params
CFLAGS += -DEVENT_THREAD_STACKSIZE_DEFAULT=1024

# the level of the other firmwares
CFLAGS_OPT ?= -O3
DOCKER_ENV_VARS += CFLAGS_OPT

include $(RIOTBASE)/Makefile.include
