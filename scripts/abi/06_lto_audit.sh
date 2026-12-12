#!/usr/bin/env bash
# P2.16 step 5: freeze the Full-LTO reproducibility evidence (read-only, no build).
# Answers: which trees/artifacts are full-LTO, is there any per-artifact hash attestation,
# and does ANY begonia (device) full-LTO artifact / certificate / hash record exist?
set -u
cd "$(dirname "$0")/../.." || exit 1
TS=$(date +%Y%m%dT%H%M%S)
OUT="logs/abi/lto_audit_${TS}.txt"
mkdir -p logs/abi
exec > >(tee "$OUT") 2>&1

echo "LTO audit  $TS  repo=$(pwd)"
echo

echo "== [1] every *.config in artifacts/ and their LTO mode =="
printf '%-40s %-8s %-12s %-12s %s\n' FILE LTO CLANG_FULL CLANG_THIN TRIM_KSYMS
for f in $(ls artifacts/*.config artifacts/dist/*/.config artifacts/dist_begonia/.config 2>/dev/null | sort -u); do
  full=$(grep -c '^CONFIG_LTO_CLANG_FULL=y' "$f")
  thin=$(grep -c '^CONFIG_LTO_CLANG_THIN=y' "$f")
  trim=$(grep -c '^CONFIG_TRIM_UNUSED_KSYMS=y' "$f")
  lto=$(grep -c '^CONFIG_LTO=y' "$f")
  printf '%-40s %-8s %-12s %-12s %s\n' "$f" "$lto" "$full" "$thin" "$trim"
done
echo

echo "== [2] official GKI full-LTO attestation material =="
for p in configs/artifacts_sha256_20261113_013415.txt logs/build_20261113_010911.log artifacts/certs; do
  if [ -e "$p" ]; then echo "PRESENT  $p  ($(du -sh "$p" | cut -f1))"; else echo "ABSENT   $p"; fi
done
if [ -f configs/artifacts_sha256_20261113_013415.txt ]; then
  echo "  hash entries: $(wc -l < configs/artifacts_sha256_20261113_013415.txt)"
  grep -E 'vmlinux|Image$|Image\.gz$' configs/artifacts_sha256_20261113_013415.txt | sed 's/^/  /'
fi
if [ -d artifacts/certs ]; then
  echo "  certs: $(ls artifacts/certs | tr '\n' ' ')"
fi
echo

echo "== [3] any begonia/device full-LTO artifact? (config + product + log evidence) =="
found=0
for f in $(ls artifacts/*.config 2>/dev/null); do
  if grep -q '^CONFIG_LTO_CLANG_FULL=y' "$f"; then
    case "$f" in
      *dist_full*|*official*) echo "  official full-LTO config: $f" ;;
      *) echo "  DEVICE full-LTO config: $f"; found=1 ;;
    esac
  fi
done
for d in artifacts/dist_begonia artifacts/dist_thin artifacts/dist_thin_clean artifacts/dist_thin_clean2; do
  [ -d "$d" ] || continue
  echo "  $d: $(ls "$d" | wc -l) files, staged=$(ls "$d"/*.staged 2>/dev/null | wc -l), certs=$([ -d "$d/certs" ] && ls "$d/certs" | wc -l || echo 0)"
done
echo "  begonia full-LTO build logs mentioning FULL:"
grep -l 'LTO_CLANG_FULL\|LTO 模式: 官方默认' logs/*.log 2>/dev/null | while read -r l; do
  echo "    $l: $(grep -m1 -E 'LTO 模式|LTO_CLANG_FULL' "$l")"
done
[ "$found" -eq 0 ] && echo "  RESULT: no begonia/full-LTO config artifact found" || echo "  RESULT: found device full-LTO config (see above)"
echo

echo "== [4] reproducibility attestation wording in docs (P1 vs P2) =="
grep -n -E '逐位|repro|标识|IDENTICAL|sha256' docs/P1_FULL_LTO_FINAL.md 2>/dev/null | head -6 | sed 's/^/  P1_FULL_LTO_FINAL.md:/'
grep -n -E '逐位|repro|LTO' docs/P2_REPORT.md 2>/dev/null | head -8 | sed 's/^/  P2_REPORT.md:/'
grep -n -E 'P2\.0|逐位|ABI target' docs/PROGRESS.md 2>/dev/null | head -6 | sed 's/^/  PROGRESS.md:/'
echo

echo "== [5] verdict =="
echo "official GKI (dist_full, 2026-11-13): full-LTO build with exit 0, 94-artifact sha256 list, fixed test certs"
echo "begonia device kernel (dist_begonia): thin-LTO, TRIM off, NO full-LTO artifact / cert / hash record"
echo "=> begonia Full-LTO bit-for-bit reproduction: NOT DONE; the P2.0 PASS is NOT inherited."
echo
echo "log: $OUT"
