#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0
#
# offline_verify.sh — P2.10 offline verification suite for begonia-gki-5.15.
#
# OFFLINE ONLY: this script never accesses the network, never flashes, never
# runs fastboot, never writes device partitions and never modifies the kernel
# sources. It only reads build artifacts / sources and writes under
# logs/offline/ (or the directory given with --out).
#
# Usage:
#   scripts/offline_verify.sh [--dist DIR] [--log FILE] [--out DIR]
#
# Final stdout line:  OFFLINE_VERIFY PASS=<n> FAIL=<n> SKIP=<n>
# Exit code: 0 = no FAIL, 1 = at least one FAIL, 2 = bad usage.

set -uo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
WS=$(cd -- "$SCRIPT_DIR/.." && pwd)

usage() {
	cat <<'U'
Usage: scripts/offline_verify.sh [options]

  --dist DIR   kernel artifact dist dir (default: artifacts/dist_begonia)
  --log FILE   explicit log file (default: <out>/offline_verify_<ts>.log)
  --out DIR    output directory for reports/artifacts (default: logs/offline)
  -h, --help   show this help

Checks (13): build_exit artifacts_present arch_check version_check config_diff
  kmi_symbols module_deps dts_compile pinctrl_tables image_budget
  boot_roundtrip warnings link_symbols

Missing inputs are reported as SKIP (with a reason), not FAIL.
U
}

resolve_path() {
	case "$1" in
		/*) printf '%s\n' "$1" ;;
		*)  printf '%s\n' "$WS/$1" ;;
	esac
}

DIST_IN="$WS/artifacts/dist_begonia"
OUT_IN=""
LOG_IN=""
while [ $# -gt 0 ]; do
	case "$1" in
		--dist)
			[ $# -ge 2 ] || { echo "error: --dist needs a value" >&2; exit 2; }
			DIST_IN="$2"; shift 2 ;;
		--log)
			[ $# -ge 2 ] || { echo "error: --log needs a value" >&2; exit 2; }
			LOG_IN="$2"; shift 2 ;;
		--out)
			[ $# -ge 2 ] || { echo "error: --out needs a value" >&2; exit 2; }
			OUT_IN="$2"; shift 2 ;;
		-h|--help)
			usage; exit 0 ;;
		*)
			echo "error: unknown argument: $1" >&2
			usage >&2
			exit 2 ;;
	esac
done

DIST=$(resolve_path "$DIST_IN")
if [ -n "$OUT_IN" ]; then
	OUT_DIR=$(resolve_path "$OUT_IN")
else
	OUT_DIR="$WS/logs/offline"
fi
mkdir -p "$OUT_DIR" || { echo "FATAL: cannot create $OUT_DIR" >&2; exit 2; }
if [ -n "$LOG_IN" ]; then
	LOG_FILE=$(resolve_path "$LOG_IN")
	mkdir -p "$(dirname -- "$LOG_FILE")" || exit 2
else
	LOG_FILE="$OUT_DIR/offline_verify_$(date +%Y%m%d_%H%M%S).log"
fi

exec 3>&1
exec >>"$LOG_FILE" 2>&1

say() { printf '%s\n' "$*"; printf '%s\n' "$*" >&3; }

REC_NAMES=()
REC_VERDICTS=()
REC_DETAILS=()
record() {
	REC_NAMES+=("$1")
	REC_VERDICTS+=("$2")
	REC_DETAILS+=("$3")
	say "RESULT $2 $1 - $3"
}

find_artifact() {
	[ -d "$DIST" ] || return 0
	case "$1" in
		Module.symvers)
			find "$DIST" -maxdepth 3 -type f \
				\( -name 'Module.symvers' -o -name '*_Module.symvers' \) \
				2>/dev/null | head -1 ;;
		modules.builtin)
			find "$DIST" -maxdepth 3 -type f -name 'modules.builtin*' \
				2>/dev/null | head -1 ;;
		.config)
			find "$DIST" -maxdepth 3 -type f -name '.config' \
				2>/dev/null | head -1 ;;
		*)
			find "$DIST" -maxdepth 3 -type f -name "$1" \
				2>/dev/null | head -1 ;;
	esac
}

latest_build_log() {
	ls -t "$WS"/logs/device_build_*.log 2>/dev/null | head -1
}

# ---------------------------------------------------------------- 1. build exit
check_build_exit() {
	local log rc ok
	log=$(latest_build_log)
	if [ -z "$log" ]; then
		record build_exit SKIP "no logs/device_build_*.log yet"
		return
	fi
	say "  build log: $log"
	rc=$(sed -nE 's/^--- exit code: ([0-9]+).*/\1/p' "$log" | tail -1)
	if grep -q '^BUILD_OK$' "$log"; then ok=1; else ok=0; fi
	if [ "$ok" -eq 1 ] && [ "${rc:-x}" = "0" ]; then
		record build_exit PASS "latest=$(basename "$log") exit=0 BUILD_OK"
	elif grep -q '^BUILD_FAILED$' "$log" || { [ -n "$rc" ] && [ "$rc" != "0" ]; }; then
		local why
		why=$(grep -E 'No rule to make target|fatal error|error:|undefined reference' "$log" | tail -1 | cut -c1-180)
		[ -n "$why" ] || why=$(grep -E '\*\*\*' "$log" | tail -1 | cut -c1-180)
		[ -n "$why" ] || why=$(grep -E 'ERROR:' "$log" | tail -1 | cut -c1-180)
		record build_exit FAIL "latest=$(basename "$log") exit=${rc:-?} BUILD_OK=no | ${why:-no error line}"
	else
		record build_exit SKIP "latest=$(basename "$log") lacks BUILD_OK/BUILD_FAILED marker (incomplete run)"
	fi
}

