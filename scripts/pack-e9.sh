#!/bin/bash
# Reconstruct the E9 pre-sign artifact only. No device, signing or AVB mutation.
set -euo pipefail
umask 077
[ $# = 3 ] || { echo 'usage: pack-e9.sh STOCK INTEGRATED_BUILD_ROOT NEW_OUT' >&2; exit 2; }
scripts=$(cd "$(dirname "$0")" && pwd)
stock=$(realpath "$1"); build=$(realpath "$2"); out=$(realpath -m "$3")
d=$build/dist
[ "$(sha256sum "$stock" | cut -d' ' -f1)" = 4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84 ]
grep -Fxq profile=android "$build/build.info"
grep -Fxq target=//common:kernel_aarch64_begonia_p352_e9_dist "$build/build.info"
grep -Fxq "tree=$(sed -n 's/^EXP_TREE=//p' "$scripts/fetch_base.sh")" "$build/build.info"
(cd "$scripts/.." && sha256sum patches/*.patch) | cmp - "$build/patches.sha256"
(cd "$d" && sha256sum --strict -c ../SHA256SUMS)
for sym in BEGONIA_E9_OBS SECURITY_SELINUX LTO_CLANG_THIN; do grep -Fxq "CONFIG_$sym=y" "$d/.config"; done
if grep -Eq '^CONFIG_(BEGONIA_FASTBOOT_LAB|BEGONIA_E72_PANEL)=y' "$d/.config"; then exit 2; fi
mkdir "$out"
cmd='clk_ignore_unused cpuidle.off=1 begonia.diag_level=2'
python3 -B "$scripts/pack_boot_offline.py" --pack --stock "$stock" --kernel "$d/Image.gz" --dtb "$d/mt6785-begonia.dtb" --mtk-image-gz-dtb --out "$out/image" --append-cmdline "$cmd" > "$out/pack.log"
images=("$out"/image/pack_*/boot_EXPERIMENTAL_OFFLINE_ONLY.img)
[ ${#images[@]} = 1 ] && [ -f "${images[0]}" ] || exit 2
python3 -B "$scripts/verify_boot_image.py" --stock "$stock" --image-gz "$d/Image.gz" --dtb "$d/mt6785-begonia.dtb" --image "${images[0]}" --json "$out/verify.json" > "$out/verify.log"
python3 - "$stock" "${images[0]}" "$cmd" "$out/boundary.json" <<'PY'
from pathlib import Path
import hashlib,json,struct,sys
stock,image,extra,report=sys.argv[1:]
s,b=Path(stock).read_bytes(),Path(image).read_bytes()
def sha(data): return hashlib.sha256(data).hexdigest()
def ram(a):
    length=struct.unpack_from('<I',a,8)[0]
    start=2048+((length+2047)//2048)*2048
    return a[start:start+struct.unpack_from('<I',a,16)[0]]
def cmd(a): return (a[64:576]+a[608:1632]).split(b'\0')[0].decode()
if s[-64:-60]!=b'AVBf' or b[-64:-60]==b'AVBf': raise SystemExit('unexpected footer state')
if ram(s)!=ram(b) or sha(ram(b))!='4ccef73958fe3fd21b029efaa95a215e30be4b62ee7416d80dcecb02a47bf2be': raise SystemExit('stock ramdisk mismatch')
if cmd(b)!=cmd(s)+' '+extra: raise SystemExit('cmdline mismatch')
x=dict(sha256=sha(b),bytes=len(b),ramdisk=sha(ram(b)),stock_footer=True,artifact='UNSIGNED_PRE_SIGN_ONLY',flash_allowed=False,verified_boot='NOT_VERIFIED')
Path(report).write_text(json.dumps(x,indent=2)+'\n');print(x)
PY
