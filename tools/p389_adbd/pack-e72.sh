#!/bin/bash
# Offline only. Historical profiles extract tooling from Git, not HEAD.
# Inputs: frozen stock boot, dist, ordinary adbd build for that release,
# authorized public key, directory containing the two stock .bin.ihex, new output.
set -euo pipefail
umask 077
profile=current
case ${1:-} in --c88|--c118|--c119|--c131) profile=${1#--}; shift;; esac
[ "$#" = 6 ] || { echo 'usage: pack-e72.sh [--c88|--c118|--c119|--c131] STOCK DIST ADB_BUILD PUBLIC_KEY IHEX_DIR NEW_OUTPUT' >&2; exit 2; }
self=$(cd "$(dirname "$0")" && pwd)
scripts=$self/../../scripts
stock=$1; d=$2; binaries=$3; public=$4; ihex=$5; out=$6
[ "$(sha256sum "$stock" | cut -d' ' -f1)" = 4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84 ]
rd=(); verify=(); expected_boot=
case $profile in
  c88)
    revision=da52f555bcbc08b9149e64173ad5a589c47c910c
    expected_boot=08efb15a616461d1b67bd091085c401c82cb68562329133e8fdc7ceb3d2fd386
    kernel=144fd5cff30a02d18cf2501dceff65df149169d7dbeb8f4bdb5b453933471c87;;
  c118)
    revision=a72ce6d848882214e2d88144041f10c9c8d0e2d6
    expected_boot=e160b2be622067b39a95e416e1a79951853627f6018c4338b02276b734303ce6
    kernel=99d5d6a085bfed1f654ef4aaf8ce567e1042901b7fd8fd88c2502d5c5f1c0bd6
    rd=(--challenge-first); verify=(--e72-c106 --challenge-first);;
  c119)
    revision=70a37cc2df8caac59eb88c45cec37d452a96b714
    expected_boot=ce278fc48e0ff1dd61cd295a1732c8b30a78c4f56e6aec5486272eab78f57f99
    kernel=99c9ff9285668ee357c696611924117feaed6234f925b023eebcfa3234e60a10
    rd=(--challenge-first); verify=(--e72-c119 --challenge-first)
    (cd "$d" && sha256sum --strict -c ../SHA256SUMS)
    grep -Fxq 'profile=touch' "$d/../build.info"
    grep -Fxq 'tree=be34522a2658419c2e9d9224188a72d890eb1d31' "$d/../build.info"
    [ "$(sha256sum "$d/../patches.sha256" | cut -d' ' -f1)" = 401d759fa10de95efdfdbfd8b26d5a8ef05685ffedb8c33c66644dcd5ab27c83 ]
    manifest=$(realpath "$d/../patches.sha256")
    (cd "$scripts/.." && sha256sum --quiet --strict -c "$manifest");;
  c131|current)
    if [ "$profile" = c131 ]; then
    revision=56ab6bb4c70b07dd1c8928453b41bb8e0067c408
    expected_boot=348ec0f1574bfd735e9efb3e9142cd11d4c44daf51809a5fb06206c36ff36788
    kernel=b450426a5587525783b0597970b45b4e7f500ebcca170030376e7e3cb9d3c1de
    rd=(--challenge-first); verify=(--e72-c131 --challenge-first)
    check(){ printf '%s  %s\n' "$1" "$2" | sha256sum --strict -c -; }
    check 4658908ac7fa100160bf3a04e952d7579ed55be057a5a89fcf7d49ef2faf0c45 "$d/../build.info"
    check f2a6643cf194d8e98632bc72036e21c5ce080c49e58f975214c1fc21b8ea0de6 "$d/../patches.sha256"
    else
    kernel=c5eedbcd6b4509955f6efa3cb991a31c50ac94bb0f76a2f3744c908ab372fdd6
    rd=(--challenge-first); verify=(--e72-c137 --challenge-first)
    check(){ printf '%s  %s\n' "$1" "$2" | sha256sum --strict -c -; }
    check 398a00d187bf52cc6511ad4f7023a2d9a58e19ea277d0767b3447539c8b60214 "$d/../build.info"
    check 3e4a1df2777962fb8d7197ab1832285f03e09be71f84b3eaca0000f7046b935d "$d/../patches.sha256"
    fi
    check 6d6a8993cb88af7b7929b24403e1998b61c77c393488a9126743822c8e30252f "$d/.config"
    check 32150709d151547c51eea3d5654042b0ba0e81dac56fdf13ce7382c35def71f4 "$d/mt6785-begonia.dtb"
    manifest=$(realpath "$d/../patches.sha256")
    (cd "$scripts/.." && sha256sum --quiet --strict -c "$manifest")
    (cd "$d" && sha256sum --strict -c ../SHA256SUMS);;
esac
[ "$(sha256sum "$d/Image" | cut -d' ' -f1)" = "$kernel" ]
if [ "$profile" != current ]; then
    tmp=$(mktemp -d); trap 'rm -rf -- "$tmp"' EXIT
    git -C "$scripts/.." archive "$revision" tools/combined_diag_initramfs tools/p389_adbd | tar -x -C "$tmp"
    self=$tmp/tools/p389_adbd
fi
for sym in BEGONIA_E72_PANEL BEGONIA_CSOT_LOCKDOWN FW_LOADER INPUT_EVDEV TOUCHSCREEN_NOVATEK_NVT_TS USB_CONFIGFS_F_FS; do
    grep -qx "CONFIG_$sym=y" "$d/.config"
done
grep -qx '# CONFIG_BEGONIA_TOUCH_ID_ONLY is not set' "$d/.config"
mkdir "$out"
python3 -B "$self/nvt_firmware.py" "$ihex" "$out/firmware"
python3 -B "$self/ramdisks.py" "$out/ramdisks" "$binaries" "$public" --e72-csot "$out/firmware" "${rd[@]}"
f=$out/ramdisks/composite
hash=$(sha256sum "$f/initramfs.cpio.gz" | cut -d' ' -f1)
c='ignore_loglevel loglevel=8 clk_ignore_unused cpuidle.off=1 begonia.diag_level=2 printk.devkmsg=on rdinit=/init usbdiag.timeout=1800 usbdiag.interval=5 usbdiag.fulllog=60 usbdiag.action=poweroff usbdiag.host_timeout=900 usbdiag.proto=3'
python3 -B "$scripts/pack_boot_offline.py" --pack --stock "$stock" --kernel "$d/Image.gz" --dtb "$d/mt6785-begonia.dtb" --ramdisk "$f/initramfs.cpio.gz" --out "$out/image" --mtk-image-gz-dtb --append-cmdline "$c" >"$out/pack.log"
img=("$out"/image/pack_*/boot_EXPERIMENTAL_OFFLINE_ONLY.img)
[ "${#img[@]}" = 1 ]
python3 -B "$scripts/verify_diag_boot_image.py" --image "${img[0]}" --stock "$stock" --kernel-gz "$d/Image.gz" --kernel-image "$d/Image" --dtb "$d/mt6785-begonia.dtb" --initramfs "$f/initramfs.cpio.gz" --expected-ramdisk-sha256 "$hash" --adb-mode composite --adb-bin-dir "$binaries" --adb-public-key "$public" --init "$f/init" --append-cmdline "$c" --profile combined --e72-csot "${verify[@]}" --json "$out/verify.json" >"$out/verify.log"
if [ -n "$expected_boot" ]; then
    printf '%s  %s\n' "$expected_boot" "${img[0]}" | sha256sum -c -
fi
sha256sum "${img[0]}"
