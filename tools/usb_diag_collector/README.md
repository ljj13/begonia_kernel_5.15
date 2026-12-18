# begonia USB diagnostic collector (P3-D.6.2)

Windows companion for the read-only begonia diagnostic gadget. It speaks only
the fixed `BEGONIA-DIAG/2` text protocol over a standard CDC ACM COM port. It
does not invoke ADB, open an interactive shell, execute device commands, mount
userdata, read keys or user data, or send anything outside the read-only
command whitelist `PING,STATUS,HELLO,VERSION,LOGS,REPORT,HELP`.

## Requirements and target isolation

- Windows 10/11 with the built-in `usbser.sys` CDC ACM driver (no custom driver
  is needed for the diagnostic gadget).
- Python 3.9+ standard library only; no pyserial/pip packages.
- Target USB identity: VID `0x18d1`, PID `0xd6d6`, transport `cdc-acm`,
  serial prefix `BEGONIA-P3D6-`, protocol `2`, `readonly=1`.

The collector never treats an arbitrary COM port as the target. Auto-discovery
uses Windows PnP (`Win32_PnPEntity`) and accepts only `USB\VID_18D1&PID_D6D6`.
Before any bytes are written to evidence files, the first non-empty protocol
line must be a valid `BEGONIA-DIAG HELLO` with the exact VID/PID/serial prefix/
transport/read-only/protocol tuple. An explicit `--port COMx` still has to pass
this identity gate. Other ADB devices (for example serial
`3FYBB24914202624`) are rejected; their payload is discarded and only a small
metadata line (port, reason, observed frame type, rejected byte count) is kept
in `rejected_ports.jsonl`. Rejected raw bytes are never saved.

## Usage

Run from the repository root on Windows:

```powershell
# Optional: list COM ports and see which ones match the diagnostic VID/PID
python tools\usb_diag_collector\usb_diag_collector.py list
python tools\usb_diag_collector\usb_diag_collector.py list --all --json

# Let the device boot into the diagnostic initramfs, then auto-detect and collect.
# Sends STATUS, HELLO, REPORT after the verified greeting; exits cleanly on END.
python tools\usb_diag_collector\usb_diag_collector.py collect --out captures\p3d6_run1

# Time-bounded collection with reconnect after surprise unplug/reset
python tools\usb_diag_collector\usb_diag_collector.py collect --out captures\p3d6_60s --duration 60 --reconnect

# Read-only passive capture (no commands sent), explicit port still identity-gated
python tools\usb_diag_collector\usb_diag_collector.py collect --out captures\passive --port COM7 --commands none

# Stop after two heartbeats or after a specific number of sessions/frames
python tools\usb_diag_collector\usb_diag_collector.py collect --out captures\hb2 --heartbeats 2
python tools\usb_diag_collector\usb_diag_collector.py collect --out captures\multi --max-sessions 3 --duration 240
```

`collect` defaults: `--baud 115200`, `--commands STATUS,HELLO,REPORT`,
`--reconnect`, `--reconnect-delay 1.0`, `--reconnect-window 30.0`,
`--handshake-timeout 4.0`, `--stop-on-end`. Use `--no-reconnect` for a single
session or `--continue-after-end` to keep waiting for the next boot. With no
`--duration`, if no verified target exists at startup the command exits with
code 2 instead of looping forever. On an unexpected serial/USB disconnect the
tool closes the port, rediscovers by VID/PID (the COM number may change), and
opens a new session directory; the overall `--duration` is still honoured.
Press Ctrl+C to finalize the current session and write the manifest.

## Outputs (all under `--out`, which must be a new directory)

For each accepted connection, `session_NNN/` holds:

| File | Contents |
| --- | --- |
| `raw.bin` | Exact bytes received from the transport, starting with the greeting. No decoding or normalization. |
| `raw_chunks.jsonl` | Each RX/TX chunk with UTC host time, Unix milliseconds, monotonic milliseconds, byte count and base64; losslessly reconstructs the raw stream and records host TX commands. |
| `events.jsonl` | One JSON object per protocol line: host real timestamp, session, line number, frame type, parsed fields and the original line. Free-form `text=` tails and `REPORT_RAW` lines are preserved. |
| `status.csv` | Status-oriented rows (HELLO, STATUS, HEARTBEAT, END, ERR, PONG, VERSION, REPORT_BEGIN/END, key diagnostic LOG lines) with a stable header; commas/quotes are handled by the `csv` module. |
| `diagnostics.log` | Human-readable host-timestamped text of every received protocol line. |
| `session_summary.json` | Identity fields, session start/end UTC and Unix ms, close reason, event counts, END frame if seen, byte sizes and SHA-256 of every session file. |

At the capture root:

- `collector.log` — host-timestamped connection/rejection/reconnect events.
- `rejected_ports.jsonl` — only failures of the identity gate metadata; never payload bytes.
- `manifest.json` — tool/version/mode, wall-clock start/end, target filter,
  exit reason/code, session summaries, totals by frame type, rejection list and
  SHA-256/byte size for every evidence file.

Host times are the Windows UTC wall clock (`host_time`, `host_unix_ms`); device
times (`uptime_ms`) are the gadget monotonic clock. Keep `raw.bin` and
`raw_chunks.jsonl` as transport evidence; the JSONL/CSV/text views are derived.

### Protocol frames understood

`BEGONIA-DIAG HELLO ...` (type `HELLO`), `HELLO`, `STATUS`, `HEARTBEAT`, `LOG`,
`KLOG`, `KLOG_END`, `LOG_REPLAY_DONE`, `DIAGNOSTICS_*` emitted inside `LOG`,
`REPORT_BEGIN`, `REPORT_RAW`, `REPORT_END`, `PONG`, `VERSION`, `HELP`, `ERR`,
`END`. Unknown/truncated lines are retained as `UNPARSED`; an unterminated last
line is kept with `"partial_at_eof": true`. A malformed line never aborts capture.

## Offline replay and self-test

`replay` runs the same parser, identity gate and evidence writer without
hardware. Each `--input FILE` is one simulated connection; repeated inputs model
reconnect. Reads are deliberately split (`--chunk-size`, default 37 bytes) to
exercise line reassembly.

```powershell
python tools\usb_diag_collector\usb_diag_collector.py self-test
python tools\usb_diag_collector\usb_diag_collector.py replay --input raw_session1.bin --input raw_session2.bin --out captures\replayed
```

The self-test checks 24 assertions: valid greeting (with the on-wire
`BEGONIA-DIAG` prefix), STATUS/KLOG/report frame parsing, real host timestamps,
CSV fields, exact raw-byte and base64 round trips, SHA-256 manifest integrity,
two accepted sessions across reconnect, rejection of a foreign VID and a wrong
PID HELLO with zero foreign payload retained, malformed line handling and
read-only command whitelist enforcement. Exit code 0 means every assertion passed.

## Limits / verification status

Offline parser, replay and evidence tests run on this host; live USB/COM
capture requires the freshly built P3-D.6.1 image flashed to the begonia and a
Windows CDC ACM port enumerated as `18d1:d6d6`. That hardware run is not
performed by this workstream. Actual Windows enumeration may show a composite
parent/interface PNP ID; discovery accepts any `VID_18D1&PID_D6D6` PnP entry
that carries a `(COMx)` name, and the HELLO gate remains mandatory.
