#!/bin/bash
# External build only. Never load the module or alter the source fixture.
set -euo pipefail
[ $# = 4 ] || { echo 'usage: module.sh GKI_ROOT INTEGRATED_OUT MIDGARD NEW_OUT' >&2; exit 2; }
lab=$(cd "$(dirname "$0")" && pwd)
g=$(realpath "$1"); base=$(realpath "$2"); src=$(realpath "$3"); dst=$(realpath -m "$4")
mkdir "$dst"
o=$dst/out; m=$dst/midgard; mkdir "$o"
(cd "$base/dist" && sha256sum --strict --quiet -c ../SHA256SUMS)
check(){
  grep -Fxq "tree=$(git -C "$g/common" rev-parse 'HEAD^{tree}')" "$base/build.info"
  test -z "$(git -C "$g/common" status --porcelain)"
}
check
release=$(modinfo -F vermagic "$base/dist/8021q.ko")
version=${release%% *}
[[ $version =~ ^5\.15\.[0-9]+[-a-zA-Z0-9._+]*$ ]]
grep -aFq "Linux version $version (" "$base/dist/Image"
sym=("$base"/dist/kernel_aarch64_begonia_*_Module.symvers)
[ ${#sym[@]} = 1 ] && test -s "${sym[0]}" || exit 2
export PATH="$g/prebuilts/clang/host/linux-x86/clang-r487747c/bin:$PATH"
python3 "$lab/build.py" --prepare-only "$src" "$o" "$m"
cp "$base/dist/.config" "$o/.config"
args=(-C "$g/common" O="$o" PAHOLE="$g/prebuilts/kernel-build-tools/linux-x86/bin/pahole" ARCH=arm64 LLVM=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- -j4)
args+=(KERNELRELEASE="$version")
make "${args[@]}" olddefconfig modules_prepare > "$dst/prepare.log" 2>&1
cmp "$base/dist/.config" "$o/.config"
cp "${sym[0]}" "$o/Module.symvers"
ln -s "$base/dist/vmlinux" "$o/vmlinux"
make "${args[@]}" M="$m" CONFIG_MTK_PLATFORM=mt6785 CONFIG_MALI_MIDGARD=m KCFLAGS="-I$lab" modules > "$dst/modules.log" 2>&1
check
readelf -h "$m/mali_kbase.ko" | grep 'Machine:.*AArch64'
test "$(modinfo -F vermagic "$m/mali_kbase.ko")" = "$release"
modprobe --show-modversions "$m/mali_kbase.ko" > "$dst/imports.tsv"
python3 - "$dst/imports.tsv" "$o/Module.symvers" <<'PY'
import sys
def entries(p):
    with open(p) as f:
        for line in f:
            crc, name, *_ = line.split()
            yield name, int(crc, 16)
imports = dict(entries(sys.argv[1]))
exports = dict(entries(sys.argv[2]))
bad = [name for name, crc in imports.items() if exports.get(name) != crc]
if 'module_layout' not in imports or bad:
    raise SystemExit('module version mismatch: '+str(bad))
print('verified versioned imports:', len(imports))
PY
sha256sum "$m/mali_kbase.ko" "$o/Module.symvers" "$o/.config"
