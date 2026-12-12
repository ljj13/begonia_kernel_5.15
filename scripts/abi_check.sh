#!/bin/bash
# P2.31-5 ABI credibility check.
#
# What this script proves:
#   1. stgdiff exit codes are meaningful ONLY when paired with the report body:
#        rc=0 + empty report  -> identical
#        rc=4 + non-empty     -> ABI differences (plain report lists them)
#        anything else        -> tool/usage error, not a verdict
#   2. A real negative sample (STG text mutation and objcopy symbol rename)
#      makes stgdiff return 4, so the tool is not silently passing.
#   3. The r7 Begonia full STG, filtered to the official 7032-symbol KMI list,
#      is compared byte-for-byte and with stgdiff against the official baseline.
#   4. Optionally runs the official Kleaf target //common:kernel_aarch64_abi_diff.
#      A Bazel BUILD success is NOT an ABI pass; the executable's rc is.
#
# This script never writes under sources/gki/common (source or ABI descriptors).
set -uo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
GKI=$ROOT/sources/gki
BIN=$GKI/prebuilts/kernel-build-tools/linux-x86/bin
STG=$BIN/stg
STGDIFF=$BIN/stgdiff
OFFICIAL=$GKI/common/android/abi_gki_aarch64.stg
R7=${R7_DIST:-$ROOT/artifacts/dist_begonia_r7_final}
R7CACHE=${R7_CACHE:-$GKI/out/cache_prev_20261212_r7/fc05eded/common}
STOCK=${STOCK_DIST:-$ROOT/artifacts/dist_full}
EVID=${ABI_EVID:-$ROOT/artifacts/p2_31}
LOGS=${ABI_LOGS:-$ROOT/logs/abi}
TS=${ABI_TS:-$(date +%Y%m%dT%H%M%S)}
RUN_OFFICIAL=${RUN_OFFICIAL:-0}
mkdir -p "$EVID" "$LOGS"
SUMMARY=$EVID/summary_$TS.tsv
printf 'case\trc\treport_bytes\tverdict\treport\n' > "$SUMMARY"

die() { echo "FATAL: $*" >&2; exit 2; }
note() { echo "[$(date +%H:%M:%S)] $*"; }

verdict() { # rc size
  local rc=$1 size=$2
  if   [ "$rc" = 0 ] && [ "$size" = 0 ]; then echo IDENTICAL
  elif [ "$rc" = 4 ] && [ "$size" -gt 0 ]; then echo DIFFERENCES
  elif [ "$rc" = 0 ] && [ "$size" -gt 0 ]; then echo ANOMALY_RC0_NONEMPTY_REPORT
  elif [ "$rc" = 4 ] && [ "$size" = 0 ]; then echo ANOMALY_RC4_EMPTY_REPORT
  else echo TOOL_ERROR
  fi
}
record() { # case rc report
  local case=$1 rc=$2 report=$3 size verdict_s
  if [ -f "$report" ]; then size=$(stat -c%s "$report"); else size=0; fi
  verdict_s=$(verdict "$rc" "$size")
  printf '%s\t%s\t%s\t%s\t%s\n' "$case" "$rc" "$size" "$verdict_s" "$report" >> "$SUMMARY"
  note "$case rc=$rc report=${size}B verdict=$verdict_s"
}

[ -x "$STG" ] || die "missing $STG"
[ -x "$STGDIFF" ] || die "missing $STGDIFF"
[ -s "$OFFICIAL" ] || die "missing official STG $OFFICIAL"

