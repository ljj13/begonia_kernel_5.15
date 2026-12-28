# begonia USB diagnostic collector

> Historical examples below describe earlier versions. See the [current project overview](../../README.md) and [hardware results](../../docs/TASK_REPORT.md) §54 and §86.

Windows companion for the read-only begonia diagnostic gadget over a standard
CDC ACM COM port. It keeps the working 1.2.1 HELLO identity gate and
PING/PONG keepalive and speaks both the legacy `BEGONIA-DIAG/2` text
protocol and protocol v3. It does not invoke ADB, open an interactive shell,
execute device commands, mount userdata, read keys or user data, or send
anything outside the read-only command whitelist (`PING`, `STATUS`, `HELLO`,
`VERSION`, `LOGS`, `REPORT`, `HELP`, `SCREEN`, `UPTIME`, `HEARTBEAT`,
`KERNEL_LOG`, `BOOT_STAGE`, `WATCHDOG`, `REGULATOR`, `BATTERY`, `THERMAL`,
`UFS`, `USB`, `RTC`, `TOUCH`, `DRIVER_STATUS`, `REBOOT_REASON`, `ERROR`,
`SUMMARY`). Sections below describe the historical 1.2.x protocol and
keepalive contract; see **Collector 1.3.0** for the current additions.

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
`EXAMPLE-USB-0001`) are rejected; their payload is discarded and only a small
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

# Passive host-only USB watch: never opens any COM port and never sends data
python tools\usb_diag_collector\usb_diag_collector.py watch --out captures\usb_watch --duration 60

# Collect with the USB/PNP monitor turned off (legacy evidence only)
python tools\usb_diag_collector\usb_diag_collector.py collect --out captures\no_events --no-usb-events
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

`collect` runs a passive USB monitor alongside protocol collection by default.
`--usb-poll-interval SECONDS` selects its WMI/CIM snapshot cadence (default
`1.0`, range `0.1..60`); `--no-usb-events` disables the monitor and writes only
the legacy files. `watch --out DIR [--duration SECONDS] [--usb-poll-interval SECONDS]`
runs only the passive monitor (`--duration 0`, the default, runs until Ctrl+C).
It never opens a serial port, including when a target-looking device is present.
Its output directory must be new. A `watch` run exits with code `2` and
`exit_reason=usb_monitor_unavailable` if its backend exits. In `collect`, a
monitor failure is non-fatal and recorded: with no successful snapshot the
summary has `status=failed` and classification `monitor_unavailable` (never
`no_usb_event_seen`); a real protocol session can still complete.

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
- `usb_events.jsonl` — passive host USB transitions (unless `--no-usb-events`).
- `pnp_snapshots.jsonl` — periodic full USB PnP and COM snapshots (unless disabled).
- `usb_event_summary.json` — monitor health, current state and target/other
  observations, including `device_session` and `classification`.

### Passive USB arrival/removal and enumeration-failure evidence

The monitor is a background Python thread reading one persistent, hidden
stock-PowerShell WMI/CIM process; it uses only the standard library. It polls
`Win32_PnPEntity` USB instances, `Win32_SerialPort` and
`HKLM\HARDWARE\DEVICEMAP\SERIALCOMM`. Stock `Register-WmiEvent` is intentionally
not used because it can block for seconds and starve detection; transitions
are inferred by comparing snapshots. The interval is the requested cadence,
not a hard real-time guarantee, and a sub-interval plug/unplug can be missed.
This is passive observation only: the monitor has no serial/TX code path.

- `usb_events.jsonl` retains the newest 10,000 records and
  `pnp_snapshots.jsonl` the newest 600; older records are discarded and the
  counts are reported in `usb_event_summary.json` (`event_records_dropped`,
  `snapshot_records_dropped`). Each record has a sequence number.
