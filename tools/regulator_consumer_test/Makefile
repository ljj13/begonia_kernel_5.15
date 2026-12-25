# Host oracle for P4 regulator supply relations (no device operations).
# It recompiles the unmodified common begonia DTS exactly as ci_dts_check.sh
# does, reconciles consumer_map.md with both DTC-decompiled binaries, and
# finally runs the existing regulator diagnostic REGTEST harness.

ROOT ?= $(abspath ../..)
COMMON ?= $(ROOT)/sources/gki/common
EVID ?= $(ROOT)/evidence/p3c28/p4_regulator
BUILD ?= build
# Make predefines CPP as "cc -E"; use a distinct variable so the default is
# literally cpp, matching ci_dts_check.sh, while still overridable.
DTS_CPP ?= cpp
DTC ?= dtc
# Set PYTHON to choose an interpreter; default is the Ubuntu python3.
PYTHON ?= python3

DTS_DIR := $(COMMON)/arch/arm64/boot/dts
BEGONIA_DTS := $(COMMON)/arch/arm64/boot/dts/mediatek/mt6785-begonia.dts
CPPFLAGS_DTS := -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
	-I $(COMMON)/include -I $(DTS_DIR) -I $(DTS_DIR)/mediatek

.PHONY: run dtb clean
run: dtb
	$(PYTHON) test_regulator_consumers.py "$(ROOT)" "$(COMMON)" "$(EVID)" "$(BUILD)/mt6785-begonia.dtb"
	$(MAKE) -C ../regulator_diag_test run
	@echo REGCONSUMERTEST_PASS

# Always rebuild: this is an oracle for the current source tree, not a stale
# cached DTB. No device tree, kernel config, or build artifact is modified.
dtb:
	@mkdir -p "$(BUILD)"
	$(DTS_CPP) $(CPPFLAGS_DTS) "$(BEGONIA_DTS)" -o "$(BUILD)/mt6785-begonia.pp.dts"
	$(DTC) -I dts -O dtb -o "$(BUILD)/mt6785-begonia.dtb" "$(BUILD)/mt6785-begonia.pp.dts"

clean:
	rm -rf "$(BUILD)"
