#!/usr/bin/env python3
"""begonia P3-D.6.2 USB diagnostic collector (Windows; Python standard library only).

Reads the read-only CDC ACM diagnostic transport, verifies the BEGONIA-DIAG
identity before retaining any payload, and keeps exact raw bytes plus
host-timestamped JSONL/CSV/text views.  It never talks to ADB and never opens a
port that does not identify itself as the begonia diagnostic gadget.
"""
from __future__ import annotations

import argparse
import base64
import collections
import csv
import ctypes
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

TOOL = "begonia-usbdiag-collector"
VERSION = "1.0.0"
MANIFEST_SCHEMA = "begonia-usbdiag-collector-manifest/1"
SESSION_SCHEMA = "begonia-usbdiag-collector-session/1"
TARGET_VID = "0x18d1"
TARGET_PID = "0xd6d6"
TARGET_SERIAL_PREFIX = "BEGONIA-P3D6-"
TARGET_TRANSPORT = "cdc-acm"
PROTO_VERSION = "2"
WHITELIST = ("PING", "STATUS", "HELLO", "VERSION", "LOGS", "REPORT", "HELP")
DEFAULT_COMMANDS = "STATUS,HELLO,REPORT"
CSV_COLUMNS = [
    "host_time", "host_unix_ms", "host_mono_ms", "session", "port",
    "event_type", "seq", "uptime_ms", "reason", "proto", "version", "kernel",
    "system_uptime_s", "boot_stage", "usb", "udc", "udc_state", "ufs",
    "watchdog", "wdt_rev", "wdt_diag", "drm", "host_seen", "log_seq",
    "log_dropped", "errors", "warnings", "text", "raw",
]
CSV_EVENTS = {"HELLO", "STATUS", "HEARTBEAT", "END", "ERR", "VERSION", "PONG",
              "REPORT_BEGIN", "REPORT_END", "LOG_REPLAY_DONE"}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def unix_ms() -> int:
    return time.time_ns() // 1_000_000


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_protocol_line(text: str) -> dict:
    """Parse one newline-free protocol line without losing the raw spelling."""
    raw = text
    s = text.strip("\r\n")
    if s.startswith("BEGONIA-DIAG HELLO "):
        # On the wire the greeting is "BEGONIA-DIAG HELLO proto=2 ...".
        s = s[len("BEGONIA-DIAG "):]
    m = re.match(r"^([A-Z][A-Z0-9_]*)(?: (.*))?$", s)
    if not m:
        return {"type": "UNPARSED", "raw": raw, "fields": {}, "error": "not_TYPE_space_payload"}
    event_type, rest = m.group(1), m.group(2) or ""
    if event_type == "REPORT_RAW":
        return {"type": event_type, "raw": raw, "fields": {"text": rest}}
    fields: dict[str, str] = {}
    pos = 0
    malformed = False
    while pos < len(rest):
        while pos < len(rest) and rest[pos] in " \t":
            pos += 1
        if pos >= len(rest):
            break
        km = re.match(r"([A-Za-z_][A-Za-z0-9_]*)=", rest[pos:])
        if not km:
            fields.setdefault("_extra", []).append(rest[pos:])
            malformed = True
            break
        key = km.group(1)
        value_start = pos + km.end()
        if key == "text":
            # text= is the free-form tail and may itself contain k=v substrings.
            fields["text"] = rest[value_start:]
            break
        vm = re.match(r"(\S+)(?:\s+|$)", rest[value_start:])
        if not vm:
            fields[key] = ""
            break
        fields[key] = vm.group(1)
        pos = value_start + vm.end()
    out = {"type": event_type, "raw": raw, "fields": fields}
    if malformed:
        out["malformed_tail"] = True
    return out


def validate_hello(parsed: dict) -> tuple[bool, str]:
    """Strict target gate. Generic serial ports and other ADB devices fail here."""
    if parsed.get("type") != "HELLO":
        return False, "first_frame_not_HELLO:" + str(parsed.get("type"))
    f = parsed.get("fields", {})
    checks = [
        (f.get("proto") == PROTO_VERSION, "proto_not_v2"),
        (str(f.get("vid", "")).lower() == TARGET_VID, "vid_mismatch"),
        (str(f.get("pid", "")).lower() == TARGET_PID, "pid_mismatch"),
        (f.get("transport") == TARGET_TRANSPORT, "transport_not_cdc_acm"),
        (f.get("readonly") == "1", "readonly_flag_not_1"),
        (str(f.get("serial", "")).startswith(TARGET_SERIAL_PREFIX), "serial_prefix_mismatch"),
    ]
    for ok, reason in checks:
        if not ok:
            return False, "hello_" + reason
    if not f.get("version"):
        return False, "hello_version_missing"
    return True, "ok"


class IdentityError(Exception):
    def __init__(self, reason: str, observed_type: str, raw_len: int = 0):
        super().__init__(reason)
        self.reason = reason
        self.observed_type = observed_type
        self.raw_len = raw_len


class SerialAccessError(OSError):
    def __init__(self, message: str, winerror: int | None = None, disconnected: bool = False):
        super().__init__(message)
        self.winerror = winerror
        self.disconnected = disconnected


if os.name == "nt":
    from ctypes import wintypes

    class DCB(ctypes.Structure):
        _fields_ = [
            ("DCBlength", wintypes.DWORD), ("BaudRate", wintypes.DWORD),
            ("flags", wintypes.DWORD), ("wReserved", wintypes.WORD),
            ("XonLim", wintypes.WORD), ("XoffLim", wintypes.WORD),
            ("ByteSize", wintypes.BYTE), ("Parity", wintypes.BYTE),
            ("StopBits", wintypes.BYTE), ("XonChar", ctypes.c_char),
            ("XoffChar", ctypes.c_char), ("ErrorChar", ctypes.c_char),
            ("EofChar", ctypes.c_char), ("EvtChar", ctypes.c_char),
            ("wReserved1", wintypes.WORD),
        ]

    class COMMTIMEOUTS(ctypes.Structure):
        _fields_ = [
            ("ReadIntervalTimeout", wintypes.DWORD),
            ("ReadTotalTimeoutMultiplier", wintypes.DWORD),
            ("ReadTotalTimeoutConstant", wintypes.DWORD),
            ("WriteTotalTimeoutMultiplier", wintypes.DWORD),
            ("WriteTotalTimeoutConstant", wintypes.DWORD),
        ]


