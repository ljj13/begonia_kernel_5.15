#!/bin/bash
# Rebuild the tiny QEMU-only arm64 smoke initramfs after the historical
# artifacts/p3c25_qemu_smoke_initramfs was removed by cleanup.
# Offline only; no device or fastboot operation.
set -euo pipefail
WS=$(cd "$(dirname "$0")/.." && pwd)
SRC="$WS/tools/qemu_smoke_initramfs"
CC=${CROSS_COMPILE:-aarch64-linux-gnu-}gcc
OUT=${OUTDIR:-$WS/artifacts/qemu_smoke_initramfs_$(date -u +%Y%m%d_%H%M%S)}
if [ -e "$OUT/initramfs.cpio.gz" ]; then
  echo "REFUSE existing initramfs: $OUT" >&2
  exit 3
fi
mkdir -p "$OUT/stage"
command -v "$CC" >/dev/null || { echo "missing cross compiler: $CC" >&2; exit 2; }
"$CC" -O2 -Wall -Wextra -static -s -o "$OUT/stage/init" "$SRC/init.c"
"$CC" -O2 -Wall -Wextra -static -s -o "$OUT/stage/qtest" "$SRC/qtest.c"
python3 "$SRC/mk_initramfs.py" --init "$OUT/stage/init" --qtest "$OUT/stage/qtest" \
  --out "$OUT/initramfs.cpio.gz"
(cd "$OUT" && sha256sum initramfs.cpio.gz > SHA256SUMS.txt)
echo "QEMU_INITRAMFS_READY=$OUT/initramfs.cpio.gz"
