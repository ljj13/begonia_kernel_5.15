# P7 Android observer core host test (offline; libc only).
COMMON ?= ../../sources/gki/common
KINC := $(COMMON)/drivers/soc/mediatek
CC ?= gcc
CFLAGS ?= -O2 -g
CFLAGS += -std=c11 -Wall -Wextra -Werror -pedantic
CPPFLAGS += -I$(KINC)
BIN := android_obs_test

.PHONY: all run clean
all: $(BIN)

$(BIN): test_android_obs.c $(KINC)/begonia_android_obs_core.h
	$(CC) $(CPPFLAGS) $(CFLAGS) -o $@ test_android_obs.c

run: $(BIN)
	./$(BIN)

clean:
	rm -f $(BIN)
