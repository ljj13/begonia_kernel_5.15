#!/bin/bash
# build_gki.sh — Kleaf 构建 ARM64 GKI（kernel_aarch64_dist）
# 用法: scripts/build_gki.sh [额外 bazel 参数...]
# 环境变量:
#   DIST_DIR   产物目录（默认 $WS/artifacts/dist）
#   JOBS       并行度（默认 8；同时用于 bazel --jobs 与内核 make -j）
#   LOCAL=1    使用 --config=local + --cache_dir（默认 1；失败后保留中间产物便于增量重试）
#   CLEAN=1    先 bazel clean --expunge（仅本项目输出）
#   DIST_FLAG_TRY=dist_dir|destdir  产物参数名（默认自动回退）
# 说明: 不修改源码、不关 CFI/LTO；只清理本项目自己的 bazel 输出
set -uo pipefail
WS=$(cd "$(dirname "$0")/.." && pwd)
GKI="$WS/sources/gki"
DIST="${DIST_DIR:-$WS/artifacts/dist}"
JOBS="${JOBS:-8}"
LOCAL="${LOCAL:-1}"
AFFINITY="${AFFINITY:-}"
BAZEL_FLAGS="${BAZEL_FLAGS:-}"   # 额外 bazel 标志，如 "--lto=thin"   # 例: 0-7 -> taskset 限制 CPU 亲和，从而限制 ld.lld thinLTO 线程数与内存峰值
TS=$(date +%Y%m%d_%H%M%S)
LOG="${BUILD_LOG:-$WS/logs/build_$TS.log}"
MEMSAMPLER="$WS/logs/build_${TS}_mem.txt"
PEAKFILE="$WS/logs/build_${TS}_peak.txt"
EXPECT_COMMIT="${EXPECT_COMMIT:-afaaa030ccf44c4ee1b97f22b8e463db7257ee7c}"  # peeled commit of tag android14-5.15-2026-10_r1

mkdir -p "$DIST" "$WS/logs"
say(){ printf '%s\n' "$*" | tee -a "$LOG"; }

# --- 中断清理：收到 INT/TERM 时清掉 detached 编译进程树（F14），避免孤儿进程吃内存 ---
cleanup_on_signal(){
  say "收到中断信号 -> 清理孤儿编译进程树（scripts/kill_orphans.sh）"
  bash "$WS/scripts/kill_orphans.sh" 2>&1 | tee -a "$LOG"
  say "BUILD_INTERRUPTED"
  exit 130
}
trap cleanup_on_signal INT TERM

say "=== build_gki.sh start $TS ==="
say "WS=$WS"
say "GKI=$GKI"
say "DIST=$DIST"
say "LOG=$LOG"
say "JOBS=$JOBS  LOCAL=$LOCAL  AFFINITY=${AFFINITY:-none}  BAZEL_FLAGS=${BAZEL_FLAGS:-none}"

# --- LTO / 内存护栏（见 docs/P1_BUILD_TROUBLESHOOTING.md F14；官方默认 full-LTO 需 >20 GB） ---
MEM_GB=$(awk '/MemTotal/{printf "%d", $2/1024/1024}' /proc/meminfo)
case "$BAZEL_FLAGS" in
  *--lto=thin*|*--lto=fast*)
    say "LTO 模式: 显式指定（$BAZEL_FLAGS）" ;;
  *)
    if [ "$MEM_GB" -lt 20 ] && [ "${FORCE_FULL_LTO:-0}" != "1" ]; then
      BAZEL_FLAGS="$BAZEL_FLAGS --lto=thin"
      say "!! 偏离声明（自动）: 宿主仅 ${MEM_GB} GB 内存，官方默认 full-LTO 必然 OOM（Error 137）。"
      say "   已自动加 --lto=thin；该偏离必须写进 P1 报告（产物非官方 full-LTO 口径）。"
      say "   若确认要试官方口径：FORCE_FULL_LTO=1 scripts/build_gki.sh"
    else
      say "LTO 模式: 官方默认（full）；内存 ${MEM_GB} GB"
    fi ;;
esac

[ -x "$GKI/tools/bazel" ] || { say "FATAL: $GKI/tools/bazel 不存在，先运行 sync_sources.sh"; exit 2; }
[ -f "$GKI/common/Makefile" ] || { say "FATAL: $GKI/common 未同步"; exit 2; }

cd "$GKI" || exit 2
say "--- 源码状态 ---"
say "common HEAD    : $(git -C common rev-parse HEAD 2>/dev/null)"
say "common describe: $(git -C common describe --tags --always 2>/dev/null)"
say "Makefile ver   : $(sed -n 's/^\(VERSION\|PATCHLEVEL\|SUBLEVEL\) = /\1=/p' common/Makefile | tr '\n' ' ')"
say "manifest rev   : $(git -C .repo/manifests rev-parse HEAD 2>/dev/null)"
if [ "$(git -C common rev-parse HEAD 2>/dev/null)" != "$EXPECT_COMMIT" ]; then
  say "WARNING: common HEAD != 期望 tag commit $EXPECT_COMMIT（继续，但记录在案）"
fi
say "工作区是否脏(common): $(git -C common status --porcelain | wc -l) 个改动"
say "host: $(uname -srm) / nproc=$(nproc) / $(free -g | awk '/^Mem:/{print $2" GiB RAM"}')"
say "disk: $(df -h "$GKI" | awk 'NR==2{print $4" free on "$6}')"