class Win32Serial:
    """Minimal overlapped-free Win32 serial port using only kernel32."""
    def __init__(self, port: str, baud: int = 115200):
        if os.name != "nt":
            raise SerialAccessError("live serial collection is implemented for Windows; use replay/self-test here")
        self.port = normalize_port(port)
        self.baud = int(baud)
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                         wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                         wintypes.HANDLE]
        self.k32.CreateFileW.restype = wintypes.HANDLE
        for name, args in {
            "GetCommState": [wintypes.HANDLE, ctypes.POINTER(DCB)],
            "SetCommState": [wintypes.HANDLE, ctypes.POINTER(DCB)],
            "SetCommTimeouts": [wintypes.HANDLE, ctypes.POINTER(COMMTIMEOUTS)],
            "PurgeComm": [wintypes.HANDLE, wintypes.DWORD],
            "ReadFile": [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                         ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID],
            "WriteFile": [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                          ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID],
            "CloseHandle": [wintypes.HANDLE],
        }.items():
            fn = getattr(self.k32, name)
            fn.argtypes = args
            fn.restype = wintypes.BOOL
        self.h = self.k32.CreateFileW("\\\\.\\" + self.port, 0xC0000000, 0, None, 3, 0x80, None)
        if self.h == wintypes.HANDLE(-1).value or self.h is None:
            err = ctypes.get_last_error()
            self.h = None
            detail = {2: "port not found", 3: "port not found", 5: "access denied or port already open",
                      1168: "device not found"}.get(err, "CreateFileW failed")
            raise SerialAccessError("cannot open %s: %s (winerror=%d)" % (self.port, detail, err), err)
        try:
            dcb = DCB()
            dcb.DCBlength = ctypes.sizeof(DCB)
            if not self.k32.GetCommState(self.h, ctypes.byref(dcb)):
                raise self._err("GetCommState")
            dcb.BaudRate = self.baud
            dcb.ByteSize = 8
            dcb.Parity = 0          # NOPARITY
            dcb.StopBits = 0        # ONESTOPBIT
            # fBinary=1, fDtrControl=ENABLE, fRtsControl=ENABLE. No flow control.
            dcb.flags = 0x1 | (1 << 4) | (1 << 12)
            if not self.k32.SetCommState(self.h, ctypes.byref(dcb)):
                raise self._err("SetCommState")
            t = COMMTIMEOUTS()
            t.ReadIntervalTimeout = 0xFFFFFFFF
            t.ReadTotalTimeoutMultiplier = 0
            t.ReadTotalTimeoutConstant = 50
            t.WriteTotalTimeoutMultiplier = 0
            t.WriteTotalTimeoutConstant = 1500
            if not self.k32.SetCommTimeouts(self.h, ctypes.byref(t)):
                raise self._err("SetCommTimeouts")
            self.k32.PurgeComm(self.h, 0x000C)  # PURGE_TXCLEAR | PURGE_RXCLEAR
        except Exception:
            self.close()
            raise

    def _err(self, what: str, err: int | None = None) -> SerialAccessError:
        err = ctypes.get_last_error() if err is None else err
        msg = "winerror=%d" % err
        try:
            msg += " " + ctypes.FormatError(err).strip()
        except Exception:
            pass
        # 31 ERROR_GEN_FAILURE, 1167 ERROR_DEVICE_NOT_CONNECTED, 22 ERROR_BAD_COMMAND,
        # 995 ERROR_OPERATION_ABORTED, 433 ERROR_NO_SUCH_DEVICE.
        disconnected = err in (22, 31, 433, 995, 1167)
        return SerialAccessError("%s on %s: %s" % (what, self.port, msg), err, disconnected)

    def read(self, size: int = 4096) -> bytes:
        if self.h is None:
            raise SerialAccessError("port is closed", disconnected=True)
        buf = ctypes.create_string_buffer(size)
        got = wintypes.DWORD(0)
        if not self.k32.ReadFile(self.h, buf, size, ctypes.byref(got), None):
            err = ctypes.get_last_error()
            if err in (121, 258, 995):  # timeout / wait timeout / aborted by timeout
                return b""
            raise self._err("ReadFile", err)
        return buf.raw[:got.value]

    def write(self, data: bytes) -> None:
        if self.h is None:
            raise SerialAccessError("port is closed", disconnected=True)
        got = wintypes.DWORD(0)
        if not self.k32.WriteFile(self.h, data, len(data), ctypes.byref(got), None) or got.value != len(data):
            err = ctypes.get_last_error()
            raise self._err("WriteFile", err)

    def close(self) -> None:
        if getattr(self, "h", None) is not None:
            try:
                self.k32.CloseHandle(self.h)
            finally:
                self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def normalize_port(port: str) -> str:
    p = port.strip()
    if p.upper().startswith("\\\\.\\"):
        p = p[4:]
    return p.upper()


