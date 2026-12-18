# SPDX-License-Identifier: GPL-2.0-only
# Freestanding ION compatibility acceptance test (no libc, no NDK required).

CC ?= gcc
CROSS_COMPILE ?= aarch64-linux-gnu-
CROSS_CC ?= $(CROSS_COMPILE)gcc
QEMU_AARCH64 ?= qemu-aarch64-static
BUILD_DIR ?= build

CFLAGS ?= -std=gnu11 -O2 -Wall -Wextra -Werror -ffreestanding -fno-builtin \
	-fno-stack-protector -fno-pie -fno-asynchronous-unwind-tables \
	-fno-unwind-tables -fno-ident
LDFLAGS ?= -nostdlib -static -no-pie -Wl,--build-id=none -Wl,-e,_start \
	-Wl,-z,noexecstack -s

HOST_BIN := $(BUILD_DIR)/ion_compat_test_x86_64
ARM64_BIN := $(BUILD_DIR)/ion_compat_test_aarch64

.PHONY: all host aarch64 self-test clean

all: host aarch64

host: $(HOST_BIN)

aarch64: $(ARM64_BIN)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(HOST_BIN): ion_compat_test.c | $(BUILD_DIR)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $<

$(ARM64_BIN): ion_compat_test.c | $(BUILD_DIR)
	$(CROSS_CC) $(CFLAGS) $(LDFLAGS) -o $@ $<

# Host and emulated-aarch64 checks need no /dev/ion and never touch hardware.
self-test: host aarch64
	$(HOST_BIN) --self-test
	$(QEMU_AARCH64) $(ARM64_BIN) --self-test

clean:
	rm -rf $(BUILD_DIR)
