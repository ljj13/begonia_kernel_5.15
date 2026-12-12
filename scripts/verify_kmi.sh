#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0
#
# verify_kmi.sh —— GKI 构建产物的构建后 KMI 自检
#
# 用途：一次 GKI 构建（`tools/bazel run //common:kernel_aarch64_dist -- --dist_dir=...`）
# 落地后，用本脚本回答四个问题：
#   1. 这个内核到底是什么版本？（从 Image / vmlinux 里抠 "Linux version ..." 串）
#   2. 这个内核对 KMI 的覆盖是否自洽？（构建出的符号集 vs 引用集，双向差集）
#   3. dist 里的 abi_gki_aarch64_* 产物齐不齐？
#   4. 引用集（configs/kmi/）本身完整吗？
#
# 符号源三级兜底（按顺序，命中即停）：
#   tier1  <dist>/Module.symvers            —— 构建产物自带（优选）
#   tier2  sources/gki/common/Module.symvers —— 构建后落在源码树根的副本
#   tier3  sources/gki/common/android/abi_gki_aarch64.stg —— 无构建产物时，只能校验"引用集"
#
# 纪律：
#   * 只读：不写 dist、不写 sources/，全部中间产物落在 logs/gki/kmi_verify_<ts>/
#   * 幂等：每次运行新建时间戳目录，不删除历史
#   * 不做任何 git / 网络操作
#
# 用法：
#   scripts/verify_kmi.sh [dist_dir]
#   默认 dist_dir = artifacts/latest（相对项目根）
#
# 退出码：0 = 全 PASS；1 = 有 FAIL；2 = 尚未就绪（dist 不存在等）

set -uo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PROJECT_ROOT=$(cd -- "$SCRIPT_DIR/.." && pwd)

# ---- 参数：第一个位置参数 = dist 目录（默认 artifacts/latest；支持绝对 / ~/ / 相对项目根）----
case "${1:-}" in
    -h|--help)
        cat <<'USAGE'
用法: scripts/verify_kmi.sh [dist_dir]

  dist_dir   构建产物目录。位置参数，可省略。
             绝对路径（/x/y）、~/x、相对项目根（artifacts/dist）均可。
             默认：artifacts/latest

示例:
  bash scripts/verify_kmi.sh                     # 用默认 artifacts/latest
  bash scripts/verify_kmi.sh artifacts/dist      # Lead 的主构建产物
  bash scripts/verify_kmi.sh ~/out/dist          # 任意路径

退出码: 0=全部 PASS  1=有 FAIL  2=尚未就绪（dist 不存在 / 无构建证据）
USAGE
        exit 0 ;;
    -*) echo "未知选项: $1（用 --help 看用法；本脚本只接受一个位置参数：dist 目录）" >&2; exit 2 ;;
esac

DIST_INPUT=${1:-artifacts/latest}
REF_STG=$PROJECT_ROOT/configs/kmi/abi_gki_aarch64.stg.txt
KMI_DIR=$PROJECT_ROOT/configs/kmi
COMMON_DIR=$PROJECT_ROOT/sources/gki/common

