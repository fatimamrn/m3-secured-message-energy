# Link quality traces (link tests T1 and T2): probe frames between a sensor node and
# its gateway node on one channel, at the three TX powers and two frame lengths
APPLICATION = link_traces
BOARD ?= iotlab-m3
RIOTBASE ?= $(HOME)/tools/RIOT
RIOTPROJECT ?= $(abspath $(CURDIR)/../..)

# sensor or gateway; both of a pair use the same channel (11 to 26)
ROLE ?= sensor
CHANNEL ?= 26
# one probe every PERIOD_MS; a summary of the probes sent every SUMMARY_S; probes start
# WARMUP_S after boot
PERIOD_MS ?= 100
SUMMARY_S ?= 10
WARMUP_S ?= 20
# name of this build in the output lines
BENCH_BUILD ?= dev
# KINDS=1: kinds test (see main.c), three kinds of probes at R4's power instead of the
# three powers; without it, the build does not change
KINDS ?= 0
DOCKER_ENV_VARS += ROLE CHANNEL PERIOD_MS SUMMARY_S WARMUP_S BENCH_BUILD KINDS
ifeq (,$(filter sensor gateway,$(ROLE)))
  $(error ROLE must be sensor or gateway)
endif
CFLAGS += -DROLE_SENSOR=$(if $(filter sensor,$(ROLE)),1,0) -DLT_CHANNEL=$(CHANNEL)
CFLAGS += -DLT_PERIOD_MS=$(PERIOD_MS) -DLT_SUMMARY_S=$(SUMMARY_S) -DLT_WARMUP_S=$(WARMUP_S)
CFLAGS += -DBENCH_BUILD='"$(BENCH_BUILD)"'
ifeq (1,$(KINDS))
  CFLAGS += -DLT_KINDS=1
endif

EXTERNAL_MODULE_DIRS += $(CURDIR)/../common
USEMODULE += radio_link
USEMODULE += ztimer_msec core_thread_flags
# message sizes, radio settings and ids, made by scripts/msg_params_header.py
INCLUDES += -I$(CURDIR)/../common/msg_params
CFLAGS += -DEVENT_THREAD_STACKSIZE_DEFAULT=1024

# same optimization level as the campaign firmwares
CFLAGS_OPT ?= -O3
DOCKER_ENV_VARS += CFLAGS_OPT

include $(RIOTBASE)/Makefile.include
