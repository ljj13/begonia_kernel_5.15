# SPDX-License-Identifier: GPL-2.0-only
# Host-only tests. No cross compiler, kernel tree build, or device access.
HOST_CC ?= cc
SUP := ../../sources/gki/common/drivers/power/supply
CFLAGS := -std=gnu11 -O2 -g -Wall -Wextra -Werror -Wno-unused-function \
	  -Wno-unused-const-variable -Ishim -I$(SUP)
TEST := test_power_diag
OBJ := test_power_diag.o

.PHONY: all run clean
all: $(TEST)

$(TEST): $(OBJ)
	$(HOST_CC) $(CFLAGS) -o $@ $<

$(OBJ): test_power_diag.c $(SUP)/begonia_power_diag.h \
	$(SUP)/begonia_battery_calc.h $(SUP)/begonia_mt6360_txn.h \
	$(SUP)/begonia_mt6360_diag.h
	$(HOST_CC) $(CFLAGS) -c -o $@ $<

run: $(TEST)
	./$(TEST)

clean:
	rm -f $(TEST) $(OBJ)
