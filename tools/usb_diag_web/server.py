#!/usr/bin/env python3
"""Begonia USB Diagnostic Dashboard 3.0 (read-only local web viewer).

Reads ONLY a USB-Diag collector output directory (manifest.json, per-session
events.jsonl and usb_event_summary.json) and serves a local live dashboard.
There is no command execution, device access, register access, or write path
back to the target.  The HTTP listener is restricted to 127.0.0.1.

Data that was not produced by a live collector (replay/fixture or a
non-Windows host) is labelled REPLAY / SIMULATED by the API and UI; the
dashboard never invents device readings for missing fields.

Usage:
    python usb_diag_web/server.py --out <collector-dir> [--port 8765]
                                  [--simulated] [--poll-ms 1000]
"""
import argparse
import datetime
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

VERSION = "3.0.0"
DASHBOARD_SCHEMA = "begonia-usbdiag-dashboard/3"
LOOPBACK_ONLY = "127.0.0.1"
MAX_EVENT_BYTES = 8 * 1024 * 1024
MAX_EVENTS = 400
FIELDS = (
    "proto", "version", "kernel", "build_id", "system_uptime_s", "uptime_ms",
    "boot_stage", "usb", "udc", "udc_state", "speed", "ufs", "ufs_driver",
    "watchdog", "wdt_identity", "wdt_timeout", "wdt_timeleft", "wdt_rev",
    "wdt_diag", "drm", "drm_driver", "drm_connectors", "ttygs", "acm",
    "acm_sessions", "host_seen", "host_idle_ms", "host_cmds", "bad_cmds",
    "errors", "warnings", "log_seq", "log_dropped", "log_ring_count",
    "reason", "seq", "model", "serial", "cpu_load", "battery",
    "battery_percent", "battery_voltage_uv", "battery_voltage_mv",
    "battery_current_ua", "voltage", "current", "temperature", "battery_temp",
    "regulator", "rtc", "touch",
)
READONLY_NO_APPLY = frozenset(("REPLAY", "READONLY", ""))


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def safe_int(value, default=None):
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _tail_jsonl(path, limit):
    try:
        size = os.path.getsize(path)
        if size > MAX_EVENT_BYTES:
            with open(path, "rb") as fh:
                fh.seek(max(0, size - MAX_EVENT_BYTES))
                data = fh.read()
        else:
            data = Path(path).read_bytes()
    except OSError:
        return []
    rows = []
    for line in data.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows[-limit:]


def _session_rows(out_dir, manifest):
    sessions = manifest.get("sessions") if isinstance(manifest, dict) else None
    result = []
    if isinstance(sessions, list):
        for s in sessions:
            if not isinstance(s, dict):
                continue
            no = safe_int(s.get("session"))
            if no is None:
                continue
            sdir = out_dir / ("session_%03d" % no)
            events = _tail_jsonl(sdir / "events.jsonl", MAX_EVENTS)
            result.append({"session": no, "summary": s, "events": events,
                           "session_dir": "session_%03d" % no})
    return result


