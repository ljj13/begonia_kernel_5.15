#!/bin/bash
# fetch_base.sh — rebuild the ported kernel tree from the pinned upstream base commit
# plus the published patch series, then prove the result byte-identical.
#
# usage: bash scripts/fetch_base.sh [dest-dir]
# env:   KERNEL_REMOTE (default: https://android.googlesource.com/kernel/common)
set -eu

BASE=afaaa030ccf44c4ee1b97f22b8e463db7257ee7c
# 2026-12-27 P3-C.50: authoritative common HEAD f96d7c29a68a9a6a8752af4af0d511a8f3374433
# rebuilt from the pinned base + the 133 published patches.  The snapshot and
# patch series must reproduce this exact tree; this is not derived from CI.
EXP_TREE=b3de64bcaa7d1d9795ea36eb2cc39d0e223618a1
REMOTE=${KERNEL_REMOTE:-https://android.googlesource.com/kernel/common}
DEST=${1:-begonia-5.15}
HERE=$(cd "$(dirname "$0")/.." && pwd)

echo "base   : $BASE"
echo "expect : $EXP_TREE"
echo "dest   : $DEST"

mkdir -p "$DEST"
cd "$DEST"
[ -d .git ] || git init -q .

echo "--- fetching base (shallow) ---"
git fetch --depth=1 "$REMOTE" "$BASE"

echo "--- checkout ---"
git checkout -q -f -B port/begonia-5.15-bringup FETCH_HEAD
git clean -qfdx

echo "--- applying patch series ---"
git -c user.name="ci" -c user.email="ci@localhost" \
    am --whitespace=nowarn "$HERE"/patches/*.patch

GOT=$(git rev-parse 'HEAD^{tree}')
echo "got    : $GOT"

# cross-check the published per-file snapshot against the patched tree
if [ -d "$HERE/kernel/src" ]; then
  bad=0
  while IFS= read -r f; do
    rel=${f#"$HERE/kernel/src/"}
    if ! cmp -s "$f" "./$rel"; then
      echo "MISMATCH kernel/src: $rel"
      bad=1
    fi
  done < <(find "$HERE/kernel/src" -type f)
  [ "$bad" -eq 0 ] && echo "kernel/src snapshot: consistent" || true
fi

if [ "$GOT" = "$EXP_TREE" ]; then
  echo "VERDICT: TREE_IDENTICAL"
  exit 0
else
  echo "VERDICT: TREE_MISMATCH"
  exit 1
fi
