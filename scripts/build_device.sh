#!/bin/bash
# build_device.sh — Kleaf build of the Begonia (MT6785) device kernel.
#
# Usage:  scripts/build_device.sh [extra bazel args...]
# Env:
#   TARGET      Kleaf dist target (default //common:kernel_aarch64_begonia_dist)
#   DIST_DIR    output dir (default $WS/artifacts/dist_begonia)
#   JOBS        parallelism (default 8)
#   LTO         thin|full|none (default thin; full cannot be combined with other big builds)
#   LOCAL=1     --config=local + --cache_dir (default 1, keeps incremental state)
#   CLEAN=1     bazel clean --expunge first (only this project's output)
#   AFFINITY    taskset cpu list, e.g. 0-7
#   BAZEL_FLAGS extra bazel flags
#   ALLOW_OVERWRITE=1  allow rebuilding into a DIST_DIR that already has MANIFEST.txt
#   BUILD_LOG   explicit log path
#
# This script NEVER touches sources/ content and never disables
# CFI / SCS / MODULE_SIG / MODVERSIONS.
set -uo pipefail
WS=$(cd "$(dirname "$0")/.." && pwd)
GKI="$WS/sources/gki"
TARGET="${TARGET:-//common:kernel_aarch64_begonia_dist}"
DIST="${DIST_DIR:-$WS/artifacts/dist_begonia}"
JOBS="${JOBS:-8}"
LOCAL="${LOCAL:-1}"
LTO="${LTO:-thin}"
AFFINITY="${AFFINITY:-}"
BAZEL_FLAGS="${BAZEL_FLAGS:-}"
TS=$(date +%Y%m%d_%H%M%S)
LOG="${BUILD_LOG:-$WS/logs/device_build_$TS.log}"
MEMSAMPLER="$WS/logs/device_build_${TS}_mem.txt"
PEAKFILE="$WS/logs/device_build_${TS}_peak.txt"

mkdir -p "$DIST" "$WS/logs"
say(){ printf '%s\n' "$*" | tee -a "$LOG"; }

cleanup_on_signal(){
  say "signal -> cleaning detached compiler tree (scripts/kill_orphans.sh)"
  bash "$WS/scripts/kill_orphans.sh" 2>&1 | tee -a "$LOG"
  say "BUILD_INTERRUPTED"
  exit 130
}
trap cleanup_on_signal INT TERM

say "=== build_device.sh start $TS ==="
say "TARGET=$TARGET"
say "DIST=$DIST"
say "LOG=$LOG"
say "JOBS=$JOBS  LOCAL=$LOCAL  LTO=$LTO  AFFINITY=${AFFINITY:-none}  BAZEL_FLAGS=${BAZEL_FLAGS:-none}"

[ -x "$GKI/tools/bazel" ] || { say "FATAL: $GKI/tools/bazel missing"; exit 2; }
[ -f "$GKI/common/Makefile" ] || { say "FATAL: $GKI/common not synced"; exit 2; }

# --- overwrite guard -------------------------------------------------------
# dist dirs are writable build outputs; a finished build leaves MANIFEST.txt.
# Refuse to clobber one unless the caller explicitly opts in.
ALLOW_OVERWRITE="${ALLOW_OVERWRITE:-0}"
# The E4-verified v24.2 dist is retained evidence, not a build output.  Refuse
# it regardless of ALLOW_OVERWRITE (even if MANIFEST were ever missing).
DIST_REAL=$(realpath -m "$DIST")
case "$DIST_REAL" in
  "$WS/artifacts/dist_p3c24_v242_combined_20261225_003053"|*/dist_p3c24_v242_combined_*)
    say "FATAL: $DIST_REAL is frozen E4 baseline evidence; choose a fresh v30 dist dir"
    say "BUILD_REFUSED_FROZEN_BASELINE"
    exit 3;;
esac
if [ "$ALLOW_OVERWRITE" != "1" ] && [ -f "$DIST/MANIFEST.txt" ]; then
  say "FATAL: $DIST already holds a finished build (MANIFEST.txt present)."
  say "       Use a fresh DIST_DIR, or set ALLOW_OVERWRITE=1 to rebuild in place."
  say "BUILD_REFUSED_EXISTING_DIST"
  exit 3
fi
# ---------------------------------------------------------------------------

cd "$GKI" || exit 2
say "--- source state ---"
say "common HEAD    : $(git -C common rev-parse HEAD 2>/dev/null)"
say "common branch  : $(git -C common rev-parse --abbrev-ref HEAD 2>/dev/null)"
say "Makefile ver   : $(sed -n 's/^\(VERSION\|PATCHLEVEL\|SUBLEVEL\) = /\1=/p' common/Makefile | tr '\n' ' ')"
say "common dirty   : $(git -C common status --porcelain | wc -l) files"
if [ -n "$(git -C common status --porcelain)" ]; then
  say "dirty files:"
  git -C common status --porcelain | head -40 | tee -a "$LOG"
fi
say "host: $(uname -srm) / nproc=$(nproc) / $(free -g | awk '/^Mem:/{print $2" GiB RAM"}')"
say "disk: $(df -h "$GKI" | awk 'NR==2{print $4" free on "$6}')"

if [ "${CLEAN:-0}" = "1" ]; then
  say "--- CLEAN=1: bazel clean --expunge (sources/gki only) ---"
  ( cd "$GKI" && tools/bazel clean --expunge 2>&1 | tee -a "$LOG" ) || true
