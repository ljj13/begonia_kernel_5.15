#!/bin/bash
# ci_dts_check.sh — structural DTS/DTB check without a full kernel build.
#
# usage: bash scripts/ci_dts_check.sh <kernel-tree>
set -eu
K=${1:?kernel tree path}
cd "$K"
OUT=${OUT:-$PWD/../dts_out}
mkdir -p "$OUT"

command -v dtc >/dev/null || { echo "FAIL: dtc missing"; exit 1; }

rc=0
for dts in mt6785-begonia.dts mt6785.dts; do
  src="arch/arm64/boot/dts/mediatek/$dts"
  [ -f "$src" ] || { echo "FAIL: $src missing"; rc=1; continue; }

  echo "=== cpp $dts ==="
  if ! cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
        -I include -I arch/arm64/boot/dts -I arch/arm64/boot/dts/mediatek \
        "$src" -o "$OUT/${dts%.dts}.pp.dts" 2>"$OUT/${dts}.cpp.err"; then
    echo "FAIL: cpp failed"; cat "$OUT/${dts}.cpp.err"; rc=1; continue
  fi
  [ -s "$OUT/${dts}.cpp.err" ] && { echo "cpp warnings:"; head -5 "$OUT/${dts}.cpp.err"; }

  echo "=== dtc $dts ==="
  if ! dtc -I dts -O dtb -o "$OUT/${dts%.dts}.dtb" "$OUT/${dts%.dts}.pp.dts" 2>"$OUT/${dts}.dtc.err"; then
    echo "FAIL: dtc failed"; cat "$OUT/${dts}.dtc.err"; rc=1; continue
  fi
  [ -s "$OUT/${dts}.dtc.err" ] && { echo "dtc warnings:"; head -5 "$OUT/${dts}.dtc.err"; }

  sz=$(stat -c %s "$OUT/${dts%.dts}.dtb")
  echo "dtb size: $sz"
  [ "$sz" -gt 5000 ] || { echo "FAIL: dtb suspiciously small"; rc=1; }

  # must contain the pieces this project is about (board dts also carries the PMIC)
  needles="mediatek,mt6785 ufshci mmc0"
  [ "$dts" = "mt6785-begonia.dts" ] && needles="$needles mt6359 11270000"
  for needle in $needles; do
    if grep -qa "$needle" "$OUT/${dts%.dts}.dtb"; then
      echo "  contains: $needle"
    else
      echo "FAIL: $needle not present in $dts dtb"; rc=1
    fi
  done
done

[ "$rc" -eq 0 ] && echo "DTS_CHECK: PASS" || echo "DTS_CHECK: FAILED"
exit "$rc"
