# usb_diag_web — Begonia USB Diagnostic Dashboard 3.0

Read-only Windows host Web Dashboard for the USB-Diag collector 1.3.0 output
(and compatible with older collector archives).
It never opens a serial port, never sends a hardware command, never writes a
register, and never talks to the target device. It only reads the collector's
own output directory (`manifest.json`, `live_status.json`,
`session_*/events.jsonl`, `session_*/commands.jsonl`,
`session_*/session_summary.json`, `usb_event_summary.json`). The HTTP server
binds **127.0.0.1 only** and only allows `GET`/`HEAD`.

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

Version constants and API shape are additive: existing `/api/status` keys
(`source`, `live`, `live_label`, `sessions`, `telemetry`, `events`, `logs`,
`errors`) remain available alongside the 3.0 fields. See
`tools/usb_diag_collector` for the full v2/v3 protocol, command queue and
collector manifest schemas.
