#!/bin/bash
# ci_full_provenance.sh — produce SHA256SUMS and a self-contained provenance
# record for a full Kleaf build performed outside this repository checkout.
#
# Usage:
#   GKI_ROOT=/path/to/sources/gki \
#   PATCH_DIR=/path/to/repo/patches \
#   bash scripts/ci_full_provenance.sh <dist_dir> <build_log> <out_dir>
#
# The script never writes into the kernel source tree and never copies
# credentials.  It is intentionally independent of gen_provenance.sh, whose
# paths are tied to the local WSL workspace.
set -euo pipefail

DIST="${1:?usage: ci_full_provenance.sh DIST LOG OUT}"
LOG="${2:?usage: ci_full_provenance.sh DIST LOG OUT}"
OUT="${3:?usage: ci_full_provenance.sh DIST LOG OUT}"
GKI="${GKI_ROOT:?GKI_ROOT is required}"
PATCH_DIR="${PATCH_DIR:-$PWD/patches}"
REPO_BIN="${REPO_BIN:-$(command -v repo || true)}"
BASE_COMMIT="${BASE_COMMIT:-afaaa030ccf44c4ee1b97f22b8e463db7257ee7c}"
EXPECTED_TREE="${EXPECTED_TREE:-870ec329a853689be634f45c754d46f307c56638}"
TARGET="${TARGET:-//common:kernel_aarch64_begonia_v304_combined_safe_dist}"
LTO="${LTO:-thin}"
JOBS="${JOBS:-4}"

[ -d "$DIST" ] || { echo "FATAL: dist not found: $DIST" >&2; exit 2; }
[ -d "$GKI/common" ] || { echo "FATAL: GKI common not found: $GKI/common" >&2; exit 2; }
mkdir -p "$OUT"

# 1. Hashes of every file shipped in dist.  Exclude the file being written so
# the manifest remains reproducible.
(
  cd "$DIST"
  find . -maxdepth 1 -type f ! -name SHA256SUMS -print0 \
    | sort -z | xargs -0 -r sha256sum > SHA256SUMS
)

# 2. Patch series hashes (content identity of the port layer).
(
  cd "$PATCH_DIR"
  sha256sum ./*.patch | sed 's#  \./#  #'
) > "$OUT/patch_sha256.txt"

# 3. Resolved repo state.  `repo` is noisy on a standalone manifest; keep its
# warnings out of the machine-readable files.
if [ -d "$GKI/.repo" ] && [ -n "$REPO_BIN" ]; then
  (
    cd "$GKI"
    "$REPO_BIN" forall -c 'printf "%s %s\n" "$REPO_PATH" "$(git rev-parse HEAD)"' \
      > "$OUT/project_heads.txt" 2> "$OUT/repo_forall.stderr" || true
    "$REPO_BIN" manifest -r -o "$OUT/manifest_resolved.xml" \
      > /dev/null 2> "$OUT/repo_manifest.stderr" || true
  )
fi

COMMON_HEAD=$(git -C "$GKI/common" rev-parse HEAD)
COMMON_TREE=$(git -C "$GKI/common" rev-parse 'HEAD^{tree}')
COMMON_DIRTY=$(git -C "$GKI/common" status --porcelain | wc -l)
KREL=$(make -s -C "$GKI/common" kernelversion 2>/dev/null || true)
CLANG_BIN=$(find "$GKI/prebuilts/clang/host/linux-x86" -maxdepth 3 -type f -name clang 2>/dev/null | head -1 || true)
CLANG_VER=""
if [ -n "$CLANG_BIN" ]; then
  CLANG_VER=$("$CLANG_BIN" --version 2>/dev/null | head -1 || true)
fi
PATCH_SERIES_SHA=$(sha256sum "$OUT/patch_sha256.txt" | cut -d' ' -f1)
REPO_ROOT="${GITHUB_WORKSPACE:-$(pwd)}"
MANIFEST_FILE="$REPO_ROOT/.github/manifests/begonia_5.15_pinned.xml"
MANIFEST_SHA=""
[ -f "$MANIFEST_FILE" ] && MANIFEST_SHA=$(sha256sum "$MANIFEST_FILE" | cut -d' ' -f1)
IMAGE_SHA=""
[ -f "$DIST/Image" ] && IMAGE_SHA=$(sha256sum "$DIST/Image" | cut -d' ' -f1)
VERDICT=$(grep -E 'BUILD_OK|BUILD_FAILED' "$LOG" 2>/dev/null | tail -1 || true)
PEAK=$(grep -E -- '--- peaks:' "$LOG" 2>/dev/null | tail -1 || true)
ELAPSED=$(grep -E -- '--- exit code:|elapsed:' "$LOG" 2>/dev/null | tail -1 || true)
DIST_FILES=$(find "$DIST" -maxdepth 1 -type f | wc -l)
DIST_BYTES=$(du -sb "$DIST" | cut -f1)
DISK_WORK=$(df -Pk "$DIST" | awk 'NR==2{print $4}')
MEM_KB=$(awk '/MemTotal/{print $2}' /proc/meminfo)

{
  echo "# Begonia GKI 5.15 full-build provenance"
  echo "generated_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "run_id=${GITHUB_RUN_ID:-local}"
  echo "run_url=${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-ljj13/begonia_kernel_5.15}/actions/runs/${GITHUB_RUN_ID:-0}"
  echo "workflow_ref=${GITHUB_WORKFLOW_REF:-local}"
  echo "repo_commit=${GITHUB_SHA:-local}"
  echo "runner_os=${ImageOS:-unknown}"
  echo "runner_image=${ImageVersion:-unknown}"
  echo "host_cpus=$(nproc)"
  echo "host_mem_kb=$MEM_KB"
  echo "work_disk_free_kb=$DISK_WORK"
  echo "source_manifest=$MANIFEST_FILE"
  echo "source_manifest_sha256=$MANIFEST_SHA"
  echo "manifest_url=${MANIFEST_URL:-}"
  echo "base_commit=$BASE_COMMIT"
  echo "expected_tree=$EXPECTED_TREE"
  echo "common_head=$COMMON_HEAD"
  echo "common_tree=$COMMON_TREE"
  echo "common_dirty_files=$COMMON_DIRTY"
  echo "patch_count=$(find "$PATCH_DIR" -maxdepth 1 -name '*.patch' | wc -l)"
  echo "patch_series_sha256=$PATCH_SERIES_SHA"
  echo "target=$TARGET"
  echo "lto=$LTO"
  echo "jobs=$JOBS"
  echo "kernel_release=$KREL"
  echo "clang=$CLANG_VER"
  echo "dist_file_count=$DIST_FILES"
  echo "dist_bytes=$DIST_BYTES"
  echo "image_sha256=$IMAGE_SHA"
  echo "build_verdict=$VERDICT"
  echo "build_peak=$PEAK"
  echo "build_elapsed=$ELAPSED"
  echo "sha256sums_sha256=$(sha256sum "$DIST/SHA256SUMS" | cut -d' ' -f1)"
} > "$OUT/provenance.txt"

echo "=== provenance ==="
cat "$OUT/provenance.txt"
echo "PROVENANCE_OK: $OUT/provenance.txt"
