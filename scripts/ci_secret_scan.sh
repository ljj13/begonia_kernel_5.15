#!/bin/bash
# ci_secret_scan.sh — fail if private keys, tokens or device-sensitive data sneak into the tree.
# Always scans the repository root (script lives in <repo>/scripts).
set -u
cd "$(dirname "$0")/.." || exit 1
fail=0

echo "scanning: $(pwd)"

echo "--- private key blocks ---"
if grep -rInE --exclude-dir=.git --exclude=ci_secret_scan.sh \
     -- '-----BEGIN ([A-Z]+ )?PRIVATE KEY-----' .; then
  echo "FAIL: private key material found"; fail=1
else
  echo "ok: none"
fi

echo "--- common token patterns ---"
PAT='(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})'
if grep -rInE "$PAT" . --exclude-dir=.git; then
  echo "FAIL: token-like string found"; fail=1
else
  echo "ok: none"
fi

echo "--- key file names ---"
if find . -path ./.git -prune -o -type f \( -name '*.pem' -o -name '*.key' -o -name 'id_rsa*' -o -name 'id_ed25519*' -o -name '*.jks' -o -name '*.keystore' \) -print | grep .; then
  echo "FAIL: key files present"; fail=1
else
  echo "ok: none"
fi

echo "--- oversized binaries (>20MB) ---"
if find . -path ./.git -prune -o -type f -size +20M -print | grep .; then
  echo "FAIL: large binary present"; fail=1
else
  echo "ok: none"
fi

echo "--- crash dumps / device data ---"
if find . -path ./.git -prune -o -type f \( -name '*.dmp' -o -name '*.etl' -o -name '*.evtx' \) -print | grep .; then
  echo "FAIL: crash dumps present"; fail=1
else
  echo "ok: none"
fi

echo "--- device identifiers ---"
if grep -rInE '(IMEI|imei)[ :=][0-9]{14,}' . --exclude-dir=.git --exclude=ci_secret_scan.sh; then
  echo "FAIL: possible IMEI present"; fail=1
else
  echo "ok: none"
fi

[ "$fail" -eq 0 ] && echo "SECRET_SCAN: CLEAN" || echo "SECRET_SCAN: FAILED"
exit "$fail"
