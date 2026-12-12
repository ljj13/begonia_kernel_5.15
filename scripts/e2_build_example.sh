#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0
#
# e2_build_example.sh —— 在 Kleaf 工作区编译 E2 示例外部模块（gki_probe.ko）
#
# 用途：把 tools/example_module/ 同步进 Kleaf 工作区，编译 //example_modules:gki_probe，
#       并对产物做 file / modinfo / nm -u / KMI 差集取证，结果落 logs/。
#
# 用法：
#   scripts/e2_build_example.sh [选项]
#     --dry-run              只打印将执行的命令（仍会同步），不调用 bazel
#     --sync-only            只同步，不编译
#     --no-sync              跳过同步（假定 sources/gki/example_modules 已就绪）
#     --jobs N               bazel --jobs（默认 4）
#     --make-jobs N          --make_jobs（默认 4）
#     --lto VALUE            bazel --lto（默认 auto：从最近一次 logs/build_*.log 探测）
#     --force-concurrent     允许在别的构建正在跑时启动（默认拒绝，避免抢内存）
#     --sandbox              不用 --config=local（用默认沙箱；慢但干净）
#     --allow-kernel-build   允许在"内核尚未构建过"时继续（会连带编 //common:kernel_aarch64，
#                            内存开销与主构建同量级，15 GiB 机器上极易 OOM）
#     --verbose-failures     bazel 失败时自动再跑一次带 --verbose_failures
#     -h|--help
#
# ★ 纪律：**不要**在 Lead 的主构建（scripts/build_gki.sh）进行中运行本脚本。
#   两者都要 clang/LTO 链接，15 GiB 内存不够并存。等 artifacts/dist 就绪再跑。
#
# 退出码：0 成功；2 前置缺失；3 模块未同步；4 bazel 失败；5 未找到 .ko；
#         6 内核尚未构建（未加 --allow-kernel-build）
#         7 检测到别的构建在跑（未加 --force-concurrent）

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WS="$ROOT/sources/gki"
MODSRC="$ROOT/tools/example_module"
MODDST="$WS/example_modules"
PKG="//example_modules:gki_probe"
KMI_REF="$ROOT/configs/kmi/abi_gki_aarch64.stg.txt"

TS="$(date +%Y%m%d_%H%M%S)"
LOG="$ROOT/logs/e2_example_${TS}.log"
META="$ROOT/logs/e2_example_meta.txt"
mkdir -p "$ROOT/logs" || { echo "FATAL: 无法创建 logs/" >&2; exit 2; }
exec 3>&1
SAY() { printf '%s\n' "$*" | tee -a "$LOG" >&3; }

DRY=0; SYNC_ONLY=0; DO_SYNC=1; JOBS=4; MAKE_JOBS=4; USE_LOCAL=1
ALLOW_KERNEL_BUILD=0; VERBOSE_FAILURES=0
LTO="auto"; FORCE_CONCURRENT=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --sync-only) SYNC_ONLY=1 ;;
    --no-sync) DO_SYNC=0 ;;
    --jobs) JOBS="${2:?--jobs 需要数值}"; shift ;;
    --jobs=*) JOBS="${1#*=}" ;;
    --make-jobs) MAKE_JOBS="${2:?--make-jobs 需要数值}"; shift ;;
    --make-jobs=*) MAKE_JOBS="${1#*=}" ;;
    --sandbox) USE_LOCAL=0 ;;
    --allow-kernel-build) ALLOW_KERNEL_BUILD=1 ;;
    --lto) LTO="${2:?--lto 需要值（thin|none|full|fast|default）}"; shift ;;
    --lto=*) LTO="${1#*=}" ;;
    --force-concurrent) FORCE_CONCURRENT=1 ;;
    --verbose-failures) VERBOSE_FAILURES=1 ;;
    -h|--help) sed -n '5,30p' "$0"; exit 0 ;;
    *) echo "未知参数: $1（--help 看用法）" >&2; exit 2 ;;
  esac
  shift
done

SAY "================================================================"
SAY " E2 示例模块构建  $(date '+%F %T %Z')"
SAY " 工作区: $WS"
SAY " 包:     $PKG"
SAY " 日志:   $LOG"
SAY "================================================================"

