#!/bin/bash
# Begonia GKI 5.15 — 逐位可复现性实验（固定模块签名密钥）
#
# 用法：
#   bash scripts/build_repro.sh <tag>            # 构建 + 记录哈希
#   bash scripts/build_repro.sh <tag> --clean    # 先 tools/bazel clean 再构建
#
# 说明：
#   - 目标 //repro:kernel_aarch64_repro 是 additive 目标（见 sources/gki/repro/BUILD.bazel），
#     复制官方 kernel_aarch64 的全部属性，仅固定 module_signing_key。
#   - 默认 --lto=thin（可复现性与 LTO 模式无关，thin 快 10 倍）；可用 LTO=full 覆盖。
#   - 不修改任何上游文件；不刷机；不联网。
set -o pipefail

WS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GKI="$WS/sources/gki"
TAG="${1:-run}"
CLEAN="${2:-}"
TS="$(date +%Y%m%d_%H%M%S)"
LOG="$WS/logs/repro_${TAG}_${TS}.log"
OUT="$WS/logs/repro_${TAG}_${TS}.txt"
LTO="${LTO:-thin}"
JOBS="${JOBS:-8}"

cd "$GKI" || { echo "no $GKI"; exit 2; }

{
  echo "=== repro build tag=$TAG ts=$TS lto=$LTO jobs=$JOBS clean=${CLEAN:-no} ==="
  echo "date: $(date -Is)"
  echo "common HEAD: $(git -C common rev-parse HEAD 2>/dev/null)"
  echo "common status: $(git -C common status --porcelain 2>/dev/null | wc -l) dirty files"
  echo "signing key: $(sha256sum repro/certs/signing_key.pem | cut -d' ' -f1)"
  echo "signing cert: $(openssl x509 -in repro/certs/cert.pem -noout -fingerprint -sha256 2>/dev/null)"
} | tee "$LOG"

if [ "$CLEAN" = "--clean" ]; then
  echo "--- tools/bazel clean ---" | tee -a "$LOG"
  tools/bazel clean 2>&1 | tail -3 | tee -a "$LOG"
fi

echo "--- build //repro:kernel_aarch64_repro ---" | tee -a "$LOG"
START=$(date +%s)
tools/bazel build \
  --lto="$LTO" \
  --jobs="$JOBS" --make_jobs="$JOBS" \
  --config=local --cache_dir="$GKI/out/cache" \
  //repro:kernel_aarch64_repro 2>&1 | tee -a "$LOG" | tail -25
RC=${PIPESTATUS[0]}
END=$(date +%s)
echo "bazel_rc=$RC elapsed=$((END-START))s" | tee -a "$LOG"

BIN="$GKI/bazel-bin/repro/kernel_aarch64_repro"
{
  echo "=== artifacts ($BIN) ==="
  for f in vmlinux Image Image.gz Image.lz4 System.map Module.symvers vmlinux.symvers modules.builtin certs/signing_key.x509; do
    if [ -f "$BIN/$f" ]; then
      printf '%-28s %12s  %s\n' "$f" "$(stat -c%s "$BIN/$f")" "$(sha256sum "$BIN/$f" | cut -d' ' -f1)"
    else
      printf '%-28s %12s  %s\n' "$f" "MISSING" "-"
    fi
  done
  echo "=== .config ==="
  CFG=$(find "$GKI/out" -path '*repro*' -name '.config' 2>/dev/null | head -1)
  if [ -n "$CFG" ]; then
    echo "config_path=$CFG size=$(stat -c%s "$CFG") sha256=$(sha256sum "$CFG" | cut -d' ' -f1)"
    grep -E '^CONFIG_MODULE_SIG_KEY=|^CONFIG_MODULE_SIG=|^CONFIG_LTO_CLANG' "$CFG"
  fi
  echo "=== .ko count ==="
  find "$BIN" -name '*.ko' 2>/dev/null | wc -l
} | tee -a "$LOG" | tee "$OUT"

echo "REPRO_DONE rc=$RC log=$LOG hashes=$OUT"
exit "$RC"
