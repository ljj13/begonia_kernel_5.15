# usb_diag_web — Begonia USB Diagnostic Dashboard 3.1 (P3-C.29 E5)

Read-only Windows host Web Dashboard for the USB-Diag collector 1.3.0 output
(and later collector snapshots, including `latest_telemetry.json` from 1.4.0) and
compatible with older collector archives. No Node modules or third-party Python
packages are needed; browser capture uses Node's built-ins only.
It never opens a serial port, never sends a hardware command, never writes a
register, and never talks to the target device. It only reads the collector's
own output directory (`manifest.json`, `live_status.json`,
`session_*/events.jsonl`, `session_*/commands.jsonl`,
  `session_*/session_summary.json`, `usb_event_summary.json`). The HTTP server
  also reads `latest_telemetry.json` when its schema and collector tool are valid.
  It binds **127.0.0.1 only** and only allows `GET`/`HEAD`.

## Run

```powershell
python tools/usb_diag_web/server.py --out D:\path\to\collector-out --port 8765
```

Open `http://127.0.0.1:8765/`. One-shot JSON without a server:

```powershell
python tools/usb_diag_web/server.py --out D:\path\to\collector-out --dump
```

Add `--simulated` when the directory is a fixture/demo: the API and UI mark
the session **SIMULATED** and never show it as live hardware evidence.
A collector `replay` session is labelled **REPLAY**, not LIVE.

Replay an archived real collector directory:

```powershell
python tools/usb_diag_web/server.py --out D:\path\to\archived-real-run --replay --port 8766
```

`--replay` forces REPLAY even if an archive was collected on real hardware;
it is never eligible for LIVE. The UI and API refresh automatically (page
polls every 1 s; status update time is explicit). The server reads files only
under the supplied `--out` directory and never serves arbitrary filesystem
paths.

## First screen (live or replay)

The top band states the data source and last update time (UTC) and marks the
mode REPLAY, LIVE, SIMULATED or DISCONNECTED. Section 01 shows:

- current image version and kernel version, with firmware/VERSION provenance
  and device status provenance when available;
- device uptime and current session duration — the collector's active
  connected time, not wall-clock since launch;
- HELLO handshake status;
- last successful command (stage, response type, elapsed ms, receive time),
  plus last sent-without-response and timeout classification where recorded;
- PING/PONG counts, RTT/current and timeout counters, frames received
  (cumulative across sessions), CRC errors, reconnect count, target COM port;
- live milestone strip at 60 / 120 / 180 / 240 / 300 / 600 seconds of active
  connected time, with the next milestone.

## P3-C.29 live diagnostic bands

Below the original overview, the dashboard renders a prominent source bar
(SIMULATED / OFFLINE / REPLAY / LIVE) and eleven keyboard-operable tabs:

| Tab | Content |
| --- | --- |
| Liveness | uptime, heartbeat sequence, CPU/load, memory; missing metrics stay missing |
| USB | transport/state, frames, CRC, bad/dropped counters, measured PING RTT only |
| Watchdog | binding, timeout/time-left, ping count, last feed and their source/quality |
| Regulator | registered total, key VS1/VS2/Vcore rails, live internal/external relations, truncation |
| Battery | voltage, current, estimated OCV/coulomb diagnostic, calibration reason |
| Analog | measured VBIF/NTC/temperature, raw ADC words; nominal constants marked NOMINAL |
| MT6360 | proved chip ID, I²C adapter identity, VBUS/charger online, actual errors |
| Touch | T00–T17 ladder, trim, IRQ, frames, real coordinates and evidence-based classification |
| Other | RTC, UFS and remaining observed subsystem fields |
| Kernel alerts | bounded kernel warning/error/panic timeline with retention caveat |
| Android diagnostics | verbatim Android observation cells |

Each card shows its state (`REAL`, `ESTIMATED`, `NOMINAL`, `UNKNOWN`, `UNAVAILABLE`,
`NOT_ENABLED`, `NOT_READ`, …), quality/reason where applicable, and source.
`UNKNOWN`/`UNAVAILABLE`/`NOT_ENABLED` never become numeric zero or a nominal
measurement. The diagnostics block exposes validity/truncated/observed per tab,
read-only evidence, and the raw source. It is additive: legacy `telemetry`,
`subsystems`, `sections`, logs and E4 replay shapes are retained.

### Data integrity and clocks

