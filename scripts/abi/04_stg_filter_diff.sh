#!/bin/bash
# Offline KMI ABI comparison, mirroring Kleaf _abi_dump_filtered_stg + abi_stgdiff:
#   1. filter the full STG dump down to the official KMI symbol list
#   2. stgdiff the filtered dump against the official ABI baseline
# Pure static analysis on frozen artifacts; no build, no bazel.
set -u
cd "$(dirname "$0")/../.." || exit 1
mkdir -p logs/abi
STG=sources/gki/prebuilts/kernel-build-tools/linux-x86/bin/stg
STGDIFF=sources/gki/prebuilts/kernel-build-tools/linux-x86/bin/stgdiff
LOCK=logs/abi/.stg_diff.lock

exec 9>"$LOCK"
if ! flock -n 9; then echo "another stg diff holds $LOCK" >&2; exit 3; fi

LAST=$(cat logs/abi/LAST_STG 2>/dev/null)
if [ -z "${LAST:-}" ] || [ ! -s "$LAST" ]; then
  LAST=$(ls -1t logs/abi/begonia_full_*.stg 2>/dev/null | head -1)
fi
[ -s "${LAST:-}" ] || { echo "no full stg dump found" >&2; exit 2; }

TS=$(date +%Y%m%dT%H%M%S)
FILTER=logs/abi/kmi_filter_7032_${TS}.txt
KMI=logs/abi/begonia_kmi_${TS}.stg
LOG=logs/abi/stg_diff_${TS}.log

# 1. KMI filter list: dedup of the 23 [abi_symbol_list] blocks shipped in dist_full
{
  echo "[abi_symbol_list]"
  grep -v '^#' artifacts/dist_full/abi_symbollist \
    | grep -v '^\s*$' \
    | grep -v '^\[abi_symbol_list\]' \
    | sed 's/^[[:space:]]*//; s/[[:space:]]*$//' \
    | sort -u
} > "$FILTER"

{
  echo "start: $(date -Is)"
  echo "full stg: $LAST"
  echo "filter: $FILTER ($(grep -c . "$FILTER") lines)"
  echo "baseline: sources/gki/common/android/abi_gki_aarch64.stg"
} > "$LOG"

# 2. filtered dump
"$STG" --symbols ":$FILTER" --output "${KMI}.part" --stg "$LAST" >> "$LOG" 2>&1
rc=$?
echo "stg filter rc=$rc" >> "$LOG"
if [ $rc -ne 0 ] || [ ! -s "${KMI}.part" ]; then
  echo "FAILED at filter stage (rc=$rc)" >> "$LOG"; exit 1
fi
mv "${KMI}.part" "$KMI"

# 3. diff against the official baseline (plain + short; rc=4 means differences)
"$STGDIFF" --stg sources/gki/common/android/abi_gki_aarch64.stg "$KMI" \
    --format plain --output "logs/abi/abi_diff_plain_${TS}.txt" \
    --format short --output "logs/abi/abi_diff_short_${TS}.txt" >> "$LOG" 2>&1
rc=$?
echo "stgdiff rc=$rc (0=identical, 4=differences)" >> "$LOG"
echo "$KMI" > logs/abi/LAST_KMI_STG
echo "end: $(date -Is)" >> "$LOG"
exit 0
