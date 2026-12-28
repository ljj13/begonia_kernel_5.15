#!/bin/sh
set -eu
cd "$(dirname "$0")"
src=../../kernel/src/drivers/power/supply
tmp=$(mktemp -d ./build.XXXXXX)
trap 'rm -rf "$tmp"' EXIT
# Compile the real static functions without maintaining host copies.
awk '/^static int fg_scale\(/ {emit=1} /^static int fg_get_locked\(/ {exit} emit' "$src/begonia_fg_active.c" > "$tmp/sample.inc"
awk '/^int main\(/ {exit} {print}' ../fg_active_test/test.c > "$tmp/sim.inc"
for case in ../fg_active_test/test.c test.c; do
    gcc -std=gnu11 -Wall -Werror -fsanitize=undefined -fno-sanitize-recover=all \
        -I"$tmp" -I"$src" -I../battery_test/shim "$case" -o "$tmp/test"
    "$tmp/test"
done
python3 ../p353_fg/test_freshness.py
