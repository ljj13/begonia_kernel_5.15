# usb_diag_web — Begonia USB Diagnostic Dashboard 3.0

Read-only Windows host Web Dashboard for the USB-Diag collector output.
It never opens a serial port, never sends a hardware command, never writes a
register, and never talks to the target device. It only reads the collector's
own output directory (`manifest.json`, `session_*/events.jsonl`,
`usb_event_summary.json`). The HTTP server binds **127.0.0.1 only** and only
allows `GET`/`HEAD`.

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

## Endpoints

| Path | Meaning |
| --- | --- |
| `/` | dashboard page (auto refresh, 1 s) |
| `/api/status` | dashboard model (source label, sessions, telemetry, events, logs, errors) |
| `/api/export.json` | download the model |
| `/api/export.json?raw=1` | download sessions + kernel log + errors |
| `/api/health` | server version and read-only/loopback flags |

`POST`/`PUT`/`DELETE` return `405 Method Not Allowed`.

## Data honesty

Fields are taken only from collector-parsed frames. A missing RTC, touch,
battery or regulator field is displayed as `—`, never synthesised. The page
shows `LIVE` only for a real collector run (`mode=collect`, not replay and
not `--simulated`). See `tools/usb_diag_collector` for the full v2/v3
protocol and collector manifest schemas.