- USB records include `event_type` (`baseline_present`, `arrival`, `removal`,
  `enum_failure`), UTC ISO time and Unix ms (`host_time`, `host_unix_ms`),
  raw/hex `vid_raw`, `pid_raw`, `vid_hex`, `pid_hex`, `instance_id`, `present`,
  `status`, `device_class`, `friendly_name`, `problem_code`,
  `config_manager_error_code`, `error_code` and its name/description, and
  `is_target`/`target_identity_tier`. Arrival/removal history comes from
  transitions after the initial baseline. Enumeration failures are also
  reported when the error signature changes while present.
- `enum_failure` is emitted for a present USB node with a nonzero problem or
  ConfigManager error (codes 22 deliberately-disabled and 45 phantom are not
  failures), status `Error`/`Unknown`, an `Unknown USB Device` / `未知 USB 设备`
  name, or a zero VID/PID (`USB\VID_0000...`). It carries
  `enumeration_failure_reasons`, `error_code_detail`, and the raw codes above.
- `com_arrival`/`com_removal` records combine both COM sources. They include
  `com_port`, `pnp_device_id`, `sources`, `owner` (`target`/`other`),
  `parent_source`, raw/hex IDs and `is_target`. A COM is target-owned only when
  its USB parent PnP path has target VID/PID and is not an unrelated serial.
  An unmapped or other-device COM is never claimable by protocol code.
- The monitor summary has `status` (`ok`/`degraded`/`failed`), `snapshots_ok`,
  `error_count`/`warnings` and `event_counts`. `passive_only=true` and
  `serial_port_opened=false` describe the monitor. `device_session` and
  `hello_received`/`frames_received`/`rx_bytes`/`tx_bytes` describe only real,
  HELLO-validated sessions, never a candidate port or raw arrival.
- `collector.log` records `USB_EVENTS_MONITOR`, `USB_PNP_SNAPSHOT`,
  `USB_EVENT_FAILURE`, `SESSION_STATE`, `CLASSIFICATION` and monitor errors.
  `manifest.json` keeps its existing keys and adds `usb_events` (summary),
  `device_session`, `no_usb_event_observed`, `classification`, and `session_state`.

The root `classification` distinguishes (in priority order): `verified_session`;
`usb_monitor_disabled`; `monitor_unavailable`; `usb_arrived_but_enum_failed`;
`com_present_no_protocol`; `enumerated_no_com`; `non_target_usb_only`;
`no_usb_event_seen`. A target-classified failed PnP node wins as a failure; a
failed node with zero VID/PID (VID/PID lost during failed enumeration) also maps
to `usb_arrived_but_enum_failed` when no healthy target/COM was seen. Unrelated
enumeration failures and unrelated arrivals never mask a healthy target or its
COM. `no_usb_event_seen` with `device_session=false` and a healthy `ok` monitor
means no matching host activity was observed; it does not diagnose firmware or
hardware. `non_target_usb_only` means only unrelated USB activity was seen.
`usb_monitor_disabled` and `monitor_unavailable` are explicitly *not* negative
device evidence.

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

Offline parser, replay and evidence tests run on this host; the passive monitor
is additionally exercised against live Windows WMI/CIM on the host (no target
hardware is required for `watch`). Live USB/COM
capture requires the freshly built P3-D.6.1 image flashed to the begonia and a
Windows CDC ACM port enumerated as `18d1:d6d6`. That hardware run is not
performed by this workstream. Actual Windows enumeration may show a composite
parent/interface PNP ID; discovery accepts any `VID_18D1&PID_D6D6` PnP entry
that carries a `(COMx)` name, and the HELLO gate remains mandatory.

Run the synthetic regression suite on Windows from the repository root:
`python -m unittest discover -s tools\usb_diag_collector\tests -p "test_usb_events.py" -v`.
It covers target/unrelated filtering, error-code mapping, classifications,
bounded logs, monitor health, and zero protocol writes for non-target traffic.
Unavailable WMI produces a recorded `failed` monitor (`monitor_unavailable`),
not a silent negative result.

## Keepalive 1.2.1 (P3-C.20)