# ----------------------------------------------------------- 2. artifacts present
check_artifacts_present() {
	if [ ! -d "$DIST" ]; then
		record artifacts_present SKIP "dist dir missing: $DIST"
		return
	fi
	local names=(Image Image.gz Image.lz4 vmlinux System.map Module.symvers .config)
local optional=(modules.builtin modules.builtin.modinfo) skipped=() optfound=0
	local found=0 missing=() name path size
	for name in "${names[@]}"; do
		path=$(find_artifact "$name")
		if [ -n "$path" ] && [ -s "$path" ]; then
			size=$(stat -c '%s' "$path")
			say "  artifact $name=present size=$size path=$path"
			found=$((found + 1))
		elif [ -n "$path" ]; then
			say "  artifact $name=present-but-empty path=$path"
			missing+=("$name(empty)")
		else
			say "  artifact $name=MISSING"
			missing+=("$name")
		fi
	done
	for name in "${optional[@]}"; do
		path=$(find_artifact "$name")
		if [ -n "$path" ] && [ -s "$path" ]; then
			size=$(stat -c '%s' "$path")
			optfound=$((optfound + 1))
			say "  artifact $name=present size=$size path=$path (optional)"
		else
			skipped+=("$name")
			say "  artifact $name=SKIP (Kleaf target 未声明该 out, 不计入 FAIL)"
		fi
	done
	if [ "$found" -eq 0 ]; then
		record artifacts_present SKIP "dist has no kernel artifacts yet ($DIST)"
		return
	fi
	if [ "${#missing[@]}" -eq 0 ]; then
		record artifacts_present PASS "7/7 core present; optional present=${optfound}/2 skipped=${skipped[*]:-none}"
	else
		record artifacts_present FAIL "found=$found/7 missing=${missing[*]}"
	fi
}