def collect_telemetry(out_dir, simulation=False):
    """Build the read-only dashboard model from a collector output directory."""
    out_dir = Path(out_dir)
    manifest = read_json(out_dir / "manifest.json", {}) or {}
    usb = read_json(out_dir / "usb_event_summary.json", {}) or {}
    if not isinstance(manifest, dict):
        manifest = {}
    if not isinstance(usb, dict):
        usb = {}
    sessions = _session_rows(out_dir, manifest)
    telemetry = {}
    kernel_log = []
    error_log = []
    counters = {}
    latest_ts = None
    latest_event = None
    frame_total = 0
    for s in sessions:
        frame_total += safe_int(s["summary"].get("frames_received"), None) or len(s["events"])
        for ev in s["events"]:
            typ = str(ev.get("event") or ev.get("event_type") or "")
            counters[typ] = counters.get(typ, 0) + 1
            fields = ev.get("fields") if isinstance(ev.get("fields"), dict) else {}
            if fields:
                for key in FIELDS:
                    if key in fields and not isinstance(fields[key], (list, dict)):
                        telemetry[key] = fields[key]
                latest_ts = ev.get("host_time") or latest_ts
                latest_event = typ
            raw = str(ev.get("raw") or "")
            if typ in ("LOG", "KLOG", "REPORT_RAW"):
                line = fields.get("text") if isinstance(fields, dict) else None
                line = line if isinstance(line, str) and line else raw
                if line:
                    entry = {"host_time": ev.get("host_time", ""), "type": typ, "text": line[:2000]}
                    kernel_log.append(entry)
                    if "error" in line.lower() or "fail" in line.lower() or "timeout" in line.lower():
                        error_log.append(entry)
            if typ in ("BAD_FRAME", "ERR"):
                error_log.append({"host_time": ev.get("host_time", ""), "type": typ,
                                  "text": str(ev.get("v3_error") or raw)[:2000]})
    target = usb.get("target") if isinstance(usb.get("target"), dict) else {}
    live = not simulation and not bool(manifest.get("replay")) and manifest.get("mode") == "collect"
    if simulation:
        source_label = "SIMULATED"
    elif manifest.get("mode") == "replay":
        source_label = "REPLAY"
    elif manifest.get("tool"):
        source_label = "LIVE_COLLECTOR"
    else:
        source_label = "NO_DATA"
    return {
        "schema": DASHBOARD_SCHEMA,
        "dashboard_version": VERSION,
        "generated_utc": utc_now(),
        "source": {
            "label": source_label,
            "simulated": bool(simulation),
            "replay": bool(manifest.get("replay") or (source_label == "REPLAY")),
            "live": bool(live),
            "collector_tool": manifest.get("tool"),
            "collector_version": manifest.get("version"),
            "collector_schema": manifest.get("schema"),
            "out_dir": str(out_dir),
            "readonly": True,
            "hardware_commands": False,
            "loopback_only": True,
        },
        "collector": {
            "mode": manifest.get("mode"),
            "exit_reason": manifest.get("exit_reason"),
            "started_utc": manifest.get("started_utc"),
            "ended_utc": manifest.get("ended_utc"),
            "active": not bool(manifest.get("ended_utc")),
            "protocols_supported": manifest.get("target_filter", {}).get("protocols_supported")
                                  if isinstance(manifest.get("target_filter"), dict) else None,
            "classification": manifest.get("classification") or usb.get("classification"),
            "device_session": manifest.get("device_session"),
            "sessions": len(sessions),
            "frames": frame_total,
            "rejected_attempts": len(manifest.get("rejected_attempts") or []),
            "protocol_versions": sorted({safe_int(s["summary"].get("protocol_version"), 2)
                                         for s in sessions}),
        },
        "usb": {
            "status": usb.get("status"),
            "enabled": usb.get("enabled"),
            "healthy_usb_seen": target.get("healthy_usb_seen"),
            "enum_failed_observed": target.get("enum_failed_observed"),
            "com_ports_observed": target.get("com_ports_observed") or [],
            "instances_observed": target.get("instances_observed") or [],
            "event_counts": usb.get("event_counts") or {},
        },
        "telemetry": telemetry,
        "events": [{"host_time": s["summary"].get("started_utc") if False else None,
                    "session": s["session"],
                    "protocol_version": s["summary"].get("protocol_version"),
                    "identity": s["summary"].get("identity") or {},
                    "frames": s["summary"].get("frames_received"),
                    "v3_frames": s["summary"].get("v3_frames"),
                    "crc_errors": s["summary"].get("crc_errors"),
                    "bad_frames": s["summary"].get("bad_frames"),
                    "dropped_frames": s["summary"].get("dropped_frames"),
                    "close_reason": s["summary"].get("close_reason")} for s in sessions],
        "counter": counters,
        "kernel_log": kernel_log[-120:],
        "errors": error_log[-80:],
        "last_event_utc": latest_ts,
        "last_event_type": latest_event,
        "replay_export": "/api/export.json",
        "raw_export": "/api/export.json?raw=1",
        "notice": ("SIMULATED DATA - not from hardware" if simulation else
                   "REPLAY of recorded collector data" if source_label == "REPLAY" else
                   "Read-only host view of collector output; absent fields are not invented."),
    }


