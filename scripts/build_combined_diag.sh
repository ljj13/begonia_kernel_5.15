#!/usr/bin/env bash
# P3-D.8.2 — forced, reproducible build of the begonia combined debug image
# (Safe Dashboard Route A + Boot State + USB gadget + combined diagnostic initramfs).
#
# Fails closed: a dist with missing configs/symbols, an old watchdog revision,
# a dirty source tree, missing Bazel target evidence, or a bad packed image can
# never be published under artifacts/begonia-p3d8-usb-diagnostic-boot.img.
set -euo pipefail
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=0

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(dirname -- "$SCRIPT_DIR")
SRC="$ROOT/tools/combined_diag_initramfs"
TARGET="//common:kernel_aarch64_begonia_v201_combined_dist"
FINAL_NAME="begonia-p3c13-v201-combined-boot.img"
APPEND_CMDLINE="ignore_loglevel loglevel=8 clk_ignore_unused cpuidle.off=1 begonia.diag_level=2 printk.devkmsg=on rdinit=/init usbdiag.timeout=1800 usbdiag.interval=5 usbdiag.fulllog=60 usbdiag.action=poweroff usbdiag.host_timeout=900 usbdiag.proto=3"

DIST=""
OUT_DIR="$ROOT/artifacts"
STOCK="${BEGONIA_STOCK_IMG:-/mnt/d/Project/REDMI/__boot_stock.img}"
COMMON="${BEGONIA_COMMON:-/home/Fog/projects/begonia-gki-5.15/sources/gki/common}"
BUILD_LOG="${BEGONIA_BUILD_LOG:-}"
ALLOW_INVALID=0

usage() {
    cat <<'EOF'
Usage: scripts/build_combined_diag.sh --dist DIR [options]
  --dist DIR                    Bazel dist containing Image, Image.gz, .config,
                                System.map, vmlinux and mt6785-begonia.dtb (required)
  --out-dir DIR                 output root (default: <repo>/artifacts)
  --stock PATH                  stock boot image supplying header geometry
  --common PATH                 GKI common worktree used by the kernel build
  --build-log PATH              Bazel log with TARGET=... and final BUILD_OK
  --allow-invalid-candidate     offline smoke only: pack/verify a candidate but
                                keep it in an INVALID_FOR_DEVICE_TEST directory
                                and still exit non-zero when provenance fails
Report failures to the operator; never flash a candidate lacking a PASS report.
EOF
}

die() { echo "BUILD_COMBINED_DIAG_ERROR: $*" >&2; exit 2; }
need_val() { [[ $# -ge 2 && -n "$2" ]] || die "missing value for $1"; }

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dist) need_val "$@"; DIST="$2"; shift 2 ;;
        --out-dir) need_val "$@"; OUT_DIR="$2"; shift 2 ;;
        --stock) need_val "$@"; STOCK="$2"; shift 2 ;;
        --common) need_val "$@"; COMMON="$2"; shift 2 ;;
        --build-log) need_val "$@"; BUILD_LOG="$2"; shift 2 ;;
        --allow-invalid-candidate) ALLOW_INVALID=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "unknown argument: $1 (see --help)" ;;
    esac
done

[[ -n "$DIST" ]] || die "--dist DIR is required"
[[ -d "$DIST" ]] || die "dist directory not found: $DIST"
DIST=$(cd "$DIST" && pwd)
[[ -f "$STOCK" ]] || die "stock boot image not found: $STOCK (set BEGONIA_STOCK_IMG or --stock)"
[[ -d "$COMMON" ]] || die "GKI common worktree not found: $COMMON (set BEGONIA_COMMON or --common)"
[[ -f "$SRC/init.c" && -f "$SRC/Makefile" && -f "$SRC/tools/mk_initramfs.py" ]] || die "initramfs sources missing under $SRC"
for tool in aarch64-linux-gnu-gcc python3 make readelf file ldd sha256sum qemu-aarch64-static; do
    command -v "$tool" >/dev/null 2>&1 || die "required host tool missing: $tool"