1.2.0 cleared the host challenge timer correctly, but after the handshake it
sent its default command list only once.  With `usbdiag.host_timeout=120` and
`usbdiag.timeout=600` the kernel therefore saw no host RX after the greeting
and powered off before the 300 s capture could finish.  Version 1.2.1 adds an
active, bounded keepalive that uses the existing read-only `PING` command:

- After an accepted `HELLO`, `collect` sends `PING\n` every `--ping-interval`
  seconds (default 20.0) and waits up to `--pong-timeout` seconds (default 5.0)
  for a `PONG` carrying the same session/time.  A late PONG is recorded but
  does not reset the timeout; an unsolicited or wrong-session PONG is counted
  as invalid.  `--no-keepalive` disables the feature for negative tests.
- Each PING/PONG/timeout is written to `keepalive.jsonl`; the session summary
  and manifest carry `pings_sent`, `pong_timeouts`, `pongs_ok`, `pongs_late`,
  `unsolicited_pongs`, RTT min/max/avg and `max_rx_gap_ms`.
- A new session after disconnect or replug starts a fresh policy and a fresh
  HELLO handshake.  The policy never writes anything except the whitelisted
  `PING\n` and never changes bytes already captured.
- V3 default commands no longer include `HELLO` (`VERSION,STATUS,REPORT,...`);
  legacy default commands are `STATUS,REPORT`.  `HELLO` remains accepted from
  the device at any time for identity and session continuity.
- Tests: `python -m unittest discover -s tools/usb_diag_collector/tests -p
  "test_*.py"` (40 tests, including virtual-time 380 s keepalive, silent
  device, late/unsolicited PONG, write failure, two reconnect sessions).

Artifact: `tools/usb_diag_collector/usb_diag_collector.py` version 1.2.1,
SHA-256 recorded in `docs/parts/p3c20_host_keepalive.json`.

## Collector 1.3.0 — P2 command queue, staged presets and live status

Version 1.3.0 builds incrementally on the 1.2.1 HELLO gate and keepalive. The
handshake is not rewritten; after it is accepted the same open session is used
for the queued read-only commands and the independent 20 s `PING` / 5 s
`PONG` keepalive continues unchanged.

### Staged presets inside one session

Without `--commands`, `collect` now uses the queued staged flow. Each preset
name is one stage, appended in the order below inside the **same accepted
session** (sequential groups, never one session per group):

| Stage / `--preset` name | Commands in order |
| --- | --- |
| `minimal` | `VERSION`, `UPTIME`, `HEARTBEAT`, `BOOT_STAGE` |
| `system` | `USB`, `UFS`, `WATCHDOG`, `RTC`, `REGULATOR` |
| `power` | `BATTERY`, `THERMAL` |
| `touch` | `TOUCH`, `DRIVER_STATUS` |
| `extras` | `REBOOT_REASON`, `ERROR`, `SUMMARY` |
| `full` (default), `staged`, `all` | `minimal -> system -> power -> touch -> extras` |

