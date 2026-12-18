# Host test harness for the Begonia legacy DT compatibility layer.
# Usage: make -C tools/dt_compat_test run

COMMON ?= ../../sources/gki/common
LIBFDT := $(COMMON)/scripts/dtc/libfdt
CC ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers -DBEGONIA_HOST_TEST -DCONFIG_BEGONIA_DT_COMPAT -DCONFIG_BEGONIA_USB_DT_COMPAT -DCONFIG_BEGONIA_DISPLAY_COMPAT -DCONFIG_DRM_SIMPLEDRM -Ishim -I$(COMMON)/include -I$(LIBFDT)
SRCS := test_dt_compat.c \
	$(COMMON)/drivers/soc/mediatek/begonia_dt_compat.c \
	$(COMMON)/drivers/soc/mediatek/begonia_display_dt.c \
	$(LIBFDT)/fdt.c $(LIBFDT)/fdt_ro.c $(LIBFDT)/fdt_rw.c $(LIBFDT)/fdt_sw.c \
	$(LIBFDT)/fdt_wip.c $(LIBFDT)/fdt_strerror.c $(LIBFDT)/fdt_addresses.c \
	$(LIBFDT)/fdt_empty_tree.c

.PHONY: all run clean
all: test_dt_compat

test_dt_compat: $(SRCS) shim/linux/*.h shim/asm/*.h
	$(CC) $(CFLAGS) -o $@ $(SRCS)

run: test_dt_compat
	./test_dt_compat

clean:
	rm -f test_dt_compat