if [ "${CLEAN:-0}" = "1" ]; then
  say "--- CLEAN=1: 清理本项目 bazel 缓存（仅 sources/gki 内） ---"
  ( cd "$GKI" && tools/bazel clean --expunge 2>&1 | tee -a "$LOG" ) || true
fi

# --- 峰值采样（写文件，避免子 shell 变量丢失） ---
echo "peak_mem_kb=0 peak_proc=0 peak_clang=0" > "$PEAKFILE"
sample_mem(){
  local m p c
  m=$(ps -eo rss --no-headers 2>/dev/null | awk '{s+=$1} END{print s+0}')
  p=$(ps -eo pid --no-headers 2>/dev/null | wc -l)
  c=$(pgrep -c -f 'clang|ld\.lld|cc1' 2>/dev/null || true)
  c=${c:-0}
  local prev_m prev_p prev_c
  prev_m=$(sed -n 's/.*peak_mem_kb=\([0-9]*\).*/\1/p' "$PEAKFILE")
  prev_p=$(sed -n 's/.*peak_proc=\([0-9]*\).*/\1/p' "$PEAKFILE")
  prev_c=$(sed -n 's/.*peak_clang=\([0-9]*\).*/\1/p' "$PEAKFILE")
  [ "$m" -gt "${prev_m:-0}" ] && prev_m=$m
  [ "$p" -gt "${prev_p:-0}" ] && prev_p=$p
  [ "$c" -gt "${prev_c:-0}" ] && prev_c=$c
  printf 'peak_mem_kb=%s peak_proc=%s peak_clang=%s\n' "$prev_m" "$prev_p" "$prev_c" > "$PEAKFILE"
  printf '%s rss_total_kb=%s procs=%s clanglike=%s\n' "$(date '+%T')" "$m" "$p" "$c" >> "$MEMSAMPLER"
}
sampler_loop(){ while :; do sample_mem; sleep 3; done; }
sampler_loop & SAMPLER=$!
trap 'kill $SAMPLER 2>/dev/null' EXIT INT TERM

BAZEL_EXTRA=( "--jobs=$JOBS" "--make_jobs=$JOBS" )
if [ -n "$BAZEL_FLAGS" ]; then read -r -a _bf <<< "$BAZEL_FLAGS"; BAZEL_EXTRA+=( "${_bf[@]}" ); fi
if [ "$LOCAL" = "1" ]; then
  mkdir -p "$GKI/out/cache"
  BAZEL_EXTRA+=( "--config=local" "--cache_dir=$GKI/out/cache" )
fi

say "--- 开始构建: //common:kernel_aarch64_dist（bazel 额外参数: ${BAZEL_EXTRA[*]}） ---"
START=$(date +%s)
TASKSET=()
if [ -n "$AFFINITY" ]; then TASKSET=( taskset -c "$AFFINITY" ); fi
if [ "${DIST_FLAG_TRY:-dist_dir}" = "dist_dir" ]; then
  "${TASKSET[@]}" tools/bazel run "${BAZEL_EXTRA[@]}" //common:kernel_aarch64_dist -- --dist_dir="$DIST" "$@" 2>&1 | tee -a "$LOG"
  RC=${PIPESTATUS[0]}
  if [ "$RC" -ne 0 ] && grep -qiE "unrecognized option|unknown option|no such option|--dist_dir.*not recognized" "$LOG"; then
    say "--- 检测到 --dist_dir 不被识别，回退 --destdir ---"
    "${TASKSET[@]}" tools/bazel run "${BAZEL_EXTRA[@]}" //common:kernel_aarch64_dist -- --destdir="$DIST" "$@" 2>&1 | tee -a "$LOG"
    RC=${PIPESTATUS[0]}
  fi
else
  "${TASKSET[@]}" tools/bazel run "${BAZEL_EXTRA[@]}" //common:kernel_aarch64_dist -- --destdir="$DIST" "$@" 2>&1 | tee -a "$LOG"
  RC=${PIPESTATUS[0]}
fi
END=$(date +%s)
kill $SAMPLER 2>/dev/null; trap - EXIT INT TERM
PEAK_MEM=$(sed -n 's/.*peak_mem_kb=\([0-9]*\).*/\1/p' "$PEAKFILE")
PEAK_PROC=$(sed -n 's/.*peak_proc=\([0-9]*\).*/\1/p' "$PEAKFILE")
PEAK_CLANG=$(sed -n 's/.*peak_clang=\([0-9]*\).*/\1/p' "$PEAKFILE")
say "--- 退出码: $RC，耗时: $((END-START)) 秒 ($(( (END-START)/60 )) 分) ---"
say "--- 资源峰值: RSS合计 ${PEAK_MEM} KB (~$((PEAK_MEM/1024)) MiB), 进程数峰值 ${PEAK_PROC}, clang/lld 并发峰值 ${PEAK_CLANG} ---"
say "--- 采样明细: $MEMSAMPLER ---"
say "--- out 目录占用: $(du -sh "$GKI/out" 2>/dev/null | awk '{print $1}') ---"
say "--- 产物列表 ---"
ls -l "$DIST" 2>/dev/null | tee -a "$LOG"
if [ "$RC" -eq 0 ]; then say "BUILD_OK"; else say "BUILD_FAILED"; fi
exit "$RC"
