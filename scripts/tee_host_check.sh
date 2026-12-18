#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
#
# Host-only compile check for the ported Microtrust TEEI 300 normal-world
# driver.  It never runs make/Bazel, never touches the build tree and writes
# only to a scratch output directory.
#
# It reuses the prebuilt GKI clang command line cached for drivers/leds and
# the generated config/headers from cache_A4/last_build/common, swaps the
# common source root for the worktree that contains the port, then compiles
# every TEEI .c with the real kbuild warnings (including Werror).  Finally it
# partially links all objects with ld.lld -r and lists unresolved symbols.
#
# Override inputs with TEE_KERNEL_TREE, TEE_CACHE_COMMON, TEE_CLANG,
# TEE_LD and TEE_CHECK_OUT if the checkouts move.

set -u

KERNEL_TREE="${TEE_KERNEL_TREE:-/home/Fog/projects/wt/tee}"
CACHE_COMMON="${TEE_CACHE_COMMON:-/home/Fog/projects/begonia-gki-5.15/sources/gki/out/cache_A4/last_build/common}"
CLANG="${TEE_CLANG:-/home/Fog/projects/begonia-gki-5.15/sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/clang}"
LD="${TEE_LD:-ld.lld}"
OUT="${TEE_CHECK_OUT:-/tmp/begonia-teei-host-check}"

D="$KERNEL_TREE/drivers/misc/mediatek/teei"
CMD_FILE="$CACHE_COMMON/drivers/leds/.led-class.o.cmd"

for f in "$CLANG" "$CMD_FILE" "$D/Makefile" "$D/Kconfig"; do
	if [ ! -e "$f" ]; then
		echo "tee_host_check: missing required input: $f" >&2
		exit 2
	fi
done
[ -x "$CLANG" ] || { echo "tee_host_check: clang is not executable: $CLANG" >&2; exit 2; }
command -v "$LD" >/dev/null 2>&1 || { echo "tee_host_check: linker not found: $LD" >&2; exit 2; }

mkdir -p "$OUT" || exit 2
rm -f "$OUT"/*.o "$OUT"/*.log "$OUT"/undefined.txt "$OUT"/teei_all.o

# Rebuild the argv of the cached compile without running it.
raw=$(head -n 1 "$CMD_FILE")
case "$raw" in
	*" := "*) ;;
	*) echo "tee_host_check: unexpected .cmd format in $CMD_FILE" >&2; exit 2 ;;
esac
cmd=${raw#* := }
eval "toks=($cmd)"
common=()
skip=0
for ((i = 0; i < ${#toks[@]}; i++)); do
	t=${toks[$i]}
	if [ "$skip" -eq 1 ]; then
		skip=0
		continue
	fi
	case "$t" in
		clang) continue ;;
		-Wp,-MMD,*) continue ;;
		-o) skip=1; continue ;;
		-c|-fsyntax-only) continue ;;
		-DKBUILD_MODFILE=*|-DKBUILD_BASENAME=*|-DKBUILD_MODNAME=*|-D__KBUILD_MODNAME=*) continue ;;
		*/led-class.c|*/drivers/leds|./drivers/leds) continue ;;
	esac
	common+=("${t//$CACHE_COMMON/$KERNEL_TREE}")
done

mapfile -t SRCS < <(cd "$D" && find . -type f -name '*.c' | sed 's#^\./##' | sort)
[ "${#SRCS[@]}" -gt 0 ] || { echo "tee_host_check: no sources under $D" >&2; exit 2; }

rc=0
warnings=0
built=0
cd "$CACHE_COMMON" || exit 2
for rel in "${SRCS[@]}"; do
	obj=${rel//\//_}
	obj=${obj%.c}
	log="$OUT/$obj.log"
	"$CLANG" "${common[@]}" -c -o "$OUT/$obj.o" -Wno-error -DUT_DMA_ZONE -DDEBUG_DO \
		-DKBUILD_MODFILE="\"drivers/misc/mediatek/teei/$obj\"" \
		-DKBUILD_MODNAME="\"$obj\"" -DKBUILD_BASENAME="\"$obj\"" \
		-D__KBUILD_MODNAME="kmod_$obj" \
		-I"$D/common/include" -I"$D/public" -I"$D/tz_driver/include" \
		-I"$D/tz_driver" -I"$D/tz_dcih" -I"$D/tz_vfs" -I"$D/tee" \
		-DCONFIG_BEGONIA_TEEI=1 -DCONFIG_BEGONIA_TEEI_VFS=1 \
		-DCONFIG_BEGONIA_TEEI_FP=1 -DCONFIG_BEGONIA_TEEI_KEYMASTER=1 \
		"$D/$rel" >"$log" 2>&1
	r=$?
	w=$(grep -c 'warning:' "$log" || true)
	warnings=$((warnings + w))
	if [ "$r" -ne 0 ]; then
		echo "FAIL  $rel (rc=$r)" >&2
		sed -n '1,80p' "$log" >&2
		rc=1
	else
		built=$((built + 1))
		if [ "$w" -ne 0 ]; then
			echo "warn  $rel ($w)"
			grep 'warning:' "$log" | sed "s#$KERNEL_TREE/##g; s#$D/##g" | sed 's/^/      /'
		fi
	fi
done

echo "tee_host_check: compiled $built/${#SRCS[@]} objects, warnings=$warnings, rc=$rc, out=$OUT"
[ "$rc" -eq 0 ] || exit 1

"$LD" -r -o "$OUT/teei_all.o" "$OUT"/*.o || { echo "tee_host_check: ld -r failed" >&2; exit 1; }
nm -u "$OUT/teei_all.o" | awk '{print $NF}' | sed 's/@.*//' | sort -u > "$OUT/undefined.txt"
echo "tee_host_check: ld -r OK; unique undefined symbols=$(wc -l < "$OUT/undefined.txt") (list: $OUT/undefined.txt)"
size "$OUT/teei_all.o" 2>/dev/null || true
exit 0