# ---------------------------------------------------------------- tool identity
TOOLS=$EVID/tools_$TS.txt
{
  echo "date: $(date -Is)"
  echo "kernel HEAD: $(git -C "$GKI" rev-parse HEAD 2>/dev/null || echo unknown)"
  echo "branch: $(git -C "$GKI" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
  for t in "$STG" "$STGDIFF"; do
    echo "tool: $t"
    echo "  size: $(stat -c%s "$t") sha256: $(sha256sum "$t" | cut -d' ' -f1)"
    echo "  buildid: $(readelf -n "$t" 2>/dev/null | awk '/Build ID/{print $3; exit}')"
  done
  echo "official_stg: $OFFICIAL"
  echo "  size: $(stat -c%s "$OFFICIAL") sha256: $(sha256sum "$OFFICIAL" | cut -d' ' -f1)"
} > "$TOOLS"
note "tool identity -> $TOOLS"

# ---------------------------------------------------------------- positive test
POS=$EVID/selftest_positive_$TS.report
"$STGDIFF" --stg "$OFFICIAL" "$OFFICIAL" --format plain --output "$POS" >"$POS.stdout" 2>&1
record positive_same_stg $? "$POS"

# ---------------------------------------------------------------- negative 1: STG size mutation
NEG_SIZE=/tmp/abi_neg_size_$TS.stg
if ! grep -q -m1 'bytesize: 40' "$OFFICIAL"; then die "no bytesize: 40 anchor in official STG"; fi
sed '0,/bytesize: 40/s//bytesize: 41/' "$OFFICIAL" > "$NEG_SIZE"
cmp -s "$OFFICIAL" "$NEG_SIZE" && die "negative STG mutation did not change bytes"
NEG_SIZE_REPORT=$EVID/selftest_neg_bytesize_$TS.report
"$STGDIFF" --stg "$OFFICIAL" "$NEG_SIZE" --format plain --output "$NEG_SIZE_REPORT" >"$NEG_SIZE_REPORT.stdout" 2>&1
record negative_stg_bytesize $? "$NEG_SIZE_REPORT"

# ---------------------------------------------------------------- negative 2: remove one interface symbol
SYM_ID=$(awk '/^elf_symbol \{/{f=1} f && /^  id:/{print $2; exit}' "$OFFICIAL")
[ -n "${SYM_ID:-}" ] || die "cannot find first elf_symbol id"
NEG_SYM=/tmp/abi_neg_sym_$TS.stg
awk -v s="$SYM_ID" '
  /^interface \{/ {inif=1}
  inif && /^\}/ {inif=0}
  inif && $1=="symbol_id:" && $2==s {next}
  {print}
' "$OFFICIAL" > "$NEG_SYM"
! cmp -s "$OFFICIAL" "$NEG_SYM" || die "negative symbol removal changed nothing"
NEG_SYM_REPORT=$EVID/selftest_neg_sym_$TS.report
"$STGDIFF" --stg "$OFFICIAL" "$NEG_SYM" --format plain --output "$NEG_SYM_REPORT" >"$NEG_SYM_REPORT.stdout" 2>&1
record negative_remove_symbol $? "$NEG_SYM_REPORT"

# ---------------------------------------------------------------- negative 3: objcopy rename in vmlinux
OBJCOPY=$(find "$GKI/prebuilts/clang/host/linux-x86" -path '*/bin/llvm-objcopy' -type f 2>/dev/null | head -1)
[ -x "${OBJCOPY:-}" ] || die "no llvm-objcopy (GNU objcopy cannot read aarch64 here)"
[ -s "$R7/vmlinux" ] || die "missing r7 vmlinux: $R7/vmlinux"
NEGV=/tmp/vmlinux_abi_neg_$TS
cp --reflink=auto "$R7/vmlinux" "$NEGV" 2>/dev/null || cp "$R7/vmlinux" "$NEGV"
"$OBJCOPY" --redefine-sym module_layout=module_layout_abi_neg "$NEGV" || die "llvm-objcopy rename failed"
readelf -s "$NEGV" 2>/dev/null | grep -q module_layout_abi_neg || die "renamed symbol absent after objcopy"
ORIG_VSTG=${ORIG_VMLINUX_STG:-$(ls -1t "$LOGS"/r7_vmlinux_orig_*.stg 2>/dev/null | head -1)}
if [ -z "${ORIG_VSTG:-}" ] || [ ! -s "$ORIG_VSTG" ]; then
  ORIG_VSTG=$LOGS/r7_vmlinux_orig_$TS.stg
  "$STG" --abi --output "$ORIG_VSTG" --elf "$R7/vmlinux" >"$LOGS/r7_vmlinux_orig_$TS.stdout" 2>&1 || die "stg orig vmlinux failed"
