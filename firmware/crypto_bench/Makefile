# Cycle bench: clock cycles of each crypto operation on the M3 (DWT cycle counter)
APPLICATION = crypto_bench
BOARD ?= iotlab-m3
RIOTBASE ?= $(HOME)/tools/RIOT
RIOTPROJECT ?= $(abspath $(CURDIR)/../..)

# fast Ascon: bi32_armv7m (firmware/common/ascon_bi32_armv7m)
ASCON_FAST ?= bi32_armv7m
DOCKER_ENV_VARS += ASCON_FAST
# AES under CCM: riot (the default, RIOT's own) or cm3 (firmware/common/aes_cm3)
DOCKER_ENV_VARS += AES_IMPL
# RIOT's AES options to compare: crypto_aes_precalculated, crypto_aes_unroll, both or none
AES_OPTIONS ?=
DOCKER_ENV_VARS += AES_OPTIONS
USEMODULE += $(AES_OPTIONS)
# name of this build in the output lines
BENCH_BUILD ?= dev
DOCKER_ENV_VARS += BENCH_BUILD
CFLAGS += -DBENCH_BUILD='"$(BENCH_BUILD)"'
# placement test: this many bytes of no-op code ahead of the crypto code in flash
# (0, the default, builds the bench unchanged)
BENCH_PAD ?= 0
DOCKER_ENV_VARS += BENCH_PAD
CFLAGS += -DBENCH_PAD=$(BENCH_PAD)

EXTERNAL_MODULE_DIRS += $(CURDIR)/../common
USEMODULE += aead
USEMODULE += ratchet
USEMODULE += full_rotation
USEMODULE += random
USEMODULE += prng_fortuna
USEMODULE += ztimer_usec
# message sizes, made by scripts/msg_params_header.py
INCLUDES += -I$(CURDIR)/../common/msg_params

# Monocypher needs about 4 KB more stack (RIOT package doc)
CFLAGS += '-DTHREAD_STACKSIZE_MAIN=(THREAD_STACKSIZE_DEFAULT + 4096)'

# optimization level of the whole firmware: -O3, chosen by measurement on the M3 (RIOT's
# default is -Os, which the masked Ascon keeps); passed to the
# build container, which only gets the variables listed here
CFLAGS_OPT ?= -O3
DOCKER_ENV_VARS += CFLAGS_OPT

include $(RIOTBASE)/Makefile.include