case "$DIST_INPUT" in
    /*)  DIST_DIR=$DIST_INPUT ;;
    "~/"*) DIST_DIR=$HOME/${DIST_INPUT#\~/} ;;
    *)   DIST_DIR=$PROJECT_ROOT/$DIST_INPUT ;;
esac

TS=$(date +%Y%m%d_%H%M%S)
LOG_DIR=$PROJECT_ROOT/logs/gki
WORK=$LOG_DIR/kmi_verify_$TS
LOG=$LOG_DIR/kmi_verify_$TS.log
mkdir -p "$LOG_DIR" "$WORK" || { echo "FATAL: 无法创建 $WORK" >&2; exit 2; }

# stdout → 日志；say() 同时回显到终端（fd3）
exec 3>&1
exec >>"$LOG" 2>&1

say() { printf '%s\n' "$*" >&3; printf '%s\n' "$*"; }
hr()  { say "────────────────────────────────────────────────────────────────────────"; }

# ---------- 结果收集 ----------
C_NAMES=(); C_VERDICTS=(); C_DETAILS=()
record() { C_NAMES+=("$1"); C_VERDICTS+=("$2"); C_DETAILS+=("${3:-}"); }

NOT_READY=0
VERSION_STRING=""
SYMSRC_TIER="none"
SYMSRC_PATH=""
SYMSRC_FILE=""
BUILD_COUNT=0
BUILD_ALL_COUNT=0
REF_COUNT=0
BUILD_COUNT=0
MISSING_COUNT=0
EXTRA_COUNT=0
BUILD_EVIDENCE=0

# ---------- 通用工具 ----------
extract_version_from() {
    # $1 = 文件；成功则打印 "Linux version ..." 串
    local f=$1 out=""
    [ -f "$f" ] || return 1
    case "$f" in
        *.gz)
            out=$(zcat -f -- "$f" 2>/dev/null \
                  | grep -a -o -m1 'Linux version [0-9][^[:cntrl:]]*' 2>/dev/null | head -1)
            ;;
        *.lz4)
            if command -v lz4 >/dev/null 2>&1; then
                out=$(lz4 -dc -- "$f" 2>/dev/null \
                      | grep -a -o -m1 'Linux version [0-9][^[:cntrl:]]*' 2>/dev/null | head -1)
            fi
            ;;
        *)
            out=$(grep -a -o -m1 'Linux version [0-9][^[:cntrl:]]*' "$f" 2>/dev/null | head -1)
            ;;
    esac
    [ -n "$out" ] || return 1
    printf '%s\n' "$out" | head -c 200
    return 0
}

# STG v2 text-protobuf → elf_symbol 名字（只取 is_defined: true）
stg_symbols() {
    awk '
        /^[ \t]*elf_symbol[ \t]*\{/ { inb=1; name=""; def=0; next }
        inb && /^[ \t]*name[ \t]*:/ {
            line=$0; sub(/^[^"]*"/, "", line); sub(/".*/, "", line); name=line; next
        }
        inb && /^[ \t]*is_defined[ \t]*:[ \t]*true/ { def=1; next }
        inb && /^[ \t]*\}/ { if (name != "" && def) print name; inb=0; next }
    ' "$1"
}

# Module.symvers → 由 vmlinux 定义的符号（KMI 必须落在这里）
symvers_kernel_symbols() {
    awk '
        {
            gsub(/\r/, "")
            n = split($0, a, "\t")
            if (n >= 3) { sym = a[2]; mod = a[3] }
            else {
                n = split($0, a, " ")
                if (n >= 3) { sym = a[2]; mod = a[3] }
                else next
            }
            if (mod == "vmlinux" && sym != "") print sym
        }
    ' "$1"
}

symvers_all_symbols() {
    # Module.symvers 全量符号（含 GKI 模块导出的），用于判断"符号是否存在于产物中"
    awk '
        {
            gsub(/\r/, "")
            n = split($0, a, "\t")
            if (n >= 3) { sym = a[2]; mod = a[3] }
            else {
                n = split($0, a, " ")
                if (n >= 3) { sym = a[2]; mod = a[3] }
                else next
            }
            if (sym != "") print sym
        }
    ' "$1"
}

find_in_dist() {
    # $1 = 相对/绝对 glob 名；打印首个命中（maxdepth 4）
    find "$DIST_DIR" -maxdepth 4 -type f -name "$1" 2>/dev/null | sort | head -1
}

# ---------- 头部 ----------
hr
say "GKI KMI 自检  $(date '+%Y-%m-%d %H:%M:%S %z')"
say "项目根   : $PROJECT_ROOT"
say "dist     : $DIST_DIR"
say "引用集   : $REF_STG"
say "日志     : $LOG"
say "工作目录 : $WORK"
hr

# ---------- C0 引用集完整性（与 dist 无关，永远执行） ----------
say ""
say "[C0] 引用集完整性（configs/kmi/）"
if [ ! -f "$REF_STG" ]; then
    say "  ✗ 缺少引用集：$REF_STG"
    record "C0 引用集" FAIL "缺少 $REF_STG"