fi
NEG_VSTG=$LOGS/r7_vmlinux_neg_objcopy_$TS.stg
"$STG" --abi --output "$NEG_VSTG" --elf "$NEGV" >"$LOGS/r7_vmlinux_neg_objcopy_$TS.stdout" 2>&1 || die "stg neg vmlinux failed"
OBJ_REPORT=$EVID/selftest_neg_objcopy_$TS.report
"$STGDIFF" --stg "$ORIG_VSTG" "$NEG_VSTG" --format plain --output "$OBJ_REPORT" >"$OBJ_REPORT.stdout" 2>&1
record negative_objcopy_symbol $? "$OBJ_REPORT"

# ---------------------------------------------------------------- r7 full STG
FULL=${FULL_STG:-$(ls -1t "$LOGS"/r7_full_*.stg 2>/dev/null | head -1)}
if [ -z "${FULL:-}" ] || [ ! -s "$FULL" ]; then
  [ -d "$R7" ] || die "missing r7 dist $R7"
  [ -d "$R7CACHE" ] || die "missing r7 unstripped cache $R7CACHE"
  MODLIST=/tmp/r7_modules_$TS.txt
  : > "$MODLIST"
  for ko in "$R7"/*.ko; do
    b=$(basename "$ko")
    f=$(find "$R7CACHE" -name "$b" -type f | head -1)
    [ -n "$f" ] || die "no unstripped module for $b under $R7CACHE"
    echo "$f" >> "$MODLIST"
  done
  note "r7 modules=$(wc -l < "$MODLIST")"
  FULL=$LOGS/r7_full_$TS.stg
  "$STG" --abi --output "$FULL.part" --elf "$R7/vmlinux" $(cat "$MODLIST") >"$LOGS/r7_full_$TS.stdout" 2>&1 || die "stg r7 full failed"
  mv "$FULL.part" "$FULL"
fi
note "r7 full STG=$FULL size=$(stat -c%s "$FULL")"

# ---------------------------------------------------------------- KMI filter
FILTER=$EVID/kmi_filter_$TS.txt
{
  echo "[abi_symbol_list]"
  grep -v '^#' "$STOCK/abi_symbollist" \
    | grep -v '^[[:space:]]*$' \
    | grep -v '^\[abi_symbol_list\]' \
    | sed 's/^[[:space:]]*//; s/[[:space:]]*$//' \
    | sort -u
} > "$FILTER"
KMI=$LOGS/r7_kmi_$TS.stg
"$STG" --symbols ":$FILTER" --output "$KMI.part" --stg "$FULL" >"$LOGS/r7_filter_$TS.stdout" 2>&1 || die "stg KMI filter failed"
mv "$KMI.part" "$KMI"
note "r7 KMI STG=$KMI size=$(stat -c%s "$KMI")"

KMI_PLAIN=$EVID/r7_kmi_vs_official_$TS.plain
KMI_SHORT=$EVID/r7_kmi_vs_official_$TS.short
"$STGDIFF" --stg "$OFFICIAL" "$KMI" --format plain --output "$KMI_PLAIN" --format short --output "$KMI_SHORT" >"$LOGS/r7_kmi_vs_official_$TS.stdout" 2>&1
record r7_kmi_vs_official $? "$KMI_PLAIN"
if cmp -s "$OFFICIAL" "$KMI"; then
  echo "byte_identical=true" > "$EVID/r7_kmi_identity_$TS.txt"
else
  echo "byte_identical=false" > "$EVID/r7_kmi_identity_$TS.txt"