# ---------------------------------------------------------------- 3. arch check
check_arch_check() {
	local vmlinux image detail rc verdicts=()
	vmlinux=$(find_artifact vmlinux)
	image=$(find_artifact Image)
	if [ -z "$vmlinux" ] && [ -z "$image" ]; then
		record arch_check SKIP "no vmlinux/Image in dist (artifacts not built yet)"
		return
	fi
	if [ -n "$vmlinux" ]; then
		detail=$(python3 - "$vmlinux" <<'PY'
import struct
import sys

path = sys.argv[1]
with open(path, "rb") as fh:
    head = fh.read(64)
if len(head) < 20 or head[:4] != b"\x7fELF":
    print("vmlinux: not an ELF file")
    sys.exit(1)
cls = {1: "ELF32", 2: "ELF64"}.get(head[4], "ELF?")
endian = {1: "LSB", 2: "MSB"}.get(head[5], "?")
machine = struct.unpack_from("<H", head, 18)[0] if endian == "LSB" else struct.unpack_from(">H", head, 18)[0]
print(f"vmlinux: {cls}/{endian} e_machine={machine}")
sys.exit(0 if cls == "ELF64" and endian == "LSB" and machine == 183 else 1)
PY
)
		rc=$?
		verdicts+=("elf=$([ $rc -eq 0 ] && echo ok || echo FAIL)")
		say "  $detail"
	fi
	if [ -n "$image" ]; then
		detail=$(python3 - "$image" <<'PY'
import struct
import sys

path = sys.argv[1]
with open(path, "rb") as fh:
    fh.seek(56)
    magic = fh.read(4)
    fh.seek(16)
    size = struct.unpack("<Q", fh.read(8))[0]
print(f"Image: magic={magic!r} image_size={size}")
sys.exit(0 if magic == b"ARM\x64" else 1)
PY
)
		rc=$?
		verdicts+=("arm64_magic=$([ $rc -eq 0 ] && echo ok || echo FAIL)")
		say "  $detail"
	fi
	local bad=0 v
	for v in "${verdicts[@]}"; do
		case "$v" in
			*FAIL*) bad=1 ;;
		esac
	done
	local summary
	summary=$(printf '%s ' "${verdicts[@]}")
	if [ "$bad" -eq 0 ]; then
		record arch_check PASS "$summary vmlinux=${vmlinux:-absent} Image=${image:-absent}"
	else
		record arch_check FAIL "$summary vmlinux=${vmlinux:-absent} Image=${image:-absent}"
	fi
}

# ------------------------------------------------------------- 4. version check
check_version_check() {
	local ver="" rel="" vmlinux
	vmlinux=$(find_artifact vmlinux)
	if [ -n "$vmlinux" ]; then
		ver=$(timeout 120 grep -a -m1 -o 'Linux version [^ ]*' "$vmlinux" 2>/dev/null | head -1 | awk '{print $3}')
	fi
	if [ -z "$ver" ]; then
		for rel in "$DIST/include/config/kernel.release" \
			   "$WS/sources/gki/common/include/config/kernel.release"; do
			if [ -f "$rel" ]; then
				ver=$(head -1 "$rel" | tr -d '[:space:]')
				[ -n "$ver" ] && break
			fi
		done
	fi
	if [ -z "$ver" ]; then
		record version_check SKIP "no vmlinux/include/config/kernel.release available"
		return
	fi
	case "$ver" in
		5.15.216*)
			local note=""
			case "$ver" in
				*-android*) note=" (Android/Kleaf suffix; 5.15.216 判定按子串, -maybe-dirty 源于 Kleaf --config=nogit)" ;;
			esac
			record version_check PASS "version=$ver$note" ;;
		5.15.*)    record version_check FAIL "version=$ver but expected 5.15.216-prefixed" ;;
		*)         record version_check FAIL "version=$ver is not 5.15.x" ;;
	esac
}

