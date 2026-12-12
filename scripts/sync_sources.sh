#!/bin/bash
# sync_sources.sh — 同步官方 GKI 源码（可断点续传、可重复执行）
# 目标: kernel/manifest 分支 common-android14-5.15-2026-10
#       kernel/common 检出 tag android14-5.15-2026-10_r1 -> commit afaaa030ccf44c4ee1b97f22b8e463db7257ee7c (5.15.216)
# 说明: kernel/manifest 仓库没有该 tag，只有同名分支，因此 repo init 用分支，common 再单独检出 tag。
set -uo pipefail
WS=$(cd "$(dirname "$0")/.." && pwd)
GKI="$WS/sources/gki"
LOGD="$WS/logs"
BR="${BR:-common-android14-5.15-2026-10}"
TAG="${TAG:-android14-5.15-2026-10_r1}"
TAG_COMMIT="${TAG_COMMIT:-afaaa030ccf44c4ee1b97f22b8e463db7257ee7c}"
JOBS="${JOBS:-8}"
mkdir -p "$GKI" "$LOGD" "$WS/configs"
LOG="$LOGD/sync_sources.out"
say(){ printf '[%s] %s\n' "$(date '+%F %T')" "$*" | tee -a "$LOG"; }

export http_proxy="${http_proxy:-http://127.0.0.1:7897}"
export https_proxy="${https_proxy:-http://127.0.0.1:7897}"
export no_proxy="localhost,127.0.0.1,::1"
export GIT_TERMINAL_PROMPT=0

cd "$GKI" || exit 2
say "START sync WS=$WS BR=$BR TAG=$TAG JOBS=$JOBS"

# ---- 1. repo init（幂等；失败重试 3 次，指数退避） ----
if [ ! -d .repo/manifests ]; then
  for i in 1 2 3; do
    say "repo init 尝试 $i/3"
    if /home/Fog/bin/repo init -u https://android.googlesource.com/kernel/manifest \
         -b "$BR" --no-clone-bundle --repo-url=https://gerrit.googlesource.com/git-repo >>"$LOGD/repo_init.log" 2>&1; then
      say "repo init OK"; break
    fi
    say "repo init 失败，等待 $((10*i))s 后重试"
    sleep $((10*i))
    [ "$i" = "3" ] && { say "FATAL repo init 连续失败"; exit 3; }
  done
fi

# ---- 2. repo sync（可断点续，失败重试 3 次） ----
for i in 1 2 3; do
  say "repo sync 尝试 $i/3 (-c -j$JOBS)"
  /home/Fog/bin/repo sync -c -j"$JOBS" --no-clone-bundle --optimized-fetch 2>&1 | tee -a "$LOGD/repo_sync.log"
  rc=${PIPESTATUS[0]}
  say "repo sync rc=$rc"
  [ "$rc" -eq 0 ] && break
  sleep $((20*i))
  [ "$i" = "3" ] && { say "FATAL repo sync 连续失败"; exit 4; }
done

# ---- 3. 固化 manifest（记录精确版本，便于复现） ----
say "写出 pinned manifest"
/home/Fog/bin/repo manifest -r -o "$WS/configs/manifest_pinned_$(date +%Y%m%d_%H%M%S).xml" >>"$LOGD/repo_init.log" 2>&1 \
  && say "pinned manifest OK" || say "WARN pinned manifest 失败"

# ---- 4. common 检出目标 tag ----
say "common: 当前 HEAD=$(git -C common rev-parse HEAD 2>/dev/null)"
if [ "$(git -C common rev-parse HEAD 2>/dev/null)" != "$TAG_COMMIT" ]; then
  say "检出 tag $TAG"
  git -C common fetch --depth=1 origin "refs/tags/$TAG" >>"$LOGD/repo_sync.log" 2>&1 || say "WARN tag fetch 失败，尝试 --tags"
  if git -C common rev-parse -q --verify FETCH_HEAD >/dev/null 2>&1; then
    git -C common checkout -q --detach FETCH_HEAD >>"$LOGD/repo_sync.log" 2>&1 && say "checkout FETCH_HEAD OK"
  else
    git -C common fetch --tags origin >>"$LOGD/repo_sync.log" 2>&1 && git -C common checkout -q --detach "tags/$TAG" >>"$LOGD/repo_sync.log" 2>&1 && say "checkout tags/$TAG OK"
  fi
fi
NEWHEAD=$(git -C common rev-parse HEAD 2>/dev/null)
say "common HEAD=$NEWHEAD (期望 $TAG_COMMIT)"

# ---- 5. 状态记录 ----
{
  echo "sync_time=$(date '+%F %T %z')"
  echo "manifest_branch=$BR"
  echo "target_tag=$TAG"
  echo "expected_commit=$TAG_COMMIT"
  echo "common_head=$NEWHEAD"
  echo "common_describe=$(git -C common describe --tags --always 2>/dev/null)"
  echo "makefile_version=$(sed -n 's/^\(VERSION\|PATCHLEVEL\|SUBLEVEL\|EXTRAVERSION\) = \(.*\)/\1=\2/p' common/Makefile 2>/dev/null | tr '\n' ' ')"
  echo "kernel_build_head=$(git -C build/kernel rev-parse HEAD 2>/dev/null)"
  echo "clang_prebuilts=$(ls prebuilts/clang/host/linux-x86 2>/dev/null | grep '^clang-' | tr '\n' ' ')"
  echo "sizes:"; du -sh . prebuilts/clang common 2>/dev/null
} > "$LOGD/sync_state.txt"
cat "$LOGD/sync_state.txt" | tee -a "$LOG"

if [ "$NEWHEAD" = "$TAG_COMMIT" ]; then say "SYNC_OK"; else say "SYNC_DONE_BUT_HEAD_MISMATCH"; fi
