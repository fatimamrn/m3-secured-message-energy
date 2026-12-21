# Energy campaign, part B (the crypto campaign): the sensor's
# crypto actions alone, the radio asleep; each action in a loop between idle parts, in an
# order drawn at random on each node (scripts/run_campaign_crypto_m3.sh)
APPLICATION = campaign_crypto
BOARD ?= iotlab-m3
RIOTBASE ?= $(HOME)/tools/RIOT

# seconds of the warm-up, of each idle part and of each loop (config/default.yaml,
# messages.energy, set from the energy pilot)
WARMUP_S ?= 300
IDLE_S ?= 30
LOOP_S ?= 120
# name of this build in the output lines
BENCH_BUILD ?= dev
DOCKER_ENV_VARS += WARMUP_S IDLE_S LOOP_S BENCH_BUILD
CFLAGS += -DCB_WARMUP_S=$(WARMUP_S) -DCB_IDLE_S=$(IDLE_S) -DCB_LOOP_S=$(LOOP_S)
CFLAGS += -DBENCH_BUILD='"$(BENCH_BUILD)"'

# the variants kept after a cycle bench on the M3; all five AEADs
ASCON_FAST ?= bi32_armv7m
DOCKER_ENV_VARS += ASCON_FAST
# AES under CCM: riot (the default, RIOT's own) or cm3 (firmware/common/aes_cm3)
DOCKER_ENV_VARS += AES_IMPL
USEMODULE += crypto_aes_precalculated crypto_aes_unroll

EXTERNAL_MODULE_DIRS += $(CURDIR)/../common
USEMODULE += aead ratchet full_rotation
USEMODULE += random prng_fortuna
# the radio is put in SLEEP, as on the sensor between two messages
USEMODULE += radio_link
USEMODULE += ztimer_msec
# message sizes and ids, made by scripts/msg_params_header.py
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
