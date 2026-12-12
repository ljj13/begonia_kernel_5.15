#!/bin/bash
# check_env.sh — 环境自检（只读，不安装任何东西）
# 用法: scripts/check_env.sh
set -u
WS=$(cd "$(dirname "$0")/.." && pwd)
GKI="$WS/sources/gki"
PASS=0; WARN=0; FAIL=0
ok(){ printf '  [PASS] %s\n' "$*"; PASS=$((PASS+1)); }
warn(){ printf '  [WARN] %s\n' "$*"; WARN=$((WARN+1)); }
bad(){ printf '  [FAIL] %s\n' "$*"; FAIL=$((FAIL+1)); }

echo "== 1. 主机与资源 =="
echo "  host      : $(uname -srm)"
echo "  distro    : $(. /etc/os-release 2>/dev/null; echo "$PRETTY_NAME")"
echo "  cpu       : $(nproc) vCPU"
echo "  memory    : $(awk '/MemTotal/{printf "%.1f GiB", $2/1048576}' /proc/meminfo)"
echo "  swap      : $(awk '/SwapTotal/{printf "%.1f GiB", $2/1048576}' /proc/meminfo)"
echo "  disk $WS: $(df -h "$WS" | awk 'NR==2{print $4" free of "$2}')"
[ "$(nproc)" -ge 8 ] && ok "CPU ≥ 8" || warn "CPU < 8，编译会很慢"
[ "$(awk '/MemTotal/{print $2}' /proc/meminfo)" -ge 8000000 ] && ok "内存 ≥ 8 GiB" || warn "内存 < 8 GiB，Kleaf 可能 OOM"
[ "$(df -Pk "$WS" | awk 'NR==2{print $4}')" -ge 41943040 ] && ok "根分区可用 ≥ 40 GiB" || bad "根分区可用 < 40 GiB"

echo
echo "== 2. 主机工具 =="
for t in git python3 make ld unzip zip rsync cpio tar gzip lz4 zstd file openssl; do
  if command -v "$t" >/dev/null 2>&1; then ok "$t -> $(command -v "$t")"; else bad "缺少 $t"; fi
done
for t in bison flex bc java clang repo; do
  if command -v "$t" >/dev/null 2>&1; then ok "$t -> $(command -v "$t")"; else warn "缺少 $t（Kleaf 构建不强制，但部分路径需要）"; fi
done
if command -v java >/dev/null 2>&1; then echo "  java      : $(java -version 2>&1 | head -1)"; fi

echo
echo "== 3. 构建所需主机库 =="
need_pkgs="libssl-dev libelf-dev libncurses-dev bison flex bc cpio rsync zstd liblz4-tool"
missing=""
for p in $need_pkgs; do dpkg -s "$p" >/dev/null 2>&1 || missing="$missing $p"; done
if [ -z "$missing" ]; then ok "内核构建依赖齐全"; else warn "缺少包:$missing（可选安装: sudo apt-get install -y$missing）"; fi

echo
echo "== 4. 网络与代理 =="
echo "  http_proxy : ${http_proxy:-<unset>}"
for u in https://android.googlesource.com/ https://dl.google.com/ https://github.com/; do
  code=$(curl -s -o /dev/null -m 25 -w '%{http_code}' "$u" 2>/dev/null)
  case "$code" in 2*|3*) ok "$u -> $code" ;; *) bad "$u -> ${code:-timeout}" ;; esac
done

echo
echo "== 5. 源码与工具链 =="
if [ -d "$GKI/.repo" ]; then ok "repo 工作区存在: $GKI"; else warn "尚未 repo init: $GKI"; fi
if [ -d "$GKI/common/.git" ]; then
  ok "common 已同步: $(git -C "$GKI/common" rev-parse --short HEAD)"
  echo "     describe: $(git -C "$GKI/common" describe --tags --always 2>/dev/null)"
else warn "common 尚未同步"; fi
for d in prebuilts/clang/host/linux-x86 prebuilts/bazel/linux-x86_64 build/kernel prebuilts/jdk/jdk11; do
  [ -e "$GKI/$d" ] && ok "存在 $d" || warn "缺少 $d"
done
if ls "$GKI"/prebuilts/clang/host/linux-x86/ 2>/dev/null | grep -q '^clang-'; then
  echo "     clang 预编译版本: $(ls "$GKI"/prebuilts/clang/host/linux-x86/ | grep '^clang-' | tr '\n' ' ')"
fi
if [ -x "$GKI/tools/bazel" ]; then ok "tools/bazel 可执行"; else warn "tools/bazel 不可执行（linkfile 未生成？）"; fi

echo
echo "== 6. 上一轮产物与状态 =="
for f in "$WS/artifacts/dist/Image" "$WS/artifacts/dist/vmlinux" "$WS/logs/sync_state.txt"; do
  [ -e "$f" ] && ok "存在 $f ($(du -h "$f" | cut -f1))" || warn "缺失 $f"
done

echo
printf '== 汇总: PASS=%d WARN=%d FAIL=%d ==\n' "$PASS" "$WARN" "$FAIL"
[ "$FAIL" -eq 0 ] && echo "ENV_OK" || echo "ENV_HAS_FAILURES"
exit "$FAIL"   # 复核修正：FAIL>0 时不再恒返回 0（可被 CI 当门禁）