INDEX_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Begonia USB Diag 3.0</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{margin:0;background:#0d1117;color:#d7e0ea;font:14px/1.45 system-ui,Segoe UI,sans-serif}
header{padding:14px 20px;background:#161b22;border-bottom:1px solid #30363d;display:flex;gap:14px;align-items:baseline;flex-wrap:wrap}
h1{font-size:18px;margin:0}.badge{font-size:11px;padding:2px 8px;border-radius:10px;background:#25354a;color:#8ecbff}
.badge.sim{background:#5a3b00;color:#ffd166}.badge.replay{background:#3a2c52;color:#d2b4ff}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;padding:14px 20px}
.card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:10px 12px}
.card .k{color:#8b949e;font-size:11px;text-transform:uppercase;letter-spacing:.04em}
.card .v{font-size:16px;margin-top:4px;word-break:break-all}
.wrap{padding:0 20px 24px}.wide{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:10px 12px;margin-bottom:12px}
pre{margin:6px 0 0;white-space:pre-wrap;word-break:break-word;max-height:260px;overflow:auto;font:12px/1.4 ui-monospace,Consolas,monospace}
.muted{color:#8b949e}.err{color:#ff9b9b}.ok{color:#7ee787}
button{background:#21262d;color:#d7e0ea;border:1px solid #30363d;border-radius:6px;padding:5px 10px;cursor:pointer;margin-right:6px}
</style></head><body>
<header><h1>BEGONIA USB DIAGNOSTIC <span id="ver">3.0</span></h1>
<span id="src" class="badge">loading</span><span id="mode" class="badge"></span>
<span class="muted">read-only host viewer &middot; loopback only</span>
<span style="margin-left:auto"><button onclick="load()">refresh</button><button onclick="window.open('/api/export.json')">export JSON</button></span></header>
<div id="notice" class="muted" style="padding:8px 20px"></div>
<div class="grid" id="cards"></div>
<div class="wrap">
<div class="wide"><b>Device / USB diagnostic telemetry</b><div id="telem"></div></div>
<div class="wide"><b>Collector sessions</b><div id="sessions"></div></div>
<div class="wide"><b>Recent kernel / diagnostic log</b><pre id="log"></pre></div>
<div class="wide"><b>Errors</b><pre id="errs" class="err"></pre></div>
</div>
<script>
const cards=[
 ['Model / Serial', s=>[s.telemetry.model||s.telemetry.serial||'—'].join(' / ')],
 ['Kernel / Build', s=>[s.telemetry.kernel||'—', s.telemetry.build_id||''].join(' ')],
 ['Uptime (s)', s=>s.telemetry.system_uptime_s??s.telemetry.uptime_ms??'—'],
 ['CPU load', s=>s.telemetry.cpu_load??'—'],
 ['Battery', s=>[s.telemetry.battery, s.telemetry.battery_percent, s.telemetry.battery_voltage_uv, s.telemetry.battery_current_ua].filter(x=>x!==undefined).join(' ')||'—'],
 ['Voltage / Current', s=>[s.telemetry.voltage, s.telemetry.current].filter(x=>x!==undefined).join(' / ')||'—'],
 ['Temperature', s=>s.telemetry.temperature??s.telemetry.battery_temp??'—'],
 ['Watchdog', s=>[s.telemetry.watchdog,s.telemetry.wdt_timeout,s.telemetry.wdt_timeleft].filter(x=>x!==undefined).join(' ')||'—'],
 ['Regulator', s=>s.telemetry.regulator??'—'],
 ['USB', s=>[s.telemetry.usb,s.telemetry.udc,s.telemetry.udc_state,s.telemetry.speed].filter(x=>x!==undefined).join(' ')||'—'],
 ['UFS', s=>[s.telemetry.ufs,s.telemetry.ufs_driver].filter(x=>x!==undefined).join(' ')||'—'],
 ['RTC', s=>s.telemetry.rtc??'—'],
 ['Touch', s=>s.telemetry.touch??'—'],
 ['Boot stage', s=>s.telemetry.boot_stage??'—'],
];
function esc(x){return String(x).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function load(){
 fetch('/api/status',{cache:'no-store'}).then(r=>r.json()).then(s=>{
  document.getElementById('ver').textContent=s.dashboard_version;
  const src=document.getElementById('src'); src.textContent=s.source.label;
  src.className='badge '+(s.source.simulated?'sim':s.source.replay?'replay':'');
  document.getElementById('mode').textContent=s.source.live?'LIVE':'NOT LIVE';
  document.getElementById('notice').textContent=s.notice;
  const cardsEl=document.getElementById('cards'); cardsEl.innerHTML='';
  for(const [name,fn] of cards){let el=document.createElement('div');el.className='card';
   el.innerHTML='<div class="k">'+esc(name)+'</div><div class="v">'+esc(fn(s))+'</div>';cardsEl.appendChild(el)}
  document.getElementById('telem').innerHTML='<pre>'+esc(JSON.stringify(s.telemetry,null,2))+'</pre>';
  document.getElementById('sessions').innerHTML='<pre>'+esc(JSON.stringify(s.events,null,2))+'</pre>';
  document.getElementById('log').textContent=s.kernel_log.map(e=>'['+e.host_time+'] '+e.text).join('\n')||'(no log lines)';
  document.getElementById('errs').textContent=s.errors.map(e=>'['+e.host_time+'] '+e.type+' '+e.text).join('\n')||'(none)';
 }).catch(e=>{document.getElementById('notice').textContent='dashboard read failed: '+e});
}
load(); setInterval(load, 1000);
</script></body></html>
"""


def _json_bytes(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def make_handler(out_dir, simulation=False, poll_ms=1000):
    class Handler(BaseHTTPRequestHandler):
        server_version = "BegoniaUsbDiagWeb/" + VERSION

        def log_message(self, fmt, *args):  # keep stderr quiet in normal use
            return

        def _send(self, code, body, content_type, extra=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _allowed(self):
            path = urlparse(self.path).path
            if path in ("/", "/index.html", "/api/status", "/api/export.json", "/api/health"):
                return True
            self._send(404, "not found\n", "text/plain; charset=utf-8")
            return False

        def do_GET(self):
            if not self._allowed():
                return
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send(200, INDEX_HTML, "text/html; charset=utf-8")
                return
            if path == "/api/health":
                self._send(200, _json_bytes({"ok": True, "version": VERSION,
                                             "loopback_only": True, "readonly": True}),
                           "application/json; charset=utf-8")
                return
            model = collect_telemetry(out_dir, simulation=simulation)
            if path == "/api/status":
                self._send(200, _json_bytes(model), "application/json; charset=utf-8")
                return
            qs = parse_qs(parsed.query)
            if qs.get("raw") == ["1"]:
                self._send(200, _json_bytes({"sessions": model["events"],
                                             "kernel_log": model["kernel_log"],
                                             "errors": model["errors"]}),
                           "application/json; charset=utf-8",
                           {"Content-Disposition": 'attachment; filename="begonia-diag-3.0-raw.json"'})
            else:
                self._send(200, _json_bytes(model), "application/json; charset=utf-8",
                           {"Content-Disposition": 'attachment; filename="begonia-diag-3.0-export.json"'})

        do_POST = do_PUT = do_DELETE = lambda self: self._send(
            405, "read-only dashboard\n", "text/plain; charset=utf-8", {"Allow": "GET, HEAD"})

        do_HEAD = do_GET

    return Handler


def create_server(out_dir, port=8765, simulation=False, poll_ms=1000):
    """Create a loopback-only ThreadingHTTPServer (never 0.0.0.0)."""
    out_dir = Path(out_dir)
    if not out_dir.is_dir():
        raise ValueError("collector output directory does not exist: %s" % out_dir)
    handler = make_handler(out_dir, simulation=simulation, poll_ms=poll_ms)
    httpd = ThreadingHTTPServer((LOOPBACK_ONLY, int(port)), handler)
    httpd.daemon_threads = True
    return httpd


def main(argv=None):
    ap = argparse.ArgumentParser(description="Begonia read-only USB Diagnostic Dashboard 3.0")
    ap.add_argument("--out", required=True, help="USB-Diag collector output directory")
    ap.add_argument("--port", type=int, default=8765, help="TCP port on 127.0.0.1 only")
    ap.add_argument("--poll-ms", type=int, default=1000)
    ap.add_argument("--simulated", action="store_true", help="label all data as SIMULATED")
    ap.add_argument("--dump", action="store_true", help="print one status snapshot and exit")
    args = ap.parse_args(argv)
    out_dir = Path(args.out)
    if args.dump:
        print(json.dumps(collect_telemetry(out_dir, simulation=args.simulated), indent=2, ensure_ascii=False))
        return 0
    try:
        httpd = create_server(out_dir, args.port, args.simulated, args.poll_ms)
    except (OSError, ValueError) as exc:
        print("usb_diag_web: %s" % exc, file=sys.stderr)
        return 2
    print("BEGONIA DIAG DASHBOARD %s listening on http://%s:%d (read-only, loopback only)" %
          (VERSION, LOOPBACK_ONLY, httpd.server_address[1]))
    if args.simulated:
        print("NOTICE: SIMULATED DATA - not from hardware")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
