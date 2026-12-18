COMMON ?= ../../sources/gki/common
CC ?= gcc
SANITIZE ?= 0

CFLAGS ?= -O2 -g
CFLAGS += -std=gnu11 -Wall -Wextra -Werror -Wno-unused-parameter -pthread
CPPFLAGS += -Ishim -idirafter $(COMMON)/include -I. \
	    -DCONFIG_BEGONIA_BOOT_STATE=1 -DCONFIG_PROC_FS=1

ifeq ($(SANITIZE),1)
CFLAGS += -fsanitize=address,undefined -fno-omit-frame-pointer
LDFLAGS += -fsanitize=address,undefined
endif

KERNEL_SRC := $(COMMON)/drivers/soc/mediatek/begonia_boot_state.c
BIN := boot_state_test
OBJS := build/test_boot_state.o build/shim_runtime.o \
	build/boot_state_parser.o build/begonia_boot_state.o

.PHONY: all test clean

all: $(BIN)

$(BIN): $(OBJS)
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(OBJS) -pthread

build/%.o: %.c | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -MMD -MP -c $< -o $@

build/begonia_boot_state.o: $(KERNEL_SRC) | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -MMD -MP -c $< -o $@

build:
	mkdir -p build

test: $(BIN)
	./$(BIN)

clean:
	rm -rf build $(BIN)

-include $(wildcard build/*.d)