fi
sha256sum "$OFFICIAL" "$KMI" >> "$EVID/r7_kmi_identity_$TS.txt"

# ---------------------------------------------------------------- symbol sets
STOCK_STG=${STOCK_STG:-$(ls -1t "$LOGS"/stock_full_*.stg 2>/dev/null | head -1)}
if [ -n "${STOCK_STG:-}" ] && [ -s "$STOCK_STG" ]; then
  names() {
    awk '/^elf_symbol \{/{f=1;next} f && /^  name: /{l=$0; sub(/^  name: "/,"",l); sub(/"$/,"",l); print l; f=0; next} f && /^\}/{f=0}' "$1" | sort -u
  }
  names "$FULL" > "$EVID/r7_symbol_names_$TS.txt"
  names "$STOCK_STG" > "$EVID/stock_symbol_names_$TS.txt"
  comm -23 "$EVID/r7_symbol_names_$TS.txt" "$EVID/stock_symbol_names_$TS.txt" > "$EVID/r7_added_vs_stock_$TS.txt"
  comm -13 "$EVID/r7_symbol_names_$TS.txt" "$EVID/stock_symbol_names_$TS.txt" > "$EVID/r7_removed_vs_stock_$TS.txt"
  note "symbols added_vs_stock=$(wc -l < "$EVID/r7_added_vs_stock_$TS.txt") removed_vs_stock=$(wc -l < "$EVID/r7_removed_vs_stock_$TS.txt")"
else
  note "no stock full STG; symbol-set delta skipped (KMI diff above is authoritative)"
fi

# ---------------------------------------------------------------- official target
# Measured 2026-12-13: this target passes analysis then starts a full
# kernel_aarch64 rebuild. Under the 16 GB guest budget it must not run
# concurrently with another build; require an explicit opt-in.
if [ "$RUN_OFFICIAL" = 1 ] && [ "${ALLOW_FULL_REBUILD:-0}" = 1 ]; then
  OLOG=$LOGS/official_abi_target_$TS.log
  note "running official //common:kernel_aarch64_abi_diff; this triggers a FULL kernel_aarch64 rebuild and must own the workspace"
  ( cd "$GKI" && ./tools/bazel run --config=local --lto=thin --jobs=6 //common:kernel_aarch64_abi_diff ) >"$OLOG" 2>&1
  ORC=$?
  OREPORT=$(find -L "$GKI/bazel-bin/common" -maxdepth 5 -type f \( -name 'abi.report' -o -name 'abi_diff*' \) 2>/dev/null | head -1)
  if [ -n "${OREPORT:-}" ] && [ -s "$OREPORT" ]; then cp "$OREPORT" "$EVID/official_abi_report_$TS.txt"; ORSIZE=$(stat -c%s "$OREPORT"); else ORSIZE=0; fi
  case "$ORC" in
    0) OV=PASS_IDENTICAL ;;
    4) OV=FAIL_DIFFERENCES ;;
    137|143) OV=ABORTED_SIGNAL ;;
    *) OV=BUILD_OR_TOOL_FAILURE ;;
  esac
  printf 'official_abi_diff\t%s\t%s\t%s\t%s\n' "$ORC" "$ORSIZE" "$OV" "$OLOG" >> "$SUMMARY"
  note "official target rc=$ORC verdict=$OV log=$OLOG"
elif [ "$RUN_OFFICIAL" = 1 ]; then
  printf 'official_abi_diff\tNA\t0\tSKIPPED_REQUIRES_ALLOW_FULL_REBUILD_16GB\t-\n' >> "$SUMMARY"
  note "RUN_OFFICIAL=1 but ALLOW_FULL_REBUILD!=1: skipped (official target triggers a full kernel rebuild; 16 GB budget + exclusive workspace)"
else
  printf 'official_abi_diff\tNA\t0\tSKIPPED_set_RUN_OFFICIAL_1\t-\n' >> "$SUMMARY"
fi

note "summary -> $SUMMARY"
cat "$SUMMARY"
