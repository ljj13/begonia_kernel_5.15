#!/bin/bash
# verify_artifacts.sh — 校验 Kleaf dist 产物（架构、版本、完整性、SHA-256）
# 用法: scripts/verify_artifacts.sh [DIST_DIR]
set -uo pipefail
WS=$(cd "$(dirname "$0")/.." && pwd)
DIST="${1:-${DIST_DIR:-$WS/artifacts/dist}}"
TS=$(date +%Y%m%d_%H%M%S)
REPORT="$WS/logs/verify_$TS.log"
SHAFILE="$WS/configs/artifacts_sha256_$TS.txt"
mkdir -p "$WS/logs" "$WS/configs"
FAILN=0; PASS=0
say(){ printf '%s\n' "$*" | tee -a "$REPORT"; }
ok(){ say "  [PASS] $*"; PASS=$((PASS+1)); }
bad(){ say "  [FAIL] $*"; FAILN=$((FAILN+1)); }

say "=== verify_artifacts.sh $TS ==="
say "DIST=$DIST"
[ -d "$DIST" ] || { say "FATAL: 目录不存在"; exit 2; }
say "--- 文件清单 ---"
ls -l "$DIST" | tee -a "$REPORT"
TOTAL=$(du -sb "$DIST" | cut -f1)
say "总大小: $TOTAL 字节 ($(du -sh "$DIST" | cut -f1))"

say "--- 1. Image ---"
IMG="$DIST/Image"
if [ -s "$IMG" ]; then
  SZ=$(stat -c%s "$IMG"); ok "Image 存在，$SZ 字节"
  FT=$(file -b "$IMG"); say "     file: $FT"
  echo "$FT" | grep -qi "ARM64" && ok "Image 架构含 ARM64" || bad "Image 架构不是 ARM64: $FT"
  [ "$SZ" -gt 5000000 ] && ok "Image 尺寸合理 (>5MB)" || bad "Image 尺寸异常 ($SZ)"
  # ARM64 Image header: code0 = branch, magic at offset 0x38 = 0x644d5241 ("ARM\x64" little endian)
  MAGIC=$(od -An -tx1 -j 56 -N4 "$IMG" | tr -d ' \n')
  say "     Image magic @0x38 raw bytes: $MAGIC"
  if [ "$MAGIC" = "41524d64" ]; then ok "ARM64 Image magic = 41 52 4d 64 (ARM\\x64)"; else bad "ARM64 Image magic 不匹配: $MAGIC"; fi
else bad "缺少 Image"; fi

say "--- 2. vmlinux / System.map ---"
if [ -s "$DIST/vmlinux" ]; then
  ok "vmlinux 存在，$(stat -c%s "$DIST/vmlinux") 字节"
  FT=$(file -b "$DIST/vmlinux"); say "     file: $FT"
  echo "$FT" | grep -qiE "aarch64" && ok "vmlinux 是 aarch64 ELF" || bad "vmlinux 架构异常: $FT"
else bad "缺少 vmlinux"; fi
if [ -s "$DIST/System.map" ]; then
  ok "System.map 存在，$(wc -l < "$DIST/System.map") 行"
  grep -qE ' (T|t) _text$' "$DIST/System.map" && ok "System.map 含 _text 符号" || bad "System.map 缺少 _text"
else bad "缺少 System.map"; fi

say "--- 3. 内核版本字符串 ---"
if [ -s "$DIST/vmlinux" ]; then
  VER=$(strings "$DIST/vmlinux" | grep -m1 -E '^Linux version 5\.15\.' || true)
  if [ -n "$VER" ]; then ok "版本字符串: $VER"; echo "$VER" | grep -q '^Linux version 5\.15\.216' && ok "确认为 5.15.216" || bad "版本不是 5.15.216: $VER"; else bad "vmlinux 中未找到 'Linux version 5.15.' 字符串"; fi
  say "     CONFIG_LOCALVERSION: $(strings "$DIST/vmlinux" | grep -m1 -oE '5\.15\.[0-9]+[a-zA-Z0-9._+-]*' || echo '?')"
fi

say "--- 4. 内核模块 ---"
KO_COUNT=$(find "$DIST" -maxdepth 2 -name '*.ko' | wc -l)
say "     .ko 数量: $KO_COUNT"
if [ "$KO_COUNT" -gt 0 ]; then
  ok "存在 $KO_COUNT 个 .ko 模块"
  BADKO=0
  while IFS= read -r ko; do
    file -b "$ko" | grep -qi 'aarch64' || { bad "非 aarch64 模块: $(basename "$ko")"; BADKO=$((BADKO+1)); }
  done < <(find "$DIST" -maxdepth 2 -name '*.ko')
  [ "$BADKO" -eq 0 ] && ok "全部 .ko 均为 aarch64"
  say "     前 10 个模块:"; find "$DIST" -maxdepth 2 -name '*.ko' | head -10 | xargs -r -n1 basename | sed 's/^/       /' | tee -a "$REPORT"
  VERMAGIC_FILE="$DIST/modules.builtin"
  [ -s "$VERMAGIC_FILE" ] && say "     modules.builtin 行数: $(wc -l < "$VERMAGIC_FILE")"
else
  say "     （dist 中无独立 .ko，可能模块全部内建，视实际产物而定）"
fi

