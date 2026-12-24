# usb_diag_e2e (P3-C.25 offline harness)

`offline_e2e.py` exercises the production collector parser/session writer/command
queue/keepalive context against the real device-side C init compiled with
`-DUSBDIAG_SIM` and executed by `qemu-aarch64-static` (user-mode). The transport is
a POSIX PTY pair with host-side command injection; it is explicitly labelled
`PTY_SIMULATION` / `QEMU_USER` in its JSON output and is **NOT** real USB hardware
or QEMU system-mode validation.

Usage (WSL):

    python3 tools/usb_diag_e2e/offline_e2e.py --out /tmp/p3c25_e2e_short --duration 30 --inject-bad-frame --reconnect-test

Output is written under `OUT/run/` (manifest, live_status, session summaries and
raw frames) and may be inspected read-only by `tools/usb_diag_web/server.py`.
