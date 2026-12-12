#!/bin/bash
# scripts/build_repro.sh — Begonia (MT6785) device kernel, fixed test
# certificate => bit-reproducible "acceptance" build.
#
# Target: //repro/begonia:kernel_aarch64_begonia_repro_dist
#   (additive package sources/gki/repro/begonia; the daily-development target
#    //common:kernel_aarch64_begonia{,_dist} is NOT touched)
#
# Modes
#   build    (default)  build + finalize DIST_DIR (Module.symvers, .config,
#                       modules.dep, MANIFEST.txt, BUILDINFO.txt)
#   --check             analysis only (`bazel build --nobuild`). Proves Bazel
#                       accepts the repro config without compiling anything.
#   --compare A B       per-file sha256 comparison of two DIST_DIRs
#
# Parameters (env or --name=value)
#   DIST_DIR=<path>    required for build; absolute or relative to project root
#   JOBS=6             bazel/ninja parallelism
#   LTO=thin           thin|full|none (reproducibility is LTO-independent)
#   CLEAN=1            1 = bazel clean --expunge on this OUTPUT_ROOT first
#                      (= empty action cache, empty Kleaf OUT_DIR cache)
#   OUTPUT_ROOT=<path> default <project>/out/repro/<basename DIST_DIR>; every
#                      build gets its own bazel output_base, so two builds never
#                      share a single bit of build state
#   FORCE=1            allow a non-empty DIST_DIR / unpinned source state
#
# Examples
#   CLEAN=1 DIST_DIR=$PWD/artifacts/repro_a bash scripts/build_repro.sh
#   CLEAN=1 DIST_DIR=$PWD/artifacts/repro_b bash scripts/build_repro.sh
#   bash scripts/build_repro.sh --compare artifacts/repro_a artifacts/repro_b
#
# Never runs git push, never flashes a device, never writes outside the paths
# listed above plus logs/.
set -u -o pipefail

SCRIPTS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WS=$(cd "$SCRIPTS_DIR/.." && pwd)                      # project root
GKI=$WS/sources/gki                                    # Kleaf workspace
PKG=$GKI/repro/begonia
PINS=$PKG/pins.env
CERT_DIR=$PKG/certs
TARGET_DEFAULT=//repro/begonia:kernel_aarch64_begonia_repro_dist
LOGDIR=$WS/logs

MODE=build
DIST_DIR=${DIST_DIR:-}
JOBS=${JOBS:-6}
LTO=${LTO:-thin}
CLEAN=${CLEAN:-1}
FORCE=${FORCE:-0}
OUTPUT_ROOT=${OUTPUT_ROOT:-}
TARGET=${TARGET:-$TARGET_DEFAULT}
CMP_A=""
CMP_B=""

while [ $# -gt 0 ]; do
    case "$1" in
        --compare)
            MODE=compare; CMP_A=${2:-}; CMP_B=${3:-}
            shift 3 2>/dev/null || shift $#
            ;;
        --check)   MODE=check; shift ;;
        --dist-dir=*)    DIST_DIR=${1#*=}; shift ;;
        --jobs=*)        JOBS=${1#*=}; shift ;;
        --lto=*)         LTO=${1#*=}; shift ;;
        --clean=*)       CLEAN=${1#*=}; shift ;;
        --output-root=*) OUTPUT_ROOT=${1#*=}; shift ;;
        --target=*)      TARGET=${1#*=}; shift ;;
        --force)         FORCE=1; shift ;;
        -h|--help)       sed -n '2,40p' "$0"; exit 0 ;;
        *) echo "FATAL: unknown argument: $1" >&2; exit 2 ;;
    esac
done

