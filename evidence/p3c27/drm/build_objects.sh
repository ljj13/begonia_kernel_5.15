#!/usr/bin/env bash
set -u
export PATH=/home/Fog/projects/begonia-gki-5.15/sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin:/home/Fog/projects/begonia-gki-5.15/sources/gki/build-tools/linux-x86/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
E=/home/Fog/projects/begonia-gki-5.15/evidence/p3c27/drm
cd /home/Fog/projects/begonia-gki-5.15/sources/gki/common
[ -f "$E/build_objects.log" ] && cp "$E/build_objects.log" "$E/build_objects_attempt2_cmdline_only.log"
./scripts/config --file /tmp/drm_mt6785_out/.config -e MTK_IOMMU -e MTK_SMI
make O=/tmp/drm_mt6785_out ARCH=arm64 CC=clang LLVM=1 olddefconfig > "$E/olddefconfig.log" 2>&1 || { cat "$E/olddefconfig.log"; exit 1; }
make O=/tmp/drm_mt6785_out ARCH=arm64 CC=clang LLVM=1 drivers/iommu/mtk_iommu.o drivers/memory/mtk-smi.o V=1 > "$E/build_objects.log" 2>&1
rc=$?
echo "RC=$rc"
tail -30 "$E/build_objects.log"
exit "$rc"
