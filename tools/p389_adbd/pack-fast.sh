#!/bin/bash
# Offline C128 composite, explicit known-good build identities; no device tools.
set -euo pipefail
umask 077
[ "$#" = 5 ] || { echo 'usage: pack-fast.sh STOCK INTEGRATED_OUT AOSP_CORE_TGZ HOST_PUBLIC_KEY NEW_OUT' >&2; exit 2; }
self=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$self/../.." && pwd)
stock=$(realpath "$1"); base=$(realpath "$2"); d=$base/dist
out=$(realpath -m "$5")
check(){ printf '%s  %s\n' "$1" "$2" | sha256sum --strict -c -; }
check 4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84 "$stock"
check 94d56f9793e996ac062e80de60524f56ce6f39a2264e4a5113afc22726b34af4 "$base/build.info"
check f2a6643cf194d8e98632bc72036e21c5ce080c49e58f975214c1fc21b8ea0de6 "$base/patches.sha256"
(cd "$repo" && sha256sum --strict --quiet -c "$base/patches.sha256")
(cd "$d" && sha256sum --strict -c ../SHA256SUMS)
check 48444d3792ac626a6542799f589915a702e8f9426408716a7ec0c2ee789a91fb "$d/Image"
check 32150709d151547c51eea3d5654042b0ba0e81dac56fdf13ce7382c35def71f4 "$d/mt6785-begonia.dtb"
check 18c725b106e40b7c93a758b2499eb9e4b57ba14b99e5d8cc9619a87f0a831b43 "$d/.config"
for option in BEGONIA_FASTBOOT_LAB BEGONIA_TOUCH_ID_ONLY RTC_DRV_MT6397 USB_CONFIGFS_ACM USB_CONFIGFS_F_FS LTO_CLANG_THIN; do
  grep -Fxq "CONFIG_$option=y" "$d/.config"
done
! grep -q '^CONFIG_BEGONIA_E72_PANEL=y' "$d/.config" || exit 1
mkdir "$out"
python3 -B "$self/build.py" "$3" "$out/bin" --fast-lab
python3 -B "$self/ramdisks.py" "$out/ramdisks" "$out/bin" "$4" --fast-lab --challenge-first
f=$out/ramdisks/composite
hash=$(sha256sum "$f/initramfs.cpio.gz" | cut -d' ' -f1)
c='ignore_loglevel loglevel=8 clk_ignore_unused cpuidle.off=1 begonia.diag_level=2 printk.devkmsg=on rdinit=/init usbdiag.timeout=1800 usbdiag.interval=5 usbdiag.fulllog=60 usbdiag.action=bootloader usbdiag.host_timeout=900 usbdiag.proto=3'
python3 -B "$repo/scripts/pack_boot_offline.py" --pack --stock "$stock" --kernel "$d/Image.gz" --dtb "$d/mt6785-begonia.dtb" --ramdisk "$f/initramfs.cpio.gz" --out "$out/image" --mtk-image-gz-dtb --append-cmdline "$c" >"$out/pack.log"
img=("$out"/image/pack_*/boot_EXPERIMENTAL_OFFLINE_ONLY.img)
[ "${#img[@]}" = 1 ]
python3 -B "$repo/scripts/verify_diag_boot_image.py" --image "${img[0]}" --stock "$stock" --kernel-gz "$d/Image.gz" --kernel-image "$d/Image" --dtb "$d/mt6785-begonia.dtb" --initramfs "$f/initramfs.cpio.gz" --expected-ramdisk-sha256 "$hash" --adb-mode composite --adb-bin-dir "$out/bin" --adb-public-key "$4" --init "$f/init" --append-cmdline "$c" --profile combined --fast-lab --challenge-first --json "$out/verify.json" >"$out/verify.log"
sha256sum "${img[0]}"
stat -c %s "${img[0]}"