def discover_windows_ports(include_all: bool = False) -> list[dict]:
    """Return PnP serial ports, filtering to the begonia diagnostic VID/PID unless include_all."""
    if os.name != "nt":
        return []
    import subprocess
    ps = ("Get-CimInstance Win32_PnPEntity | Where-Object { $_.Name -match '\\(COM\\d+\\)' } | "
          "Select-Object Name,PNPDeviceID,Manufacturer,Status | ConvertTo-Json -Compress")
    try:
        cp = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                            capture_output=True, text=True, timeout=30, check=True)
    except Exception as exc:
        raise RuntimeError("Windows PnP port discovery failed: %s" % exc) from exc
    raw = cp.stdout.strip()
    if not raw:
        return []
    rows = json.loads(raw)
    if isinstance(rows, dict):
        rows = [rows]
    out = []
    for row in rows:
        name = str(row.get("Name") or "")
        m = re.search(r"\((COM\d+)\)", name, re.IGNORECASE)
        if not m:
            continue
        pnp = str(row.get("PNPDeviceID") or "")
        target = ("VID_18D1&PID_D6D6" in pnp.upper()) or ("BEGONIA-P3D6" in pnp.upper())
        # Never infer target identity from an arbitrary serial port or another ADB serial.
        if "3FYBB24914202624" in pnp.upper():
            target = False
        if include_all or target:
            out.append({"port": m.group(1).upper(), "name": name, "pnp_device_id": pnp,
                        "manufacturer": row.get("Manufacturer"), "status": row.get("Status"),
                        "target_match": target})
    out.sort(key=lambda r: int(re.search(r"\d+", r["port"]).group()))
    return out


