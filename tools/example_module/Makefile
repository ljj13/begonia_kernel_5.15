# SPDX-License-Identifier: GPL-2.0
#
# 仅用于 legacy 路径（Kleaf 的 kernel_module() 或手工 `make M=`）。
# DDK 的 ddk_module() 会自动生成 makefile，不会读本文件。
#
# 手工编外部模块（不在 Kleaf 工作区里时）：
#   make -C <kernel_src_or_dist_headers> M=$PWD modules
# 注意：内核头必须是 bring-up 时用的那棵树的产物（含 Module.symvers），
# 不能拿宿主 /lib/modules/$(uname -r)/build 顶替。

obj-m += gki_probe.o

# 如果本模块依赖"另一个 vendor 模块"导出的符号，必须显式告诉 modpost：
# KBUILD_EXTRA_SYMBOLS += /path/to/other_vendor_module/Module.symvers