done
mkdir -p "$OUT_DIR"
OUT_DIR=$(cd "$OUT_DIR" && pwd)
STAMP=$(date -u +%Y%m%d_%H%M%S)
DIST_NAME=$(basename "$DIST")
if [[ "$ALLOW_INVALID" -eq 1 ]]; then
    RUN_DIR="$OUT_DIR/p3d8_combined_offline_INVALID_${DIST_NAME}"
    STAGE="$RUN_DIR/build_${STAMP}"
else
    RUN_DIR="$OUT_DIR"
    STAGE="$OUT_DIR/p3c13_v201_combined_build_${STAMP}"
fi
mkdir -p "$STAGE"
echo "STAGE=$STAGE"

cleanup() { make -C "$SRC" clean >/dev/null 2>&1 || true; }
trap cleanup EXIT

# ---- 1. compile only from committed repository sources ----------------------
echo "[1/8] compile static init + simulation build"
make -C "$SRC" clean >/dev/null
make -C "$SRC" all init.sim > "$STAGE/compile.log" 2>&1 || { cat "$STAGE/compile.log" >&2; die "init compile failed"; }
cp "$SRC/init" "$STAGE/init"
cp "$SRC/init.sim" "$STAGE/init.sim"
aarch64-linux-gnu-gcc --version | head -1 > "$STAGE/toolchain.txt"
qemu-aarch64-static --version | head -1 >> "$STAGE/toolchain.txt"
python3 --version >> "$STAGE/toolchain.txt"
sha256sum "$STAGE/init" "$STAGE/init.sim" | tee "$STAGE/binary_sha256.txt"

# ---- 2. static binary/initramfs-source checks -------------------------------
echo "[2/8] static ELF checks"
{
    echo "== file(init) =="; file "$STAGE/init"
    echo "== readelf -h init =="; readelf -h "$STAGE/init"
    echo "== program headers (INTERP must be absent) =="; readelf -lW "$STAGE/init"
    echo "== dynamic section (must be absent) =="; readelf -dW "$STAGE/init" 2>&1 || true
    echo "== ldd (must not be dynamic) =="; ldd "$STAGE/init" 2>&1 || true
    echo "== file(init.sim) =="; file "$STAGE/init.sim"
    echo "== sha256 =="; sha256sum "$STAGE/init" "$STAGE/init.sim"
} > "$STAGE/static_checks.txt"
file "$STAGE/init" | grep -q 'ELF 64-bit LSB executable, ARM aarch64' || die "init is not a 64-bit ARM ELF executable"
file "$STAGE/init" | grep -q 'statically linked' || die "init is not statically linked"
file "$STAGE/init" | grep -q 'stripped' || die "init is not stripped"
file "$STAGE/init.sim" | grep -q 'ELF 64-bit LSB executable, ARM aarch64' || die "init.sim is not AArch64"
hdr=$(readelf -h "$STAGE/init")
grep -q 'Class:.*ELF64' <<<"$hdr" || die "init ELF class is not ELF64"
grep -q 'Type:.*EXEC' <<<"$hdr" || die "init is not a non-PIE EXEC"
grep -q 'Machine:.*AArch64' <<<"$hdr" || die "init machine is not AArch64"
if readelf -lW "$STAGE/init" | grep -q 'INTERP'; then die "init has a PT_INTERP program interpreter"; fi
if readelf -dW "$STAGE/init" 2>&1 | grep -Eq 'NEEDED|Shared library:'; then die "init has dynamic dependencies"; fi
ldd_out=$(ldd "$STAGE/init" 2>&1 || true)
if grep -Eq '=> /|libc\.so|ld-linux' <<<"$ldd_out"; then die "ldd reports dynamic dependencies for init"; fi
init_sha=$(sha256sum "$STAGE/init" | awk '{print $1}')
grep -q "$init_sha" "$SRC/initramfs.list" 2>/dev/null || true
echo "STATIC_CHECKS_OK init_sha256=$init_sha"