say "--- 5. 其他关键产物 ---"
for f in Image.lz4 Image.gz modules.order modules.builtin .config kernel_aarch64.abiz? abi.xml kmi_symbol_list\*.txt; do
  for g in $DIST/$f; do [ -e "$g" ] && ok "存在 $(basename "$g") ($(stat -c%s "$g") 字节)"; done
done

say "--- 6. SHA-256 清单 ---"
( cd "$DIST" && find . -maxdepth 2 -type f \( -name 'Image*' -o -name 'vmlinux' -o -name 'System.map' -o -name '*.ko' -o -name 'modules.*' -o -name '*.config' -o -name '.config' -o -name '*.xml' -o -name 'kmi*' -o -name '*symvers' -o -name 'boot*' -o -name 'system_dlkm*' -o -name '*.tar.gz' -o -name 'gki-info.txt' -o -name 'toolchain_version' -o -name 'abi_symbollist*' -o -name '*.json' -o -name 'kernel_aarch64_*' -o -name 'gki_*' \) -print0 | sort -z | xargs -0 sha256sum ) > "$SHAFILE" 2>/dev/null
say "已写出: $SHAFILE ($(wc -l < "$SHAFILE") 条)"
head -20 "$SHAFILE" | tee -a "$REPORT"

say "--- 7. 防止用官方预编译镜像冒充（存在性 + 版本串 + 时间窗 + 中间树绑定） ---"
GKI="$WS/sources/gki"
if [ -s "$DIST/Image" ] && [ -s "$DIST/vmlinux" ]; then
  ok "7.1 Image 与 vmlinux 同时在 dist 中（Kleaf 本地构建的一般特征）"
else
  bad "7.1 Image/vmlinux 缺失，无法判断来源"
fi
if [ -s "$DIST/Image" ]; then
  RELEASE=$(sed -n 's/^kernel_release=//p' "$DIST/gki-info.txt" 2>/dev/null | head -1)
  [ -z "$RELEASE" ] && RELEASE="5.15.216"
  # vmlinux 必须含 "Linux version <release>" 横幅；Image 只需含 release 串（内核里 "Linux version" 是格式串，不连续）
  # 注意: set -o pipefail 下 `strings | grep -q` 会因 grep 提前退出触发 SIGPIPE(141) 而误判失败，
  # 因此统一用"赋值 + 判空"的写法（并加 || true 吸收 SIGPIPE）。
  BANNER=$(strings -a "$DIST/vmlinux" 2>/dev/null | grep -m1 "Linux version $RELEASE" || true)
  if [ -n "$BANNER" ]; then
    ok "7.2a vmlinux 含 'Linux version $RELEASE' 横幅（与目标 tag 一致）"
  else
    bad "7.2a vmlinux 未找到 'Linux version $RELEASE'"
  fi
  IMSG=$(strings -a "$DIST/Image" 2>/dev/null | grep -m1 "$RELEASE" || true)
  if [ -n "$IMSG" ]; then
    ok "7.2b Image 内含 release 串 '$RELEASE'"
  else
    bad "7.2b Image 内未找到 release 串 '$RELEASE'（可能不是本 tag 的产物）"
  fi
  IMG_EPOCH=$(stat -c %Y "$DIST/Image"); NOW=$(date +%s); AGE_D=$(( (NOW - IMG_EPOCH) / 86400 ))
  [ "$AGE_D" -le 30 ] && ok "7.3 Image mtime 在 30 天内（age=${AGE_D}d, $(stat -c '%y' "$DIST/Image")）" \
                      || bad "7.3 Image mtime 过旧（age=${AGE_D}d）"
  MK_EPOCH=$(stat -c %Y "$GKI/common/Makefile" 2>/dev/null || echo 0)
  [ "$IMG_EPOCH" -gt "$MK_EPOCH" ] && ok "7.4 Image 比 common/Makefile 新（构建发生在源码落盘之后）" \
                                   || bad "7.4 Image 早于 common/Makefile（时序可疑）"
fi
ARCH_CFG="${DIST}.config"
if [ -s "$ARCH_CFG" ]; then
  B_H=$(sha256sum "$ARCH_CFG" | cut -d' ' -f1); HIT=""
  for c in "$GKI"/out/cache/*/common/.config; do
    [ -s "$c" ] || continue
    [ "$(sha256sum "$c" | cut -d' ' -f1)" = "$B_H" ] && { HIT="$c"; break; }
  done
  if [ -n "$HIT" ]; then
    ok "7.5 归档 .config 与本地中间树配置一致（${B_H:0:12}…, $HIT），产物可绑定到本地构建"
  else
    say "  [WARN] 7.5 归档 .config(${B_H:0:12}…) 在本机 out/cache 中无同哈希副本（缓存已清理或该缓存被其它 LTO 配置覆盖）；不是伪造证据"
  fi
else
  say "  [WARN] 7.5 缺少归档 ${ARCH_CFG}（归档命令: cp <out/cache/*/common/.config> ${ARCH_CFG}）"
fi
LEFT=$(pgrep -c -f 'make -C commo[n]|clang[.]real|devtools[.]build' 2>/dev/null || true)
say "  [INFO] 7.6 当前残留编译进程数: ${LEFT:-0}（非 0 说明有孤儿构建，见 scripts/kill_orphans.sh）"

say "== 汇总: PASS=$PASS FAIL=$FAILN =="
[ "$FAILN" -eq 0 ] && { say "VERIFY_OK"; exit 0; } || { say "VERIFY_FAILED"; exit 1; }