# --------------------------------------------------------------- 5. config diff
check_config_diff() {
	local distcfg ref report counts rc
	distcfg=$(find_artifact .config)
	ref="$WS/configs/defconfigs/gki_defconfig.515tag"
	[ -f "$ref" ] || ref="$WS/sources/gki/common/arch/arm64/configs/gki_defconfig"
	if [ -z "$distcfg" ] || [ ! -s "$distcfg" ]; then
		record config_diff SKIP "dist .config missing (no artifact yet)"
		return
	fi
	if [ ! -f "$ref" ]; then
		record config_diff SKIP "no reference defconfig (gki_defconfig.515tag / gki_defconfig)"
		return
	fi
	report="$OUT_DIR/config_diff_$(date +%Y%m%d_%H%M%S).txt"
	counts=$(python3 - "$ref" "$distcfg" "$report" <<'PY'
import sys

ref_path, dist_path, report_path = sys.argv[1:4]


def parse(path):
    values = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("# CONFIG_") and line.endswith(" is not set"):
                values[line[2:].split(" ", 1)[0]] = "n"
            elif line.startswith("CONFIG_"):
                key, _, value = line.partition("=")
                values[key] = value
    return values


ref = parse(ref_path)
dist = parse(dist_path)
added = sorted(set(dist) - set(ref))
removed = sorted(set(ref) - set(dist))
changed = sorted(k for k in set(ref) & set(dist) if ref[k] != dist[k])
same = len(set(ref) & set(dist)) - len(changed)

with open(report_path, "w", encoding="utf-8") as fh:
    fh.write("# config diff: reference defconfig -> dist .config\n")
    fh.write(f"# reference: {ref_path}\n")
    fh.write(f"# dist     : {dist_path}\n")
    fh.write(f"# ref_symbols={len(ref)} dist_symbols={len(dist)}\n")
    fh.write(f"# added={len(added)} removed={len(removed)} changed={len(changed)} same={same}\n")
    for title, items in (("ADDED (in dist only)", added),
                         ("REMOVED (in reference only)", removed),
                         ("CHANGED", changed)):
        fh.write(f"\n## {title} ({len(items)})\n")
        for key in items:
            if title == "CHANGED":
                fh.write(f"{key}: ref={ref[key]} dist={dist[key]}\n")
            else:
                value = dist.get(key, ref.get(key))
                fh.write(f"{key}={value}\n")

print(f"added={len(added)} removed={len(removed)} changed={len(changed)} "
      f"same={same} ref_total={len(ref)} dist_total={len(dist)}")
PY
)
	rc=$?
	if [ "$rc" -ne 0 ] || [ -z "$counts" ]; then
		record config_diff FAIL "config diff computation failed (rc=$rc)"
		return
	fi
	record config_diff PASS "$counts report=$report"
}

# ---------------------------------------------------------------- 6. KMI symbols
check_kmi_symbols() {
	local vs summary rc out
	vs="$WS/scripts/verify_kmi.sh"
	if [ ! -f "$vs" ]; then
		record kmi_symbols SKIP "scripts/verify_kmi.sh missing"
		return
	fi
	out="$OUT_DIR/kmi_verify_$(date +%Y%m%d_%H%M%S).txt"
	timeout 900 bash "$vs" "$DIST" >"$out" 2>&1
	rc=$?
	summary=$(grep -m1 '^SUMMARY ' "$out")
	if [ -z "$summary" ]; then
		if [ "$rc" -eq 2 ]; then
			record kmi_symbols SKIP "verify_kmi: NOT_READY (dist artifacts absent)"
		elif [ "$rc" -eq 124 ]; then
			record kmi_symbols FAIL "verify_kmi timeout after 900s log=$out"
		else
			record kmi_symbols FAIL "verify_kmi produced no SUMMARY (rc=$rc) log=$out"
		fi
		return
	fi
	say "  $summary"
	local missing extra result
	missing=$(printf '%s' "$summary" | sed -nE 's/.*missing=([0-9]+).*/\1/p')
	extra=$(printf '%s' "$summary" | sed -nE 's/.*extra=([0-9]+).*/\1/p')
	result=$(printf '%s' "$summary" | sed -nE 's/.*result=([A-Z_]+).*/\1/p')
	case "$result" in
		PASS)      record kmi_symbols PASS "result=PASS missing=${missing:-?} extra=${extra:-?} log=$out" ;;
		NOT_READY) record kmi_symbols SKIP "result=NOT_READY missing=${missing:-?} log=$out" ;;
		*)         record kmi_symbols FAIL "result=${result:-?} missing=${missing:-?} extra=${extra:-?} log=$out" ;;
	esac
}

