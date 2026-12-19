# Host unit tests for begonia_battery_calc.h (the exact header the driver includes).
CC ?= gcc
CFLAGS ?= -O2 -g -std=gnu11 -Wall -Wextra -Werror -Ishim -I.
TEST ?= battery_test
all: $(TEST)
$(TEST): battery_test.c begonia_battery_calc.h shim/linux/types.h shim/linux/errno.h shim/linux/math64.h
	$(CC) $(CFLAGS) -o $@ battery_test.c -lm
check: $(TEST)
	./$(TEST)
clean:
	rm -f $(TEST)
.PHONY: all check clean