# ---- 3. QEMU user-mode simulation and protocol/failure-path tests -----------
echo "[3/8] QEMU user-mode tests"
mkdir -p "$STAGE/sim_work" "$STAGE/protocol_work"
python3 "$SRC/tests/sim_tests.py" --qemu qemu-aarch64-static --init "$STAGE/init.sim" --workdir "$STAGE/sim_work" --json-out "$STAGE/sim_tests.json" > "$STAGE/sim_tests.log" 2>&1 || { tail -80 "$STAGE/sim_tests.log" >&2; die "sim_tests.py failed"; }
tail -3 "$STAGE/sim_tests.log"
python3 "$SRC/tests/protocol_tests.py" --qemu qemu-aarch64-static --init "$STAGE/init.sim" --workdir "$STAGE/protocol_work" --out "$STAGE/protocol_tests.json" > "$STAGE/protocol_tests.log" 2>&1 || { tail -80 "$STAGE/protocol_tests.log" >&2; die "protocol_tests.py failed"; }
grep '^PASS\|^FAIL' "$STAGE/protocol_tests.log"

# ---- 4. deterministic initramfs, built twice and byte-compared -------------
echo "[4/8] deterministic initramfs build"
python3 "$SRC/tools/mk_initramfs.py" --init "$STAGE/init" --out "$STAGE/initramfs.cpio.gz" --list "$STAGE/initramfs.list" > "$STAGE/initramfs_build.log"
mkdir -p "$STAGE/repro"
python3 "$SRC/tools/mk_initramfs.py" --init "$STAGE/init" --out "$STAGE/repro/initramfs.cpio.gz" --list "$STAGE/repro/initramfs.list" > "$STAGE/repro/initramfs_build.log"
cmp -s "$STAGE/initramfs.cpio.gz" "$STAGE/repro/initramfs.cpio.gz" || die "initramfs build is not reproducible (gzip differs)"
cmp -s "$STAGE/initramfs.list" "$STAGE/repro/initramfs.list" || die "initramfs inventory is not reproducible"
# Generated inventory is evidence in staging only; never let it dirty the repo.
rm -f "$SRC/initramfs.list"
cat "$STAGE/initramfs_build.log"
RD_SHA=$(sha256sum "$STAGE/initramfs.cpio.gz" | awk '{print $1}')
printf 'ramdisk_sha256=%s bytes=%s reproducible=byte-identical\n' "$RD_SHA" "$(stat -c %s "$STAGE/initramfs.cpio.gz")" > "$STAGE/reproducibility.txt"

# ---- 5. offline boot image pack --------------------------------------------
echo "[5/8] offline boot image pack (project pack_boot_offline.py)"
DTB=""
for cand in "$DIST/mt6785-begonia.dtb" "$DIST/dtb/mt6785-begonia.dtb" "$DIST/dtb/mediatek/mt6785-begonia.dtb"; do
    if [[ -f "$cand" ]]; then DTB="$cand"; break; fi
done
if [[ -z "$DTB" ]]; then
    DTB=$(find "$DIST" -maxdepth 4 -type f -name 'mt6785-begonia.dtb' -print -quit)
fi
[[ -n "$DTB" && -f "$DTB" ]] || die "mt6785-begonia.dtb not found under $DIST"
python3 "$ROOT/scripts/pack_boot_offline.py" --pack --stock "$STOCK" --kernel "$DIST/Image.gz" --ramdisk "$STAGE/initramfs.cpio.gz" --dtb "$DTB" --mtk-image-gz-dtb --append-cmdline "$APPEND_CMDLINE" --out "$STAGE/pack_out" > "$STAGE/pack.log" 2>&1 || { tail -80 "$STAGE/pack.log" >&2; die "pack_boot_offline.py failed"; }
PACK_IMAGE=$(sed -n 's/^PACK_IMAGE=//p' "$STAGE/pack.log" | tail -1)
if [[ -z "$PACK_IMAGE" || ! -f "$PACK_IMAGE" ]]; then
    PACK_IMAGE=$(find "$STAGE/pack_out" -type f -name 'boot_*.img' -print -quit || true)
