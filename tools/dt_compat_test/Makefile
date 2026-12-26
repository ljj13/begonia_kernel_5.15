# Host test harness for the Begonia legacy DT compatibility layer.
# Usage: make -C tools/dt_compat_test run

COMMON ?= ../../sources/gki/common
LIBFDT := $(COMMON)/scripts/dtc/libfdt
CC ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers -DBEGONIA_HOST_TEST -DCONFIG_BEGONIA_DT_COMPAT -DCONFIG_BEGONIA_USB_DT_COMPAT -DCONFIG_BEGONIA_DISPLAY_COMPAT -DCONFIG_DRM_SIMPLEDRM -DCONFIG_BEGONIA_REGULATOR_SAFE -DCONFIG_BEGONIA_DISPLAY_DT_NATIVE -DCONFIG_TOUCHSCREEN_NOVATEK_NVT_TS -Ishim -I$(COMMON)/include -I$(LIBFDT)

# P3-E.6.1 gate tests: same source compiled with and without the native DT
# normalizer opt-in.  The safe build deliberately does not link
# begonia_display_dt.c, so an accidental reference fails at link time.
SAFE_CFLAGS := -O2 -g -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers -DBEGONIA_HOST_TEST -DCONFIG_BEGONIA_DT_COMPAT -DCONFIG_BEGONIA_USB_DT_COMPAT -DCONFIG_BEGONIA_DISPLAY_COMPAT -DCONFIG_DRM_SIMPLEDRM -Ishim -I$(COMMON)/include -I$(LIBFDT)
TOUCH_OFF_CFLAGS := $(SAFE_CFLAGS) -DBEGONIA_TOUCH_GATE_ONLY -DCONFIG_TOUCHSCREEN_NOVATEK_NVT_TS -DCONFIG_BEGONIA_TOUCH_HW_ISOLATION -Wno-unused-function
NATIVE_CFLAGS := $(SAFE_CFLAGS) -DCONFIG_BEGONIA_DISPLAY_DT_NATIVE
FDT_SRCS := $(LIBFDT)/fdt.c $(LIBFDT)/fdt_ro.c $(LIBFDT)/fdt_rw.c $(LIBFDT)/fdt_sw.c \
	$(LIBFDT)/fdt_wip.c $(LIBFDT)/fdt_strerror.c $(LIBFDT)/fdt_addresses.c \
	$(LIBFDT)/fdt_empty_tree.c
BC_SRCS := $(COMMON)/drivers/soc/mediatek/begonia_dt_compat.c
SRCS := test_dt_compat.c $(BC_SRCS) \
	$(COMMON)/drivers/soc/mediatek/begonia_display_dt.c $(FDT_SRCS)
SAFE_SRCS := test_dashboard_safe.c $(BC_SRCS) $(FDT_SRCS)
NATIVE_SRCS := test_dashboard_safe.c $(BC_SRCS) \
	$(COMMON)/drivers/soc/mediatek/begonia_display_dt.c $(FDT_SRCS)

SHIM_HDRS := shim/linux/*.h shim/asm/*.h
# Retained real phone FDT only; explicit LIVE_DTB wins, missing => BLOCKED 77.
LIVE_DTB ?= $(shell ../../scripts/resolve_retained_fdt.sh 2>/dev/null)

.PHONY: all run run_live run_safe_display clean
all: test_dt_compat

test_dt_compat: $(SRCS) shim/linux/*.h shim/asm/*.h
	$(CC) $(CFLAGS) -o $@ $(SRCS)

run: test_dt_compat
	./test_dt_compat

run_live: test_dt_compat
	@if [ -z "$(LIVE_DTB)" ]; then echo "BLOCKED: retained real live FDT unavailable"; exit 77; fi
	LIVE_DTB="$(LIVE_DTB)" ./test_dt_compat

test_dashboard_safe: $(SAFE_SRCS) $(SHIM_HDRS)
	$(CC) $(SAFE_CFLAGS) -o $@ $(SAFE_SRCS)

test_dashboard_native: $(NATIVE_SRCS) $(SHIM_HDRS)
	$(CC) $(NATIVE_CFLAGS) -o $@ $(NATIVE_SRCS)

run_safe_display: test_dashboard_safe test_dashboard_native
	@if [ -z "$(LIVE_DTB)" ]; then echo "BLOCKED: retained real live FDT unavailable"; exit 77; fi
	LIVE_DTB="$(LIVE_DTB)" ./test_dashboard_safe
	LIVE_DTB="$(LIVE_DTB)" ./test_dashboard_native

test_touch_disabled: test_dt_compat.c $(BC_SRCS) $(FDT_SRCS) $(SHIM_HDRS)
	$(CC) $(TOUCH_OFF_CFLAGS) -o $@ test_dt_compat.c $(BC_SRCS) $(FDT_SRCS)

run_touch_disabled: test_touch_disabled
	./test_touch_disabled

clean:
	rm -f test_dt_compat test_dashboard_safe test_dashboard_native test_touch_disabled
