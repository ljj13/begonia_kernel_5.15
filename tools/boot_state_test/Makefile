COMMON ?= ../../sources/gki/common
CC ?= gcc
SANITIZE ?= 0

CFLAGS ?= -O2 -g
CFLAGS += -std=gnu11 -Wall -Wextra -Werror -Wno-unused-parameter -pthread
CPPFLAGS += -Ishim -idirafter $(COMMON)/include -I. \
	    -DCONFIG_BEGONIA_BOOT_STATE=1 -DCONFIG_PROC_FS=1
# Disabled-framework build: same header, no CONFIG_BEGONIA_BOOT_STATE.
STUB_CPPFLAGS := -Ishim -idirafter $(COMMON)/include -I.

ifeq ($(SANITIZE),1)
CFLAGS += -fsanitize=address,undefined -fno-omit-frame-pointer
LDFLAGS += -fsanitize=address,undefined
endif

KERNEL_SRC := $(COMMON)/drivers/soc/mediatek/begonia_boot_state.c
BIN := boot_state_test
OBJS := build/test_boot_state.o build/shim_runtime.o \
	build/boot_state_parser.o build/begonia_boot_state.o
EARLY_BIN := early_time_test
EARLY_OBJS := build/test_early_time.o build/shim_runtime.o \
	build/begonia_boot_state.o
STUB_BIN := stub_test
STUB_OBJS := build/test_boot_state_stubs.o

.PHONY: all test clean

all: $(BIN) $(EARLY_BIN) $(STUB_BIN)

$(BIN): $(OBJS)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(OBJS) -pthread

$(EARLY_BIN): $(EARLY_OBJS)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(EARLY_OBJS) -pthread

$(STUB_BIN): $(STUB_OBJS)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(STUB_OBJS)

build/%.o: %.c | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -MMD -MP -c $< -o $@

build/test_boot_state_stubs.o: test_boot_state_stubs.c | build
	$(CC) $(STUB_CPPFLAGS) $(CFLAGS) -MMD -MP -c $< -o $@

build/begonia_boot_state.o: $(KERNEL_SRC) | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -MMD -MP -c $< -o $@

build:
	mkdir -p build

test: $(BIN) $(EARLY_BIN) $(STUB_BIN)
	./$(BIN)
	./$(EARLY_BIN)
	./$(STUB_BIN)

clean:
	rm -rf build $(BIN) $(EARLY_BIN) $(STUB_BIN)

-include $(wildcard build/*.d)