fi
[[ -n "$PACK_IMAGE" && -f "$PACK_IMAGE" ]] || { tail -80 "$STAGE/pack.log" >&2; die "packer produced no boot image"; }
cp "$PACK_IMAGE" "$STAGE/$FINAL_NAME"
grep -E 'PACK_STATUS|PACK_IMAGE|PACK_GEOMETRY|APPENDED|CMDLINE|SHA256' "$STAGE/pack.log" | tail -20 || true

# ---- 5b. independent diagnostic image verification --------------------------
# Ordinary Android boot candidates keep the strict stock-ramdisk rule
# (verify_boot_image.py: ramdisk_matches_stock_payload).  Diagnostic images
# use the separate explicit profile in verify_diag_boot_image.py: the ramdisk
# is not skipped -- its exact expected SHA256/bytes/cpio members/init ELF and
# the diagnostic cmdline contract are verified straight from the packed
# image.  Fail closed before provenance/publish.
echo "[5b/8] independent diagnostic image verification (ramdisk-aware profile)"
python3 "$ROOT/scripts/verify_diag_boot_image.py" \
    --image "$STAGE/$FINAL_NAME" --stock "$STOCK" \
    --kernel-gz "$DIST/Image.gz" --kernel-image "$DIST/Image" --dtb "$DTB" \
    --initramfs "$STAGE/initramfs.cpio.gz" --expected-ramdisk-sha256 "$RD_SHA" \
    --init "$STAGE/init" --append-cmdline "$APPEND_CMDLINE" \
    --sim-results "$STAGE/sim_tests.json" --protocol-results "$STAGE/protocol_tests.json" \
    --profile combined --json "$STAGE/diag_image_verify.json" \
    > "$STAGE/diag_image_verify.log" 2>&1 \
    || { cat "$STAGE/diag_image_verify.log" >&2; die "independent diagnostic image verification failed"; }
grep -E '^(image_sha256|ramdisk_sha256|verdict)=' "$STAGE/diag_image_verify.log"

# ---- 6. provenance attestation (built from current repo + dist) -------------
echo "[6/8] provenance attestation"
ATTEST_ARGS=(--profile combined --dist "$DIST" --common "$COMMON" --repo "$ROOT" --out "$STAGE/attestation.json" --image "$STAGE/$FINAL_NAME" --ramdisk "$STAGE/initramfs.cpio.gz" --target "$TARGET")
if [[ "$ALLOW_INVALID" -eq 1 ]]; then
    # Synthetic mode is an explicit offline-smoke declaration. It relaxes only
    # log/label/clean-source guards; the 12 artifact checks still run in full.
    ATTEST_ARGS+=(--synthetic-test --label "SMOKE_ONLY_${DIST_NAME}_NOT_FOR_DEVICE")
else
    [[ -n "$BUILD_LOG" ]] || die "--build-log PATH (or BEGONIA_BUILD_LOG) is required for a publishable build"
    [[ -f "$BUILD_LOG" ]] || die "build log not found: $BUILD_LOG"
    ATTEST_ARGS+=(--build-log "$BUILD_LOG" --label FINAL_CANDIDATE)
fi
python3 "$ROOT/scripts/usbdiag_attest.py" "${ATTEST_ARGS[@]}" > "$STAGE/attest.log" 2>&1 || { cat "$STAGE/attest.log" >&2; die "provenance attestation failed (stale/wrong/dirty build refused)"; }
cat "$STAGE/attest.log"

