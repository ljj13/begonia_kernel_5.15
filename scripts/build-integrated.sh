#!/bin/bash
# Build one clean source-tree profile. Never reuse a previous dist.
set -euo pipefail
umask 077
[ $# = 3 ] || { echo 'usage: build-integrated.sh PROFILE GKI_ROOT NEW_OUT' >&2; exit 2; }
case $1 in
  touch) target=p350_e72;;
  display) target=p342_pq;;
  fast) target=p394_fast;;
  power) target=p351_fg;;
  android) target=p352_e9;;
  *) exit 2;;
esac
repo=$(cd "$(dirname "$0")/.." && pwd)
gki=$(realpath "$2"); out=$(realpath -m "$3")
expected=$(sed -n 's/^EXP_TREE=//p' "$repo/scripts/fetch_base.sh")
cd "$gki"
check_tree() {
  test "$(git -C common rev-parse 'HEAD^{tree}')" = "$expected"
  test -z "$(git -C common status --porcelain --untracked-files=all)"
}
check_tree
mkdir "$out"
label=//common:kernel_aarch64_begonia_${target}_dist
printf 'profile=%s\ntarget=%s\ntree=%s\nlto=thin\n' "$1" "$label" "$expected" > "$out/build.info"
python3 -B "$repo/scripts/patch_manifest.py" > "$out/patches.sha256"
tools/bazel run --jobs="${JOBS:-6}" --lto=thin "$label" -- --dist_dir="$out/dist" >"$out/build.log" 2>&1
check_tree
python3 -B "$repo/scripts/patch_manifest.py" --check "$out/patches.sha256"
common/scripts/extract-ikconfig "$out/dist/Image" > "$out/dist/.config"
cd "$out/dist"
grep -qx CONFIG_LTO_CLANG_THIN=y .config
gzip -dc Image.gz | cmp - Image
readelf -h vmlinux | grep -q 'Machine:.*AArch64'
nm vmlinux > ../symbols.txt
sha256sum Image Image.gz mt6785-begonia.dtb vmlinux .config ../build.info ../patches.sha256 > ../SHA256SUMS
cat ../SHA256SUMS
