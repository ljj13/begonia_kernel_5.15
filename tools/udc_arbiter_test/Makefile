# Host tests for the begonia UDC arbitration helper.
#   make run          build (dynamic) and run the fake-sysfs matrix
#   make run-static   same, linked statically (static-friendly requirement)
#   make clean
#
# CC defaults to cc; override e.g. `make run CC=clang` or `make run CC=gcc`.
HERE      := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
ARB_DIR   ?= $(abspath $(HERE)../../tools/combined_diag_initramfs)
CC        ?= cc
CFLAGS    ?= -O2 -g -std=c11 -Wall -Wextra -Werror -pedantic
CPPFLAGS  += -I$(ARB_DIR)
BUILD     ?= $(HERE)build

.PHONY: run run-static clean all
all: run

$(BUILD):
	@mkdir -p $(BUILD)

$(BUILD)/udc_arbiter.o: $(ARB_DIR)/udc_arbiter.c $(ARB_DIR)/udc_arbiter.h | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) -DUDC_ARBITER_NO_MAIN -c $(ARB_DIR)/udc_arbiter.c -o $@

$(BUILD)/test_udc_arbiter.o: $(HERE)test_udc_arbiter.c $(ARB_DIR)/udc_arbiter.h | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) -c $(HERE)test_udc_arbiter.c -o $@

$(BUILD)/udc_arbiter_test: $(BUILD)/udc_arbiter.o $(BUILD)/test_udc_arbiter.o
	$(CC) $(CFLAGS) $(LDFLAGS) $^ -o $@

run: $(BUILD)/udc_arbiter_test
	# Host test matrix runs only against a mkdtemp() fake tree.
	$(BUILD)/udc_arbiter_test
	@echo UDCARBITERTEST_PASS

$(BUILD)/udc_arbiter_static_test: $(ARB_DIR)/udc_arbiter.c $(HERE)test_udc_arbiter.c $(ARB_DIR)/udc_arbiter.h | $(BUILD)
	$(CC) $(CFLAGS) $(CPPFLAGS) -DUDC_ARBITER_NO_MAIN -static $(ARB_DIR)/udc_arbiter.c $(HERE)test_udc_arbiter.c -o $@

run-static: $(BUILD)/udc_arbiter_static_test
	$(BUILD)/udc_arbiter_static_test
	@echo UDCARBITERTEST_STATIC_PASS

clean:
	rm -rf $(BUILD)
