#!/bin/bash
# Offline ABI dump (Full STG) for the Begonia GKI-derived kernel.
# Mirrors Kleaf _abi_dump_full_stg: stg --output <out> --elf vmlinux <all unstripped .ko>
# No build, no bazel; static analysis of existing artifacts only.
#
# Concurrency rules (after the 2026-12-12 double-writer incident):
#   * exclusive flock so two invocations can never share one dump
#   * output name carries a timestamp; never reuse a fixed filename
#   * writes go to <out>.part and are renamed to <out> only on success
set -u
cd "$(dirname "$0")/../.." || exit 1   # repo root
mkdir -p logs/abi
STG=sources/gki/prebuilts/kernel-build-tools/linux-x86/bin/stg
UNSTRIPPED=sources/gki/bazel-bin/common/kernel_aarch64_begonia/unstripped
LOCK=logs/abi/.stg_dump.lock

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "another stg dump already holds $LOCK - refusing to run in parallel" >&2
  exit 3
fi

TS=$(date +%Y%m%dT%H%M%S)
OUT=logs/abi/begonia_full_${TS}.stg
TMP=${OUT}.part
LOG=logs/abi/stg_full_${TS}.log

{
  echo "start: $(date -Is)"
  echo "pid: $$"
  echo "elf count: $(find "$UNSTRIPPED" -name '*.ko' | wc -l) ko + vmlinux"
  echo "cmd: $STG --output $TMP --elf artifacts/dist_begonia/vmlinux <unstripped ko>"
} > "$LOG"

# shellcheck disable=SC2046
"$STG" --output "$TMP" --elf artifacts/dist_begonia/vmlinux \
    $(find "$UNSTRIPPED" -name '*.ko' | sort) >> "$LOG" 2>&1
rc=$?
echo "EXIT=$rc" >> "$LOG"
if [ $rc -eq 0 ] && [ -s "$TMP" ]; then
  mv "$TMP" "$OUT"
  echo "$OUT" > logs/abi/LAST_STG
  echo "wrote $OUT ($(stat -c%s "$OUT") bytes)" >> "$LOG"
else
  echo "FAILED rc=$rc, keeping $TMP for inspection" >> "$LOG"
fi
echo "end: $(date -Is)" >> "$LOG"
exit $rc
