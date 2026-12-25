#!/bin/bash
# Locate the retained REAL live FDT captured from the phone (P3-A.2).
# Never falls back to a locally built DTB.  Missing/mismatched evidence is
# reported as BLOCKED (exit 77); stdout is only the verified path.
set -u
WS=${BEGONIA_WS:-$(cd "$(dirname "$0")/.." && pwd)}
EXPECTED=cb5a163aa9fb456736059766079b81242f3af4e04401a1c8117131d1ba57975a

collect() {
  if [ -n "${LIVE_DTB:-}" ]; then printf '%s\n' "$LIVE_DTB"; return; fi
  if [ -n "${BEGONIA_RETAINED_DELIVERY:-}" ]; then
    printf '%s\n' "$BEGONIA_RETAINED_DELIVERY/logs/p3a2_dt/fdt_live.bin"
  fi
  # Only one explicitly named retained evidence file is searched.  Do not
  # glob artifacts/ or substitute a build DTB for real device evidence.
  for base in \
    "$WS/logs/p3a2_dt/fdt_live.bin" \
    "$WS/__gki_deliver/logs/p3a2_dt/fdt_live.bin" \
    "$WS/../__gki_deliver/logs/p3a2_dt/fdt_live.bin" \
    "/mnt/d/Project/REDMI/__gki_deliver/logs/p3a2_dt/fdt_live.bin" \
    "$HOME/begonia-5.15/__gki_deliver/logs/p3a2_dt/fdt_live.bin"; do
    [ -f "$base" ] && printf '%s\n' "$base"
  done
}

last=""
for candidate in $(collect); do
  last=$candidate
  if [ -r "$candidate" ]; then
    actual=$(sha256sum "$candidate" | awk '{print $1}')
    if [ "$actual" = "$EXPECTED" ]; then printf '%s\n' "$candidate"; exit 0; fi
    printf 'BLOCKED: retained live FDT hash mismatch: %s sha256=%s expected=%s\n' \
      "$candidate" "$actual" "$EXPECTED" >&2
    exit 77
  fi
done
printf 'BLOCKED: real retained live FDT missing (last candidate: %s); pass LIVE_DTB=/path/to/retained/fdt_live.bin or BEGONIA_RETAINED_DELIVERY=/path. No compiled DTB substitution.\n' \
  "${last:-<none>}" >&2
exit 77
