#!/bin/bash
# Offline C138 only. No active node injection or charging control.
set -euo pipefail
umask 077
[ "$#" = 5 ] || { echo 'usage: pack-e81.sh STOCK POWER_DIST E81_ADB_BUILD PUBLIC_KEY NEW_OUT' >&2; exit 2; }
self=$(cd "$(dirname "$0")" && pwd)
scripts=$self/../../scripts
stock=$1; d=$2; binaries=$3; public=$4; out=$5
check(){ printf '%s  %s\n' "$1" "$2" | sha256sum --strict -c -; }
check 4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84 "$stock"
check ce445cafb396512dfeb3683ad0177e2dda99e75441cde73ae3d64fede1877183 "$d/../build.info"
check 3e4a1df2777962fb8d7197ab1832285f03e09be71f84b3eaca0000f7046b935d "$d/../patches.sha256"
check 819b2dc0f8822eb485b85bae64ab6f5293dbacdd17dc715fde45abeebe931761 "$d/.config"
check 32150709d151547c51eea3d5654042b0ba0e81dac56fdf13ce7382c35def71f4 "$d/mt6785-begonia.dtb"
check 1fcae42e001fc691b59322d0fac60e6585ca7bafc4351a09e015bead43e6bbd2 "$d/Image"
manifest=$(realpath "$d/../patches.sha256")
(cd "$scripts/.." && sha256sum --quiet --strict -c "$manifest")
(cd "$d" && sha256sum --strict -c ../SHA256SUMS)
for sym in BEGONIA_FG_ACTIVE BEGONIA_E8_LAB BEGONIA_E81_CALIBRATED BEGONIA_TOUCH_HW_ISOLATION BEGONIA_MT6360_OF_ONLY BEGONIA_MT6360_VBUS USB_CONFIGFS_ACM USB_CONFIGFS_F_FS; do
    grep -qx "CONFIG_$sym=y" "$d/.config"
done
mkdir "$out"
python3 -B "$self/ramdisks.py" "$out/ramdisks" "$binaries" "$public" --e81 --challenge-first
f=$out/ramdisks/composite
hash=$(sha256sum "$f/initramfs.cpio.gz" | cut -d' ' -f1)
c='ignore_loglevel loglevel=8 clk_ignore_unused cpuidle.off=1 begonia.diag_level=2 printk.devkmsg=on rdinit=/init usbdiag.timeout=1800 usbdiag.interval=5 usbdiag.fulllog=60 usbdiag.action=poweroff usbdiag.host_timeout=900 usbdiag.proto=3'
python3 -B "$scripts/pack_boot_offline.py" --pack --stock "$stock" --kernel "$d/Image.gz" --dtb "$d/mt6785-begonia.dtb" --ramdisk "$f/initramfs.cpio.gz" --out "$out/image" --mtk-image-gz-dtb --append-cmdline "$c" >"$out/pack.log"
img=("$out"/image/pack_*/boot_EXPERIMENTAL_OFFLINE_ONLY.img)
[ "${#img[@]}" = 1 ]
python3 -B "$scripts/verify_diag_boot_image.py" --image "${img[0]}" --stock "$stock" --kernel-gz "$d/Image.gz" --kernel-image "$d/Image" --dtb "$d/mt6785-begonia.dtb" --initramfs "$f/initramfs.cpio.gz" --expected-ramdisk-sha256 "$hash" --adb-mode composite --adb-bin-dir "$binaries" --adb-public-key "$public" --init "$f/init" --append-cmdline "$c" --profile combined --e81-c138 --challenge-first --json "$out/verify.json" >"$out/verify.log"
sha256sum "${img[0]}"
