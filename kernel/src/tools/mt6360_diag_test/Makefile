# Host tests for the pure MT6360 read-only diagnostic register decoder.
CC ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra -Werror
INCDIR := ../../drivers/power/supply
TEST := test_mt6360_diag

.PHONY: all run clean source-check
all: $(TEST)

$(TEST): test_mt6360_diag.c $(INCDIR)/begonia_mt6360_diag.h
	$(CC) $(CFLAGS) -I$(INCDIR) -o $@ test_mt6360_diag.c

source-check:
	python3 check_mt6360_vbus_source.py

run: $(TEST)
	./$(TEST)
	python3 check_mt6360_vbus_source.py

clean:
	rm -f $(TEST)
