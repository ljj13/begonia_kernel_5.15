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
