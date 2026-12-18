# SPDX-License-Identifier: GPL-2.0-only
#
# Microtrust TEEI 300 build for the begonia 5.15 tree.  Derived from the
# vendor drivers/misc/mediatek/teei/300/Makefile (GPL-2.0).

subdir-ccflags-y += -I$(src)/common/include
subdir-ccflags-y += -I$(src)/tz_dcih -I$(src)/public -I$(src)/tz_driver/include
# Vendor 4.14 code: keep warnings visible but never let a warning break the
# begonia vendor-target build (tz_driver already carried -Wno-error itself).
subdir-ccflags-y += -Wno-error

obj-$(CONFIG_BEGONIA_TEEI)		+= begonia_teei_dt.o
obj-$(CONFIG_BEGONIA_TEEI)		+= tee/
obj-$(CONFIG_BEGONIA_TEEI)		+= tz_driver/
obj-$(CONFIG_BEGONIA_TEEI_VFS)		+= tz_vfs/
obj-$(CONFIG_BEGONIA_TEEI_VFS)		+= tz_dcih/
obj-$(CONFIG_BEGONIA_TEEI_FP)		+= teei_fp/
obj-$(CONFIG_BEGONIA_TEEI_KEYMASTER)	+= ut_keymaster/