fi

echo "peak_mem_kb=0 peak_proc=0 peak_clang=0" > "$PEAKFILE"
sample_mem(){
  local m p c
  m=$(ps -eo rss --no-headers 2>/dev/null | awk '{s+=$1} END{print s+0}')
  p=$(ps -eo pid --no-headers 2>/dev/null | wc -l)
  c=$(pgrep -c -f 'clang|ld\.lld|cc1' 2>/dev/null || true); c=${c:-0}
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

BAZEL_EXTRA=( "--jobs=$JOBS" "--make_jobs=$JOBS" "--lto=$LTO" )
if [ -n "$BAZEL_FLAGS" ]; then read -r -a _bf <<< "$BAZEL_FLAGS"; BAZEL_EXTRA+=( "${_bf[@]}" ); fi
if [ "$LOCAL" = "1" ]; then
  mkdir -p "$GKI/out/cache"
  BAZEL_EXTRA+=( "--config=local" "--cache_dir=$GKI/out/cache" )
fi

say "--- building: $TARGET (bazel extra: ${BAZEL_EXTRA[*]}) ---"
START=$(date +%s)
TASKSET=()
if [ -n "$AFFINITY" ]; then TASKSET=( taskset -c "$AFFINITY" ); fi
"${TASKSET[@]}" tools/bazel run "${BAZEL_EXTRA[@]}" "$TARGET" -- --dist_dir="$DIST" "$@" 2>&1 | tee -a "$LOG"
RC=${PIPESTATUS[0]}
if [ "$RC" -ne 0 ] && grep -qiE "unrecognized option|unknown option|no such option" "$LOG"; then
  say "--- --dist_dir not accepted, retrying with --destdir ---"
  "${TASKSET[@]}" tools/bazel run "${BAZEL_EXTRA[@]}" "$TARGET" -- --destdir="$DIST" "$@" 2>&1 | tee -a "$LOG"
  RC=${PIPESTATUS[0]}
fi
END=$(date +%s)
kill $SAMPLER 2>/dev/null; trap - EXIT INT TERM
PEAK_MEM=$(sed -n 's/.*peak_mem_kb=\([0-9]*\).*/\1/p' "$PEAKFILE")
PEAK_PROC=$(sed -n 's/.*peak_proc=\([0-9]*\).*/\1/p' "$PEAKFILE")
PEAK_CLANG=$(sed -n 's/.*peak_clang=\([0-9]*\).*/\1/p' "$PEAKFILE")
say "--- exit code: $RC, elapsed: $((END-START)) s ($(( (END-START)/60 )) min) ---"
say "--- peaks: RSS total ${PEAK_MEM} KB (~$((PEAK_MEM/1024)) MiB), procs ${PEAK_PROC}, clang/lld ${PEAK_CLANG} ---"
say "--- samples: $MEMSAMPLER ---"
say "--- out size: $(du -sh "$GKI/out" 2>/dev/null | awk '{print $1}') ---"
if [ "$RC" -eq 0 ]; then
  # P3-C.25 P0: every device build must pass the proc callback lifetime check
  # (btd_proc_open/bwd_proc_open must not live in .init.text).  The JSON is
  # written before finalize_dist so it is covered by MANIFEST.txt.
  say "--- P3-C.25 proc lifecycle acceptance ---"
  python3 "$WS/scripts/check_begonia_proc_lifecycle.py" --dist "$DIST" \
      --json "$DIST/proc_lifecycle_acceptance.json" 2>&1 | tee -a "$LOG"
  LRC=${PIPESTATUS[0]}
  if [ "$LRC" -ne 0 ]; then
    say "PROC_LIFECYCLE_ACCEPTANCE_FAIL rc=$LRC"
    RC=4
  else
    say "PROC_LIFECYCLE_ACCEPTANCE_PASS"
  fi
fi
if [ "$RC" -eq 0 ]; then
  # P3-C.28 P0: no begonia-owned function may exceed the arm64 per-function
  # stack limit (2048).  Scans the build log for ld.lld frame warnings and
  # independently measures every begonia_* frame in the linked vmlinux.
  # JSON is written before finalize_dist so MANIFEST.txt covers it.
  say "--- P3-C.28 stack frame acceptance ---"
  python3 "$WS/scripts/check_begonia_stack_frames.py" --log "$LOG" \
      --vmlinux "$DIST/vmlinux" --json "$DIST/stack_frame_acceptance.json" 2>&1 | tee -a "$LOG"
  FRC=${PIPESTATUS[0]}
  if [ "$FRC" -ne 0 ]; then
    say "STACK_FRAME_ACCEPTANCE_FAIL rc=$FRC"
    RC=5
  else
    say "STACK_FRAME_ACCEPTANCE_PASS"
  fi
fi
if [ "$RC" -eq 0 ]; then
  KBNAME="${TARGET##*:}"; KBNAME="${KBNAME%_dist}"
  bash "$WS/scripts/finalize_dist.sh" "$DIST" "$KBNAME" 2>&1 | tee -a "$LOG"
fi
say "--- artifacts ---"
ls -l "$DIST" 2>/dev/null | tee -a "$LOG"
if [ "$RC" -eq 0 ]; then say "BUILD_OK"; else say "BUILD_FAILED"; fi
exit "$RC"
