ROOT := ../..
COMMON := $(ROOT)/sources/gki/common
SHIM := shim
CC ?= cc
CFLAGS ?= -O2 -g -Wall -Wextra -Wno-unused-parameter -Wno-misleading-indentation
OUT := build

.PHONY: all test clean
all: $(OUT)/test_wdt $(OUT)/test_reg

$(OUT):
	mkdir -p $(OUT)

$(OUT)/test_wdt: test_wdt.c $(COMMON)/include/linux/begonia_wdt_status.h | $(OUT)
	$(CC) $(CFLAGS) -I$(SHIM) -I$(COMMON)/include -o $@ $<

# Deliberately do NOT define BEGONIA_HOST_TEST: the production proc renderer is compiled.
# Core inventory is replaced by test_reg.c's fixture snapshots; production diag.c remains linked.
$(OUT)/test_reg: test_reg.c $(COMMON)/drivers/regulator/begonia_regulator_diag.c | $(OUT)
	$(CC) $(CFLAGS) -DCONFIG_BEGONIA_REGULATOR_DIAG -DCONFIG_BEGONIA_REGULATOR_AUDIT=1 -I$(SHIM) -I$(COMMON)/include -o $@ $< $(COMMON)/drivers/regulator/begonia_regulator_diag.c

test: all
	./$(OUT)/test_wdt
	./$(OUT)/test_reg

clean:
	rm -rf $(OUT)
