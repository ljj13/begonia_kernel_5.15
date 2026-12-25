# Host tests for the begonia kbase MFG power-control / frequency stubs (P5).
#
# Unit under test: the real midgard file
#   platform/mtk_platform_common/mtk_vendor_stubs_5_15.c
# compiled on the host against a minimal shim of the kernel headers it uses.
# MIDGARD must point at the kbase Midgard tree (the Kbuild M= directory).
MIDGARD ?= /home/Fog/projects/kbase_attempt/midgard
CC ?= gcc
BASE := -O2 -g -Wall -Wextra -Wno-unused-parameter -DBEGONIA_HOST_TEST -Ishim
SRC := $(MIDGARD)/platform/mtk_platform_common/mtk_vendor_stubs_5_15.c
SHIM := $(wildcard shim/linux/*)

.PHONY: run clean
run: test_gpu
	./test_gpu

test_gpu: test_gpu.c $(SRC) $(SHIM)
	$(CC) $(BASE) -o $@ test_gpu.c $(SRC)

clean:
	rm -f test_gpu
