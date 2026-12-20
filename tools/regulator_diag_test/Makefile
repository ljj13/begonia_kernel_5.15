# Host tests for begonia regulator late-cleanup diagnostics (P3-C.15).
COMMON ?= ../../sources/gki/common
CC ?= gcc
BASE := -O2 -g -Wall -Wextra -Wno-unused-parameter -DBEGONIA_HOST_TEST -DCONFIG_BEGONIA_REGULATOR_DIAG -Ishim -I$(COMMON)/include
SRC := $(COMMON)/drivers/regulator/begonia_regulator_diag.c

.PHONY: run clean
run: test_regdiag_audit test_regdiag_normal test_regdiag_stub
	./test_regdiag_audit
	./test_regdiag_normal
	./test_regdiag_stub

test_regdiag_audit: test_regdiag.c $(SRC) shim/linux/*.h shim/linux/regulator/*.h
	$(CC) $(BASE) -DCONFIG_BEGONIA_REGULATOR_AUDIT=1 -o $@ test_regdiag.c $(SRC)

test_regdiag_normal: test_regdiag.c $(SRC) shim/linux/*.h shim/linux/regulator/*.h
	$(CC) $(BASE) -DCONFIG_BEGONIA_REGULATOR_AUDIT=0 -o $@ test_regdiag.c $(SRC)

test_regdiag_stub: test_regdiag_stub.c shim/linux/*.h
	$(CC) -O2 -g -Wall -Wextra -DBEGONIA_HOST_TEST -Ishim -I$(COMMON)/include -o $@ test_regdiag_stub.c

clean:
	rm -f test_regdiag_audit test_regdiag_normal test_regdiag_stub
