# SPDX-License-Identifier: GPL-2.0-only
# Standalone host-only tests; never touches a device or a kernel output tree.
CC ?= cc
CFLAGS ?= -O2 -g -std=c11 -Wall -Wextra -Werror -Wshadow -Wconversion
CPPFLAGS ?= -I../.. -I.

.PHONY: all test run clean
all: test_touch

test_touch: test_touch.o mock_nvt_spi.o
	$(CC) $(CFLAGS) -o $@ $^

test_touch.o: test_touch.c mock_nvt_spi.h ../../sources/gki/common/drivers/input/touchscreen/novatek/nvt_ts_protocol.h
mock_nvt_spi.o: mock_nvt_spi.c mock_nvt_spi.h ../../sources/gki/common/drivers/input/touchscreen/novatek/nvt_ts_protocol.h

test: test_touch
	./test_touch

run: test_touch
	@./test_touch; rc=$$?; \
	if [ $$rc -eq 0 ]; then echo TOUCHTEST_PASS; else echo TOUCHTEST_FAIL; fi; \
	exit $$rc

clean:
	rm -f test_touch test_touch.o mock_nvt_spi.o
