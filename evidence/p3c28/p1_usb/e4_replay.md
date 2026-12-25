# E4 real-history replay regression (P1 item 7)

**Result: PASS — 15/15 tests, 0.181 s.** This is a REPLAY of captured wire
history through the current offline Collector model, not a new device run.

## Evidence used

- Capture directory (mounted workspace artifact, not committed here):
  `D:\Project\REDMI\__wsl\p36\real\expE4\usb_collector`, visible in WSL as
  `/mnt/d/Project/REDMI/__wsl/p36/real/expE4/usb_collector`.
- `session_007/raw.bin` — 583,763 bytes of real B3 wire records. The test
  independently decodes every base64 payload, checks declared length and
  CRC-32, and asserts protocol version 3 / "proto3".
- Persisted `raw.bin` has 1,864 frames. Three handshake preamble frames
  (epoch/log replay) were replayed in memory into the first three events and
  are not in `raw.bin`; total `frames_received` is therefore 1,867. This is a
  property of the capture format, not dropped data.
- `live_status.json` SHA-256:
  `f23cb6983c2aa98f217a13316a40c6d7d99345f4b6026f4672f9962578faa6e7`.
  Its `active_session` is `null` because session 7 finished; the integer
  `active_session` LiveSummary case is tested separately in `runner_types.md`.

## Regression test

`tools/usb_diag_web/tests/test_e4_replay.py` loads the real
`tools/usb_diag_web/server.py`, reads the actual `events.jsonl` and session
summary artifacts with `collect_telemetry(..., replay=True)`, and checks the
Dashboard-facing state against the E4 evidence in the §48/§49 report bundle
(`docs/parts/p3c26_e4_evidence.json` and the offline-fix note in the task
evidence).

Run:

```sh
cd /home/Fog/projects/begonia-gki-5.15/tools/usb_diag_web
python3 -m unittest -v tests.test_e4_replay
# Ran 15 tests in 0.181s — OK (REPLAY label from the harness)
```

The capture path can be overridden with the test's capture-directory
environment variable. If no capture is present the test module skips with an
explicit SKIP reason instead of inventing state.

## Observed state (REPLAY)

| Area | Assertion |
|---|---|
| Source | `state=REPLAY`, replay flag true, never LIVE; SIMULATED is not substituted |
| USB | phy READY, mtu3 READY, UDC `musb-hdrc`, configured, high-speed, ACM open, ttyGS0 |
| Storage / clock | UFS bound `ufshcd-mtk`; RTC `1798192362` = 2026-12-25T09:52:42Z |
| Watchdog | bound `mtk-wdt`; timeout/timeleft `?`, keepalive `n/a` (not fabricated) |
| Regulator | `unavailable`; vs1/vs2/vcore absent/None; not fabricated |
| Battery | 77%, 4,114,000 µV, -92,720 µA, 29.5 °C, Discharging, Good, Li-ion, charge counter 3,465,616, temp 29,500 m°C |
| Touch | present=1 but state `no`, driver `none`, connected `no`, driver_bound `no`, input_registered `no`, chip_id `not_read`; full DRIVER_STATUS pm text retained |
| Identity | HELLO_OK accepted; identity `p3d7-usbdiag-3.0`, device protocol 3, serial `BEGONIA-P3D6-0001`, VID 0x18d1 / PID 0xd6d6, CDC-ACM, read-only 1, kernel `5.15.216-android14-11-maybe-dirty` |
| Uptime | session 7 uptime 595 s; equals the latest boot-evidence uptime (ms) and exceeds the 566 s active-duration floor |
| Errors | 0 hard errors, 1 device warning; no framing/CRC errors, dropped frames 0, reconnect count 0 |
| Session | 1 session; 1,867 frames, 566.748 s active, ended `serial_error_disconnected`; all milestones 60/120/180/240/300 reached, next 600 |
| Keepalive | 56 PING sent / 56 PONG OK; 0 pong timeouts, 0 late; average RTT 179.245 ms, max 1,092.777 ms, max receive gap 1,058.9 ms; re-auth on reconnect true |
| Commands | 16/16 responded, zero timed out/cancelled/not sent; stages minimal/system/power/touch/extras OK |

## Open findings, not hidden by the replay

1. The capture is a real E4 device run, but this regression is offline replay
   against today's Collector; it does not claim the E4 dashboard code was
   identically the current version.
2. E4 proved TOUCH responds, not that hardware is bound. E4 also lacked a
   regulator summary and watchdog time fields. Those absences are asserted as
   unknown/unavailable and remain hardware/observability follow-ups.
3. The capture is a workspace artifact outside the repository; CI without a
   mounted capture skips rather than silently passing replay assertions.
4. `raw.bin` contains 1,864 frames while live status counts 1,867 because three
   replay-preamble frames were only in memory. Both counts are now explained
   and asserted.