# ---------- 前置检查 ----------
miss=0
for f in "$WS/WORKSPACE" "$WS/tools/bazel" "$WS/common/Makefile" "$WS/build/kernel/kleaf/kernel.bzl"; do
  if [ -e "$f" ]; then SAY "  ✓ $f"; else SAY "  ✗ 缺少 $f"; miss=1; fi
done
[ "$miss" -eq 0 ] || { SAY "FATAL: Kleaf 工作区不完整，先等 sync_sources.sh 完成"; exit 2; }

COMMON_HEAD="$(git -C "$WS/common" rev-parse HEAD 2>/dev/null || echo unknown)"
COMMON_KREL="$(sed -n 's/^VERSION *= *\([0-9]*\)/v=\1/p;s/^PATCHLEVEL *= *\([0-9]*\)/p=\1/p;s/^SUBLEVEL *= *\([0-9]*\)/s=\1/p' "$WS/common/Makefile" 2>/dev/null | tr -d '\n' | sed 's/v=//;s/p=/./;s/s=/./')"
SAY "  common HEAD: ${COMMON_HEAD:0:12}   Makefile: ${COMMON_KREL:-unknown}"

# 内核是否已经构建过（决定本脚本会不会连带编内核）
SYMVERS=""
for c in "$WS/bazel-bin/common/kernel_aarch64/Module.symvers" \
         "$WS/bazel-bin/common/Module.symvers" \
         "$WS/common/Module.symvers"; do
  [ -f "$c" ] && { SYMVERS="$c"; break; }
