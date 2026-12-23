# Host tests for the pure MT6360 read-only diagnostic register decoder.
CC ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra -Werror
INCDIR := ../../drivers/power/supply
TEST := test_mt6360_diag

.PHONY: all run clean
all: $(TEST)

$(TEST): test_mt6360_diag.c $(INCDIR)/begonia_mt6360_diag.h
	$(CC) $(CFLAGS) -I$(INCDIR) -o $@ test_mt6360_diag.c

run: $(TEST)
	./$(TEST)

clean:
	rm -f $(TEST)
