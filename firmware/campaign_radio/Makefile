# Energy campaign, part A (the message campaign): every configuration as it runs, on a
# sensor node (power measured) and its gateway node
APPLICATION = campaign_radio
BOARD ?= iotlab-m3
RIOTBASE ?= $(HOME)/tools/RIOT
RIOTPROJECT ?= $(abspath $(CURDIR)/../..)

# sensor or gateway; both of a pair use the same channel (11 to 26)
ROLE ?= sensor
CHANNEL ?= 26
# PILOT=1: the radio pilot's six configurations instead of all 85; RUNS: repeats
PILOT ?= 0
RUNS ?= 1
# seconds of the warm-up, of each idle part and of each loop (config/default.yaml)
WARMUP_S ?= 300
IDLE_S ?= 30
LOOP_S ?= 120
# name of this build in the output lines
BENCH_BUILD ?= dev
# T3=1: the loops of step T3 of the link tests (links of every quality), P2 only, and a
# loop goes on when the gateway does not acknowledge its begin or end (poor links); left
# out of CFLAGS otherwise, so that a part A build stays the same
T3 ?= 0
DOCKER_ENV_VARS += ROLE CHANNEL PILOT RUNS WARMUP_S IDLE_S LOOP_S BENCH_BUILD T3
ifeq (1,$(T3))
  CFLAGS += -DCR_T3=1
endif
ifeq (,$(filter sensor gateway,$(ROLE)))
  $(error ROLE must be sensor or gateway)
endif
CFLAGS += -DROLE_SENSOR=$(if $(filter sensor,$(ROLE)),1,0) -DCR_CHANNEL=$(CHANNEL)
CFLAGS += -DCR_PILOT=$(PILOT) -DCR_RUNS=$(RUNS) -DCR_WARMUP_S=$(WARMUP_S)
CFLAGS += -DCR_IDLE_S=$(IDLE_S) -DCR_LOOP_S=$(LOOP_S) -DBENCH_BUILD='"$(BENCH_BUILD)"'

# the variants kept after a cycle bench on the M3; the gateway opens P6's messages
# with the unmasked Ascon, so it does not need the masked one
ASCON_FAST ?= bi32_armv7m
DOCKER_ENV_VARS += ASCON_FAST
USEMODULE += crypto_aes_precalculated crypto_aes_unroll
ifeq (gateway,$(ROLE))
  AEAD_ALGS = aes128_ccm aes256_ccm ascon chacha20_poly1305
endif

EXTERNAL_MODULE_DIRS += $(CURDIR)/../common
USEMODULE += aead ratchet full_rotation replay radio_link
USEMODULE += random prng_fortuna
USEMODULE += ztimer_msec core_thread_flags
ifeq (sensor,$(ROLE))
  # nonce counter saved in the M3's external flash before it is used
  USEMODULE += nonce
endif
# message sizes, radio settings and ids, made by scripts/msg_params_header.py
INCLUDES += -I$(CURDIR)/../common/msg_params
CFLAGS += -DEVENT_THREAD_STACKSIZE_DEFAULT=1024
# Monocypher needs about 4 KB more stack (RIOT package doc), as in the cycle bench
CFLAGS += '-DTHREAD_STACKSIZE_MAIN=(THREAD_STACKSIZE_DEFAULT + 4096)'

# optimization level of the whole firmware: -O3, chosen by measurement on the M3 (RIOT's
# default is -Os, which the masked Ascon keeps); passed to the
# build container, which only gets the variables listed here
CFLAGS_OPT ?= -O3
DOCKER_ENV_VARS += CFLAGS_OPT

include $(RIOTBASE)/Makefile.include
