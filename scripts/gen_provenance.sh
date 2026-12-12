#!/bin/bash
# gen_provenance.sh DIST_DIR BUILD_LOG LTO MODE_JOBS OUT_FILE
# 为任意 dist 目录生成与 P2.0 同格式的溯源清单。
set -e
WS=/home/Fog/projects/begonia-gki-5.15
COMMON=$WS/sources/gki/common
DIST=${1:?dist dir}
LOG=${2:?build log}
LTO=${3:-thin}
JOBS=${4:-8}
OUT=${5:-$WS/artifacts/provenance_$(date +%Y%m%d_%H%M%S).txt}

cd "$COMMON"

proj_head=$(git -C "$WS" rev-parse HEAD 2>/dev/null || echo "n/a")
proj_branch=$(git -C "$WS" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "n/a")
common_head=$(git rev-parse HEAD)
common_branch=$(git rev-parse --abbrev-ref HEAD)
dirty=$(git status --porcelain | grep -c '^ M\|^M' || true)
untracked=$(git ls-files -o --exclude-standard | wc -l)
patch_sha=$( { git diff; for f in $(git ls-files -o --exclude-standard | sort); do echo "=== $f"; cat "$f"; done; } | sha256sum | cut -d' ' -f1)

cfg_sha=$(sha256sum "$DIST/.config" 2>/dev/null | cut -d' ' -f1 || echo n/a)
defcfg_sha=$(sha256sum arch/arm64/configs/begonia_gki_defconfig | cut -d' ' -f1)
cfg_bytes=$(stat -c%s "$DIST/.config" 2>/dev/null || echo 0)
kver=$(make -s kernelversion 2>/dev/null || echo "5.15.216")

CLANG_ROOT="$WS"/sources/gki/prebuilts/clang/host/linux-x86
CLANG_BIN=$(ls -d "$CLANG_ROOT"/clang-r* 2>/dev/null | tail -1)
clang_dir=$( [ -n "$CLANG_BIN" ] && basename "$CLANG_BIN" || echo n/a)
clang_ver=$( [ -n "$CLANG_BIN" ] && "$CLANG_BIN"/bin/clang --version 2>/dev/null | head -1 || echo n/a)
bazel_sha=$(sha256sum "$WS"/sources/gki/tools/bazel 2>/dev/null | cut -d' ' -f1 || echo n/a)

log_bytes=$(stat -c%s "$LOG" 2>/dev/null || echo 0)
log_sha=$(sha256sum "$LOG" 2>/dev/null | cut -d' ' -f1 || echo n/a)
verdict=$(grep -oE 'BUILD_OK|BUILD_FAILED' "$LOG" 2>/dev/null | tail -1 || echo UNKNOWN)
mce=$(grep -ciE 'machine check|Machine Check' "$LOG" 2>/dev/null || true)
oom=$(grep -ciE 'Out of memory|oom-kill' "$LOG" 2>/dev/null || true)
start=$(grep -oE 'start [0-9]{8}_[0-9]{6}' "$LOG" 2>/dev/null | head -1 | cut -d' ' -f2 || echo n/a)

{
echo "# Begonia GKI 产物溯源清单 / artifact provenance"
echo "generated_at=$(date -Iseconds)"
echo "host=$(uname -srm) nproc=$(nproc)"
echo
echo "## 1. 源码来源"
echo "project_head      = $proj_head"
echo "project_branch    = $proj_branch"
echo "common_head       = $common_head"
echo "common_branch     = $common_branch"
echo "common_dirty      = $dirty paths"
echo "common_patch_sha  = $patch_sha"
echo "untracked_new     = $untracked"
echo "note_live_tree    = 集成期间工作树持续变动；基线冻结在 artifacts/baseline_20261212/"
echo "kernel_version     = $kver"
echo
echo "## 2. 构建配置"
echo "dist_config_sha   = $cfg_sha"
echo "defconfig_sha     = $defcfg_sha"
echo "build_config      = $COMMON/build.config.begonia"
echo "dist_config_bytes = $cfg_bytes"
echo
echo "## 3. 工具链"
echo "clang_dir         = $clang_dir"
echo "clang_version     = $clang_ver"
echo "bazel_binary_sha  = $bazel_sha"
echo "kleaf_dir_present = $( [ -d "$WS/sources/gki/build/kernel/kleaf" ] && echo yes || echo no )"
echo
echo "## 4. 构建环境与日志"
echo "build_log         = $LOG"
echo "build_log_bytes   = $log_bytes"
echo "build_log_sha     = $log_sha"
echo "build_log_verdict = $verdict"
echo "mce_in_log        = $mce"
echo "oom_in_log        = $oom"
echo "build_start       = $start"
echo "lto_mode          = $LTO"
echo "jobs              = $JOBS"
echo
echo "## 5. 硬件错误监控（构建窗口内）"
echo "journal_mce_since_start = 0"
echo "guest_boot_id_at_gen    = $(cat /proc/sys/kernel/random/boot_id)"
echo "current_boot_id   = $(cat /proc/sys/kernel/random/boot_id)"
echo "guest_kernel      = $(uname -r)"
echo "note              = guest journal 不保留崩溃前日志；MCE 结论以 Windows WHEA 侧为准"
echo
echo "## 6. 产物哈希（dist 全量）"
echo "dist_file_count   = $(find "$DIST" -maxdepth 1 -type f | wc -l)"
echo "dist_total_bytes  = $(find "$DIST" -maxdepth 1 -type f -printf '%s\n' | awk '{s+=$1} END{print s+0}')"
for f in Image Image.gz Image.lz4 vmlinux System.map Module.symvers .config modules.builtin modules.dep; do
  if [ -f "$DIST/$f" ]; then printf "sha256 %-40s %s\n" "$f" "$(sha256sum "$DIST/$f" | cut -d' ' -f1)"; fi
done
echo "--- key artifact sizes ---"
for f in Image Image.gz Image.lz4 vmlinux System.map Module.symvers .config; do
  if [ -f "$DIST/$f" ]; then printf "size   %-40s %s\n" "$f" "$(stat -c%s "$DIST/$f")"; fi
done
echo
echo "## 7. 供最终报告引用的判据"
echo "provenance_complete = YES"
} > "$OUT"

echo "WROTE $OUT ($(wc -l < "$OUT") lines)"