# ---- 7. twelve-item provenance gate -----------------------------------------
echo "[7/8] twelve-item provenance gate"
CHECK_ARGS=(--profile combined --image "$STAGE/$FINAL_NAME" --dist "$DIST" --attestation "$STAGE/attestation.json" --ramdisk "$STAGE/initramfs.cpio.gz" --repo "$ROOT" --common "$COMMON" --report "$STAGE/provenance_report.json")
if [[ "$ALLOW_INVALID" -eq 1 ]]; then CHECK_ARGS+=(--synthetic-test); fi
set +e
python3 "$ROOT/scripts/check_usbdiag_provenance.py" "${CHECK_ARGS[@]}" > "$STAGE/provenance_check.log" 2>&1
CHECK_RC=$?
set -e
cat "$STAGE/provenance_check.log"

# ---- 8. publish only after PASS ---------------------------------------------
echo "[8/8] publish gate"
if [[ "$CHECK_RC" -eq 0 ]]; then
    if [[ "$ALLOW_INVALID" -eq 1 ]]; then
        die "internal error: synthetic smoke candidate must never be published"
    fi
    cp "$STAGE/$FINAL_NAME" "$RUN_DIR/$FINAL_NAME"
    cp "$STAGE/provenance_report.json" "$RUN_DIR/combined_provenance_report.json"
    cp "$STAGE/attestation.json" "$RUN_DIR/combined_attestation.json"
    cp "$STAGE/diag_image_verify.json" "$RUN_DIR/combined_image_verify.json"
    cp "$STAGE/sim_tests.json" "$RUN_DIR/combined_sim_tests.json"
    cp "$STAGE/protocol_tests.json" "$RUN_DIR/combined_protocol_tests.json"
    {
        echo "verdict=COMBINED_DIAG_PROVENANCE_PASS"
        echo "label=FINAL_CANDIDATE"
        echo "artifact=$RUN_DIR/$FINAL_NAME"
        sha256sum "$RUN_DIR/$FINAL_NAME" "$STAGE/initramfs.cpio.gz" "$STAGE/attestation.json" "$STAGE/provenance_report.json" "$STAGE/diag_image_verify.json" "$STAGE/init" | sed "s#$STAGE/#build/#"
        echo "dist=$DIST"
        echo "target=$TARGET"
        echo "report=$RUN_DIR/combined_provenance_report.json"
        echo "diag_image_verify=$RUN_DIR/combined_image_verify.json"
        echo "diag_image_verify_verdict=$(sed -n 's/^verdict=//p' "$STAGE/diag_image_verify.log" | tail -1)"
        echo "note=offline provenance PASS is not a device-test pass; see docs/TASK_REPORT.md"
    } > "$RUN_DIR/combined_build_manifest.txt"
    echo "BUILD_COMBINED_DIAG_OK image=$RUN_DIR/$FINAL_NAME report=$RUN_DIR/combined_provenance_report.json"
    exit 0
fi
if [[ "$ALLOW_INVALID" -eq 1 ]]; then
    cp "$STAGE/provenance_report.json" "$RUN_DIR/provenance_report.json" 2>/dev/null || true
    cp "$STAGE/attestation.json" "$RUN_DIR/attestation.json" 2>/dev/null || true
    {
        echo "INVALID_FOR_DEVICE_TEST"
        echo "This offline smoke candidate was packed from a pre-integrated/stale dist and/or unverified source."
        echo "It is retained only to exercise the build/checker failure paths. NEVER flash it."
        echo "dist=$DIST ($DIST_NAME)"
        echo "provenance_checker_exit=$CHECK_RC"
        echo "report=$RUN_DIR/provenance_report.json"
        echo "reason=one or more of the twelve provenance checks failed; see report"
    } > "$RUN_DIR/INVALID_FOR_DEVICE_TEST.txt"
    echo "BUILD_COMBINED_DIAG_REFUSED_INVALID_CANDIDATE dir=$RUN_DIR checker_exit=$CHECK_RC" >&2
    exit 3
fi
cp "$STAGE/provenance_report.json" "$OUT_DIR/combined_provenance_report.FAILED.json" 2>/dev/null || true
echo "BUILD_COMBINED_DIAG_FAILED provenance gate rejected candidate; nothing published as $OUT_DIR/$FINAL_NAME (checker_exit=$CHECK_RC)" >&2
exit 3
