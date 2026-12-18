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

obj-$(CONFIG_BEGONIA_TEEI_VFS) += tz_dcih.o
obj-$(CONFIG_BEGONIA_TEEI_VFS) += tz_dcih_test.o
ccflags-y += -D DEBUG_DO -fno-pic
# Vendor carried -Werror here; begonia keeps the diagnostic test driver
# warnings-only so it cannot break the vendor target.

# begonia: explicit include paths for out-of-tree builds; the parent
# Makefile's subdir-ccflags-y is not inherited by recursive subdir builds.
TEEI_ROOT := $(srctree)/drivers/misc/mediatek/teei
ccflags-y += -I$(TEEI_ROOT)/common/include -I$(TEEI_ROOT)/public -I$(TEEI_ROOT)/tz_driver/include -I$(TEEI_ROOT)/tz_dcih
