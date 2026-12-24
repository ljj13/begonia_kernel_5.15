#!/bin/bash
# P3-C.25 P1: QEMU ARM64 virt smoke runner (offline-only; never touches a phone).
set -uo pipefail
QROOT="${QROOT:-/home/Fog/qemu-local/root}"
QEMU="${QEMU:-$QROOT/usr/bin/qemu-system-aarch64}"
P="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${IMAGE:-$P/artifacts/dist_p3c25_v30_qemu_smoke_20261225_0332/Image}"
INITRD="${INITRD:-$P/artifacts/p3c25_qemu_smoke_initramfs/initramfs.cpio.gz}"
DURATION="${DURATION:-600}"
TIMEOUT="${TIMEOUT:-$((DURATION + 105))}"
OUTDIR="${OUTDIR:-$P/artifacts/p3c25_qemu_smoke_run_${DURATION}s}"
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