# ---------------------------------------------------------------- 7. module deps
check_module_deps() {
	local depfile root line deps dep total=0 missing=0 missing_show="" ko
	depfile=$(find "$DIST" -maxdepth 3 -type f -name modules.dep 2>/dev/null | head -1)
	if [ -z "$depfile" ]; then
		record module_deps SKIP "no modules.dep in dist (no modules built yet)"
		return
	fi
	root=$(dirname -- "$depfile")
	while IFS= read -r line; do
		[ -n "$line" ] || continue
		total=$((total + 1))
		deps=${line#*:}
		for dep in $deps; do
			if [ ! -f "$root/$dep" ]; then
				missing=$((missing + 1))
				if [ "$(printf '%s' "$missing_show" | wc -w)" -lt 300 ]; then
					missing_show="$missing_show $dep"
				fi
			fi
		done
	done <"$depfile"
	ko=$(find "$DIST" -type f -name '*.ko' 2>/dev/null | wc -l)
	say "  modules.dep=$depfile entries=$total ko=$ko"
	if [ "$missing" -eq 0 ]; then
		record module_deps PASS "entries=$total deps_missing=0 ko_files=$ko"
	else
		record module_deps FAIL "entries=$total deps_missing=$missing missing:${missing_show}"
	fi
}

# --------------------------------------------------------------- 8. DTS compile
check_dts_compile() {
	local dtsdir work inc=() dts base fails=0 compiled=0 warn totalwarn=0
	dtsdir="$WS/sources/gki/common/arch/arm64/boot/dts/mediatek"
	shopt -s nullglob
	local dts_list=("$dtsdir"/mt6785*.dts)
	local dtsi_list=("$dtsdir"/mt6785*.dtsi)
	shopt -u nullglob
	if [ "${#dts_list[@]}" -eq 0 ]; then
		record dts_compile SKIP "no mt6785*.dts in $dtsdir (dtsi=${#dtsi_list[@]})"
		return
	fi
	if ! command -v dtc >/dev/null 2>&1; then
		record dts_compile SKIP "dtc not installed"
		return
	fi
	if ! command -v cpp >/dev/null 2>&1; then
		record dts_compile SKIP "cpp not installed"
		return
	fi
	inc=(-I "$WS/sources/gki/common/scripts/dtc/include-prefixes"
	     -I "$WS/sources/gki/common/include"
	     -I "$WS/sources/gki/common/arch/arm64/include"
	     -I "$dtsdir"
	     -I "$WS/sources/gki/common/arch/arm64/boot/dts")
	work="$OUT_DIR/dts_$(date +%Y%m%d_%H%M%S)"
	mkdir -p "$work"
	say "  dtc=$(dtc --version 2>/dev/null | head -1)"
	say "  cmd: cpp -nostdinc ${inc[*]} -undef -D__DTS__ -x assembler-with-cpp <dts> -o <pre.dts>"
	say "  cmd: dtc -I dts -O dtb -o <dtb> <pre.dts>"
	local details=""
	for dts in "${dts_list[@]}"; do
		base=$(basename -- "$dts" .dts)
		if ! cpp -nostdinc "${inc[@]}" -undef -D__DTS__ \
			-x assembler-with-cpp "$dts" -o "$work/$base.pre.dts" \
			2>"$work/$base.cpp.err"; then
			fails=$((fails + 1))
			details="$details $base:cpp-fail"
			say "  cpp failed for $base: $(head -2 "$work/$base.cpp.err" | tr '\n' ' ')"
			continue
		fi
		if ! dtc -I dts -O dtb -o "$work/$base.dtb" "$work/$base.pre.dts" \
			2>"$work/$base.dtc.err"; then
			fails=$((fails + 1))
			details="$details $base:dtc-fail"
			say "  dtc failed for $base: $(head -2 "$work/$base.dtc.err" | tr '\n' ' ')"
			continue
		fi
		warn=$(grep -c 'Warning' "$work/$base.dtc.err" 2>/dev/null || true)
		totalwarn=$((totalwarn + warn))
		if ! dtc -I dtb -O dts -o "$work/$base.re.dts" "$work/$base.dtb" \
			2>"$work/$base.re.dtc.err"; then
			fails=$((fails + 1))
			details="$details $base:reverse-fail"
			continue
		fi
		if ! dtc -I dts -O dtb -o "$work/$base.re.dtb" "$work/$base.re.dts" \
			2>>"$work/$base.re.dtc.err"; then
			fails=$((fails + 1))
			details="$details $base:reverse-compile-fail"
			continue
		fi
		if cmp -s "$work/$base.dtb" "$work/$base.re.dtb"; then
			compiled=$((compiled + 1))
			say "  ok $base warnings=$warn dtb=$(stat -c '%s' "$work/$base.dtb")B roundtrip=identical"
		else
			fails=$((fails + 1))
			details="$details $base:roundtrip-diff"
		fi
	done
	if [ "$fails" -ne 0 ]; then
		record dts_compile FAIL "compiled=$compiled/${#dts_list[@]} failures=$fails$details work=$work"
	else
		record dts_compile PASS "compiled=${#dts_list[@]}/${#dts_list[@]} dtc_warnings=$totalwarn roundtrip=identical work=$work"
	fi
}

# ------------------------------------------------------------ 9. pinctrl tables
check_pinctrl_tables() {
	local c h regs pins funcs eints verdict
	c="$WS/sources/gki/common/drivers/pinctrl/mediatek/pinctrl-mt6785.c"
	h="$WS/sources/gki/common/drivers/pinctrl/mediatek/pinctrl-mtk-mt6785.h"
	if [ ! -f "$c" ]; then
		record pinctrl_tables SKIP "pinctrl-mt6785.c not found (pinctrl driver not landed)"
		return
	fi
	if [ ! -f "$h" ]; then
		record pinctrl_tables FAIL "pinctrl-mt6785.c present but pinctrl-mtk-mt6785.h missing"
		return
	fi
	regs=$(grep -c '^[[:space:]]*\[PINCTRL_PIN_REG_' "$c" || true)
	pins=$(grep -c 'MTK_PIN(' "$h" || true)
	funcs=$(grep -c 'MTK_FUNCTION(' "$h" || true)
	eints=$(grep -c 'MTK_EINT_FUNCTION(' "$h" || true)
	say "  reg_cals=$regs pins=$pins functions=$funcs eint_functions=$eints (expected 13/211/1005)"
	say "  reg_cals array: $(grep -n 'reg_cals\[PINCTRL_PIN_REG_MAX\]' "$c" | head -1)"
	if grep -q 'pinctrl-mtk-mt6785.h' "$c"; then
		say "  header include: yes"
	else
		say "  header include: NO (tables not referenced by driver build?)"
	fi
	if [ "$regs" -eq 13 ] && [ "$pins" -eq 211 ] && [ "$funcs" -eq 1005 ]; then
		record pinctrl_tables PASS "reg_cals=13 pins=211 functions=1005 eint_functions=$eints"
	else
		verdict="reg_cals=$regs (expect 13) pins=$pins (expect 211) functions=$funcs (expect 1005)"
		record pinctrl_tables FAIL "$verdict"
	fi
}

# ---------------------------------------------------------------- 10. image budget
check_image_budget() {
	local found=0 over=() lines=() name limit path size margin
	for spec in "Image.gz:47185920" "Image.lz4:53477376" "Image:67108864"; do
		name=${spec%%:*}
		limit=${spec##*:}
		path=$(find_artifact "$name")
		if [ -z "$path" ] || [ ! -s "$path" ]; then
			lines+=("$name=absent")
			continue
		fi
		found=$((found + 1))
		size=$(stat -c '%s' "$path")
		margin=$((limit - size))
		lines+=("$name=size=$size limit=$limit margin=$margin")
		if [ "$size" -gt "$limit" ]; then
			over+=("$name(size=$size>limit=$limit margin=$margin)")
		fi
	done
	local line
	for line in "${lines[@]}"; do say "  budget $line"; done
	if [ "$found" -eq 0 ]; then
		record image_budget SKIP "no Image/Image.gz/Image.lz4 in dist yet"
		return
	fi
	if [ "${#over[@]}" -eq 0 ]; then
		record image_budget PASS "all present formats within GKI budget"
	else
		record image_budget FAIL "over budget: ${over[*]}"
	fi
}

# -------------------------------------------------------------- 11. boot roundtrip
check_boot_roundtrip() {
	local py stock out rc status fields bytes verdict
	py="$WS/scripts/pack_boot_offline.py"
	stock="${STOCK_BOOT_IMG:-/mnt/d/Project/REDMI/__boot_stock.img}"
	if [ ! -f "$py" ]; then
		record boot_roundtrip SKIP "scripts/pack_boot_offline.py missing"
		return
	fi
	if [ ! -f "$stock" ]; then
		record boot_roundtrip SKIP "stock boot image missing: $stock"
		return
	fi
	out="$OUT_DIR/boot_roundtrip_$(date +%Y%m%d_%H%M%S).txt"
	timeout 600 python3 "$py" --roundtrip --stock "$stock" --out "$OUT_DIR/boot" >"$out" 2>&1
	rc=$?
	status=$(grep -m1 '^ROUNDTRIP_STATUS=' "$out" | cut -d= -f2)
	fields=$(grep -m1 '^ROUNDTRIP_FIELDS=' "$out" | cut -d= -f2)
	bytes=$(grep -m1 '^ROUNDTRIP_BYTES=' "$out" | cut -d= -f2)
	verdict=$(grep -m1 '^ROUNDTRIP_VERDICT=' "$out" | cut -d= -f2)
	case "$status" in
		PASS|FAIL|SKIP)
			record boot_roundtrip "$status" "verdict=${verdict:-?} fields=${fields:-?} bytes=${bytes:-?} rc=$rc log=$out" ;;
		*)
			record boot_roundtrip FAIL "pack_boot_offline.py gave no ROUNDTRIP_STATUS (rc=$rc) log=$out" ;;
	esac
}