done
# --config=local 时，内核 make 的 O= 目录落在 out/cache/<hash>/common/
if [ -z "$SYMVERS" ]; then
  for c in "$WS"/out/cache/*/common/Module.symvers; do
    [ -f "$c" ] && { SYMVERS="$c"; break; }
  done
fi
if [ -n "$SYMVERS" ]; then
  SAY "  ✓ 内核符号表已存在: $SYMVERS"
else
  SAY "  ⚠ 未发现已构建的 Module.symvers：本次会连带构建 //common:kernel_aarch64"
  SAY "     （vmlinux + LTO 链接，15 GiB 机器上极可能 OOM；建议等 Lead 的 dist 就绪）"
  if [ "$ALLOW_KERNEL_BUILD" -ne 1 ] && [ "$SYNC_ONLY" -eq 0 ] && [ "$DRY" -eq 0 ]; then
    SAY "FATAL: 需要 --allow-kernel-build 才继续（或等 artifacts/dist 就绪）"
    exit 6
  fi
fi

# ---------- 同步模块到工作区 ----------
if [ "$DO_SYNC" -eq 1 ]; then
  SAY ""
  SAY "--- 同步 $MODSRC → $MODDST ---"
  [ -d "$MODSRC" ] || { SAY "FATAL: 源目录不存在: $MODSRC"; exit 2; }
  mkdir -p "$MODDST" || { SAY "FATAL: 无法创建 $MODDST"; exit 3; }
  changed=0
  for f in "$MODSRC"/*; do
    b="$(basename "$f")"
    if [ -f "$f" ]; then
      if [ ! -f "$MODDST/$b" ] || ! cmp -s "$f" "$MODDST/$b"; then
        cp -f "$f" "$MODDST/$b" && { SAY "  → $b"; changed=$((changed + 1)); }
      else
        SAY "  = $b（已一致）"
      fi
    fi
  done
  extra="$(ls -1 "$MODDST" 2>/dev/null | grep -vxF -f <(ls -1 "$MODSRC" | xargs -n1 basename) || true)"
  [ -n "$extra" ] && SAY "  ⚠ 目标目录存在非本模板文件（未删除）: $(echo "$extra" | tr '\n' ' ')"
  SAY "  同步完成，变更 $changed 个文件"
fi
[ -f "$MODDST/BUILD.bazel" ] || { SAY "FATAL: $MODDST/BUILD.bazel 不存在（用 --sync-only 先同步）"; exit 3; }

if [ "$SYNC_ONLY" -eq 1 ]; then SAY "仅同步模式（--sync-only），结束。"; exit 0; fi

# ---------- LTO 与已构建配置对齐（关键：--lto 属于 config，不一致会重建整个内核） ----------
LTO_ARG=""
if [ "$LTO" = "auto" ]; then
  # 探测规则（按优先级）：
  #   1) 最近一次 logs/build_*.log 里显式带 --lto=X → 原样沿用
  #   2) 否则在最近 10 个构建日志里找 --lto=thin（排除全量 LTO 反例日志）
  #   3) 都没有 → 不传 --lto（沿用 defconfig 默认）
  # 反例黑名单：logs/build_20261112_155531.log（漏传 --lto 导致退化成 full-LTO 的那次）
  LTO_BLACKLIST="build_20261112_155531.log"
  detected=""
  src_log=""
  last_log=$(ls -t "$ROOT"/logs/build_*.log 2>/dev/null | head -1)
  if [ -n "${last_log:-}" ] && [ "$(basename "$last_log")" != "$LTO_BLACKLIST" ]; then
    detected=$(grep -o -- '--lto=[a-z]*' "$last_log" 2>/dev/null | tail -1 | sed 's/--lto=//')
    [ -n "${detected:-}" ] && src_log=$(basename "$last_log")
  fi
  if [ -z "${detected:-}" ]; then
    for f in $(ls -t "$ROOT"/logs/build_*.log 2>/dev/null | head -10); do
      [ "$(basename "$f")" = "$LTO_BLACKLIST" ] && continue
      hit=$(grep -o -- '--lto=[a-z]*' "$f" 2>/dev/null | tail -1 | sed 's/--lto=//')
      if [ -n "${hit:-}" ]; then detected="$hit"; src_log=$(basename "$f"); break; fi
    done
  fi
  if [ -n "${detected:-}" ]; then
    LTO="$detected"
    SAY "  LTO: 从 $src_log 探测到 --lto=$LTO（与内核构建保持一致；已排除 ${LTO_BLACKLIST}）"
  else
    LTO="none-flag"
    SAY "  LTO: 没探测到 --lto（已排除 ${LTO_BLACKLIST}），本次不传 --lto（沿用 defconfig 默认）"
  fi
fi
case "$LTO" in
  ""|none-flag|default) : ;;
  *) LTO_ARG="--lto=$LTO" ;;
esac

# ---------- 并发护栏：别的构建在跑就拒绝（避免抢 15 GiB 内存） ----------
if [ "$FORCE_CONCURRENT" -ne 1 ] && [ "$DRY" -eq 0 ]; then
  others=$(ps -eo pid,args 2>/dev/null | grep -E 'bazel .*(build|run) |make -C .*common ' | grep -v grep | grep -v "$$" | head -3 || true)
  if [ -n "$others" ]; then
    SAY "FATAL: 检测到别的构建正在运行，拒绝并发（避免抢内存）："
    printf '%s\n' "$others" | while IFS= read -r l; do SAY "    ${l:0:160}"; done
    SAY "  等它结束再跑；确实要并发请加 --force-concurrent"
    exit 7
  fi
fi

# ---------- 组装 bazel 命令 ----------
BAZEL=( tools/bazel build "--jobs=$JOBS" "--make_jobs=$MAKE_JOBS" )
[ -n "$LTO_ARG" ] && BAZEL+=( "$LTO_ARG" )
[ "$USE_LOCAL" -eq 1 ] && BAZEL+=( "--config=local" "--cache_dir=$WS/out/cache" )
BAZEL+=( "$PKG" )

SAY ""
SAY "--- 命令（cwd=$WS） ---"
SAY "  ${BAZEL[*]}"
if [ "$DRY" -eq 1 ]; then
  SAY ""
  SAY "dry-run：未调用 bazel。去掉 --dry-run 即真正编译。"
  exit 0
fi

# ---------- 编译 ----------
START=$SECONDS
( cd "$WS" && "${BAZEL[@]}" ) >>"$LOG" 2>&1
RC=$?
DUR=$((SECONDS - START))
SAY "  bazel 退出码=$RC，耗时 ${DUR}s"

if [ "$RC" -ne 0 ]; then
  SAY ""
  SAY "--- 失败分类（先看这里，再决定要不要贴日志） ---"
  if grep -qiE 'Killed|Error 137|signal 9|out of memory|cannot allocate memory|OOM' "$LOG"; then
    SAY "  ⚠ 命中 OOM 特征（Killed / Error 137 / out of memory）"
    SAY "    → 这是**宿主内存不足**，不是示例模块或 Kleaf 的问题。降低 --jobs/--make_jobs，"
    SAY "      或等 Lead 的 dist 就绪后用 bazel 缓存复用（那时模块编译只需几秒）。"
  elif grep -qE 'compiler-version\.h.*file not found|linux/kconfig\.h.*file not found' "$LOG"; then
    SAY "  ⚠ 命中 DDK 头文件依赖缺失（常见且已定位）"
    SAY "    → ddk_module 缺少 deps=[\"//common:all_headers_aarch64\"]，"
    SAY "      内核 LINUXINCLUDE 的 -include compiler-version.h 没有声明输入进沙箱。"
    SAY "      官方条目：build/kernel/kleaf/docs/ddk/errors.md:126-180"
    SAY "      这是项目侧 BUILD 定义缺陷，不是 Kleaf/环境缺陷，也不是 MT6785 结论。"
  elif grep -qE 'no such package|no such target|not a valid label|Label .* is invalid' "$LOG"; then
    SAY "  ⚠ 命中标签/包缺失：检查 sources/gki/example_modules/BUILD.bazel 是否存在、"
    SAY "      package 名是否为 example_modules（注意别放到 common/ 下面）。"
  elif grep -qE 'ERROR: .*(analysis|loading phase)' "$LOG"; then
    SAY "  ⚠ 命中 Bazel 加载/分析阶段错误：看日志里第一条 ERROR 的 label 与 BUILD 文件行号。"
  elif grep -qE 'undefined!|Module.symvers.*missing|Symbol version dump' "$LOG"; then
    SAY "  ⚠ 命中符号解析问题：模块用到了 KMI 之外的符号（见 docs/E2_VENDOR_MODULE_PREP.md §6 G1）。"
  else
    SAY "  ⚠ 未命中已知特征，请贴日志尾部给 Lead。"
  fi
  if [ "$VERBOSE_FAILURES" -eq 1 ]; then
    SAY ""
    SAY "--- 用 --verbose_failures 重跑一次（只为拿更细的错误） ---"
    ( cd "$WS" && "${BAZEL[@]}" --verbose_failures ) >>"$LOG" 2>&1
    SAY "  重跑退出码=$?"
  else
    SAY "  建议：加 --verbose-failures 重跑，或手动执行"
    SAY "     cd $WS && ${BAZEL[*]} --verbose_failures"
  fi
  SAY ""
  SAY "SUMMARY result=BAZEL_FAIL rc=$RC dur=${DUR}s log=$LOG"
  exit 4
fi

# ---------- 产物取证 ----------
say_section() { SAY ""; SAY "--- $* ---"; }

KO="$(find -L "$WS/bazel-bin/example_modules" -name 'gki_probe.ko' 2>/dev/null | head -1)"
[ -z "$KO" ] && KO="$(find "$WS/out" -name 'gki_probe.ko' -type f 2>/dev/null | head -1)"
if [ -z "$KO" ] || [ ! -f "$KO" ]; then
  SAY "FATAL: bazel 成功但找不到 gki_probe.ko（检查 BUILD.bazel 的 out= 与 ddk_module 名）"
  SAY "SUMMARY result=NO_KO rc=0 dur=${DUR}s log=$LOG"
  exit 5
fi
SIZE="$(stat -c %s "$KO")"
SHA="$(sha256sum "$KO" | awk '{print $1}')"

UNDEF="$(mktemp)"; : > "$UNDEF"
if command -v nm >/dev/null 2>&1; then
  nm -u "$KO" 2>/dev/null | awk '{print $NF}' | sed 's/@.*//' | LC_ALL=C sort -u > "$UNDEF" || true
