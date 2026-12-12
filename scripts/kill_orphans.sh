#!/bin/bash
# kill_orphans.sh — 清理 Kleaf 中断后残留的编译进程树
# 背景：`--config=local` 下 Kleaf 把编译交给 detached 的 make 进程树；
#       杀掉 bazel server 后 `make -C common`/clang/lld 仍会继续跑（实测 19 分 29 秒、13 GiB）。
#       详见 docs/P1_BUILD_TROUBLESHOOTING.md F14。
# 用法: scripts/kill_orphans.sh [--quiet]   # 退出码 0=已清干净，5=仍有残留
set -uo pipefail
QUIET="${1:-}"
say(){ [ -n "$QUIET" ] || printf '%s\n' "$*"; }

# 正则里的字符类（[n] 等）用于避免 pkill 匹配到本脚本自身的命令行
kill_one(){
  local pat="$1" name="$2" n
  n=$(pgrep -c -f "$pat" 2>/dev/null || true); n=${n:-0}
  if [ "$n" -gt 0 ]; then
    say "kill $name: $n 个进程"
    pkill -9 -f "$pat" 2>/dev/null || true
  fi
}
kill_one 'make -C commo[n]' 'kernel make'
kill_one 'process-wrappe[r]' 'bazel process-wrapper'
kill_one 'clang[.]real' 'clang'
kill_one 'ld[.]lld' 'lld'
kill_one 'devtools[.]build' 'bazel server'
kill_one 'local-spawn-runne[r]' 'bazel spawn runner'

sleep 3
left=$(pgrep -c -f 'make -C commo[n]|process-wrappe[r]|clang[.]real|ld[.]lld|devtools[.]build' 2>/dev/null || true)
left=${left:-0}
say "orphans_left=$left"
free -g | sed -n '2p' | sed 's/^/mem: /'
[ "$left" -eq 0 ] && exit 0 || exit 5