# ------------------------------------------------------------------ 12. warnings
check_warnings() {
	local log total report top
	log=$(latest_build_log)
	if [ -z "$log" ]; then
		record warnings SKIP "no device_build log to scan"
		return
	fi
	total=$(grep -c 'warning:' "$log" 2>/dev/null || true)
	report="$OUT_DIR/warnings_$(date +%Y%m%d_%H%M%S).txt"
	{
		printf '### warning summary from %s\n' "$log"
		printf 'total=%s\n\n' "$total"
		grep -oE '[^ :]+\.(c|h|S):[0-9]+:[0-9]+: warning:' "$log" 2>/dev/null |
			sed -E 's/:[0-9]+:[0-9]+: warning:$//' |
			sort | uniq -c | sort -rn | head -10
	} >"$report"
	top=$(grep -v -E '^(###|total=|$)' "$report" | head -3 | tr '\n' ';')
	say "  warnings total=$total top: ${top:-none}"
	record warnings PASS "total=$total report=$report"
}


# -------------------------------------------------------------- 13. link symbols
check_link_symbols() {
	local vmlinux nm bin report out rc
	vmlinux=$(find_artifact vmlinux)
	if [ -z "$vmlinux" ]; then
		record link_symbols SKIP "vmlinux missing in dist (no link evidence yet)"
		return
	fi
	bin=$(command -v llvm-nm 2>/dev/null || true)
	if [ -z "$bin" ]; then
		for c in "$WS/sources/gki/prebuilts/clang/host/linux-x86/llvm-binutils-stable/llvm-nm" \
			 "$WS/sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/llvm-nm"; do
			[ -x "$c" ] && { bin=$c; break; }
		done
	fi
	if [ -z "$bin" ]; then
		bin=$(command -v nm 2>/dev/null || true)
	fi
	if [ -z "$bin" ]; then
		record link_symbols SKIP "no llvm-nm/nm available to inspect vmlinux"
		return
	fi
	report="$OUT_DIR/link_symbols_$(date +%Y%m%d_%H%M%S).txt"
	out="$report"
	say "  nm=$bin vmlinux=$(basename "$vmlinux") size=$(stat -c '%s' "$vmlinux")"
	if ! timeout 300 "$bin" --defined-only "$vmlinux" >"$report.def" 2>"$report.err"; then
		record link_symbols FAIL "nm failed: $(head -1 "$report.err")"
		return
	fi
	timeout 300 "$bin" --undefined-only "$vmlinux" >"$report.und" 2>>"$report.err" || true
	local req=(mt6785_pinctrl_probe mt6785_pinctrl_driver mt6785_pinctrl_of_match mtk_pins_mt6785 \
	           clk_mt6785_init mt6785_clk_lock mtk_topckgen_mt6785_of_clk_init_driver \
	           mt_msdc_driver mt_msdc_ops pwrap_init pwrap_mt6785 pwrap_drv)
	local missing=() sym found=0 clkof undef
	{
		printf '### link_symbols report (P2.10 第 13 项)\n'
		printf 'vmlinux=%s size=%s nm=%s\n\n' "$vmlinux" "$(stat -c '%s' "$vmlinux")" "$bin"
		printf '## required symbols (Kbuild 已把驱动编进 vmlinux)\n'
	} >"$out"
	for sym in "${req[@]}"; do
		if grep -qE "[a-zA-Z] $sym\$" "$report.def"; then
			found=$((found + 1))
			printf 'OK   %s\n' "$sym" >>"$out"
		else
			missing+=("$sym")
			printf 'MISS %s\n' "$sym" >>"$out"
		fi
	done
	clkof=$(grep -cE '__of_table_mtk_.*_mt6785$' "$report.def" || true)
	undef=$(grep -cE 'mt6785|mtk6785' "$report.und" || true)
	{
		printf '\n## clk of_match tables: %s (require >=10)\n' "$clkof"
		grep -E '__of_table_mtk_.*_mt6785$' "$report.def" | sed -E 's/^[0-9a-f]+ [a-zA-Z] //' | sort
		printf '\n## undefined mt6785 symbols: %s (require 0)\n' "$undef"
		grep -E 'mt6785|mtk6785' "$report.und" || true
		printf '\n## all clean mt6785 defined symbols\n'
		grep -E 'mt6785|mtk6785' "$report.def" \
			| grep -vE '__initstub|__initcall|\.cfi|__crc|__ksymtab|__kstrtab' \
			| sed -E 's/^[0-9a-f]+ [a-zA-Z] //' | sort -u
	} >>"$out" 2>&1
	say "  required=$found/${#req[@]} clk_of_tables=$clkof undefined_mt6785=$undef report=$out"
	if [ "${#missing[@]}" -eq 0 ] && [ "$clkof" -ge 10 ] && [ "$undef" -eq 0 ]; then
		record link_symbols PASS "required=${#req[@]}/${#req[@]} clk_of_tables=$clkof (>=10) undef_mt6785=0 report=$out"
	else
		record link_symbols FAIL "required=$found/${#req[@]} missing=${missing[*]:-none} clk_of_tables=$clkof undef_mt6785=$undef report=$out"
	fi
}

