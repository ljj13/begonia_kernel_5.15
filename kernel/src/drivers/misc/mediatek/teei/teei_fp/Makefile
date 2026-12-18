# Copyright (c) 2015-2019, MICROTRUST Incorporated
# All Rights Reserved.
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# version 2 as published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.

obj-$(CONFIG_BEGONIA_TEEI_FP) += fp_func.o
ccflags-y += -D DEBUG_DO -fno-pic

MTK_PLATFORM := $(shell echo $(CONFIG_MTK_PLATFORM) | grep -o "[0-9]\+")
ccflags-y += -D MTK_PLATFORM=$(MTK_PLATFORM)

# begonia: explicit include paths for out-of-tree builds; the parent
# Makefile's subdir-ccflags-y is not inherited by recursive subdir builds.
TEEI_ROOT := $(srctree)/drivers/misc/mediatek/teei
ccflags-y += -I$(TEEI_ROOT)/common/include -I$(TEEI_ROOT)/public -I$(TEEI_ROOT)/tz_driver/include -I$(TEEI_ROOT)/teei_fp
