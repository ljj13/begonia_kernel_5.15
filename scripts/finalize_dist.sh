#!/bin/bash
# finalize_dist.sh — 把 dist 目录补齐为「可离线验证」的完整产物集：
#   Module.symvers / .config 从 bazel-bin 拷入；用 depmod 生成 modules.dep；
#   输出 MANIFEST.txt（路径 大小 sha256）供 P2 验收引用。
# 用法：bash scripts/finalize_dist.sh [DIST_DIR]
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
DIST=${1:-$ROOT/artifacts/dist_begonia}
# 2nd arg: kernel_build target name (default: the normal begonia target).
KBNAME=${2:-kernel_aarch64_begonia}
GKI=$ROOT/sources/gki
KB=$GKI/bazel-bin/common/$KBNAME
CFG=$GKI/bazel-bin/common/${KBNAME}_config/out_dir/.config

say(){ printf '%s\n' "$*"; }
say "=== finalize_dist: $DIST ==="
[ -d "$DIST" ] || { say "FATAL: dist not found"; exit 1; }

if [ -f "$KB/Module.symvers" ]; then
  cp -f "$KB/Module.symvers" "$DIST/Module.symvers" && say "copied Module.symvers ($(stat -c%s "$DIST/Module.symvers") B)"
else
  say "WARN: Module.symvers not found at $KB"
fi
if [ -f "$CFG" ]; then
  cp -f "$CFG" "$DIST/.config" && say "copied .config ($(stat -c%s "$DIST/.config") B, $(wc -l < "$DIST/.config") lines)"
else
  say "WARN: .config not found at $CFG"
fi

# kernel release for depmod
KREL=$(find "$KB" -maxdepth 3 -name kernel.release 2>/dev/null | head -1)
if [ -n "$KREL" ]; then KREL=$(tr -d '\n' < "$KREL"); else KREL=""; fi
if [ -z "$KREL" ] && [ -f "$DIST/Image" ]; then
  KREL=$(grep -a -o -m1 'Linux version [0-9][^ ]*' "$DIST/Image" 2>/dev/null | awk '{print $3}')
fi
say "kernel release: ${KREL:-<unknown>}"

if command -v depmod >/dev/null && [ -n "$KREL" ]; then
  STAGE=$(mktemp -d)
  mkdir -p "$STAGE/lib/modules/$KREL"
  find "$DIST" -maxdepth 1 -name '*.ko' -exec cp {} "$STAGE/lib/modules/$KREL/" \;
  for f in modules.order modules.builtin modules.builtin.modinfo; do
    [ -f "$KB/$f" ] && cp -f "$KB/$f" "$STAGE/lib/modules/$KREL/"
  done
  if depmod -b "$STAGE" "$KREL" 2>"$STAGE/depmod.err"; then
    cp -f "$STAGE/lib/modules/$KREL/modules.dep" "$DIST/modules.dep"
    for f in modules.alias modules.symbols modules.builtin.modinfo; do
      [ -f "$STAGE/lib/modules/$KREL/$f" ] && cp -f "$STAGE/lib/modules/$KREL/$f" "$DIST/$f"
    done
    say "depmod OK: modules.dep $(wc -l < "$DIST/modules.dep") lines"
  else
    say "WARN: depmod failed: $(head -3 "$STAGE/depmod.err")"
  fi
  rm -rf "$STAGE"
else
  say "WARN: depmod 或 kernel release 不可用，跳过 modules.dep"
fi

{ echo "# dist manifest  $(date '+%Y-%m-%d %H:%M:%S')  kernel=${KREL:-unknown}"; } > "$DIST/MANIFEST.txt"
( cd "$DIST" && find . -maxdepth 1 -type f ! -name MANIFEST.txt -printf '%f\t%s\t' -exec sha256sum {} \; 2>/dev/null \
  | awk -F'\t' '{split($3,a," "); printf "%s\t%s\t%s\n", $1, $2, substr(a[1],1,16)}' ) >> "$DIST/MANIFEST.txt"
say "manifest: $(grep -vc '^#' "$DIST/MANIFEST.txt") entries"
say "total files in dist: $(ls -1 "$DIST" | wc -l)"
say "FINALIZE_OK"