class SessionWriter:
    """Per-connection evidence writer. Data is not persisted until HELLO validates."""
    def __init__(self, run_root: Path, session_no: int, port: str, baud: int):
        self.run_root = run_root
        self.session_no = session_no
        self.port = port
        self.baud = baud
        self.final_dir = run_root / ("session_%03d" % session_no)
        self.tmp_dir = run_root / (".session_%03d.partial" % session_no)
        self.accepted = False
        self.rejected_reason: str | None = None
        self.started_utc = utc_now()
        self.started_ms = unix_ms()
        self.t0 = time.monotonic()
        self._buf = bytearray()
        self._pending_chunks: list[dict] = []
        self._pending_raw = bytearray()
        self._pending_events: list[dict] = []
        self._line_no = 0
        self.counts = collections.Counter()
        self.end_event: dict | None = None
        self.hello_fields: dict = {}
        self._files = {}
        self._writers = {}

    def _host_fields(self) -> dict:
        return {"host_time": utc_now(), "host_unix_ms": unix_ms(),
                "host_mono_ms": round((time.monotonic() - self.t0) * 1000.0, 3),
                "session": self.session_no, "port": self.port}

    def _open(self) -> None:
        self.tmp_dir.mkdir(parents=True, exist_ok=False)
        self._files["raw"] = open(self.tmp_dir / "raw.bin", "wb")
        self._files["chunks"] = open(self.tmp_dir / "raw_chunks.jsonl", "w", encoding="utf-8", newline="\n")
        self._files["events"] = open(self.tmp_dir / "events.jsonl", "w", encoding="utf-8", newline="\n")
        self._files["diag"] = open(self.tmp_dir / "diagnostics.log", "w", encoding="utf-8", newline="\n")
        csv_fh = open(self.tmp_dir / "status.csv", "w", encoding="utf-8", newline="")
        self._files["csv"] = csv_fh
        self._writers["csv"] = csv.writer(csv_fh, lineterminator="\n")
        self._writers["csv"].writerow(CSV_COLUMNS)

    def _raw_chunk(self, direction: str, data: bytes, host: dict) -> None:
        rec = dict(host)
        rec.update({"direction": direction, "bytes": len(data),
                    "b64": base64.b64encode(data).decode("ascii")})
        self._pending_chunks.append(rec)
        if direction == "rx":
            # Exact received stream; flushed alongside the next parsed event.
            self._pending_raw.extend(data)

    def record_tx(self, command: str) -> None:
        data = (command + "\n").encode("ascii")
        host = self._host_fields()
        self._raw_chunk("tx", data, host)
        if self.accepted:
            self._flush_chunks([self._pending_chunks.pop()])

    def _flush_chunks(self, chunks: list[dict]) -> None:
        for rec in chunks:
            self._files["chunks"].write(json.dumps(rec, separators=(",", ":")) + "\n")
        self._files["chunks"].flush()

    def feed(self, data: bytes) -> None:
        if not data:
            return
        host = self._host_fields()
        self._raw_chunk("rx", data, host)
        self._buf.extend(data)
        while True:
            idx = self._buf.find(b"\n")
            if idx < 0:
                break
            line_bytes = bytes(self._buf[:idx + 1])
            del self._buf[:idx + 1]
            self._on_line(line_bytes, True)

    def _on_line(self, line_bytes: bytes, terminated: bool) -> None:
        decoded = line_bytes.decode("utf-8", errors="replace")
        parsed = parse_protocol_line(decoded.rstrip("\n"))
        host = self._host_fields()
        if not self.accepted:
            if not decoded.strip():
                return
            # First non-empty line on a candidate port must be a valid HELLO.
            ok, reason = validate_hello(parsed)
            if not ok:
                raise IdentityError(reason, parsed["type"], len(line_bytes))
            self.hello_fields = dict(parsed["fields"])
            self._accept()
        self._emit(parsed, line_bytes, host, terminated)

    def _accept(self) -> None:
        self._open()
        self.accepted = True
        self._flush_chunks(self._pending_chunks)
        self._pending_chunks.clear()
        # No earlier non-empty event can exist: a non-HELLO first frame rejects.
        for ev in self._pending_events:
            self._write_event(ev)
        self._pending_events.clear()

    def _emit(self, parsed: dict, line_bytes: bytes, host: dict, terminated: bool) -> None:
        self._line_no += 1
        self.counts[parsed["type"]] += 1
        pending_raw = bytes(self._pending_raw)
        self._pending_raw.clear()
        ev = {"host_time": host["host_time"], "host_unix_ms": host["host_unix_ms"],
              "host_mono_ms": host["host_mono_ms"], "session": self.session_no,
              "port": self.port, "line_no": self._line_no, "event": parsed["type"],
              "raw": parsed["raw"], "fields": parsed["fields"]}
        if not terminated:
            ev["partial_at_eof"] = True
        if parsed.get("malformed_tail"):
            ev["malformed_tail"] = True
        if parsed["type"] == "END":
            self.end_event = ev
        if self.accepted:
            if pending_raw:
                self._files["raw"].write(pending_raw)
            self._flush_chunks(self._pending_chunks)
            self._pending_chunks.clear()
            self._write_event(ev)
        else:
            self._pending_events.append(ev)

    def _write_event(self, ev: dict) -> None:
        self._files["events"].write(json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n")
        self._files["diag"].write("[%s] [session %d] %s\n" % (ev["host_time"], self.session_no, ev["raw"]))
        typ, f = ev["event"], ev["fields"]
        is_ready_log = typ == "LOG" and str(f.get("text", "")).startswith(("DIAG_READY", "DIAGNOSTICS_REPORT", "ACM_SERIAL_OPEN"))
        if typ in CSV_EVENTS or is_ready_log:
            row = {c: "" for c in CSV_COLUMNS}
            for c in ("host_time", "host_unix_ms", "host_mono_ms", "session", "port"):
                row[c] = ev[c]
            row["event_type"] = typ
            for k in CSV_COLUMNS:
                if k in f and not isinstance(f[k], list):
                    row[k] = f[k]
            row["raw"] = ev["raw"]
            self._writers["csv"].writerow([row[c] for c in CSV_COLUMNS])
            self._files["csv"].flush()

    def finalize(self, close_reason: str) -> dict | None:
        if not self.accepted:
            self.discard()
            return None
        # Retain an unterminated tail, if any, as an explicit partial event.
        if self._buf:
            line_bytes = bytes(self._buf)
            self._buf.clear()
            self._on_line(line_bytes, False)
        self._files["raw"].flush()
        for key in ("chunks", "events", "diag", "csv"):
            self._files[key].flush()
            self._files[key].close()
        self._files["raw"].close()
        ended_utc, ended_ms = utc_now(), unix_ms()
        files = {}
        for name in ("raw.bin", "raw_chunks.jsonl", "events.jsonl", "status.csv", "diagnostics.log"):
            p = self.tmp_dir / name
            files[name] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
        summary = {
            "schema": SESSION_SCHEMA, "session": self.session_no, "port": self.port,
            "baud": self.baud, "identity": self.hello_fields,
            "started_utc": self.started_utc, "ended_utc": ended_utc,
            "started_unix_ms": self.started_ms, "ended_unix_ms": ended_ms,
            "duration_s": round(ended_ms / 1000.0 - self.started_ms / 1000.0, 3),
            "close_reason": close_reason, "line_count": self._line_no,
            "event_counts": dict(sorted(self.counts.items())), "files": files,
            "end_frame": self.end_event,
        }
        (self.tmp_dir / "session_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(self.tmp_dir, self.final_dir)
        return summary

    def discard(self) -> None:
        for fh in self._files.values():
            try:
                fh.close()
            except Exception:
                pass
        self._files.clear()
        if self.tmp_dir.exists():
            shutil.rmtree(self.tmp_dir, ignore_errors=True)


class RunContext:
    def __init__(self, out_dir: Path, mode: str, args: argparse.Namespace):
        self.out_dir = out_dir
        self.mode = mode
        self.args = args
        self.out_dir.mkdir(parents=True, exist_ok=False)
        self.started_utc, self.started_ms = utc_now(), unix_ms()
        self.rejected: list[dict] = []
        self.sessions: list[dict] = []
        self.session_counter = 0
        self.log_fh = open(self.out_dir / "collector.log", "a", encoding="utf-8", newline="\n")

    def log(self, message: str, also_stdout: bool = True) -> None:
        line = "[%s] %s" % (utc_now(), message)
        self.log_fh.write(line + "\n")
        self.log_fh.flush()
        if also_stdout:
            print(line, flush=True)

    def new_session(self, port: str, baud: int) -> SessionWriter:
        self.session_counter += 1
        return SessionWriter(self.out_dir, self.session_counter, port, baud)

    def reject(self, writer: SessionWriter, reason: str, observed_type: str = "", raw_len: int = 0) -> None:
        rec = {"host_time": utc_now(), "host_unix_ms": unix_ms(), "port": writer.port,
               "session_attempt": writer.session_no, "reason": reason,
               "observed_type": observed_type, "rejected_bytes_not_saved": raw_len}
        writer.discard()
        self.rejected.append(rec)
        with open(self.out_dir / "rejected_ports.jsonl", "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        self.log("REJECTED port=%s reason=%s observed_type=%s (no payload retained)" %
                 (writer.port, reason, observed_type or "-"))

    def add_session(self, summary: dict) -> None:
        self.sessions.append(summary)
        self.log("SESSION_CLOSED session=%d port=%s reason=%s lines=%d events=%s" %
                 (summary["session"], summary["port"], summary["close_reason"],
                  summary["line_count"], json.dumps(summary["event_counts"], separators=(",", ":"))))

    def finish(self, exit_reason: str, exit_code: int) -> int:
        ended_utc, ended_ms = utc_now(), unix_ms()
        totals = collections.Counter()
        for s in self.sessions:
            totals.update(s["event_counts"])
        files = {}
        for p in sorted(self.out_dir.rglob("*")):
            if p.is_file() and p.name != "manifest.json":
                files[str(p.relative_to(self.out_dir)).replace("\\", "/")] = {
                    "bytes": p.stat().st_size, "sha256": sha256_file(p)}
        manifest = {
            "schema": MANIFEST_SCHEMA, "tool": TOOL, "version": VERSION, "mode": self.mode,
            "started_utc": self.started_utc, "ended_utc": ended_utc,
            "started_unix_ms": self.started_ms, "ended_unix_ms": ended_ms,
            "exit_reason": exit_reason, "exit_code": exit_code,
            "target_filter": {"vid": TARGET_VID, "pid": TARGET_PID,
                              "serial_prefix": TARGET_SERIAL_PREFIX, "transport": TARGET_TRANSPORT,
                              "proto": PROTO_VERSION},
            "sessions": self.sessions, "rejected_attempts": self.rejected,
            "totals": {"sessions": len(self.sessions), "events": dict(sorted(totals.items())),
                       "accepted_lines": sum(s["line_count"] for s in self.sessions)},
            "files": files,
            "note": "host timestamps are UTC from the Windows host clock; device uptime_ms is the gadget monotonic clock",
        }
        (self.out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self.log_fh.close()
        return exit_code


def parse_commands(text: str) -> list[str]:
    if not text or text.strip().lower() == "none":
        return []
    cmds = [c.strip().upper() for c in text.split(",") if c.strip()]
    bad = [c for c in cmds if c not in WHITELIST]
    if bad:
        raise ValueError("commands outside read-only whitelist %s: %s" % (",".join(WHITELIST), ",".join(bad)))
    return cmds


def collect_live(args: argparse.Namespace) -> int:
    if os.name != "nt":
        print("collect is Windows-only in this build; replay and self-test run everywhere", file=sys.stderr)
        return 2
    commands = parse_commands(args.commands)
    explicit = normalize_port(args.port) if args.port else None
    out = Path(args.out).resolve()
    ctx = RunContext(out, "collect-live", args)
    ctx.log("%s %s target VID=%s PID=%s serial_prefix=%s explicit_port=%s" %
            (TOOL, VERSION, TARGET_VID, TARGET_PID, TARGET_SERIAL_PREFIX, explicit or "auto-discovery"))
    run_deadline = time.monotonic() + args.duration if args.duration > 0 else None
    exit_reason, exit_code = "unknown", 1
    try:
        while True:
            if run_deadline is not None and time.monotonic() >= run_deadline:
                exit_reason, exit_code = "duration_reached", 0
                break
            if args.max_sessions and len(ctx.sessions) >= args.max_sessions:
                exit_reason, exit_code = "max_sessions_reached", 0
                break
            if explicit:
                candidates = [{"port": explicit, "name": "explicit --port", "pnp_device_id": "EXPLICIT_UNVERIFIED",
                               "target_match": True}]
            else:
                try:
                    candidates = discover_windows_ports()
                except Exception as exc:
                    ctx.log("DISCOVERY_ERROR %s" % exc)
                    candidates = []
                ctx.log("DISCOVERY candidates=%s" % ",".join(c["port"] for c in candidates) if candidates else "DISCOVERY candidates=none")
            has_prior_session = bool(ctx.sessions)
            if not candidates:
                if run_deadline is None and not has_prior_session:
                    ctx.log("NO_DEVICE no COM port with begonia diagnostic VID/PID 18d1:d6d6; plug the target in or pass --duration/--port")
                    exit_reason, exit_code = "no_target_port", 2
                    break
                # Wait for late enumeration or re-enumeration after a disconnect.
                if has_prior_session:
                    if not args.reconnect:
                        exit_reason, exit_code = "disconnected_reconnect_disabled", 0
                        break
                    if not hasattr(ctx, "_reconnect_deadline"):
                        ctx._reconnect_deadline = time.monotonic() + args.reconnect_window
                    if time.monotonic() >= ctx._reconnect_deadline:
                        exit_reason, exit_code = "reconnect_window_expired", 0
                        break
                if run_deadline is not None:
                    time.sleep(min(args.reconnect_delay, max(0.0, run_deadline - time.monotonic())))
                else:
                    time.sleep(args.reconnect_delay)
                continue
            got_session = False
            for cand in candidates:
                if run_deadline is not None and time.monotonic() >= run_deadline:
                    break
                port = cand["port"]
                try:
                    ser = Win32Serial(port, args.baud)
                except SerialAccessError as exc:
                    ctx.log("OPEN_FAILED %s" % exc)
                    continue
                writer = ctx.new_session(port, args.baud)
                ctx.log("PORT_OPEN port=%s baud=%d pnp=%s awaiting HELLO identity" % (port, args.baud, cand.get("pnp_device_id")))
                opened = time.monotonic()
                session_reason = "unknown"
                commands_sent = False
                identity_rejected = False
                try:
                    while True:
                        now = time.monotonic()
                        if run_deadline is not None and now >= run_deadline:
                            session_reason = "duration_reached"
                            break
                        if not writer.accepted:
                            if now - opened > args.handshake_timeout:
                                ctx.reject(writer, "handshake_timeout", "", len(writer._pending_raw) + len(writer._buf))
                                identity_rejected = True
                                break
                        data = ser.read(4096)
                        if data:
                            writer.feed(data)
                            if writer.accepted and not commands_sent:
                                for cmd in commands:
                                    ser.write((cmd + "\n").encode("ascii"))
                                    writer.record_tx(cmd)
                                commands_sent = True
                                if hasattr(ctx, "_reconnect_deadline"):
                                    delattr(ctx, "_reconnect_deadline")
                                ctx.log("HANDSHAKE_OK port=%s serial=%s version=%s commands=%s" %
                                        (port, writer.hello_fields.get("serial"), writer.hello_fields.get("version"), ",".join(commands) or "none"))
                            if args.max_events and sum(writer.counts.values()) >= args.max_events:
                                session_reason = "max_events_reached"
                                break
                            if args.heartbeats and writer.counts["HEARTBEAT"] >= args.heartbeats:
                                session_reason = "heartbeat_target_reached"
                                break
                            if writer.end_event is not None:
                                session_reason = "device_END_frame"
                                break
                        elif not writer.accepted and time.monotonic() - opened > args.handshake_timeout:
                            ctx.reject(writer, "handshake_timeout", "", len(writer._pending_raw) + len(writer._buf))
                            identity_rejected = True
                            break
                except IdentityError as exc:
                    ctx.reject(writer, exc.reason, exc.observed_type, exc.raw_len)
                    identity_rejected = True
                except SerialAccessError as exc:
                    session_reason = "serial_error_disconnected" if exc.disconnected else "serial_error"
                    ctx.log("SERIAL_ERROR port=%s %s" % (port, exc))
                    if not writer.accepted:
                        ctx.reject(writer, session_reason, "", len(writer._pending_raw))
                except KeyboardInterrupt:
                    session_reason = "operator_interrupt"
                    if writer.accepted:
                        summary = writer.finalize(session_reason)
                        if summary:
                            ctx.add_session(summary)
                    else:
                        writer.discard()
                    ser.close()
                    raise
                finally:
                    ser.close()
                if identity_rejected:
                    continue
                if writer.accepted:
                    summary = writer.finalize(session_reason)
                    if summary:
                        ctx.add_session(summary)
                        got_session = True
                    end_reason = (summary.get("end_frame") or {}).get("fields", {}).get("reason", "")
                    action = (summary.get("end_frame") or {}).get("fields", {}).get("action", "")
                    ctx.log("SESSION_END_FRAME reason=%s action=%s" % (end_reason or "-", action or "-"))
                if session_reason in ("duration_reached", "max_events_reached", "heartbeat_target_reached", "operator_interrupt"):
                    exit_reason, exit_code = session_reason, 0
                    break
                if session_reason == "device_END_frame":
                    if args.stop_on_end:
                        exit_reason, exit_code = "device_END_frame", 0
                        break
                    if not args.reconnect:
                        exit_reason, exit_code = "disconnected_reconnect_disabled", 0
                        break
                    ctx.log("END_RECEIVED continue_after_end=1; waiting for next diagnostic session")
                    break
                if not args.reconnect:
                    exit_reason, exit_code = "disconnected_reconnect_disabled", 0
                    break
                ctx.log("DISCONNECTED port=%s; reconnect loop enabled (delay=%.2fs window=%.1fs)" %
                        (port, args.reconnect_delay, args.reconnect_window))
                break
            if exit_reason != "unknown":
                break
            if got_session:
                if args.max_sessions and len(ctx.sessions) >= args.max_sessions:
                    exit_reason, exit_code = "max_sessions_reached", 0
                    break
                # A new session was accepted and then disconnected; loop to discover it again.
                if args.reconnect:
                    if not hasattr(ctx, "_reconnect_deadline"):
                        ctx._reconnect_deadline = time.monotonic() + args.reconnect_window
                else:
                    exit_reason, exit_code = "disconnected_reconnect_disabled", 0
                    break
                continue
            # Candidate(s) existed but none produced a verified session this pass.
            # After a previously accepted session, keep rediscovering for a bounded window.
            if ctx.sessions and args.reconnect:
                if not hasattr(ctx, "_reconnect_deadline"):
                    ctx._reconnect_deadline = time.monotonic() + args.reconnect_window
                if time.monotonic() >= ctx._reconnect_deadline:
                    exit_reason, exit_code = "reconnect_window_expired", 0
                    break
                time.sleep(min(args.reconnect_delay, max(0.0, ctx._reconnect_deadline - time.monotonic())))
                continue
            if run_deadline is None:
                exit_reason, exit_code = "no_verified_target", 2
                break
            deadline_wait = run_deadline - time.monotonic()
            if deadline_wait <= 0:
                continue
            time.sleep(min(args.reconnect_delay, deadline_wait))
    except KeyboardInterrupt:
        exit_reason, exit_code = "operator_interrupt", 0
    ctx.log("COLLECTOR_EXIT reason=%s code=%d" % (exit_reason, exit_code))
    return ctx.finish(exit_reason, exit_code)


def replay(args: argparse.Namespace) -> tuple[int, Path]:
    out = Path(args.out).resolve()
    ctx = RunContext(out, "replay", args)
    ctx.log("%s %s replay inputs=%d; identity gate active exactly as in live mode" % (TOOL, VERSION, len(args.input)))
    for path_str in args.input:
        path = Path(path_str)
        if not path.is_file():
            ctx.log("REPLAY_MISSING %s" % path)
            return ctx.finish("replay_input_missing", 2), out
        data = path.read_bytes()
        writer = ctx.new_session("REPLAY", args.baud)
        try:
            step = max(1, args.chunk_size)
            for i in range(0, len(data), step):
                writer.feed(data[i:i + step])
            if not writer.accepted:
                ctx.reject(writer, "handshake_timeout", "", len(data))
                continue
            summary = writer.finalize("replay_eof")
            if summary:
                ctx.add_session(summary)
        except IdentityError as exc:
            ctx.reject(writer, exc.reason, exc.observed_type, exc.raw_len)
    ctx.log("REPLAY_DONE accepted=%d rejected=%d" % (len(ctx.sessions), len(ctx.rejected)))
    return ctx.finish("replay_complete", 0), out


def list_ports(args: argparse.Namespace) -> int:
    if os.name != "nt":
        print("live port listing is Windows-only")
        return 2
    rows = discover_windows_ports(include_all=args.all)
    if args.json:
        print(json.dumps(rows, indent=2))
    elif not rows:
        print("No matching serial ports." + ("" if args.all else " (try --all to list every COM port)"))
    else:
        for r in rows:
            print("%-7s target=%-5s pnp=%s name=%s" % (r["port"], str(r["target_match"]), r["pnp_device_id"], r["name"]))
    return 0


SELFTEST_FIXTURE = b"""BEGONIA-DIAG HELLO proto=2 version=p3d6-usbdiag-2.0 serial=BEGONIA-P3D6-0001 vid=0x18d1 pid=0xd6d6 transport=cdc-acm readonly=1 reason=acm_open session=1 log_seq=355 log_oldest=100 log_dropped=99 log_ring_max=256
LOG seq=355 uptime_ms=1027 ring=0 text=ACM_SERIAL_OPEN path=/dev/ttyGS0 fd=6 session=1 proto=2
LOG seq=100 uptime_ms=25 ring=1 text=SIM_RING_FILL index=46
LOG seq=354 uptime_ms=27 ring=1 text=DIAG_READY proto=2 version=p3d6-usbdiag-2.0 readonly=1 boot_stage=configured host_timeout_s=0 heartbeat_ms=1000
LOG_REPLAY_DONE reason=acm_open count=256 dropped=99
STATUS proto=2 seq=1 reason=acm_open uptime_ms=1030 system_uptime_s=123 boot_stage=configured kernel=5.15.216-begonia-sim udc_count=1 udc=musb-hdrc udc_state=configured speed=high-speed usb=configured ufs=unavailable ufs_driver=none watchdog=unavailable wdt_identity=none wdt_timeout=? wdt_timeleft=? wdt_keepalive=unknown wdt_rev=unknown wdt_diag=absent drm=absent drm_driver=none drm_connectors=0/0 ttygs=ttyGS0 acm=open acm_sessions=1 host_seen=0 host_idle_ms=n/a host_cmds=0 bad_cmds=0 errors=0 warnings=1 log_seq=355 log_dropped=99 log_ring_count=256
HEARTBEAT proto=2 seq=1 uptime_ms=1282 boot_stage=configured usb=configured udc_state=configured ufs=unavailable watchdog=unavailable drm=absent log_seq=356 log_dropped=100 host_seen=0 errors=0 warnings=1
KLOG uptime_ms=1290 reason=periodic text=mtk_wdt 10007000.watchdog: BEGONIA-WDT-DIAG: ping at 1280 ms
REPORT_BEGIN proto=2 reason=periodic bytes=1024 inline=0
REPORT_RAW ===== BEGONIA P3-D.6.2 USB DIAGNOSTIC REPORT =====
REPORT_RAW [HOST] reason=periodic host_time=2026-12-19T00:00:00Z
REPORT_END proto=2 reason=periodic bytes=1024 lines=2 inline=1
PONG uptime_ms=1400 host_cmds=3
END proto=2 reason=timeout action=poweroff uptime_ms=180000 boot_stage=configured errors=0 warnings=1 log_seq=500 log_dropped=0
"""
SELFTEST_FOREIGN = b"HELLO proto=2 version=other vid=0x2717 pid=0x9039 serial=3FYBB24914202624 transport=adb readonly=0\nSTATUS proto=2 seq=1 uptime_ms=1 kernel=should-not-be-retained\n"


def self_test() -> int:
    failures: list[str] = []
    checks = [0]
    def check(cond: bool, message: str) -> None:
        checks[0] += 1
        if not cond:
            failures.append(message)
            print("FAIL " + message)
        else:
            print("PASS " + message)
    with tempfile.TemporaryDirectory(prefix="usbdiag-collector-selftest-") as td:
        td_path = Path(td)
        good = td_path / "good.txt"
        foreign = td_path / "foreign_adb_3FYBB24914202624.txt"
        foreign_hello = td_path / "foreign_same_hello.txt"
        malformed = td_path / "malformed.txt"
        good.write_bytes(SELFTEST_FIXTURE)
        foreign.write_bytes(SELFTEST_FOREIGN)
        foreign_hello.write_bytes(SELFTEST_FIXTURE.replace(b"vid=0x18d1 pid=0xd6d6", b"vid=0x18d1 pid=0x9999"))
        malformed.write_bytes(SELFTEST_FIXTURE + b"not a protocol line\nLOG seq=999 uptime_ms=1 ring=0 text=tail without newline")
        out = td_path / "out"
        ns = argparse.Namespace(input=[str(good), str(foreign), str(foreign_hello), str(malformed)], out=str(out),
                                baud=115200, chunk_size=7)
        rc, out = replay(ns)
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        check(rc == 0 and manifest["exit_reason"] == "replay_complete", "replay completes with manifest")
        check(len(manifest["sessions"]) == 2, "two valid HELLO sessions accepted across reconnect")
        check(len(manifest["rejected_attempts"]) == 2, "foreign first frame and wrong PID HELLO both rejected")
        reasons = sorted(r["reason"] for r in manifest["rejected_attempts"])
        check(reasons == ["hello_pid_mismatch", "hello_vid_mismatch"], "rejection reasons exact: %s" % reasons)
        check(not any("should-not-be-retained" in p.read_text(encoding="utf-8", errors="ignore")
                      for p in out.rglob("*") if p.is_file()), "foreign-device payload absent from every output")
        # First replay session is session 001; foreign attempt 002 rejected; wrong PID 003 rejected; malformed is 004.
        s1 = out / "session_001"
        s4 = out / "session_004"
        check(s1.is_dir() and s4.is_dir() and not list(out.glob("*.partial")), "accepted session dirs finalized; no partial debris")
        check((s1 / "raw.bin").read_bytes() == SELFTEST_FIXTURE, "raw transport bytes are byte-identical to input (HELLO included)")
        events = [json.loads(l) for l in (s1 / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        types = [e["event"] for e in events]
        check(types == ["HELLO", "LOG", "LOG", "LOG", "LOG_REPLAY_DONE", "STATUS", "HEARTBEAT", "KLOG", "REPORT_BEGIN", "REPORT_RAW", "REPORT_RAW", "REPORT_END", "PONG", "END"], "event type sequence parsed: %s" % ",".join(types))
        status = next(e for e in events if e["event"] == "STATUS")
        check(status["fields"]["kernel"] == "5.15.216-begonia-sim" and status["fields"]["udc"] == "musb-hdrc" and status["fields"]["usb"] == "configured", "STATUS key=value fields intact")
        log = next(e for e in events if e["event"] == "LOG")
        check(log["fields"]["text"] == "ACM_SERIAL_OPEN path=/dev/ttyGS0 fd=6 session=1 proto=2", "free-form LOG text tail retained verbatim")
        klog = next(e for e in events if e["event"] == "KLOG")
        check(klog["fields"]["text"].startswith("mtk_wdt ") and "BEGONIA-WDT-DIAG: ping" in klog["fields"]["text"], "KLOG text containing spaces/colon retained")
        raw_report = [e for e in events if e["event"] == "REPORT_RAW"]
        check(len(raw_report) == 2 and raw_report[1]["fields"]["text"] == "[HOST] reason=periodic host_time=2026-12-19T00:00:00Z", "REPORT_RAW k=v-like content not misparsed")
        check(all(re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$", e["host_time"]) for e in events), "every event has real UTC host timestamp")
        check(all(isinstance(e["host_unix_ms"], int) and e["host_unix_ms"] > 1700000000000 for e in events), "every event has Unix millisecond host timestamp")
        csv_rows = list(csv.DictReader((s1 / "status.csv").open(encoding="utf-8", newline="")))
        csv_types = [r["event_type"] for r in csv_rows]
        check(csv_types.count("STATUS") == 1 and csv_types.count("HEARTBEAT") == 1 and csv_types.count("HELLO") == 1 and csv_types.count("END") == 1, "CSV carries HELLO/STATUS/HEARTBEAT/END rows")
        check(next(r for r in csv_rows if r["event_type"] == "STATUS")["kernel"] == "5.15.216-begonia-sim", "CSV STATUS columns populated")
        check("BEGONIA-DIAG HELLO" in (s1 / "diagnostics.log").read_text(encoding="utf-8"), "human text log includes raw protocol line")
        chunks = [json.loads(l) for l in (s1 / "raw_chunks.jsonl").read_text(encoding="utf-8").splitlines()]
        rebuilt = b"".join(base64.b64decode(c["b64"]) for c in chunks if c["direction"] == "rx")
        check(rebuilt == SELFTEST_FIXTURE and len(chunks) > 10, "chunked raw evidence base64 round-trip exact")
        summary = json.loads((s1 / "session_summary.json").read_text(encoding="utf-8"))
        check(summary["files"]["raw.bin"]["sha256"] == hashlib.sha256(SELFTEST_FIXTURE).hexdigest(), "session summary sha256 matches raw transport")
        mfiles = manifest["files"]
        check(mfiles["session_001/raw.bin"]["sha256"] == hashlib.sha256(SELFTEST_FIXTURE).hexdigest(), "manifest sha256 matches raw transport")
        check(all(sha256_file(out / rel) == meta["sha256"] for rel, meta in mfiles.items() if rel != "collector.log"), "manifest file hashes recompute for all captured evidence")
        s4_events = [json.loads(l) for l in (s4 / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        check(s4_events[-2]["event"] == "UNPARSED" and s4_events[-1]["event"] == "LOG" and s4_events[-1].get("partial_at_eof") is True, "malformed line and unterminated tail handled without data loss")
        check(parse_commands("STATUS,HELLO,REPORT") == ["STATUS", "HELLO", "REPORT"], "read-only command whitelist accepts STATUS/HELLO/REPORT")
        try:
            parse_commands("STATUS,rm -rf /")
            check(False, "non-whitelisted command must be rejected")
        except ValueError:
            check(True, "non-whitelisted command rejected before touching any port")
    print("SELFTEST_%s passed=%d failed=%d" % ("OK" if not failures else "FAILED", checks[0] - len(failures), len(failures)))
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version="%s %s" % (TOOL, VERSION))
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="collect from the real Windows COM port with auto-discovery/reconnect")
    c.add_argument("--out", required=True, help="new output directory for raw evidence and parsed views")
    c.add_argument("--port", help="explicit COM port (still gated by strict BEGONIA-DIAG HELLO identity)")
    c.add_argument("--baud", type=int, default=115200, help="CDC ACM line rate requested from Windows (default 115200)")
    c.add_argument("--commands", default=DEFAULT_COMMANDS, help="comma-separated read-only whitelist commands after HELLO, or none (default %s)" % DEFAULT_COMMANDS)
    c.add_argument("--duration", type=float, default=0.0, help="overall seconds to collect; 0 = until END/stop condition")
    c.add_argument("--reconnect", dest="reconnect", action="store_true", default=True, help="rediscover target by VID/PID after an unexpected disconnect (default)")
    c.add_argument("--no-reconnect", dest="reconnect", action="store_false")
    c.add_argument("--reconnect-delay", type=float, default=1.0)
    c.add_argument("--reconnect-window", type=float, default=30.0, help="max seconds without a verified session before giving up after a disconnect")
    c.add_argument("--handshake-timeout", type=float, default=4.0)
    c.add_argument("--max-sessions", type=int, default=0)
    c.add_argument("--max-events", type=int, default=0)
    c.add_argument("--heartbeats", type=int, default=0, help="stop after N HEARTBEAT frames in one session")
    c.add_argument("--stop-on-end", dest="stop_on_end", action="store_true", default=True, help="finish cleanly when the gadget sends its END frame (default)")
    c.add_argument("--continue-after-end", dest="stop_on_end", action="store_false")
    r = sub.add_parser("replay", help="run the same parser/identity/evidence pipeline on transcript files")
    r.add_argument("--input", action="append", required=True, help="raw transcript file; repeat to simulate reconnect sessions")
    r.add_argument("--out", required=True)
    r.add_argument("--baud", type=int, default=115200)
    r.add_argument("--chunk-size", type=int, default=37, help="deliberately split reads into small chunks to exercise line buffering")
    l = sub.add_parser("list", help="list Windows COM ports mapped to the begonia diagnostic VID/PID")
    l.add_argument("--all", action="store_true", help="show every COM PnP port, marking target matches")
    l.add_argument("--json", action="store_true")
    sub.add_parser("self-test", help="hermetic replay/parser/evidence self-test (no hardware required)")
    return ap


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.cmd == "collect":
            return collect_live(args)
        if args.cmd == "replay":
            rc, _ = replay(args)
            return rc
        if args.cmd == "list":
            return list_ports(args)
        if args.cmd == "self-test":
            return self_test()
    except ValueError as exc:
        print("collector: %s" % exc, file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