- Diagnostic `*_META/_CHUNK/_DECODED/_END` exchanges are reassembled only after
  base64/length/CRC validation. Invalid, incomplete or inconsistent chunks never
  populate values. Truncated data retains `TRUNCATED` and the relevant lower-bound
  caveat. Additive event names are not discarded as unknown log lines.
- `latest_telemetry.json` requires schema `begonia-usbdiag-latest-telemetry/1` and
  collector tool identity. Only fully assembled, valid/truncated raw snapshots
  replace the wire view; metadata-only/test records do not. The final adopted raw
  is retained in the artifact and its interface source is named.
- `capture_clock` anchors on the first accepted HELLO seen in persisted events (or
  the accepted collector handshake). It prefers the absolute collector monotonic
  clock only when its elapsed time agrees with UTC within the clock-guard tolerance;
  cross-host/rebooted mono epochs and excessive skew are rejected and explicitly
  labelled UTC-basis. Runner start time is never the experiment anchor.
- The API remains read-only (`GET`/`HEAD`) with loopback-only binding; write
  methods return 405 without accepting payloads. Untrusted device strings are
  escaped in the UI.

## Second section: subsystem health and telemetry

Only observed fields are shown; missing ones read as not reported /
unavailable rather than being synthesised. Cards cover USB PHY / MTU3 / UDC /
Gadget, UFS, RTC, watchdog, regulator, battery, temperature/thermal, touch and
driver status, and Android boot stage. Provenance hints name the collector
frame each value came from; the full raw payload remains available from the
read-only export API.

## Third section: logs, timeline, anomalies and provenance

Recent collector log tail (bounded), event timeline, anomaly events
(CRC/framing, timeouts, disconnect/reconnect, hardware warnings reported by
the target), and data source plus update time. The log heading says **Recent
live log** only for a genuinely LIVE model; REPLAY reads *Recent archived log*,
SIMULATED reads *Recent simulated log · NOT LIVE*, and retained STALE data is
labelled stale. Target log lines are displayed as untrusted text
(HTML-escaped), never executed.

## Disconnect, stale data and honest states

- **LIVE** requires a real collector run (`mode=collect`), a non-simulated,
  non-replay input, a fresh `live_status.json` or recent fresh raw session
  activity. Stale, disconnected, simulated and replay data can never satisfy
  LIVE.
- On disconnect the last valid telemetry, logs, timeline and session fields
  are preserved and explicitly marked **STALE** (or **DISCONNECTED** with
  STALE badge) together with the last update time. The page never continues
  to present retained values as a live connection.
- **SIMULATED** is enforced by `--simulated` and always overrides fresh,
  live-looking input.
- **REPLAY** is enforced by `--replay` or by the collector manifest's replay
  mode. E2's 12 archived real protocol v3 sessions render as REPLAY, never
  LIVE.
- A collector run that has finished without an active live status is shown
  as STALE/DISCONNECTED with its preserved data, not LIVE.

The status model also exposes computed `state`, `stale`, `live`, `source`,
`last_update_utc`, `milestones`, `hello`, `commands`, `keepalive`, `usb`,
`ufs`, `rtc`, `watchdog`, `regulator`, `battery`, `thermal`, `touch`,
`android_stage`, `logs`, `timeline`, `anomalies` and `provenance`.

## Endpoints

| Path | Meaning |
| --- | --- |
| `/` | dashboard page (auto refresh, 1.0 s; safe GET polling, no hardware access) |
| `/api/status` | dashboard model (source label, sessions, telemetry, events, logs, errors) |
| `/api/export.json` | download the model |
| `/api/export.json?raw=1` | download sessions + kernel log + errors |
| `/api/health` | server version and read-only/loopback flags |

`POST`/`PUT`/`DELETE` return `405 Method Not Allowed`.

## Tests and host evidence

- `python -m unittest discover -s tools/usb_diag_web/tests -p "test_*.py" -v`
  covers the original dashboard contract plus Dashboard 3.0 live transitions
  (LIVE -> STALE -> DISCONNECTED -> new session), flag overrides, first-screen
  fields, all six milestones including a simulated 612 s stream, CRC/timeouts,
  loopback-only binding and GET/HEAD-only methods.
