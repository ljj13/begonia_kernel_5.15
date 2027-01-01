# P7 Android observer core host test (offline; libc only).
COMMON ?= ../../kernel/src
KINC := $(COMMON)/drivers/soc/mediatek
CC ?= gcc
CFLAGS ?= -O2 -g
CFLAGS += -std=c11 -Wall -Wextra -Werror -pedantic
CPPFLAGS += -I$(KINC)
BIN := android_obs_test
E9_BIN := e9_test

.PHONY: all run clean
all: $(BIN) $(E9_BIN)

$(BIN): test_android_obs.c $(KINC)/begonia_android_obs_core.h
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ test_android_obs.c

$(E9_BIN): e9.c $(KINC)/begonia_e9.h $(KINC)/begonia_android_lineage.h
	$(CC) $(CPPFLAGS) $(filter-out -pedantic,$(CFLAGS)) -o $@ e9.c

run: all
	./$(BIN)
	./$(E9_BIN)

clean:
	rm -f $(BIN) $(E9_BIN)
