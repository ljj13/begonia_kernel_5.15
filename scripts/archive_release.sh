#!/bin/bash
# archive_release.sh — stage a verified dist directory into the read-only
# archive area so later builds cannot overwrite it.
#
# Usage: scripts/archive_release.sh <dist_dir> <tag>     e.g. p3a-20261213
# Steps: verify MANIFEST -> copy -> full SHA-256 -> provenance -> metadata -> chmod a-w.
set -uo pipefail
WS=$(cd "$(dirname "$0")/.." && pwd)
D="${1:-}"; TAG="${2:-}"
[ -n "$D" ] && [ -n "$TAG" ] || { echo "usage: $0 <dist_dir> <tag>" >&2; exit 2; }
[ -d "$D" ] || { echo "FATAL: $D not a directory" >&2; exit 2; }

echo "--- 1. verify MANIFEST of $D ---"
bash "$WS/scripts/verify_dist.sh" "$D" || { echo "ARCHIVE_REFUSED: manifest mismatch"; exit 3; }

A="$WS/artifacts/archive/$TAG"
[ -e "$A" ] && { echo "FATAL: $A already exists (archives are append-only)" >&2; exit 4; }
mkdir -p "$A"

echo "--- 2. copy ---"
cp -a "$D/." "$A/" || { echo "FATAL: copy failed" >&2; exit 5; }

echo "--- 3. full SHA-256 ---"
( cd "$A" && find . -type f ! -name SHA256SUMS.full ! -name ARCHIVED.txt -print0 \
    | sort -z | xargs -0 sha256sum ) > "$A/SHA256SUMS.full"

echo "--- 4. provenance ---"
bash "$WS/scripts/gen_provenance.sh" "$A" > "$A/provenance.txt" 2>&1 || echo "WARN provenance failed" | tee -a "$A/provenance.txt"

echo "--- 5. metadata ---"
cat > "$A/ARCHIVED.txt" <<EOF
archive_tag=$TAG
archived_at=$(date -Iseconds)
source_dist=$D
files=$(find "$A" -type f ! -name ARCHIVED.txt | wc -l)
note=read-only staged artifact area; authoritative copy of this build.
note=directories under artifacts/dist_* are writable build outputs and may be overwritten.
EOF

echo "--- 6. freeze (chmod a-w) ---"
chmod -R a-w "$A"
echo "ARCHIVE_OK $A"
