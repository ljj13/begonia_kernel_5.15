#!/bin/bash
# verify_dist.sh — verify a dist directory against its MANIFEST.txt.
#
# Usage: scripts/verify_dist.sh <dist_dir>
# Exit: 0 all match, 1 mismatches, 2 usage/missing manifest.
set -uo pipefail
D="${1:-}"
[ -n "$D" ] || { echo "usage: $0 <dist_dir>" >&2; exit 2; }
[ -f "$D/MANIFEST.txt" ] || { echo "FATAL: $D/MANIFEST.txt missing" >&2; exit 2; }

tot=0; bad=0
while IFS=$'\t' read -r name size sha; do
  case "$name" in ''|'#'*) continue;; esac
  tot=$((tot+1))
  f="$D/$name"
  if [ ! -f "$f" ]; then echo "MISSING   $name"; bad=$((bad+1)); continue; fi
  asize=$(stat -c %s "$f")
  ash=$(sha256sum "$f" | cut -c1-16)
  if [ "$asize" != "$size" ] || [ "$ash" != "$sha" ]; then
    echo "MISMATCH  $name size=$asize(expected $size) sha256_16=$ash(expected $sha)"
    bad=$((bad+1))
  fi
done < "$D/MANIFEST.txt"
echo "verify_dist: dir=$D files=$tot mismatch=$bad"
if [ "$bad" -ne 0 ]; then echo "VERIFY_DIST_FAIL"; exit 1; fi
echo "VERIFY_DIST_OK"
