#!/bin/bash
# Offline only. Inputs: frozen stock boot, C88 dist, ordinary adbd build,
# authorized public key, directory containing the two stock .bin.ihex, new output.
set -euo pipefail
umask 077
[ "$#" = 6 ] || { echo 'usage: pack-e72.sh STOCK DIST ADB_BUILD PUBLIC_KEY IHEX_DIR NEW_OUTPUT' >&2; exit 2; }
self=$(cd "$(dirname "$0")" && pwd)
scripts=$self/../../scripts
stock=$1; d=$2; binaries=$3; public=$4; ihex=$5; out=$6
[ "$(sha256sum "$stock" | cut -d' ' -f1)" = 4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84 ]
[ "$(sha256sum "$d/Image" | cut -d' ' -f1)" = 144fd5cff30a02d18cf2501dceff65df149169d7dbeb8f4bdb5b453933471c87 ]
for sym in BEGONIA_E72_PANEL BEGONIA_CSOT_LOCKDOWN FW_LOADER INPUT_EVDEV TOUCHSCREEN_NOVATEK_NVT_TS USB_CONFIGFS_F_FS; do
    grep -qx "CONFIG_$sym=y" "$d/.config"
done
grep -qx '# CONFIG_BEGONIA_TOUCH_ID_ONLY is not set' "$d/.config"
mkdir "$out"
python3 -B "$self/nvt_firmware.py" "$ihex" "$out/firmware"
python3 -B "$self/ramdisks.py" "$out/ramdisks" "$binaries" "$public" --e72-csot "$out/firmware"
f=$out/ramdisks/composite
hash=$(sha256sum "$f/initramfs.cpio.gz" | cut -d' ' -f1)
c='ignore_loglevel loglevel=8 clk_ignore_unused cpuidle.off=1 begonia.diag_level=2 printk.devkmsg=on rdinit=/init usbdiag.timeout=1800 usbdiag.interval=5 usbdiag.fulllog=60 usbdiag.action=poweroff usbdiag.host_timeout=900 usbdiag.proto=3'
python3 -B "$scripts/pack_boot_offline.py" --pack --stock "$stock" --kernel "$d/Image.gz" --dtb "$d/mt6785-begonia.dtb" --ramdisk "$f/initramfs.cpio.gz" --out "$out/image" --mtk-image-gz-dtb --append-cmdline "$c" >"$out/pack.log"
img=("$out"/image/pack_*/boot_EXPERIMENTAL_OFFLINE_ONLY.img)
[ "${#img[@]}" = 1 ]
python3 -B "$scripts/verify_diag_boot_image.py" --image "${img[0]}" --stock "$stock" --kernel-gz "$d/Image.gz" --kernel-image "$d/Image" --dtb "$d/mt6785-begonia.dtb" --initramfs "$f/initramfs.cpio.gz" --expected-ramdisk-sha256 "$hash" --adb-mode composite --adb-bin-dir "$binaries" --adb-public-key "$public" --init "$f/init" --append-cmdline "$c" --profile combined --e72-csot --json "$out/verify.json" >"$out/verify.log"
sha256sum "${img[0]}"
