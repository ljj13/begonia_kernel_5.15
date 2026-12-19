# P3-E.8 begonia v20.1 control init (independent simple initramfs)
#
# Production `init` is a static, non-PIE AArch64 ELF (no dynamic loader or
# shared libraries).  `init.sim` is the same control flow compiled with
# -DV201_SIM for qemu-aarch64-static user-mode tests.

CROSS_COMPILE ?= aarch64-linux-gnu-
CC := $(CROSS_COMPILE)gcc
QEMU ?= qemu-aarch64-static

WARN := -Wall -Wextra -Wpedantic -Wshadow -Wformat=2 -Werror
CFLAGS_COMMON := -O2 -std=gnu11 $(WARN) -static -no-pie -fno-ident
LDFLAGS_STATIC := -static -no-pie -Wl,--build-id=none

.PHONY: all sim test clean

all: init

init: init.c
	$(CC) $(CFLAGS_COMMON) -s -o $@ $< $(LDFLAGS_STATIC)

init.sim: init.c
	$(CC) $(CFLAGS_COMMON) -DV201_SIM -o $@ $< $(LDFLAGS_STATIC)

sim: init.sim

test: init.sim
	python3 tests/sim_tests.py --qemu "$(QEMU)" --init ./init.sim

clean:
	rm -f init init.sim
