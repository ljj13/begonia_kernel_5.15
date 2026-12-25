#!/bin/bash
# P3-C.25 P1: QEMU ARM64 virt smoke runner (offline-only; never touches a phone).
set -uo pipefail
QROOT="${QROOT:-/home/Fog/qemu-local/root}"
QEMU="${QEMU:-$QROOT/usr/bin/qemu-system-aarch64}"
P="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${IMAGE:-}"
INITRD="${INITRD:-}"
# Cleanup removed historical artifacts. Explicit IMAGE/INITRD always win;
# otherwise discover the newest finalized QEMU-only smoke dist and its
# separately built initramfs under artifacts/. Never substitute a phone kernel.
if [ -z "$IMAGE" ]; then
  for candidate in $(find "$P/artifacts" -maxdepth 2 -type f -path '*/dist*_v30_qemu_smoke_*/Image' -printf '%T@ %p\n' 2>/dev/null | sort -nr | awk '{print $2}'); do
    cfg=$(dirname "$candidate")/.config
    if [ -f "$cfg" ] && grep -q '^CONFIG_BEGONIA_QEMU_SMOKE=y$' "$cfg"; then IMAGE=$candidate; break; fi
  done
fi
if [ -z "$INITRD" ]; then
  for candidate in $(find "$P/artifacts" -maxdepth 4 -type f -name 'initramfs.cpio.gz' -printf '%T@ %p\n' 2>/dev/null | sort -nr | awk '{print $2}'); do
    case "$candidate" in *qemu_smoke*initramfs*|*qemu_smoke_initramfs*) INITRD=$candidate; break;; esac
  done
fi
if [ ! -f "$IMAGE" ]; then
  echo "BLOCKED: QEMU smoke Image missing; set IMAGE=/path/to/qemu-only/Image or build //common:kernel_aarch64_begonia_v30_qemu_smoke_dist into a fresh v30_qemu_smoke dist."
  exit 77
fi
if [ ! -f "$INITRD" ]; then
  echo "BLOCKED: QEMU smoke initramfs missing; set INITRD=/path/to/initramfs.cpio.gz or rebuild via tools/qemu_smoke_initramfs/mk_initramfs.py."
  exit 77
fi
DURATION="${DURATION:-600}"
TIMEOUT="${TIMEOUT:-$((DURATION + 105))}"
OUTDIR="${OUTDIR:-$P/artifacts/qemu_smoke_run_$(date -u +%Y%m%d_%H%M%S)_${DURATION}s}"
mkdir -p "$OUTDIR"
SERIAL="$OUTDIR/serial.log"
: > "$SERIAL"
echo "QEMU_RUN_START utc=$(date -u +%FT%TZ) duration=$DURATION timeout=$TIMEOUT image=$IMAGE initrd=$INITRD"
export LD_LIBRARY_PATH="$QROOT/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
timeout --foreground -k 10 "$TIMEOUT" "$QEMU" \
  -machine virt -cpu cortex-a57 -smp 2 -m 2048 -nic none \
  -nographic -monitor none -no-reboot \
  -kernel "$IMAGE" -initrd "$INITRD" \
  -append "console=ttyAMA0 earlycon=pl011,0x09000000 rdinit=/init qemu_smoke.duration=${DURATION} panic=-1" \
  > "$SERIAL" 2>&1
RC=$?
echo "QEMU_RC=$RC"
echo "SERIAL_LINES=$(wc -l < "$SERIAL") SERIAL_BYTES=$(wc -c < "$SERIAL")"
grep -E "QEMU_SMOKE_END status=|QEMU_SMOKE_END check|still_alive_after_duration|reboot: Power down|Kernel panic" "$SERIAL" | tail -20
exit "$RC"