# --------------------------------------------------------------------- driver
say "=== begonia-gki-5.15 offline verification suite (OFFLINE ONLY) ==="
say "DATE=$(date -Is)"
say "HOST=$(uname -srm)"
say "DIST=$DIST"
say "OUT_DIR=$OUT_DIR"
say "LOG=$LOG_FILE"
say "NOTICE=read-only; no network, no flashing, no device writes, no source edits"
say ""

check_build_exit
check_artifacts_present
check_arch_check
check_version_check
check_config_diff
check_kmi_symbols
check_module_deps
check_dts_compile
check_pinctrl_tables
check_image_budget
check_boot_roundtrip
check_warnings
check_link_symbols

npass=0
nfail=0
nskip=0
i=0
say ""
while [ "$i" -lt "${#REC_NAMES[@]}" ]; do
	case "${REC_VERDICTS[$i]}" in
		PASS) npass=$((npass + 1)) ;;
		FAIL) nfail=$((nfail + 1)) ;;
		*)    nskip=$((nskip + 1)) ;;
	esac
	i=$((i + 1))
done
say "OFFLINE_VERIFY_SUMMARY pass=$npass fail=$nfail skip=$nskip total=${#REC_NAMES[@]}"

{
	printf 'TIMESTAMP=%s\n' "$(date -Is)"
	printf 'DIST=%s\n' "$DIST"
	printf 'LOG=%s\n' "$LOG_FILE"
	i=0
	while [ "$i" -lt "${#REC_NAMES[@]}" ]; do
		printf '%s %s %s\n' "${REC_VERDICTS[$i]}" "${REC_NAMES[$i]}" "${REC_DETAILS[$i]}"
		i=$((i + 1))
	done
	printf 'OFFLINE_VERIFY PASS=%s FAIL=%s SKIP=%s\n' "$npass" "$nfail" "$nskip"
} >"$OUT_DIR/last_summary.txt"

say "OFFLINE_VERIFY PASS=$npass FAIL=$nfail SKIP=$nskip"
[ "$nfail" -eq 0 ] && exit 0
exit 1