fi
REF="$(mktemp)"; : > "$REF"
if [ -f "$KMI_REF" ]; then
  awk '
    /^[ \t]*elf_symbol[ \t]*\{/ { inb=1; name=""; def=0; next }
    inb && /^[ \t]*name[ \t]*:/ { l=$0; sub(/^[^"]*"/,"",l); sub(/".*/,"",l); name=l; next }
    inb && /^[ \t]*is_defined[ \t]*:[ \t]*true/ { def=1; next }
    inb && /^[ \t]*\}/ { if (name!="" && def) print name; inb=0; next }
  ' "$KMI_REF" | LC_ALL=C sort -u > "$REF" || true
fi
MISS="$(mktemp)"; : > "$MISS"
[ -s "$REF" ] && [ -s "$UNDEF" ] && comm -23 "$UNDEF" "$REF" > "$MISS"

say_section "产物"
SAY "  ko:     $KO"
SAY "  size:   $SIZE bytes"
SAY "  sha256: $SHA"
say_section "file"
{ file "$KO"; } 2>&1 | sed 's/^/  /' | tee -a "$LOG" >&3
if command -v modinfo >/dev/null 2>&1; then
  say_section "modinfo"
  for k in name vermagic license depends; do
    v="$(modinfo -F "$k" "$KO" 2>/dev/null || true)"
    [ -n "$v" ] && SAY "  $k: $v"
  done
else
  say_section "modinfo"; SAY "  （宿主无 modinfo，跳过；可在设备上 modinfo gki_probe.ko 复看）"
fi
say_section "nm -u（未定义符号 → 必须全部在 KMI 内）"
SAY "  未定义符号数: $(wc -l < "$UNDEF")"
sed 's/^/  /' "$UNDEF" | head -40 | tee -a "$LOG" >&3
say_section "KMI 差集（未定义 − KMI 引用集）"
SAY "  KMI 引用集: $(wc -l < "$REF") 个符号（来源 ${KMI_REF#$ROOT/}）"
SAY "  不在 KMI 的未定义符号: $(wc -l < "$MISS")"
[ -s "$MISS" ] && { SAY "  ⚠ 以下符号会导致真机 insmod 报 Unknown symbol："; sed 's/^/    /' "$MISS" | tee -a "$LOG" >&3; }

# ---------- 元数据归档 ----------
{
  echo "# E2 示例模块产物元数据"
  echo "timestamp: $(date '+%F %T %Z')"
  echo "project:   $ROOT"
  echo "workspace: $WS"
  echo "package:   $PKG"
  echo "common_HEAD: $COMMON_HEAD"
  echo "kernel_release_in_Makefile: ${COMMON_KREL:-unknown}"
  echo "symvers_seen_at_start: ${SYMVERS:-none}"
  echo "bazel_cmd: ${BAZEL[*]}"
  echo "bazel_rc: 0"
  echo "duration_s: $DUR"
  echo "ko:        $KO"
  echo "ko_size:   $SIZE"
  echo "ko_sha256: $SHA"
  echo "undef_count: $(wc -l < "$UNDEF")"
  echo "kmi_ref_count: $(wc -l < "$REF")"
  echo "undef_not_in_kmi: $(wc -l < "$MISS")"
  echo ""
  echo "## file"; file "$KO"
  if command -v modinfo >/dev/null 2>&1; then
    echo ""; echo "## modinfo"
    for k in name vermagic license depends; do
      echo "$k: $(modinfo -F "$k" "$KO" 2>/dev/null || true)"
    done
  fi
  echo ""; echo "## nm -u"; sed 's/^/  /' "$UNDEF"
  echo ""; echo "## undef not in KMI"; sed 's/^/  /' "$MISS"
  echo ""; echo "## log"; echo "  $(basename "$LOG")"
} > "$META"
UCOUNT=$(wc -l < "$UNDEF")
MCOUNT=$(wc -l < "$MISS")
rm -f "$UNDEF" "$REF" "$MISS"

SAY ""
SAY "================================================================"
SAY " SUMMARY result=OK dur=${DUR}s size=$SIZE undef=$UCOUNT undef_not_in_kmi=$MCOUNT"
SAY " 产物: $KO"
SAY " 元数据: $META"
SAY " 日志:   $LOG"
SAY ""
SAY " 下一步（真机只读）："
SAY "   sudo insmod gki_probe.ko magic=0x6785 ; cat /proc/gki_probe ; dmesg | tail -5 ; sudo rmmod gki_probe"
if [ "$MCOUNT" -gt 0 ]; then
  SAY " ⚠ 有 $MCOUNT 个未定义符号不在 KMI：该 .ko 真机 insmod 会报 Unknown symbol（属示例模块自身的门禁失败）"
fi
SAY " ★ 编译并加载成功 ≠ MT6785 适配成功（见 docs/E2_VENDOR_MODULE_PREP.md §1.2）"
SAY "================================================================"
exit 0
