#!/bin/bash
# resume.sh — 依据检查点与真实产物状态决定下一步（不信任文字进度）
# 用法: scripts/resume.sh            # 自动挑选已有产物目录并校验；无产物才构建
#       DIST_DIR=... scripts/resume.sh
# 环境变量: EXPECT_COMMIT / BAZEL_FLAGS / JOBS / LOCAL / ALLOW_FULL_LTO=1（危险，需 >=20GB 内存）
# 退出码: 0=已有产物且校验通过；3=repo sync 运行中；4=内存不足拒绝启动 full-LTO 构建；其他=构建结果
set -uo pipefail
WS=$(cd "$(dirname "$0")/.." && pwd)
GKI="$WS/sources/gki"
EXPECT_COMMIT="${EXPECT_COMMIT:-afaaa030ccf44c4ee1b97f22b8e463db7257ee7c}"
mkdir -p "$WS/logs"
LOG="$WS/logs/resume_$(date +%Y%m%d_%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1
step(){ printf '\n>>> %s\n' "$*"; }

echo "== resume 检查 $WS $(date '+%F %T') =="
echo "日志: $LOG"

# ------------------------------------------------------------------
# 0. 状态报告：真实产物清单（事实优先于任何进度文字）
# ------------------------------------------------------------------
step "真实产物快照"
shopt -s nullglob
CANDIDATES=()
for d in "$WS"/artifacts/dist*; do
  [ -d "$d" ] || continue
  if [ -s "$d/Image" ] && [ -s "$d/vmlinux" ]; then
    CANDIDATES+=("$d")
    printf '  %-42s Image=%s vmlinux=%s .ko=%s\n' "$(basename "$d")" \
      "$(stat -c%s "$d/Image")" "$(stat -c%s "$d/vmlinux")" \
      "$(find "$d" -maxdepth 1 -name '*.ko' | wc -l)"
  fi
done
[ ${#CANDIDATES[@]} -eq 0 ] && echo "  （无任何含 Image+vmlinux 的产物目录）"

# ------------------------------------------------------------------
# 1. 源码是否已 init / sync
# ------------------------------------------------------------------
if [ ! -d "$GKI/.repo" ]; then
  step "未 repo init -> 执行 sync_sources.sh"
  exec "$WS/scripts/sync_sources.sh"
fi
if [ ! -f "$GKI/common/Makefile" ]; then
  step "common 未同步 -> 执行 sync_sources.sh（可断点续）"
  exec "$WS/scripts/sync_sources.sh"
fi
if pgrep -af 'repo sync' >/dev/null 2>&1; then
  echo "!! repo sync 正在运行，等待其结束后再 resume（不并发构建）"
  exit 3
fi

HEAD=$(git -C "$GKI/common" rev-parse HEAD 2>/dev/null)
echo "common HEAD      : $HEAD"
echo "期望 tag commit  : $EXPECT_COMMIT"
[ "$HEAD" = "$EXPECT_COMMIT" ] && echo "版本匹配         : yes" || echo "版本匹配         : NO（记录但不阻断，构建脚本会再校验）"
echo "common 脏文件数  : $(git -C "$GKI/common" status --porcelain | wc -l)"

# ------------------------------------------------------------------
# 2. 选定产物目录：显式 DIST_DIR 优先，否则取最新的合格目录
# ------------------------------------------------------------------
DIST="${DIST_DIR:-}"
if [ -n "$DIST" ]; then
  echo "DIST_DIR 显式指定: $DIST"
elif [ ${#CANDIDATES[@]} -gt 0 ]; then
  DIST=$(ls -1dt "${CANDIDATES[@]}" | head -1)
  echo "自动选定最新产物目录: $DIST"
else
  DIST="$WS/artifacts/dist_thin"
  echo "无既有产物 -> 将构建到 $DIST"
fi

# ------------------------------------------------------------------
# 3. 已有产物：先做幂等校验，通过即结束（不做多余构建）
# ------------------------------------------------------------------
if [ -s "$DIST/Image" ] && [ -s "$DIST/vmlinux" ]; then
  step "已有构建产物 -> 先做产物校验（幂等，不触发编译）"
  "$WS/scripts/verify_artifacts.sh" "$DIST"
  VRC=$?
  if [ "$VRC" -eq 0 ]; then
    echo
    echo "!! 产物校验通过，无需构建。"
    echo "   若需验证增量可复现：bash scripts/build_gki.sh（同 DIST 或新 DIST）后比对 SHA-256。"
    echo "   若需验证干净重建：cd sources/gki && tools/bazel clean，再 build 到新 DIST。"
    exit 0
  fi
  step "产物校验失败 (rc=$VRC) -> 转入构建流程"
fi

# ------------------------------------------------------------------
# 4. 构建前的资源护栏（2026-11-12 事故后新增，见 TROUBLESHOOTING F14）
#    full-LTO 链接峰值 >20GB；本机 15GiB 时必然 Error 137。
# ------------------------------------------------------------------
MEM_GB=$(awk '/MemTotal/{printf "%d", $2/1024/1024}' /proc/meminfo)
echo "内存总量: ${MEM_GB} GB；BAZEL_FLAGS='${BAZEL_FLAGS:-}'"
case "${BAZEL_FLAGS:-}" in
  *--lto=thin*|*--lto=fast*) : ;;
  *)
    if [ "$MEM_GB" -lt 20 ] && [ "${ALLOW_FULL_LTO:-0}" != "1" ]; then
      echo
      echo "!! 拒绝启动：官方默认 full-LTO 需要 >20 GB 内存，本机仅 ${MEM_GB} GB。"
      echo "   二选一："
      echo "     BAZEL_FLAGS='--lto=thin' scripts/resume.sh   # 可完成（偏离官方 LTO 模式，须在报告中声明）"
      echo "     ALLOW_FULL_LTO=1 scripts/resume.sh           # 明知会 OOM 仍试（不推荐）"
      exit 4
    fi
    ;;
esac

# ------------------------------------------------------------------
# 5. 构建
# ------------------------------------------------------------------
step "执行 build_gki.sh（DIST=$DIST）"
exec env DIST_DIR="$DIST" "$WS/scripts/build_gki.sh"