say() { printf '%s\n' "$*"; }
die() { printf 'FATAL: %s\n' "$*" | tee -a "${LOG:-/dev/null}" >&2; exit 1; }
sha() { sha256sum "$1" | cut -d' ' -f1; }
abs() { case "$1" in /*) printf '%s' "$1" ;; *) printf '%s/%s' "$WS" "$1" ;; esac; }

# ==========================================================================
# compare mode: two DIST_DIRs, no build
# ==========================================================================
if [ "$MODE" = compare ]; then
    [ -n "$CMP_A" ] && [ -n "$CMP_B" ] || die "usage: --compare <DIST_A> <DIST_B>"
    CMP_A=$(abs "$CMP_A"); CMP_B=$(abs "$CMP_B")
    [ -f "$CMP_A/MANIFEST.txt" ] || die "no MANIFEST.txt in $CMP_A"
    [ -f "$CMP_B/MANIFEST.txt" ] || die "no MANIFEST.txt in $CMP_B"
    OUT=$WS/logs/compare_$(basename "$CMP_A")_$(basename "$CMP_B")_$(date +%Y%m%d_%H%M%S).txt
    TMPD=$(mktemp -d)

    {
        echo "=== repro compare: A=$CMP_A B=$CMP_B ==="
        echo "=== $(date -Is)"
        awk -F'\t' 'NF==3 && $1 !~ /^#/ {print $1"\t"$3}' "$CMP_A/MANIFEST.txt" | sort > "$TMPD/a"
        awk -F'\t' 'NF==3 && $1 !~ /^#/ {print $1"\t"$3}' "$CMP_B/MANIFEST.txt" | sort > "$TMPD/b"
        join -t $'\t' -a1 -a2 -e MISSING -o 0,1.2,2.2 "$TMPD/a" "$TMPD/b" \
            | awk -F'\t' '{
                  if ($2 == $3 && $2 != "MISSING") { same++; st="SAME" }
                  else { diff++; st=($2=="MISSING" || $3=="MISSING") ? "ONLY-ONE" : "DIFF" }
                  printf "%-8s %s\n", st, $1
              } END { printf "\nfiles_same=%d files_diff=%d\n", same+0, diff+0 }' \
            | tee "$TMPD/rows"
        echo
        echo "=== artifact-class verdict ==="
        for pat in '^Image$' '^Image\.gz$' '^Image\.lz4$' '^vmlinux$' '^System\.map$' \
                   '\.dtb$' '\.ko$' '^Module\.symvers$' '^\.config$' '^modules\.(dep|alias|symbols)$' \
                   '^modules\.builtin(\.modinfo)?$' '^vmlinux\.symvers$'; do
            tot=$(grep -c -E "$pat" "$TMPD/rows" || true)
            d=$(grep -E "$pat" "$TMPD/rows" | grep -c '^DIFF\|^ONLY-ONE' || true)
            printf '%-28s %3d file(s), %3d differ\n' "$pat" "${tot:-0}" "${d:-0}"
        done
        echo
        echo "=== .config ==="
        for f in "$CMP_A/.config" "$CMP_B/.config"; do
            [ -f "$f" ] && printf '%s %s\n' "$(sha "$f")" "$f"
        done
        if [ -f "$CMP_A/.config" ] && [ -f "$CMP_B/.config" ]; then
            diff -u "$CMP_A/.config" "$CMP_B/.config" | head -20 || true
        fi
    } 2>&1 | tee "$OUT"
    rm -rf "$TMPD"

    if grep -q 'files_diff=0' "$OUT" && ! grep -q '^DIFF\|^ONLY-ONE' "$OUT"; then
        say "COMPARE_IDENTICAL log=$OUT"
        exit 0
    fi
    say "COMPARE_DIFFERS log=$OUT"
    exit 1
fi

# ==========================================================================
# preflight (build / check)
# ==========================================================================
[ -f "$PINS" ] || die "missing $PINS"
# shellcheck disable=SC1090
. "$PINS"

DIST_NAME=${DIST_DIR:+$(basename "$DIST_DIR")}
[ -n "$DIST_NAME" ] || DIST_NAME=analysis
[ -n "$OUTPUT_ROOT" ] || OUTPUT_ROOT=$WS/out/repro/$DIST_NAME
OUTPUT_ROOT=$(abs "$OUTPUT_ROOT")
mkdir -p "$LOGDIR"
TS=$(date +%Y%m%d_%H%M%S)
LOG=$LOGDIR/repro_${DIST_NAME}_${TS}.log
: > "$LOG"

say "=== build_repro.sh mode=$MODE dist=${DIST_DIR:-<none>} jobs=$JOBS lto=$LTO clean=$CLEAN ===" | tee -a "$LOG"
say "date:        $(date -Is)" | tee -a "$LOG"
say "output_root: $OUTPUT_ROOT" | tee -a "$LOG"
say "log:         $LOG" | tee -a "$LOG"

cd "$GKI" || die "no $GKI"

# TARGET is normally the *_dist target (a Kleaf copy_to_dist_dir rule).  The
# kernel_build instance and its config sibling are derived from it so that the
# artifact lookups below stay correct for a --target= override.
case "$TARGET" in
    //*:*) TARGET_PKG=${TARGET%%:*}; TARGET_NAME=${TARGET##*:} ;;
    *) die "TARGET must look like //pkg:name (got $TARGET)" ;;
esac
KERNEL_NAME=${TARGET_NAME%_dist}
KERNEL_TARGET=$TARGET_PKG:$KERNEL_NAME
CFG_TARGET=$TARGET_PKG:${KERNEL_NAME}_config

# Kernel sources live in their own nested repository (sources/gki/common); the
# outer project repository (repo root == project root) only carries build glue
# (sources/gki/build, this repro package, scripts/).  Pin both: the kernel tree
# by commit, the repro build definition by file hash (below), and require the
# tracked files under sources/gki/ to be unmodified.
OUTER_HEAD=$(git -C "$WS" rev-parse HEAD 2>/dev/null || echo unknown)
HEAD=$(git -C "$GKI/common" rev-parse HEAD 2>/dev/null || echo unknown)
DIRTY=$(git -C "$GKI/common" status --porcelain 2>/dev/null | wc -l)
BUILD_MOD=$(git -C "$WS" status --porcelain -uno -- sources/gki 2>/dev/null | wc -l)
say "source:      common $HEAD ($(git -C "$GKI/common" rev-parse --abbrev-ref HEAD 2>/dev/null)), dirty=$DIRTY" | tee -a "$LOG"
say "outer repo:  $OUTER_HEAD, tracked changes under sources/gki: $BUILD_MOD" | tee -a "$LOG"
if [ "$HEAD" != "$PIN_COMMIT" ] || [ "$DIRTY" != "0" ] || [ "$BUILD_MOD" != "0" ]; then
    if [ "$FORCE" != "1" ] && [ "${ALLOW_UNPINNED:-0}" != "1" ]; then
        die "source not reproducible: common HEAD=$HEAD (pin $PIN_COMMIT) common_dirty=$DIRTY sources/gki_tracked_changes=$BUILD_MOD; set FORCE=1 to override"
    fi
    say "WARNING: building from non-pinned source state (recorded in BUILDINFO)" | tee -a "$LOG"
fi
[ "$OUTER_HEAD" = "$PIN_OUTER_COMMIT" ] || \
    say "WARNING: outer repo HEAD $OUTER_HEAD != pin $PIN_OUTER_COMMIT (recorded in BUILDINFO)" | tee -a "$LOG"

sha_of() { [ -f "$1" ] && sha "$1" || echo MISSING; }
chk_pin() {
    local what=$1 file=$2 want=$3 got
    got=$(sha_of "$file")
    [ "$got" = "$want" ] || die "$what drift: $file sha256=$got want=$want"
    say "pin ok:      $what ($got)" | tee -a "$LOG"
}
chk_pin "begonia_gki_defconfig" "common/$PIN_DEFCONFIG"            "$PIN_DEFCONFIG_SHA256"
chk_pin "build.config.begonia"  "common/$PIN_DEVICE_BUILD_CONFIG"  "$PIN_DEVICE_BUILD_CONFIG_SHA256"
chk_pin "repro BUILD.bazel"     "repro/begonia/BUILD.bazel"         "$PIN_REPRO_BUILD_SHA256"
chk_pin "repro build.config"    "repro/begonia/build.config.begonia.repro" "$PIN_REPRO_BUILD_CONFIG_SHA256"
chk_pin "test cert"             "$CERT_DIR/cert.pem"               "$PIN_CERT_SHA256"
chk_pin "test key"              "$CERT_DIR/key.pem"                "$PIN_KEY_SHA256"
chk_pin "test key+cert PEM"     "$CERT_DIR/signing_key.pem"        "$PIN_SIGNING_KEY_SHA256"

if ! grep -q 'PRIVATE KEY' "$CERT_DIR/signing_key.pem" || ! grep -q 'BEGIN CERTIFICATE' "$CERT_DIR/signing_key.pem"; then
    die "$CERT_DIR/signing_key.pem is not a combined key+cert PEM"
fi
if git -C "$WS" ls-files --error-unmatch "sources/gki/repro/begonia/certs/key.pem" >/dev/null 2>&1; then
    die "PRIVATE KEY IS TRACKED BY GIT - remove it from the index and history"
fi
say "git:         test key is untracked (expected)" | tee -a "$LOG"

CLANG=$GKI/$PIN_CLANG_DIR/bin/clang
[ -x "$CLANG" ] || die "toolchain not found: $CLANG"
CLANG_VER=$("$CLANG" --version | head -2 | tr '\n' ' ')
say "toolchain:   $CLANG" | tee -a "$LOG"
say "             $CLANG_VER" | tee -a "$LOG"
case "$CLANG_VER" in *"clang version 17"*) ;; *) say "WARNING: clang version does not look pinned" | tee -a "$LOG" ;; esac
BAZEL_BIN_BIN=$GKI/prebuilts/bazel/linux-x86_64/bazel
BAZEL_SHA=$(sha "$BAZEL_BIN_BIN")
say "bazel:       $BAZEL_BIN_BIN sha256=$BAZEL_SHA" | tee -a "$LOG"
[ "$BAZEL_SHA" = "$PIN_BAZEL_SHA256" ] || say "WARNING: bazel binary sha differs from pin $PIN_BAZEL_SHA256" | tee -a "$LOG"

KLEAF=(tools/bazel --output_root="$OUTPUT_ROOT")
# --output_root : distinct Bazel output_base => distinct action cache/execroot.
# Also relocates Kleaf's $OUT_DIR cache: build/kernel/kleaf/bazel.py:168 sets
#   absolute_out_dir = output_root ; absolute_cache_dir = <absolute_out_dir>/cache
#   cache_dir.bazelrc = <absolute_out_dir>/bazel/cache_dir.bazelrc   (bazel.py:322)
# so with --output_root=<per-build dir> the Kbuild OUT_DIR cache is per build too.
# --disk_cache= : empty => Bazel disk cache disabled, nothing reused across builds
BUILD_OPTS=(--config=local "--lto=$LTO" "--jobs=$JOBS" "--make_jobs=$JOBS" "--disk_cache=")

# ==========================================================================
# check mode: analysis only - proves Bazel accepts the repro configuration
# ==========================================================================
if [ "$MODE" = check ]; then
    say "--- [1/3] bazel build --nobuild $TARGET (analysis only) ---" | tee -a "$LOG"
    "${KLEAF[@]}" build "${BUILD_OPTS[@]}" --nobuild "$TARGET" 2>&1 | tee -a "$LOG" | tail -5
    rc=${PIPESTATUS[0]}
    say "analysis rc=$rc" | tee -a "$LOG"
    [ "$rc" -eq 0 ] || die "analysis failed (rc=$rc)"

    say "--- [2/3] bazel query //repro/begonia:all ---" | tee -a "$LOG"
    "${KLEAF[@]}" query //repro/begonia:all 2>&1 | tee -a "$LOG"

    say "--- [3/3] aquery: fixed signing key is an input of the config action ---" | tee -a "$LOG"
    AQ=$("${KLEAF[@]}" aquery --output=text "$CFG_TARGET" 2>&1)
    HITS=$(printf '%s\n' "$AQ" | grep -c -e '--set-str MODULE_SIG_KEY signing_key.pem' || true)
    FRAG=$(printf '%s\n' "$AQ" | grep -c 'for fragment in common/arch/arm64/configs/begonia_gki_defconfig' || true)
    printf '%s\n' "$AQ" | grep -o -- '--set-str MODULE_SIG_KEY signing_key.pem' | sort -u | tee -a "$LOG"
    printf '%s\n' "$AQ" | grep -o -- 'for fragment in common/arch/arm64/configs/begonia_gki_defconfig' | sort -u | tee -a "$LOG"
    TMPL=$(printf '%s\n' "$AQ" | grep -c 'kernel_aarch64_begonia_repro_env.sh' || true)
    say "evidence: MODULE_SIG_KEY set-str hits=$HITS, defconfig fragment hits=$FRAG, env template refs=$TMPL" | tee -a "$LOG"
    [ "$HITS" -ge 1 ] || die "config action does not pin MODULE_SIG_KEY=signing_key.pem"
    [ "$FRAG" -ge 1 ] || die "config action does not merge begonia_gki_defconfig"
    say "aquery done (evidence above is grep of the generated action)" | tee -a "$LOG"
    BB=$("${KLEAF[@]}" info bazel-bin 2>/dev/null | tail -1)
    say "bazel-bin:   $BB" | tee -a "$LOG"
    case "$BB" in *"$OUTPUT_ROOT"*) say "isolation:   bazel-bin is under OUTPUT_ROOT (ok)" | tee -a "$LOG" ;; *) say "WARNING: bazel-bin not under OUTPUT_ROOT" | tee -a "$LOG" ;; esac
    say "ANALYSIS_OK target=$TARGET kernel_target=$KERNEL_TARGET log=$LOG"
    exit 0
fi

# ==========================================================================
# build mode
# ==========================================================================
[ -n "$DIST_DIR" ] || die "DIST_DIR is required (or use --check / --compare)"
DIST_DIR=$(abs "$DIST_DIR")
if [ -e "$DIST_DIR" ] && [ -n "$(ls -A "$DIST_DIR" 2>/dev/null)" ] && [ "$FORCE" != "1" ]; then
    die "DIST_DIR $DIST_DIR is not empty (set FORCE=1 to reuse)"
fi

if [ "$CLEAN" = "1" ]; then
    case "$OUTPUT_ROOT" in
        /|"$WS"|"$GKI"|"$WS"/out/..) die "refusing to clean suspicious OUTPUT_ROOT=$OUTPUT_ROOT" ;;
    esac
    say "--- clean: bazel clean --expunge + wipe $OUTPUT_ROOT (output_base + cache) ---" | tee -a "$LOG"
    if [ -e "$OUTPUT_ROOT" ]; then
        "${KLEAF[@]}" clean --expunge 2>&1 | tail -3 | tee -a "$LOG" || true
    fi
    rm -rf "$OUTPUT_ROOT"
    rm -rf "$DIST_DIR"
    say "clean ok:    output_root and $DIST_DIR wiped" | tee -a "$LOG"
fi
mkdir -p "$DIST_DIR"

say "--- build $TARGET (lto=$LTO jobs=$JOBS) ---" | tee -a "$LOG"
START=$(date +%s)
"${KLEAF[@]}" build "${BUILD_OPTS[@]}" "$TARGET" 2>&1 | tee -a "$LOG" | tail -15
rc=${PIPESTATUS[0]}
say "bazel_rc=$rc elapsed=$(( $(date +%s) - START ))s" | tee -a "$LOG"
[ "$rc" -eq 0 ] || die "build failed (rc=$rc)"

say "--- dist: copy_to_dist_dir -> $DIST_DIR ---" | tee -a "$LOG"
START=$(date +%s)
"${KLEAF[@]}" run "${BUILD_OPTS[@]}" "$TARGET" -- --dist_dir="$DIST_DIR" 2>&1 | tee -a "$LOG" | tail -8
rc=${PIPESTATUS[0]}
say "dist_rc=$rc elapsed=$(( $(date +%s) - START ))s" | tee -a "$LOG"
[ "$rc" -eq 0 ] || die "dist copy failed (rc=$rc)"

# --- finalize: Module.symvers / .config / modules.dep / manifests ----------
BAZEL_BIN=${KLEAF_BIN:-$GKI/bazel-bin}
KB=$BAZEL_BIN/repro/begonia/$KERNEL_NAME
CFG=$BAZEL_BIN/repro/begonia/${KERNEL_NAME}_config/out_dir/.config
say "bazel-bin:   $BAZEL_BIN" | tee -a "$LOG"

if [ -f "$KB/Module.symvers" ]; then
    cp -f "$KB/Module.symvers" "$DIST_DIR/Module.symvers"
    say "Module.symvers: $(sha "$DIST_DIR/Module.symvers")" | tee -a "$LOG"
else
    say "WARNING: $KB/Module.symvers missing" | tee -a "$LOG"
fi
if [ -f "$CFG" ]; then
    cp -f "$CFG" "$DIST_DIR/.config"
    say ".config:     $(sha "$DIST_DIR/.config") ($(wc -l < "$DIST_DIR/.config") lines)" | tee -a "$LOG"
    for knob in CONFIG_MODULE_SIG CONFIG_MODULE_SIG_KEY CONFIG_MODULE_SIG_ALL CONFIG_LTO_CLANG CONFIG_CFI_CLANG CONFIG_SHADOW_CALL_STACK CONFIG_MODVERSIONS CONFIG_LOCALVERSION; do
        grep -E "^${knob}=" "$DIST_DIR/.config" || true
    done | tee -a "$LOG"
    grep -q '^CONFIG_MODULE_SIG_KEY="signing_key.pem"$' "$DIST_DIR/.config" \
        || die "CONFIG_MODULE_SIG_KEY is not the relative fixed key name - repro mechanism not engaged"
else
    say "WARNING: $CFG missing" | tee -a "$LOG"
fi
if [ -f "$KB/certs/signing_key.x509" ]; then
    FP=$(openssl x509 -inform DER -in "$KB/certs/signing_key.x509" -noout -fingerprint -sha256 2>/dev/null | sed 's/^.*=//')
    say "built cert:  $FP" | tee -a "$LOG"
    [ "$FP" = "$PIN_CERT_FINGERPRINT" ] || die "built signing cert fingerprint differs from pin"
else
    die "$KB/certs/signing_key.x509 missing"
fi

KREL=""
for cand in "$KB/kernel.release" "$KB/out_dir/include/config/kernel.release"; do
    if [ -f "$cand" ]; then KREL=$(tr -d '\n' < "$cand"); break; fi
done
if [ -z "$KREL" ] && [ -f "$DIST_DIR/Image" ]; then
    KREL=$(grep -a -o -m1 'Linux version [0-9][^ ]*' "$DIST_DIR/Image" 2>/dev/null | awk '{print $3}')
fi
say "kernel release: ${KREL:-<unknown>}" | tee -a "$LOG"

if command -v depmod >/dev/null && [ -n "$KREL" ]; then
    STAGE=$(mktemp -d)
    mkdir -p "$STAGE/lib/modules/$KREL"
    find "$DIST_DIR" -maxdepth 1 -name '*.ko' -exec cp {} "$STAGE/lib/modules/$KREL/" \;
    for f in modules.order modules.builtin modules.builtin.modinfo; do
        [ -f "$KB/$f" ] && cp -f "$KB/$f" "$STAGE/lib/modules/$KREL/"
    done
    if depmod -b "$STAGE" "$KREL" 2>"$STAGE/depmod.err"; then
        cp -f "$STAGE/lib/modules/$KREL/modules.dep" "$DIST_DIR/modules.dep"
        for f in modules.alias modules.symbols modules.builtin.modinfo; do
            [ -f "$STAGE/lib/modules/$KREL/$f" ] && cp -f "$STAGE/lib/modules/$KREL/$f" "$DIST_DIR/$f"
        done
        say "depmod ok:   modules.dep $(wc -l < "$DIST_DIR/modules.dep") lines" | tee -a "$LOG"
    else
        say "WARNING: depmod failed: $(head -3 "$STAGE/depmod.err")" | tee -a "$LOG"
    fi
    rm -rf "$STAGE"
fi

if grep -rIl 'PRIVATE KEY' "$DIST_DIR" >/dev/null 2>&1; then
    die "private key material found in DIST_DIR - refusing to finish"
fi

{
    echo "# BUILDINFO  $(date -Is)"
    echo "mode=build"
    echo "target=$TARGET"
    echo "source_commit=$HEAD"
    echo "source_branch=$(git -C "$GKI/common" rev-parse --abbrev-ref HEAD 2>/dev/null)"
    echo "source_dirty=$DIRTY"
    echo "outer_repo_commit=$OUTER_HEAD"
    echo "sources_gki_tracked_changes=$BUILD_MOD"
    echo "repro_build_bazel_sha256=$(sha "$GKI/repro/begonia/BUILD.bazel")"
    echo "repro_build_config_sha256=$(sha "$GKI/repro/begonia/build.config.begonia.repro")"
    echo "lto=$LTO jobs=$JOBS clean=$CLEAN"
    echo "output_root=$OUTPUT_ROOT"
    echo "cache_dir=$OUTPUT_ROOT/cache"
    echo "disk_cache=<disabled>"
    echo "bazel_bin=$BAZEL_BIN"
    echo "bazel_sha256=$BAZEL_SHA"
    echo "clang=$CLANG"
    echo "clang_version=$CLANG_VER"
    echo "cert_subject=$PIN_CERT_CN"
    echo "cert_fingerprint_sha256=$PIN_CERT_FINGERPRINT"
    echo "signing_key_pem_sha256=$(sha "$CERT_DIR/signing_key.pem")"
    echo "kernel_release=${KREL:-unknown}"
    echo "artifact_count=$(find "$DIST_DIR" -maxdepth 1 -type f | wc -l)"
    echo "host=$(uname -srm)"
    echo "cpus=$(nproc)"
} > "$DIST_DIR/BUILDINFO.txt"

# full-length sha256 per top-level file (acceptance compares these exactly)
{
    echo "# dist manifest  $(date '+%Y-%m-%d %H:%M:%S')  kernel=${KREL:-unknown}  commit=$HEAD"
} > "$DIST_DIR/MANIFEST.txt"
find "$DIST_DIR" -maxdepth 1 -type f ! -name MANIFEST.txt -print0 | sort -z | \
while IFS= read -r -d '' f; do
    printf '%s\t%s\t%s\n' "$(basename "$f")" "$(stat -c%s "$f")" "$(sha "$f")"
done >> "$DIST_DIR/MANIFEST.txt"

say "=== key artifacts ===" | tee -a "$LOG"
awk -F'\t' 'NF==3 && $1 ~ /^(Image|Image\.gz|Image\.lz4|vmlinux|System\.map|Module\.symvers|modules\.dep|\.config|.*\.dtb)$/ {printf "%-24s %10s  %s\n", $1, $2, $3}' "$DIST_DIR/MANIFEST.txt" | tee -a "$LOG"
say "ko files:    $(find "$DIST_DIR" -maxdepth 1 -name '*.ko' | wc -l)" | tee -a "$LOG"
say "dist files:  $(awk -F'\t' 'NF==3' "$DIST_DIR/MANIFEST.txt" | wc -l)" | tee -a "$LOG"
say "REPRO_BUILD_OK dist=$DIST_DIR manifest=$DIST_DIR/MANIFEST.txt log=$LOG"