`--preset NAME` selects one stage; a comma list such as
`--preset minimal,power,touch` runs exactly those stages in that order.
`--stage-interval SECONDS` optionally waits between stages (default `0.0`:
the next stage starts after the previous stage's last response or timeout).
The manifest records the plan, per-stage command lists, stage boundaries and
`one_in_flight=1`, `same_session=1`. The same facts are logged as
`COMMAND_PLAN_CONFIG`, `COMMAND_PLAN`, and `COMMAND_PLAN_ACTIVE`.

Backward compatibility:

- `--commands auto` keeps the 1.2.1-compatible pipelined burst (v3 complete
  default command string; v2 legacy `STATUS,REPORT`) and is recorded as
  `legacy_pipelined`, not as the queued staged flow.
- `--commands LIST` and `--commands none` still behave as explicit legacy
  command overrides. `--commands` is mutually exclusive with `--preset`.
- Default v3 queued flow is the complete set listed above. Discovery remains
  protocol-aware, so a v2 target still gets its legacy defaults unless a
  preset is explicitly requested.

### Queue semantics and per-command evidence

- Commands are sent in plan order with at most one in flight. The queue does
  not write command N+1 until command N is answered, timed out, cancelled, or
  the transport closes. Writes never overlap the keepalive PING or each other.
- A valid matching frame is a **response**. No matching frame within
  `--command-timeout` seconds (default `3.0`) is a **timeout**; a later frame
  is not promoted to a response. Results also distinguish `write_failed`,
  `not_sent`, and close-cancelled commands. Protocol v3 has no request id, so
  frames are matched by response type to the single in-flight command.
- Every attempt is appended to the session's `commands.jsonl` with item index,
  command, stage, send monotonic time, receive monotonic time, elapsed
  milliseconds, result (`response` / `timeout` / ...), timeout flag, response
  frame type, and error if any. Session summary and manifest carry the same
  per-item result records plus send/receive wall-clock timestamps where
  applicable.
- Status exposes `last_successful_command` (with its timing), `last_command`,
  `last_sent_without_response` (the last sent command that received no
  matching reply), `last_successful_stage` (the last command's stage that
  actually succeeded), per-stage command states, counts for responses vs
  timeouts, `timeout_classification`, and `command_interval_ms`
  (min/max/avg between queued sends, plus configured timeout and stage gap).

### Continuous run time, disconnect classes and live status

- Each accepted session measures real active connected time on the monotonic
  clock: `active_duration_s` / `active_duration_ms` in the session summary
  and manifest. It starts at HELLO acceptance and ends when that session
  closes; it is not uptime and not wall-clock time spent between sessions.
  Reconnect creates a new session with its own duration.
- Session finalization records `disconnect_class` and a detailed
  `disconnect_classification`. Classes are `usb_disconnect`, `device_reboot`,
  `protocol_error`, `device_timeout`, `host_stopped`, plus
  `device_session_end` for a clean device END and `unknown` when evidence is
  insufficient. The classifier uses the close reason, serial/transport error,
  observed Windows PnP removal/re-enumeration or new port appearance, a reset
  device boot token / uptime / repeated log sequence, CRC or framing errors,
  and keepalive/command timeout evidence. It records the evidence signals
  used; it never invents USB events or a reboot that was not observed.
- While collecting, `write_live_status` atomically replaces
  `live_status.json` with schema `begonia-usbdiag-live-status/1`. It includes
  collector version, pid/run id, target port/baud, active state, session
  number/phase, active connected duration, image/kernel versions when
  reported, cumulative frames, CRC errors, reconnect count, HELLO status,
  PING/PONG/RTT and timeout counters, last successful command/stage, last
  sent-without-response item, timeout classification, subsystem telemetry,
  recent logs, events and anomalies. The file is updated on HELLO, command
  events, frames, keepalive events, heartbeats and disconnect/finalization.
  Protocol v2 still reports via its legacy frames; fields the target does not
  send stay absent instead of being fabricated.

### Fast host tests

`tests/test_collector_130.py` uses a virtual monotonic clock (no real sleeps)
and the existing `SimulatedUsbDevice`/fake ports. It covers ordered one-at-a-
time queue sends with per-item timing, delayed responses, response vs timeout
classification, disconnect classes (USB disconnect, reboot evidence,
protocol error, device timeout, host stop), reconnect into a fresh session,
continuous active duration for a simulated run of at least 600 seconds,
same-session staged presets, manifest/summary/live-status fields, and
dashboard-relevant real-time milestone snapshots. The pre-existing
`test_usb_events.py` and `test_keepalive.py` suites still run unchanged in
contract (the latter's version assertion follows the package version).

Run from the repository root:

```powershell
python -m unittest discover -s tools/usb_diag_collector/tests -p "test_*.py" -v
```

Example staged run (Windows host only; this tooling workstream did not run
any device, ADB, fastboot, flash or reboot command):

```powershell
python tools/usb_diag_collector/usb_diag_collector.py collect --out D:\diag-out --preset minimal,system,power,touch,extras --command-timeout 3 --stage-interval 0
```