else
    stg_symbols "$REF_STG" | LC_ALL=C sort -u > "$WORK/ref_syms.txt"
    REF_COUNT=$(wc -l < "$WORK/ref_syms.txt" | tr -d ' ')
    crc_n=$(grep -c 'crc: *0x' "$REF_STG" 2>/dev/null || true)
    say "  引用集符号数 : $REF_COUNT"
    say "  带 CRC 的行  : $crc_n"
    if [ "$REF_COUNT" -lt 1000 ]; then
        say "  ✗ 引用集解析出的符号数异常（<1000），STG 可能损坏"
        record "C0 引用集" FAIL "ref_syms=$REF_COUNT 异常"
    else
        say "  ✓ 引用集可解析"
        record "C0 引用集" PASS "ref_syms=$REF_COUNT crc=$crc_n"
    fi

    # 附带的厂商清单：只报告，零字节文件单独告警
    say "  附带的清单文件："
    for f in "$KMI_DIR"/*; do
        [ -f "$f" ] || continue
        sz=$(wc -c < "$f" | tr -d ' ')
        if [ "$sz" -eq 0 ]; then
            say "    ⚠ $(basename "$f")  0 字节（空占位，别当证据用）"
        else
            say "    · $(basename "$f")  ${sz} B"
        fi
    done
fi

# ---------- C1 dist 目录 ----------
say ""
say "[C1] dist 目录"
if [ ! -e "$DIST_DIR" ]; then
    NOT_READY=1
    say "  · dist 尚未产出：$DIST_DIR"
    say "    这不是脚本错误：构建还没落地（或路径写错）。等待下面这条命令完成："
    say "      cd sources/gki && tools/bazel run //common:kernel_aarch64_dist -- --dist_dir=<dir>"
    say "    本轮只做 C0（引用集）校验，C2–C5 跳过。"
    record "C1 dist 目录" SKIP "不存在：$DIST_DIR"
elif [ ! -d "$DIST_DIR" ]; then
    say "  ✗ $DIST_DIR 存在但不是目录"
    record "C1 dist 目录" FAIL "不是目录"
    NOT_READY=1
else
    nfiles=$(find "$DIST_DIR" -maxdepth 2 -type f 2>/dev/null | wc -l | tr -d ' ')
    if [ "$nfiles" -eq 0 ]; then
        say "  ⚠ 目录存在但为空（构建可能刚开始或 --dist_dir 指错）"
        record "C1 dist 目录" WARN "空目录"
    else
        say "  ✓ 存在，顶层以下文件数（maxdepth 2）: $nfiles"
        record "C1 dist 目录" PASS "files=$nfiles"
    fi
fi

# ---------- C2 内核版本串 ----------
say ""
say "[C2] 内核版本串（Image / vmlinux）"
if [ "$NOT_READY" -eq 1 ]; then
    say "  · 跳过（dist 未就绪）"
    record "C2 内核版本" SKIP "dist 未就绪"
else
    for cand in vmlinux Image Image.gz Image.lz4; do
        f=$(find_in_dist "$cand")
        [ -n "$f" ] || continue
        if VERSION_STRING=$(extract_version_from "$f"); then
            say "  ✓ 来源：$f"
            say "    $VERSION_STRING"
            BUILD_EVIDENCE=1
            record "C2 内核版本" PASS "$VERSION_STRING"
            break
        fi
    done
    if [ -z "$VERSION_STRING" ]; then
        say "  · 未能在 vmlinux/Image/Image.gz/Image.lz4 中解析出版本串"
        say "    （若只有 Image.lz4 且系统无 lz4 命令，属工具缺失，不是内核问题）"
        record "C2 内核版本" SKIP "无可解析镜像"
    fi
fi

# ---------- C3 符号集双向对比 ----------
say ""
say "[C3] 符号集双向对比（引用集 vs 构建产物）"

resolve_symsrc() {
    local f
    # dist 里的真实文件名有三种形态：
    #   Module.symvers（legacy build.sh） / kernel_aarch64_Module.symvers（Kleaf） / vmlinux.symvers
    for cand in "Module.symvers" "*_Module.symvers" "vmlinux.symvers" "*.symvers"; do
        f=$(find_in_dist "$cand")
        if [ -n "$f" ]; then
            SYMSRC_TIER="tier1"; SYMSRC_PATH=$f; SYMSRC_FILE=$(basename "$f"); return 0
        fi
    done
    if [ -f "$COMMON_DIR/Module.symvers" ]; then
        SYMSRC_TIER="tier2"; SYMSRC_PATH="$COMMON_DIR/Module.symvers"; return 0
    fi
    if [ -f "$COMMON_DIR/android/abi_gki_aarch64.stg" ]; then
        SYMSRC_TIER="tier3"; SYMSRC_PATH="$COMMON_DIR/android/abi_gki_aarch64.stg"; return 0
    fi
    if [ -f "$COMMON_DIR/abi/abi_gki_aarch64.stg" ]; then
        SYMSRC_TIER="tier3"; SYMSRC_PATH="$COMMON_DIR/abi/abi_gki_aarch64.stg"; return 0
    fi
    SYMSRC_TIER="none"; SYMSRC_PATH=""; return 1
}

if resolve_symsrc; then
    case "$SYMSRC_TIER" in
        tier1) say "  符号源：tier1（dist 里的 Module.symvers）" ;;
        tier2) say "  符号源：tier2（sources/gki/common/Module.symvers，构建后副本）" ;;
        tier3) say "  符号源：tier3（common/android/abi_gki_aarch64.stg，无构建产物）" ;;
    esac
    SYMSRC_FILE=${SYMSRC_FILE:-$(basename "$SYMSRC_PATH")}
    say "  路径   ：$SYMSRC_PATH"
    say "  文件名 ：$SYMSRC_FILE"

    if [ "$SYMSRC_TIER" = "tier3" ]; then
        say "  · 没有构建产物，无法做「构建 vs 引用」对比；本轮以 C0 为准。"
        say "    tier3 仅确认：KMI 定义本身就是构建输入（GKI 的 .stg 与 symbol list 同源）。"
        record "C3 符号集" SKIP "tier3：无构建产物可比"
    else
        symvers_kernel_symbols "$SYMSRC_PATH" | LC_ALL=C sort -u > "$WORK/build_syms.txt"
        symvers_all_symbols    "$SYMSRC_PATH" | LC_ALL=C sort -u > "$WORK/build_all_syms.txt"
        BUILD_COUNT=$(wc -l < "$WORK/build_syms.txt" | tr -d ' ')
        BUILD_ALL_COUNT=$(wc -l < "$WORK/build_all_syms.txt" | tr -d ' ')
        # 判 FAIL 的口径：KMI 符号在"产物的任何一个导出者"里都找不到
        comm -23 "$WORK/ref_syms.txt" "$WORK/build_all_syms.txt" > "$WORK/missing_in_build.txt"
        # 参考口径：仅由 vmlinux（core）定义的那部分
        comm -23 "$WORK/ref_syms.txt" "$WORK/build_syms.txt" > "$WORK/missing_vs_vmlinux.txt"
        comm -13 "$WORK/ref_syms.txt" "$WORK/build_all_syms.txt" > "$WORK/extra_vs_ref.txt"
        MISSING_COUNT=$(wc -l < "$WORK/missing_in_build.txt" | tr -d ' ')
        MISSING_VMLINUX_COUNT=$(wc -l < "$WORK/missing_vs_vmlinux.txt" | tr -d ' ')
        EXTRA_COUNT=$(wc -l < "$WORK/extra_vs_ref.txt" | tr -d ' ')
        MOD_EXPORTED_KMI=$((MISSING_VMLINUX_COUNT - MISSING_COUNT))

        say "  构建导出符号（vmlinux 定义）: $BUILD_COUNT"
        say "  构建导出符号（含 GKI 模块） : $BUILD_ALL_COUNT"
        say "  引用集（KMI）              : $REF_COUNT"
        say "  缺失（KMI 有、产物全无）   : $MISSING_COUNT  → $WORK/missing_in_build.txt"
        say "  仅由 GKI 模块导出的 KMI    : $MOD_EXPORTED_KMI  → $WORK/missing_vs_vmlinux.txt（不算缺失）"
        say "  多余（产物有、KMI 无）     : $EXTRA_COUNT  → $WORK/extra_vs_ref.txt"

        if [ "$MISSING_COUNT" -gt 0 ]; then
            say "  ✗ 有 $MISSING_COUNT 个 KMI 符号没出现在产物里（前 15 个）："
            head -15 "$WORK/missing_in_build.txt" | while read -r s; do say "      $s"; done
            record "C3 符号集" FAIL "missing=$MISSING_COUNT extra=$EXTRA_COUNT"
        else
            say "  ✓ 引用集是产物的子集（missing=0）"
            if [ "$EXTRA_COUNT" -eq 0 ]; then
                say "    extra=0：产物导出集恰好等于 KMI（开了 TRIM_UNUSED_KSYMS 的形态）"
            else
                say "    extra=$EXTRA_COUNT：产物导出全集大于 KMI（未 trim 的常态，非错误）"
            fi
            BUILD_EVIDENCE=1
            record "C3 符号集" PASS "missing=0 extra=$EXTRA_COUNT"
        fi
    fi
else
    say "  · 三级符号源全部缺失（dist / common/Module.symvers / common/android/*.stg 都不在）"
    record "C3 符号集" SKIP "无符号源"
fi

# ---------- C4 dist 里的 ABI 产物 ----------
say ""
say "[C4] dist 内 abi_gki_aarch64_* 产物"
if [ "$NOT_READY" -eq 1 ]; then
    say "  · 跳过（dist 未就绪）"
    record "C4 ABI 产物" SKIP "dist 未就绪"
else
    mapfile -t abi_files < <(find "$DIST_DIR" -maxdepth 4 -type f \
        \( -name 'abi_gki_aarch64' -o -name 'abi_gki_aarch64.*' \
           -o -name 'abi_gki_protected_exports_aarch64*' \
           -o -name 'gki_aarch64_protected_modules*' \) 2>/dev/null | sort)
    if [ "${#abi_files[@]}" -eq 0 ]; then
        say "  · dist 里没有任何 ABI 产物（kernel_aarch64_dist 的常态）"
        say "    ABI 文件由另一个 target 产出："
        say "      tools/bazel run //common:kernel_aarch64_abi_dist -- --dist_dir=<abi_dir>"
        record "C4 ABI 产物" SKIP "dist 未含 ABI 文件"
    else
        say "  找到 ${#abi_files[@]} 个："
        for f in "${abi_files[@]}"; do say "    · ${f#$DIST_DIR/}"; done
        missing_names=""
        for want in abi_gki_aarch64 abi_gki_aarch64.stg abi_gki_protected_exports_aarch64 gki_aarch64_protected_modules; do
            hit=0
            for f in "${abi_files[@]}"; do
                case "$(basename "$f")" in "$want"*) hit=1 ;; esac
            done
            [ "$hit" -eq 0 ] && missing_names="$missing_names $want"
        done
        core_hit=0
        for f in "${abi_files[@]}"; do
            case "$(basename "$f")" in abi_gki_aarch64*) core_hit=1 ;; esac
        done
        if [ -n "$missing_names" ] && [ "$core_hit" -eq 0 ]; then
            say "  · 只有 gki_aarch64_protected_modules，没有 abi_gki_aarch64* —— 说明本次跑的是"
            say "    //common:kernel_aarch64_dist，ABI 文件由另一个 target 产出："
            say "      tools/bazel run //common:kernel_aarch64_abi_dist -- --dist_dir=<abi_dir>"
            record "C4 ABI 产物" SKIP "ABI target 未跑（只有 protected_modules）"
        elif [ -n "$missing_names" ]; then
            say "  ✗ 缺少：$missing_names"
            record "C4 ABI 产物" FAIL "缺少:$missing_names"
        else
            say "  ✓ 四个核心 ABI 文件齐全"
            record "C4 ABI 产物" PASS "found=${#abi_files[@]}"
        fi
    fi
fi

# ---------- C5 版本串联校验 ----------
say ""
say "[C5] 版本串联（是否为本项目的 5.15 / android14）"
if [ -z "$VERSION_STRING" ]; then
    say "  · 跳过（没有版本串）"
    record "C5 版本串联" SKIP "无版本串"
else
    if printf '%s' "$VERSION_STRING" | grep -q ' 5\.15\.'; then
        if printf '%s' "$VERSION_STRING" | grep -q 'android14'; then
            say "  ✓ 5.15 + android14 均命中"
            record "C5 版本串联" PASS "5.15+android14"
        else
            say "  ⚠ 是 5.15，但版本串里没有 android14 标记（可能是纯上游/自编树）"
            record "C5 版本串联" WARN "缺 android14 标记"
        fi
    else
        say "  ✗ 不是 5.15.x：$VERSION_STRING"
        record "C5 版本串联" FAIL "非 5.15"
    fi
fi

# ---------- C6 产物清单（纯信息） ----------
say ""
say "[C6] dist 关键产物清单（信息项）"
if [ "$NOT_READY" -eq 1 ]; then
    say "  · 跳过（dist 未就绪）"
    record "C6 产物清单" SKIP "dist 未就绪"
else
    for pat in vmlinux System.map Image Image.lz4 Image.gz Module.symvers "*_Module.symvers" vmlinux.symvers kernel-headers.tar.gz "system_dlkm*"; do
        f=$(find_in_dist "$pat")
        if [ -n "$f" ]; then
            sz=$(wc -c < "$f" | tr -d ' ')
            say "  ✓ $(printf '%-24s' "$pat") ${sz} B"
        else
            say "  · $(printf '%-24s' "$pat") 缺失"
        fi
    done
    ko_n=$(find "$DIST_DIR" -maxdepth 3 -name '*.ko' -type f 2>/dev/null | wc -l | tr -d ' ')
    say "  · $(printf '%-24s' '*.ko 数量') $ko_n"
    sd=$(find "$DIST_DIR" -maxdepth 3 -type d -name 'system_dlkm*' 2>/dev/null | head -1)
    say "  · $(printf '%-24s' 'system_dlkm') ${sd:-（无）}"
    record "C6 产物清单" INFO "ko=$ko_n"
fi

# ---------- 汇总 ----------
n_pass=0; n_fail=0; n_skip=0; n_warn=0; n_info=0
for v in "${C_VERDICTS[@]}"; do
    case "$v" in
        PASS) n_pass=$((n_pass+1)) ;;
        FAIL) n_fail=$((n_fail+1)) ;;
        SKIP) n_skip=$((n_skip+1)) ;;
        WARN) n_warn=$((n_warn+1)) ;;
        INFO) n_info=$((n_info+1)) ;;
    esac
done
total=$((n_pass+n_fail+n_skip+n_warn+n_info))

RESULT=PASS
[ "$n_fail" -gt 0 ] && RESULT=FAIL
if [ "$RESULT" = "PASS" ] && [ "$BUILD_EVIDENCE" -eq 0 ]; then RESULT=NOT_READY; fi
if [ "$RESULT" = "PASS" ] && [ "$NOT_READY" -eq 1 ]; then RESULT=NOT_READY; fi

hr
say "检查明细"
i=0
while [ "$i" -lt "${#C_NAMES[@]}" ]; do
    printf -v line '  %-6s %-22s %s' "${C_VERDICTS[$i]}" "${C_NAMES[$i]}" "${C_DETAILS[$i]}"
    say "$line"
    i=$((i+1))
done
hr

ver_norm=$(printf '%s' "${VERSION_STRING:-none}" | sed -nE 's/^Linux version ([^ ]+).*/\1/p')
[ -z "$ver_norm" ] && ver_norm=$(printf '%s' "${VERSION_STRING:-none}" | tr ' ' '_' | cut -c1-60)
SUMMARY="SUMMARY result=$RESULT checks=$total pass=$n_pass fail=$n_fail skip=$n_skip warn=$n_warn info=$n_info symsrc=$SYMSRC_TIER symfile=${SYMSRC_FILE:-none} ref_syms=$REF_COUNT build_syms=$BUILD_COUNT build_all_syms=${BUILD_ALL_COUNT:-0} missing=$MISSING_COUNT extra=$EXTRA_COUNT version=$ver_norm dist=$DIST_DIR log=$LOG"
say "$SUMMARY"
printf '%s\n' "$SUMMARY" > "$WORK/summary.txt"
say ""

case "$RESULT" in
    PASS)       say "结论：全部硬性检查通过（SKIP 项见上）。"; exit 0 ;;
    FAIL)       say "结论：有 FAIL 项，按上面的提示定位。"; exit 1 ;;
    NOT_READY)  say "结论：构建产物尚未就绪；本脚本可随时重跑（幂等）。"; exit 2 ;;
esac