- The v3 replay test reads the mounted E2 archive of 12 real protocol v3
  sessions (overridable with `USB_DIAG_E2_ARCHIVE`; it skips with an explicit
  reason only when the archive is not mounted). It checks all 12 sessions and
  266 frames are read, the model is REPLAY with zero LIVE eligibility, and the
  real captured image/kernel/subsystem values are present. Because E2 was
  recorded by collector 1.2.1, fields it did not record (command queue
  timings, keepalive history, disconnect class) are checked to stay absent or
  unavailable rather than being fabricated. The original archives remain under
  the P3-C.22 evidence paths; no raw archive was modified.
- `ui.html` is the rendered page template served by `server.py`; it is static
  local HTML/CSS/JS with no external resources. Real Chromium screenshots
  taken by the workstream are under the P3-C.23 `tools_evidence/dashboard_*.png`
  files when present; if not present, capture the served page in a browser
  rather than treating a saved HTML file as a screenshot.

### P3-C.29 tests and real Chrome capture

From the repository root:

```powershell
python -m unittest discover -s tools/usb_diag_web/tests -p "test_*.py"
node --test tools/usb_diag_web/tests/capture_runner.test.mjs
```

The Python suite covers the original contract plus wire reassembly/CRC/truncation,
honest tri-state fields for all diagnostic producers, typed latest-snapshot
adoption, clock guard and collector-directory integration. The Node suite covers
clock domains, first-HELLO anchoring, lateness/missed/end planning, T+600 vs end
distinctness, deduplication/resume and SIMULATED/OFFLINE provenance.

The standalone dependency-free runner spawns this production server, controls a
real installed Chrome/Edge over native CDP, captures an actual PNG of the full
page, and saves the exact `/api/status` model shown at that moment:

```powershell
node tools/usb_diag_web/capture_runner.mjs `
  --out D:\path\to\collector-output --evidence D:\path\to\evidence `
  --chrome "C:\Program Files\Google\Chrome\Application\chrome.exe" `
  --label my-run
```

It needs Node >= 22 (built-in WebSocket/fetch) and Chrome or Edge. It does not
use Playwright or ship dependencies. `--simulated` / `--replay` forward to the
server; otherwise provenance is derived from the collector source. `--width` and
`--height` are the CSS viewport (default 1600×1100); the PNG clip uses the full
page dimensions. Use `--server-url http://127.0.0.1:<port>` to attach to a
loopback dashboard instead of spawning one. Other options are shown by `--help`.

Scheduled slots are `hello`, `t30`, `t60`, `t120`, `t300`, `t600`, `end`. The
manifest records each slot's timeliness and the artifact records capture UTC,
actual offset, lateness and basis. An on-time capture is within `--late-grace-s`
(default 15 s). If the runner was absent, it records missed slots and may capture
only the newest still-useful due slot as `captured_late` at its **actual** offset;
it never backdates a screenshot. Experiment finish comes from a finished
collector heartbeat/snapshot, page close, or the final safety deadline
(`--max-duration-s`, default 720). Pending future slots become
`experiment_finished_before_due`; `t600` and `end` remain distinct. Re-run with the
same `--out`/`--evidence`/label to resume without duplicating files.

Long-term production-collector browser evidence is in
[`evidence/p3c29/e5_dashboard_simulated`](../../evidence/p3c29/e5_dashboard_simulated/):

- [`capture-manifest.json`](../../evidence/p3c29/e5_dashboard_simulated/capture-manifest.json):
  source SIMULATED, clock guard result, actual captured slots and missed reasons.
- `p329-e5-production-simulated-20261226T050550414Z__t120.png` and `.json`:
  real Chrome full-page capture, **1600×2203**, first available late slot at
  actual offset +168.559 s (scheduled +120 s). Provenance **SIMULATED**, not hardware.
- `p329-e5-production-simulated-20261226T050550414Z__end.png` and `.json`:
  distinct end capture at +169.795 s, **1600×2203**, provenance **SIMULATED**.

The collector-sourced fixture was already finished when capture began, so
`hello`, `t30` and `t60` are honestly recorded missed (`late_before_capture_window`),
`t300`/`t600` as `experiment_finished_before_due`, and `t120` as `captured_late`.
On-time long-run scheduling is covered by the runner's schedule unit tests;
arbitrary long real-device runtime and physical fault/touch behavior are outside
this host-dashboard verification.

Version constants and API shape are additive: existing `/api/status` keys
(`source`, `live`, `live_label`, `sessions`, `telemetry`, `events`, `logs`,
`errors`) remain available alongside the 3.0 fields. See
`tools/usb_diag_collector` for the full v2/v3 protocol, command queue and
collector manifest schemas.
