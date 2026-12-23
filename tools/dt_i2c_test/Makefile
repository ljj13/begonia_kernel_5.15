# Host-only test for P3-C.21 I2C DT normalization.
COMMON ?= ../../sources/gki/common
LIBFDT := $(COMMON)/scripts/dtc/libfdt
CC ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers -Wno-unused-function -Wno-unused-variable -DBEGONIA_HOST_TEST -DCONFIG_BEGONIA_DT_COMPAT -DCONFIG_BEGONIA_USB_DT_COMPAT -DCONFIG_BEGONIA_DISPLAY_COMPAT -DCONFIG_DRM_SIMPLEDRM -I../dt_compat_test/shim -I$(COMMON)/include -I$(LIBFDT)
FDT_SRCS := $(LIBFDT)/fdt.c $(LIBFDT)/fdt_ro.c $(LIBFDT)/fdt_rw.c $(LIBFDT)/fdt_sw.c $(LIBFDT)/fdt_wip.c $(LIBFDT)/fdt_strerror.c $(LIBFDT)/fdt_addresses.c $(LIBFDT)/fdt_empty_tree.c
SRCS := test_i2c_normalize.c $(COMMON)/drivers/soc/mediatek/begonia_dt_compat.c $(FDT_SRCS)
HEADERS := ../dt_compat_test/shim/linux/*.h ../dt_compat_test/shim/asm/*.h

.PHONY: test run clean
test: run

test_i2c_normalize: $(SRCS) $(HEADERS)
	$(CC) $(CFLAGS) -o $@ $(SRCS)

run: test_i2c_normalize
	./test_i2c_normalize

clean:
	rm -f test_i2c_normalize
