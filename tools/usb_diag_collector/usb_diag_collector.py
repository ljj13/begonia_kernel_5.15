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
import copy
import csv
import ctypes
import datetime as dt
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zlib

from p329_detail import (
    LEGACY_DIAG_TYPES,
    DETAIL_COMMANDS as P329_DETAIL_COMMANDS,
    DETAIL_SCHEMA as P329_DETAIL_SCHEMA,
    LATEST_TELEMETRY_SCHEMA as P329_LATEST_TELEMETRY_SCHEMA,
    DetailTracker as P329DetailTracker,
    empty_telemetry as p329_empty_telemetry,
    make_latest_telemetry as p329_make_latest_telemetry,
)
from p330_periodic import (
    DEFAULT_DETAIL_PERIODS, DEFAULT_STALE_AFTER_PERIODS, DETAIL_PERIOD_OPTIONS,
    PeriodicDetailScheduler, make_periodic_config,
)
from p331_boundary import SCHEMA as P331_BOUNDARY_SCHEMA, classify_unterminated_b3_tail

TOOL = "begonia-usbdiag-collector"
VERSION = "1.6.0"
FRESH_FRAME_LIMIT_S = 15.0
COMMANDS_SCHEMA = "begonia-usbdiag-commands/1"
LIVE_STATUS_SCHEMA = "begonia-usbdiag-live-status/1"
COLLECTOR_CAPABILITIES = ("command_queue", "command_presets", "staged_commands",
                          "disconnect_classification", "active_duration", "live_status",
                          "detail_protocol", "detail_reassembly", "detail_telemetry",
                          "latest_telemetry", "simulated_marking",
                          "periodic_detail_samples", "bounded_detail_backpressure",
                          "detail_freshness", "terminal_boundary_accounting")
MANIFEST_SCHEMA = "begonia-usbdiag-collector-manifest/1"
SESSION_SCHEMA = "begonia-usbdiag-collector-session/1"
USB_EVENTS_SCHEMA = "begonia-usbdiag-usb-events/1"
PNP_SNAPSHOT_SCHEMA = "begonia-usbdiag-pnp-snapshot/1"
USB_EVENT_SUMMARY_SCHEMA = "begonia-usbdiag-usb-event-summary/1"
TARGET_VID = "0x18d1"
TARGET_PID = "0xd6d6"
COMPOSITE_PID = "0xd6d8"
TARGET_SERIAL_PREFIX = "BEGONIA-P3D6-"
TARGET_TRANSPORT = "cdc-acm"
PROTO_VERSION = "2"
SUPPORTED_PROTO_VERSIONS = ("2", "3")
# Keep the existing exclusion without publishing a hardware identifier.
_EXCLUDED_DIGEST = "670b06c1f84f2f8ef869e15529f34bb53b6e3969874f811303c32a2e8e69fa00"


def _excluded_usb_id(text: str) -> bool:
    if "EXAMPLE-USB-0001" in text:
        return True
    return any(hashlib.sha256(m[1].encode()).hexdigest() == _EXCLUDED_DIGEST
               for m in re.finditer(r"(?=([A-Z0-9]{16}))", text))


DEFAULT_USB_POLL_INTERVAL = 1.0
MAX_USB_EVENT_RECORDS = 10000
MAX_PNP_SNAPSHOT_RECORDS = 600
WHITELIST = ("PING", "STATUS", "HELLO", "VERSION", "LOGS", "REPORT", "HELP",
             "SCREEN", "UPTIME", "HEARTBEAT", "KERNEL_LOG", "BOOT_STAGE",
             "WATCHDOG", "REGULATOR", "BATTERY", "THERMAL", "UFS", "USB",
             "RTC", "TOUCH", "DRIVER_STATUS", "REBOOT_REASON", "ERROR",
             "SUMMARY",
             # P3-C.29 additive read-only detail commands (init-transport handoff)
             "WDT_DETAIL", "REGULATOR_DETAIL", "BATTERY_DETAIL", "MT6360",
             "VBIF", "TOUCH_DETAIL", "ANDROID_OBS")
LEGACY_DEFAULT_COMMANDS = "STATUS,REPORT"
V3_DEFAULT_COMMANDS = ("VERSION,UPTIME,HEARTBEAT,BOOT_STAGE,USB,UFS,"
                       "WATCHDOG,BATTERY,REGULATOR,THERMAL,RTC,TOUCH,"
                       "DRIVER_STATUS,REBOOT_REASON,ERROR,SUMMARY")
DEFAULT_COMMANDS = "auto"
# Collector 1.3.0 staged diagnostic presets.  Each name is one stage; the
# default flow appends the groups in order inside the SAME accepted session.
COMMAND_PRESETS = collections.OrderedDict([
    ("minimal", ["VERSION", "UPTIME", "HEARTBEAT", "BOOT_STAGE"]),
    ("system", ["USB", "UFS", "WATCHDOG", "RTC", "REGULATOR"]),
    ("power", ["BATTERY", "THERMAL"]),
    ("touch", ["TOUCH", "DRIVER_STATUS"]),
    ("extras", ["REBOOT_REASON", "ERROR", "SUMMARY"]),
    # P3-C.29: additive stage, only in the default full/staged/all flow.  The
    # five older presets above keep their exact legacy command lists.
    ("detail", ["WDT_DETAIL", "REGULATOR_DETAIL", "BATTERY_DETAIL", "MT6360",
                "VBIF", "TOUCH_DETAIL", "ANDROID_OBS"]),
])
STAGED_PRESET_ORDER = ("minimal", "system", "power", "touch", "extras", "detail")
DEFAULT_PRESET = "full"
DEFAULT_COMMAND_TIMEOUT = 3.0
# P3-C.29 follow-up: a detail export can be up to 256 KiB of raw kernel text
# carried in thousands of characters over a slow USB/qemu PTY.  The short
# 3 s legacy timeout is appropriate for one-line status replies only.  Detail
# commands therefore get their own (larger) first-response window, extended
# by validated stream progress up to DETAIL_COMMAND_HARD_TIMEOUT.
DEFAULT_DETAIL_COMMAND_TIMEOUT = 60.0
DETAIL_COMMAND_HARD_TIMEOUT = 900.0
# Progress-extended deadlines use the detail timeout as an idle window; the
# hard cap is an absolute bound from the original send time.
DEFAULT_STAGE_INTERVAL = 0.0
# Device->host frame types that answer each diagnostic command.  Protocol v3
# frames carry no request id, so a response is matched by type to the single
# in-flight command.  Everything else (unsolicited HEARTBEAT/LOG/HELLO/PONG
# or a late frame after a timeout) is never counted as a command response.
COMMAND_RESPONSES = {
    "VERSION": ("VERSION",),
    "UPTIME": ("UPTIME",),
    "HEARTBEAT": ("HEARTBEAT",),
    "BOOT_STAGE": ("BOOT_STAGE",),
    "USB": ("USB",),
    "UFS": ("UFS",),
    "WATCHDOG": ("WATCHDOG",),
    "RTC": ("RTC",),
    "REGULATOR": ("REGULATOR",),
    "BATTERY": ("BATTERY",),
    "THERMAL": ("THERMAL",),
    "TOUCH": ("TOUCH",),
    "DRIVER_STATUS": ("DRIVER_STATUS",),
    "REBOOT_REASON": ("REBOOT_REASON",),
    "ERROR": ("ERROR",),
    "SUMMARY": ("SUMMARY", "REPORT_BEGIN", "REPORT_END"),
    "STATUS": ("STATUS",),
    "REPORT": ("REPORT_BEGIN", "REPORT_END", "REPORT_RAW"),
    "SCREEN": ("SCREEN",),
    "LOGS": ("LOG", "LOG_REPLAY_DONE", "KLOG", "KLOG_END"),
    "KERNEL_LOG": ("KLOG", "KLOG_BEGIN", "KLOG_END"),
    "HELP": ("HELP",),
    "HELLO": ("HELLO",),
    "PING": ("PONG",),
    # New detail exports resolve the in-flight command only on their END
    # frame (META/CHUNK/DECODED precede it); an old init's
    # ERR code=UNSUPPORTED_COMMAND is handled separately as "unsupported".
    "WDT_DETAIL": ("WDT_DETAIL_END",),
    "REGULATOR_DETAIL": ("REGULATOR_DETAIL_END",),
    "BATTERY_DETAIL": ("BATTERY_DETAIL_END",),
    "MT6360": ("MT6360_END",),
    "VBIF": ("VBIF_END",),
    "TOUCH_DETAIL": ("TOUCH_DETAIL_END",),
    "ANDROID_OBS": ("ANDROID_OBS_END",),
}
BOOT_TOKEN_FIELDS = ("boot_id", "boot_count", "boot_counter", "boot_seq",
                     "reset_reason", "boot_reason", "boot_mode", "reboot_reason")
TERMINAL_COMMAND_RESULTS = ("response", "timeout", "write_failed",
                            "cancelled_disconnect", "cancelled_host_stopped",
                            "cancelled_session_end", "no_response_before_close",
                            "unsupported")
UNSUPPORTED_ERR_CODES = ("UNSUPPORTED_COMMAND", "UNSUPPORTED", "UNKNOWN_COMMAND",
                         "NOT_SUPPORTED", "UNKNOWN_CMD")
# Protocol v2 device->host frames that may already be in flight when the host
# reopens the CDC ACM port after Windows usbser probed it. They are kept in
# memory only until a valid HELLO proves the peer identity.
PREAMBLE_FRAME_TYPES = frozenset(("STATUS", "HEARTBEAT", "LOG", "KLOG",
                                   "REPORT_BEGIN", "REPORT_RAW", "REPORT_END",
                                   "END", "PONG", "VERSION", "HELP", "ERR"))
MAX_PREAMBLE_FRAMES = 4096
MAX_PREAMBLE_BYTES = 4 * 1024 * 1024
HELLO_CHALLENGE = b"HELLO\n"
DEFAULT_HELLO_RETRIES = 3
DEFAULT_HELLO_RETRY_INTERVAL = 1.0
DEFAULT_PING_INTERVAL = 20.0
DEFAULT_PONG_TIMEOUT = 5.0
PING_COMMAND = b"PING\n"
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


def host_timestamp_fields() -> dict:
    """One host clock sample in ISO local/UTC forms and Unix epoch units."""
    ms = unix_ms()
    utc = dt.datetime.now(dt.timezone.utc)
    local = utc.astimezone()
    utc_text = utc.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {"timestamp_local": local.isoformat(timespec="milliseconds"),
            "timestamp_utc": utc_text, "host_time": utc_text,
            "epoch_ms": ms, "epoch_s": round(ms / 1000.0, 3),
            "host_unix_ms": ms}


ERROR_CODE_INFO = {
    1: ("CM_PROB_NOT_CONFIGURED", "device is not configured"),
    10: ("CM_PROB_FAILED_START", "device cannot start"),
    18: ("CM_PROB_REINSTALL", "drivers must be reinstalled"),
    22: ("CM_PROB_DISABLED", "device is disabled"),
    24: ("CM_PROB_DEVICE_NOT_THERE", "device is not present"),
    28: ("CM_PROB_FAILED_INSTALL", "drivers are not installed"),
    31: ("CM_PROB_FAILED_ADD", "device cannot be installed"),
    37: ("CM_PROB_FAILED_DRIVER_ENTRY", "driver entry failed"),
    39: ("CM_PROB_DRIVER_FAILED_LOAD", "driver failed to load"),
    43: ("CM_PROB_FAILED_POST_START", "Windows stopped the device after it reported a problem"),
    45: ("CM_PROB_PHANTOM", "device is not connected (phantom entry)"),
    52: ("CM_PROB_UNSIGNED_DRIVER", "driver signature could not be verified"),
}


def publish_session(source: Path, target: Path, files: dict) -> None:
    """Publish closed session files. Never remove a locked evidence directory."""
    if os.path.lexists(target):
        raise FileExistsError(target)
    for delay in (0, .05, .15, .4, .8):
        if delay:
            time.sleep(delay)
        try:
            os.rename(source, target)
            return
        except PermissionError as exc:
            if getattr(exc, 'winerror', None) not in (5, 32, 33):
                raise
    # A Windows reader may hold a child without FILE_SHARE_DELETE. Copy to
    # an unadvertised sibling and verify bytes before the atomic rename.
    summary = source / 'session_summary.json'
    manifest = dict(files)
    manifest[summary.name] = {'bytes': summary.stat().st_size, 'sha256': sha256_file(summary)}
    if {p.name for p in source.iterdir()} != set(manifest):
        raise ValueError('session inventory differs from manifest')
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='.publish-') as temp:
        stage = Path(temp) / 'closed'
        stage.mkdir()
        for name, spec in manifest.items():
            src, dst = source / name, stage / name
            if src.is_symlink() or not src.is_file():
                raise ValueError('unexpected session entry')
            shutil.copyfile(src, dst)
            if dst.stat().st_size != spec['bytes'] or sha256_file(dst) != spec['sha256']:
                raise ValueError('session copy verification failed: ' + name)
        if os.path.lexists(target):
            raise FileExistsError(target)
        os.rename(stage, target)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _parse_b3_frame(raw: str) -> dict:
    """Parse BEGONIA-DIAG/3 framed line: B3|3|<session>|<seq>|<ms>|<type>|<len>|<crc32>|<b64>."""
    parts = raw.strip("\r\n").split("|", 8)
    if len(parts) != 9 or parts[0] != "B3":
        return {"type": "BAD_FRAME", "raw": raw, "fields": {"error": "b3_structure"},
                "v3": {"crc_ok": False, "error": "b3_structure"}, "v3_error": "b3_structure"}
    _, proto, s_id, seq, ts, typ, plen, crc, b64 = parts
    v3 = {"proto": proto, "session_id": s_id, "seq": seq, "timestamp_ms": ts,
          "type": typ, "payload_len": plen, "crc32": crc.lower(),
          "crc_ok": False, "error": None}
    if proto != "3":
        v3["error"] = "b3_proto_not_3"
    payload = None
    try:
        payload = base64.b64decode(b64.encode("ascii"), validate=True)
    except Exception:
        v3["error"] = v3["error"] or "b3_base64_invalid"
    if payload is not None:
        if str(len(payload)) != plen:
            v3["error"] = v3["error"] or "b3_length_mismatch"
        got = "%08x" % (zlib.crc32(payload) & 0xffffffff)
        if got != crc.lower():
            v3["error"] = v3["error"] or "b3_crc_mismatch"
        elif v3["error"] is None:
            v3["crc_ok"] = True
    if not typ:
        v3["error"] = v3["error"] or "b3_type_missing"
    if v3["error"]:
        return {"type": "BAD_FRAME", "raw": raw,
                "fields": {"error": v3["error"], "frame_type": typ},
                "v3": v3, "v3_error": v3["error"]}
    try:
        inner_text = payload.decode("utf-8")
    except UnicodeDecodeError:
        v3["error"] = "b3_payload_not_utf8"
        return {"type": "BAD_FRAME", "raw": raw,
                "fields": {"error": v3["error"], "frame_type": typ},
                "v3": v3, "v3_error": v3["error"]}
    inner = parse_protocol_line(inner_text)
    if inner.get("type") != typ:
        v3["error"] = "b3_type_mismatch"
        return {"type": "BAD_FRAME", "raw": raw,
                "fields": {"error": v3["error"], "frame_type": typ},
                "v3": v3, "v3_error": v3["error"]}
    out = dict(inner)
    out["raw"] = raw
    out["v3"] = v3
    out["protocol"] = 3
    return out


def parse_protocol_line(text: str) -> dict:
    """Parse one newline-free protocol line without losing the raw spelling."""
    raw = text
    s = text.strip("\r\n")
    if s.startswith("B3|"):
        return _parse_b3_frame(raw)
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
    v3 = parsed.get("v3")
    if TARGET_PID == COMPOSITE_PID:
        if v3 is None:
            return False, "composite_requires_v3"
        if f.get("serial") != "BEGONIA-P3D6-0001":
            return False, "composite_serial_mismatch"
    if v3 is not None:
        if not v3.get("crc_ok") or v3.get("error"):
            return False, "hello_v3_invalid:" + str(v3.get("error"))
        if f.get("proto") != "3" or v3.get("proto") != "3":
            return False, "hello_proto_not_v3"
        if v3.get("type") != "HELLO":
            return False, "hello_v3_type_mismatch"
    else:
        if f.get("proto") != PROTO_VERSION:
            return False, "hello_proto_not_v2"
    checks = [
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


def classify_rx_error(line: bytes, parsed: dict, session_id, identity: dict) -> dict:
    """Annotate a rejected physical line. Never feed a suffix back as a frame."""
    reason = parsed.get('v3_error') or parsed.get('error') or 'unknown'
    result = {'reason': reason, 'line_bytes': len(line), 'classification': reason}
    start = line.rfind(b'B3|', 1)
    if start < 0:
        return result
    result.update(classification='embedded_b3', suffix_offset=start)
    if not line.endswith(b'\n') or not session_id:
        result['suffix_status'] = 'not_eligible'
        return result
    suffix = line[start:-1].removesuffix(b'\r')
    if not suffix.isascii():
        result['suffix_status'] = 'non_ascii'
        return result
    candidate = _parse_b3_frame(suffix.decode('ascii'))
    frame = candidate.get('v3', {})
    ok, why = validate_hello(candidate)
    if not ok:
        result['suffix_status'] = candidate.get('v3_error') or why
    elif frame.get('session_id') != session_id or any(
            identity.get(key) != candidate['fields'].get(key) for key in ('serial', 'version')):
        result['suffix_status'] = 'identity_mismatch'
    elif not all(re.fullmatch('[0-9]{1,20}', frame[k]) for k in ('seq', 'timestamp_ms')):
        result['suffix_status'] = 'invalid_header'
    else:
        result.update(suffix_status='verified_hello_evidence_only', suffix_frame=frame)
    return result


class HandshakePolicy:
    """Bounded HELLO challenge schedule for one opened candidate port.

    The collector sends a read-only ``HELLO`` immediately after opening the
    port, then repeats it at a fixed interval up to ``retries`` additional
    times.  No retry is sent after acceptance, exhaustion, or timeout.  The
    policy is pure so the timing contract is testable without a real COM port.
    """
    def __init__(self, timeout: float, challenge_enabled: bool = True,
                 retries: int = DEFAULT_HELLO_RETRIES,
                 interval: float = DEFAULT_HELLO_RETRY_INTERVAL):
        self.timeout = max(0.0, float(timeout))
        self.challenge_enabled = bool(challenge_enabled)
        self.retries = max(0, int(retries))
        self.interval = max(0.05, float(interval))
        self.max_challenges = self.retries + 1 if self.challenge_enabled else 0
        self.started = None
        self.next_at = None
        self.challenges_sent = 0

    def start(self, now: float) -> None:
        self.started = float(now)
        self.next_at = self.started if self.challenge_enabled else None
        self.challenges_sent = 0

    def take_challenge(self, now: float) -> bool:
        if self.started is None or not self.challenge_enabled:
            return False
        if self.challenges_sent >= self.max_challenges:
            return False
        now = float(now)
        if self.next_at is None or now + 1e-9 < self.next_at:
            return False
        self.challenges_sent += 1
        self.next_at = now + self.interval
        return True

    def expired(self, now: float) -> bool:
        if self.started is None:
            return False
        return float(now) - self.started > self.timeout + 1e-9

    def next_wait(self, now: float) -> float:
        if self.started is None:
            return 0.0
        now = float(now)
        remaining = max(0.0, self.started + self.timeout - now)
        if not self.challenge_enabled or self.challenges_sent >= self.max_challenges:
            return remaining
        if self.next_at is None:
            return remaining
        return min(remaining, max(0.0, self.next_at - now))

    def status(self) -> dict:
        return {"challenge_enabled": self.challenge_enabled, "timeout_s": self.timeout,
                "retry_interval_s": self.interval, "retries_configured": self.retries,
                "max_challenges": self.max_challenges,
                "challenges_sent": self.challenges_sent}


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


IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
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


    class COMSTAT(ctypes.Structure):
        _fields_ = [(field, wintypes.DWORD) for field in ('flags', 'cbInQue', 'cbOutQue')]


class Win32Serial:
    """Minimal overlapped-free Win32 serial port using only kernel32."""
    def _device_path(self):
        return "\\\\.\\" + self.port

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
            "ClearCommError": [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(COMSTAT)],
            "ReadFile": [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                         ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID],
            "WriteFile": [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                          ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID],
            "CloseHandle": [wintypes.HANDLE],
        }.items():
            fn = getattr(self.k32, name)
            fn.argtypes = args
            fn.restype = wintypes.BOOL
        self.h = self.k32.CreateFileW(self._device_path(), 0xC0000000, 0, None, 3, 0x80, None)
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
            # MAXDWORD/MAXDWORD/finite: return buffered data immediately,
            # otherwise wait for one byte, not the entire 4096-byte request.
            t.ReadTotalTimeoutMultiplier = 0xFFFFFFFF
            t.ReadTotalTimeoutConstant = 50
            t.WriteTotalTimeoutMultiplier = 0
            t.WriteTotalTimeoutConstant = 1500
            if not self.k32.SetCommTimeouts(self.h, ctypes.byref(t)):
                raise self._err("SetCommTimeouts")
            self.rx_stats = dict(samples=0, query_failures=0, max_pending=0,
                                 error_mask=0, rx_overflow_reports=0, overrun_reports=0,
                                 full_reads=0, read_calls=0, first_error_before_read=None)
            # Deliberately NO PurgeComm here.  An unconditional
            # PURGE_RXCLEAR after open discards bytes that Windows usbser has
            # already buffered, including the gadget's boot-time HELLO.  The
            # collector preserves receiver data from the very first read.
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
        # Record sticky driver indications before clearing. No queue purge,
        # no data rejection, and no assumption that usbser reports all loss.
        flags, stat = wintypes.DWORD(), COMSTAT()
        stats = self.rx_stats
        stats['read_calls'] += 1
        if self.k32.ClearCommError(self.h, ctypes.byref(flags), ctypes.byref(stat)):
            stats['samples'] += 1
            stats['max_pending'] = max(stats['max_pending'], stat.cbInQue)
            stats['error_mask'] |= flags.value
            stats['rx_overflow_reports'] += bool(flags.value & 1)
            stats['overrun_reports'] += bool(flags.value & 2)
            if flags.value and stats['first_error_before_read'] is None:
                stats['first_error_before_read'] = stats['read_calls']
        else:
            stats['query_failures'] += 1
        if not self.k32.ReadFile(self.h, buf, size, ctypes.byref(got), None):
            err = ctypes.get_last_error()
            if err in (121, 258, 995):  # timeout / wait timeout / aborted by timeout
                return b""
            raise self._err("ReadFile", err)
        stats['full_reads'] += got.value == size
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


class PosixSerial:
    """Minimal POSIX tty/PTY transport for offline/simulated E2E only.

    It reads/writes an already-existing character device (e.g. a pty slave
    path on Linux/WSL) with non-blocking select; it never enumerates or
    scans host devices.  Identity is still gated by the BEGONIA-DIAG HELLO.
    """
    def __init__(self, port: str, baud: int = 115200):
        self.port = port
        self.baud = baud
        try:
            self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as exc:
            raise SerialAccessError("cannot open PTY %s: %s" % (port, exc),
                                    getattr(exc, "errno", None), False) from exc

    def read(self, size: int = 4096) -> bytes:
        if getattr(self, "fd", None) is None:
            raise SerialAccessError("port is closed", disconnected=True)
        try:
            ready, _, _ = select.select([self.fd], [], [], 0.02)
        except (OSError, ValueError) as exc:
            raise SerialAccessError("PTY select failed: %s" % exc, getattr(exc, "errno", None), True) from exc
        if not ready:
            return b""
        try:
            data = os.read(self.fd, size)
        except BlockingIOError:
            return b""
        except OSError as exc:
            err = getattr(exc, "errno", None)
            disconnected = err in (errno.EIO, errno.ENXIO, errno.EBADF)
            raise SerialAccessError("PTY read failed: %s" % exc, err, disconnected) from exc
        if data == b"":
            # On a pty, a zero-length read means the master side closed.
            raise SerialAccessError("PTY peer closed (EOF)", None, True)
        return data

    def write(self, data: bytes) -> None:
        if getattr(self, "fd", None) is None:
            raise SerialAccessError("port is closed", disconnected=True)
        view = memoryview(data)
        while view:
            try:
                n = os.write(self.fd, view)
            except BlockingIOError:
                select.select([], [self.fd], [], 0.1)
                continue
            except OSError as exc:
                err = getattr(exc, "errno", None)
                disconnected = err in (errno.EIO, errno.ENXIO, errno.EBADF)
                raise SerialAccessError("PTY write failed: %s" % exc, err, disconnected) from exc
            if n <= 0:
                raise SerialAccessError("PTY write returned 0", disconnected=True)
            view = view[n:]

    def close(self) -> None:
        if getattr(self, "fd", None) is not None:
            try:
                os.close(self.fd)
            finally:
                self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def discover_windows_ports(include_all: bool = False) -> list[dict]:
    """Return PnP serial ports, filtering to the begonia diagnostic VID/PID unless include_all."""
    if os.name != "nt":
        return []
    import subprocess
    ps = ("[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
          "Get-CimInstance Win32_PnPEntity | Where-Object { $_.Name -match '\\(COM\\d+\\)' } | "
          "Select-Object Name,PNPDeviceID,Manufacturer,Status | ConvertTo-Json -Compress")
    try:
        cp = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                            stdin=subprocess.DEVNULL, capture_output=True, text=False,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=30, check=True)
    except Exception as exc:
        raise RuntimeError("Windows PnP port discovery failed: %s" % exc) from exc
    raw = (cp.stdout or b"").decode("utf-8-sig").strip()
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
        target = is_target_instance(pnp)
        if TARGET_PID == COMPOSITE_PID:
            target = target and bool(re.fullmatch(
                r"USB\\VID_18D1&PID_D6D8&MI_01\\[^\\]+", pnp, re.I))
        # Never infer target identity from an arbitrary serial port or another ADB serial.
        if _excluded_usb_id(pnp.upper()):
            target = False
        if include_all or target:
            out.append({"port": m.group(1).upper(), "name": name, "pnp_device_id": pnp,
                        "manufacturer": row.get("Manufacturer"), "status": row.get("Status"),
                        "target_match": target})
    out.sort(key=lambda r: int(re.search(r"\d+", r["port"]).group()))
    return out


# ---------------------------------------------------------------------------
# P3-D.8.1 passive USB PnP / COM observation.  This layer is deliberately
# read-only: it invokes PowerShell/WMI, writes local diagnostics, and never
# opens a serial port or sends protocol bytes.  Serial I/O stays exclusively in
# collect_live()/Win32Serial behind the existing verified-HELLO identity gate.
# ---------------------------------------------------------------------------
def _to_int(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text, 0)
    except ValueError:
        try:
            return int(text)
        except ValueError:
            return None


def _to_bool(value, default=True):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1", "yes"):
            return True
        if text in ("false", "0", "no"):
            return False
    return default


def _pick(raw, *names):
    for name in names:
        if name in raw and raw[name] is not None:
            return raw[name]
    return None


def error_code_info(code) -> dict:
    """Map a Windows CM_PROB / ConfigManagerErrorCode to a stable label."""
    number = _to_int(code)
    if number is None:
        return {"error_code": None, "error_code_name": None, "error_code_description": None}
    name, description = ERROR_CODE_INFO.get(number, ("CM_PROB_%d" % number, "Windows device problem code %d" % number))
    return {"error_code": number, "error_code_name": name, "error_code_description": description}


def parse_usb_ids(instance_id: str) -> dict:
    """Extract raw VID/PID from a PnP instance id without rewriting the id."""
    text = str(instance_id or "")
    vid_m = re.search(r"(?:^|[\\&])VID_([0-9A-Fa-f]{4})(?=[\\&]|$)", text, re.I)
    pid_m = re.search(r"(?:^|[\\&])PID_([0-9A-Fa-f]{4})(?=[\\&]|$)", text, re.I)
    vid = vid_m.group(1) if vid_m else None
    pid = pid_m.group(1) if pid_m else None
    return {"vid_raw": vid, "pid_raw": pid,
            "vid_hex": ("0x" + vid) if vid else None,
            "pid_hex": ("0x" + pid) if pid else None}


def is_target_instance(instance_id: str) -> bool:
    """USB parent identity hint only.  Never sufficient to authorize writes."""
    text = str(instance_id or "").upper()
    if _excluded_usb_id(text):
        return False
    ids = parse_usb_ids(text)
    # Both numeric IDs are required for this passive hint.  A serial-shaped
    # string alone (or a borrowed vendor/product ID) is not evidence of the
    # begonia gadget.  The protocol gate still requires the full HELLO identity.
    return ((ids["vid_hex"] or "").lower() == TARGET_VID and
            (ids["pid_hex"] or "").lower() == TARGET_PID)


def normalize_pnp_device(raw: dict) -> dict:
    """Normalize Get-PnpDevice *and* Win32_PnPEntity property spellings."""
    raw = raw if isinstance(raw, dict) else {}
    instance_id = str(_pick(raw, "instance_id", "InstanceId", "PNPDeviceID", "DeviceID") or "").strip()
    ids = parse_usb_ids(instance_id)
    present = _to_bool(_pick(raw, "present", "Present"), True)
    problem = _to_int(_pick(raw, "problem_code", "Problem"))
    config = _to_int(_pick(raw, "config_manager_error_code", "ConfigManagerErrorCode"))
    nonzero = [code for code in (problem, config) if code not in (None, 0)]
    error_code = nonzero[0] if nonzero else (problem if problem is not None else config)
    name = _pick(raw, "friendly_name", "FriendlyName", "Name", "name")
    status = _pick(raw, "status", "Status")
    device_class = _pick(raw, "device_class", "PNPClass", "Class")
    service = _pick(raw, "service", "Service")
    description = _pick(raw, "description", "Description")
    info = error_code_info(error_code)
    result = {
        "instance_id": instance_id,
        "vid_raw": ids["vid_raw"], "pid_raw": ids["pid_raw"],
        "vid_hex": ids["vid_hex"], "pid_hex": ids["pid_hex"],
        "vendor_id": ids["vid_hex"], "product_id": ids["pid_hex"],
        "present": present, "status": str(status) if status is not None else None,
        "device_class": str(device_class) if device_class is not None else None,
        "friendly_name": str(name) if name is not None else None,
        "description": str(description) if description is not None else None,
        "service": str(service) if service is not None else None,
        "problem_code": problem, "config_manager_error_code": config,
        "error_code": error_code,
        "target_serial_prefix_match": TARGET_SERIAL_PREFIX.upper() in instance_id.upper(),
        "unrelated_serial_match": _excluded_usb_id(instance_id.upper()),
    }
    result.update(info)
    result["is_target"] = is_target_instance(instance_id)
    result["target_match"] = result["is_target"]
    result["target_identity_tier"] = "pnp_hint_only" if result["is_target"] else ("unrelated_excluded" if result["unrelated_serial_match"] else "not_target")
    return result


def enumeration_failure(record: dict) -> tuple:
    """Return (is_enumeration_failure, reasons) for a normalized PnP record.

    Code 45 (phantom / not connected) and Present=False are removal noise, not
    an enumeration failure.  Code 22 deliberately installed-disabled devices
    are recorded but are not treated as failed enumeration either.
    """
    if not record.get("present", True):
        return False, []
    code = _to_int(record.get("error_code"))
    if code in (22, 45):
        # Disabled by policy / phantom "not connected" entries are not an
        # arrival that failed enumeration, even if their status string is odd.
        return False, []
    status = str(record.get("status") or "").strip().lower()
    name = str(record.get("friendly_name") or "").lower()
    reasons = []
    if code not in (None, 0):
        reasons.append("device_problem_code_%d" % code)
    if status in ("error", "unknown"):
        reasons.append("status_%s" % status)
    if "unknown usb device" in name or "未知 usb 设备" in name or "未知usb设备" in name:
        reasons.append("unknown_usb_device_name")
    if record.get("vid_raw") == "0000" or record.get("pid_raw") == "0000":
        reasons.append("zero_vid_or_pid")
    return bool(reasons), reasons


def _normalize_serial_port(raw: dict) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    device = str(_pick(raw, "device", "DeviceID", "device_id") or "").strip().upper()
    return {"device": device, "device_id": device,
            "name": _pick(raw, "name", "Name"),
            "pnp_device_id": _pick(raw, "pnp_device_id", "PNPDeviceID"),
            "status": _pick(raw, "status", "Status"),
            "config_manager_error_code": _to_int(_pick(raw, "config_manager_error_code", "ConfigManagerErrorCode"))}


def _normalize_serialcomm(raw) -> dict:
    if isinstance(raw, str):
        raw = {"device": raw}
    raw = raw if isinstance(raw, dict) else {}
    value = str(_pick(raw, "device", "value", "data") or "").strip()
    match = re.search(r"COM\d+", value, re.I)
    return {"device": match.group(0).upper() if match else value.upper(),
            "registry_value_name": _pick(raw, "registry_value_name", "name", "RegistryValueName")}


def build_com_state(serial_ports, serialcomm, usb_devices) -> tuple:
    """Combine Win32_SerialPort, SERIALCOMM and USB parents into COM state.

    Returns (com_list, normalized_serial_ports, normalized_serialcomm).  A COM
    port is target-owned only when its parent PnP path carries target identity;
    same-name COMs from unrelated devices are explicitly left as other.
    """
    ports = [_normalize_serial_port(item) for item in (serial_ports or []) if isinstance(item, dict)]
    registry = [_normalize_serialcomm(item) for item in (serialcomm or [])]
    ports = [item for item in ports if item["device"]]
    registry = [item for item in registry if item["device"]]
    usb_list = list(usb_devices or [])
    usb_by_id = {str(item.get("instance_id", "")).upper(): item for item in usb_list}
    by_port = {}
    for item in ports:
        by_port[item["device"]] = {"device": item["device"], "name": item["name"],
                                   "pnp_device_id": item["pnp_device_id"], "status": item["status"],
                                   "config_manager_error_code": item["config_manager_error_code"],
                                   "registry_value_name": None, "sources": ["Win32_SerialPort"]}
    for item in registry:
        entry = by_port.setdefault(item["device"], {"device": item["device"], "name": None,
                                                     "pnp_device_id": None, "status": None,
                                                     "config_manager_error_code": None,
                                                     "registry_value_name": None, "sources": []})
        entry["registry_value_name"] = item["registry_value_name"]
        if "SERIALCOMM" not in entry["sources"]:
            entry["sources"].append("SERIALCOMM")
    com_list = []
    for device in sorted(by_port):
        entry = by_port[device]
        parent = usb_by_id.get(str(entry["pnp_device_id"] or "").upper())
        parent_source = "win32_serialport_pnp"
        if parent is None and entry["pnp_device_id"]:
            probe = normalize_pnp_device({"InstanceId": entry["pnp_device_id"]})
            if probe["is_target"]:
                parent = probe
            else:
                parent_source = "win32_serialport_parent_not_target"
        if parent is not None:
            pnp_id = str(entry["pnp_device_id"] or parent.get("instance_id") or "")
            ids = parse_usb_ids(pnp_id)
            target = bool(parent.get("is_target"))
            entry.update({"pnp_device_id": pnp_id, "vid_raw": ids["vid_raw"], "pid_raw": ids["pid_raw"],
                          "vid_hex": ids["vid_hex"], "pid_hex": ids["pid_hex"]})
        else:
            target = False
            if not entry["pnp_device_id"]:
                parent_source = "unmapped"
            probe = normalize_pnp_device({"InstanceId": entry["pnp_device_id"] or ""})
            entry.update({key: probe[key] for key in ("vid_raw", "pid_raw", "vid_hex", "pid_hex")})
        entry.update({"is_target": target, "target_match": target, "owner": "target" if target else "other",
                      "parent_source": parent_source})
        com_list.append(entry)
    return com_list, ports, registry


class BoundedJsonl:
    """Append-only JSONL retaining the newest `limit` records."""

    def __init__(self, path: Path, limit: int):
        self.path = Path(path)
        self.limit = max(1, int(limit))
        self._items = []
        self.seq = 0
        self.records = 0
        self.dropped = 0
        self._write()

    def append(self, item: dict) -> None:
        self.seq += 1
        wrapped = {"seq": self.seq}
        wrapped.update(item)
        self._items.append(wrapped)
        if len(self._items) > self.limit:
            self._items = self._items[-self.limit:]
            self.dropped += 1
        self.records += 1
        if self.records == 1 or len(self._items) < self.limit and self.dropped == 0:
            # Common case: append-only, O(1).
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(wrapped, ensure_ascii=False, separators=(",", ":")) + "\n")
        else:
            # Rewrite as soon as the bound is reached so the on-disk log is
            # bounded even if the process exits without a graceful close.
            self._write()

    def _write(self) -> None:
        self.path.write_text("".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n" for item in self._items),
                             encoding="utf-8", newline="\n")

    def close(self) -> None:
        self._write()


# The backend is one persistent, hidden PowerShell process.  Event records and
# periodic snapshots share stdout as JSON lines.  It only *reads* WMI/CIM and
# the SERIALCOMM registry value; there is no serial/device I/O in this script.
WINDOWS_USB_WMI_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$stdout = New-Object System.IO.StreamWriter([Console]::OpenStandardOutput(), $utf8)
$stdout.AutoFlush = $true
function Emit-Object {
    param($Payload)
    try { $stdout.WriteLine(($Payload | ConvertTo-Json -Depth 8 -Compress)) }
    catch { try { $stdout.WriteLine((@{kind='monitor_warning'; code='serialize_failed'; message=[string]$_.Exception.Message} | ConvertTo-Json -Compress)) } catch {} }
}
function Emit-Warning {
    param([string]$Code, [string]$Message)
    Emit-Object ([ordered]@{kind='monitor_warning'; code=$Code; message=$Message})
}
function Get-CimSafe {
    param([string]$Class, [string]$Filter, [string[]]$Properties)
    try {
        $cimArgs = @{ ClassName=$Class; ErrorAction='Stop' }
        if($Properties -and $Properties.Count -gt 0){ $cimArgs['Property']=$Properties }
        if($Filter){ $cimArgs['Filter']=$Filter }
        return @(Get-CimInstance @cimArgs)
    } catch {
        Emit-Warning ('cim_'+$Class.ToLower()+'_failed') ([string]$_.Exception.Message)
        return @()
    }
}
function Convert-WmiTarget {
    param($T)
    $cfg = $null
    if($null -ne $T.ConfigManagerErrorCode){ $cfg=[int]$T.ConfigManagerErrorCode }
    $name = $null
    if($null -ne $T.Name){ $name=[string]$T.Name }
    $cls = $null
    if($null -ne $T.PNPClass){ $cls=[string]$T.PNPClass }
    $status = $null
    if($null -ne $T.Status){ $status=[string]$T.Status }
    $present = $null
    if($null -ne $T.Present){ $present=[bool]$T.Present }
    return [ordered]@{ instance_id=[string]$T.PNPDeviceID; friendly_name=$name; device_class=$cls; status=$status; config_manager_error_code=$cfg; present=$present }
}
$exitCode = 0
try {
    # Deliberately poll Win32_PnPEntity instead of calling Register-WmiEvent.
    # Register-WmiEvent can block for seconds on stock Windows PowerShell and
    # would starve periodic snapshots.  This process only reads CIM/WMI and
    # SERIALCOMM; it never opens a serial port.
    Emit-Object ([ordered]@{kind='monitor_ready'; backend='windows-wmi-powershell'; backend_pid=$PID;
        wmi_events_registered=@(); wmi_events_requested=@(); observed_local=(Get-Date).ToString('o')})
    $intervalMs = __POLL_INTERVAL_MS__
    $lastSnapshot = [DateTime]::MinValue
    while($true){
        $now = [DateTime]::Now
        if(($now - $lastSnapshot).TotalMilliseconds -ge $intervalMs){
            $usb = New-Object System.Collections.ArrayList
            $rows = Get-CimSafe -Class 'Win32_PnPEntity' -Filter "PNPDeviceID LIKE 'USB\\%'" -Properties @('PNPDeviceID','Name','Status','ConfigManagerErrorCode','Present','PNPClass','Service')
            foreach($r in $rows){
                $id = [string]$r.PNPDeviceID
                if($id.StartsWith('USB\')){
                    [void]$usb.Add([ordered]@{ instance_id=$id; friendly_name=$r.Name; device_class=$r.PNPClass; service=$r.Service;
                        status=[string]$r.Status; config_manager_error_code=$(if($null -ne $r.ConfigManagerErrorCode){[int]$r.ConfigManagerErrorCode}else{$null});
                        present=$(if($null -ne $r.Present){[bool]$r.Present}else{$true}); source='cim_snapshot' })
                }
            }
            $serialPorts = @()
            foreach($p in @(Get-CimSafe -Class 'Win32_SerialPort' -Filter '' -Properties @('DeviceID','Name','PNPDeviceID','Status','ConfigManagerErrorCode'))){
                $serialPorts += [ordered]@{ device_id=[string]$p.DeviceID; device=[string]$p.DeviceID; name=[string]$p.Name; pnp_device_id=[string]$p.PNPDeviceID;
                    status=[string]$p.Status; config_manager_error_code=$(if($null -ne $p.ConfigManagerErrorCode){[int]$p.ConfigManagerErrorCode}else{$null}) }
            }
            $serialcomm = @()
            try {
                $regPath = 'HKLM:\HARDWARE\DEVICEMAP\SERIALCOMM'
                if(Test-Path -LiteralPath $regPath){
                    $reg = Get-ItemProperty -LiteralPath $regPath -ErrorAction Stop
                    foreach($prop in $reg.PSObject.Properties){
                        if($prop.Name -notlike 'PS*'){ $serialcomm += [ordered]@{ registry_value_name=[string]$prop.Name; device=[string]$prop.Value } }
                    }
                }
            } catch { Emit-Warning 'serialcomm_read_failed' ([string]$_.Exception.Message) }
            Emit-Object ([ordered]@{kind='snapshot'; observed_local=$now.ToString('o'); source='windows-wmi-powershell';
                wmi_events_registered=@(); usb_devices=@($usb); win32_serial_ports=@($serialPorts); serialcomm=@($serialcomm)})
            $lastSnapshot = [DateTime]::Now
        }
        Start-Sleep -Milliseconds 100
    }
} catch {
    $exitCode = 1
    Emit-Object ([ordered]@{kind='monitor_error'; code='powershell_backend_failed'; message=[string]$_.Exception.Message})
} finally {
    try { $stdout.Flush() } catch {}
}
if($exitCode -ne 0){ exit $exitCode }
'''


class WindowsPowerShellUsbSource:
    """Stdlib subprocess wrapper around WINDOWS_USB_WMI_SCRIPT."""

    def __init__(self, poll_interval: float = DEFAULT_USB_POLL_INTERVAL):
        self.poll_interval = max(0.1, min(60.0, float(poll_interval)))
        self.proc = None
        self.returncode = None

    def stream(self):
        script = WINDOWS_USB_WMI_SCRIPT.replace("__POLL_INTERVAL_MS__", str(int(self.poll_interval * 1000)))
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
        cmd = [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
        # Keep the JSON stdout stream clean.  PowerShell's redirected stderr is
        # a CLIXML diagnostic channel; all backend warnings/errors we need are
        # emitted explicitly as JSON objects on stdout by WINDOWS_USB_WMI_SCRIPT.
        kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.proc = subprocess.Popen(cmd, **kwargs)
        except Exception as exc:
            self.returncode = -1
            yield {"kind": "monitor_error", "code": "powershell_spawn_failed", "message": str(exc)}
            return
        try:
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except Exception:
                    yield {"kind": "monitor_warning", "code": "non_json_backend_output", "message": text[:1200]}
                    continue
                if isinstance(obj, dict):
                    obj.setdefault("kind", "monitor_warning")
                    yield obj
                else:
                    yield {"kind": "monitor_warning", "code": "unexpected_backend_json", "message": str(obj)[:1200]}
        finally:
            self.returncode = self.proc.poll()
            self.close()

    def terminate(self) -> None:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    def close(self) -> None:
        proc = self.proc
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
        self.returncode = proc.poll()
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:
            pass


class UsbEventMonitor:
    """Threaded passive USB PnP/COM monitor with bounded JSONL output."""

    def __init__(self, out_dir, poll_interval=DEFAULT_USB_POLL_INTERVAL, log=None,
                 source_factory=WindowsPowerShellUsbSource, max_event_records=MAX_USB_EVENT_RECORDS,
                 max_snapshot_records=MAX_PNP_SNAPSHOT_RECORDS):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.poll_interval = max(0.1, min(60.0, float(poll_interval)))
        self._log_cb = log
        self._source_factory = source_factory
        self.max_event_records = max_event_records
        self.max_snapshot_records = max_snapshot_records
        self._thread = None
        self._source = None
        self._stop = threading.Event()
        self._first_snapshot = threading.Event()
        self._started = False
        self._stopped = False
        self._summary_lock = threading.RLock()
        self._event_counts = {}
        self._errors = []
        self._warnings = []
        self._error_count = 0
        self._warning_count = 0
        self._backend = None
        self._wmi_events_registered = []
        self._wmi_events_requested = []
        self._wmi_events_received = 0
        self._ready = False
        self._snapshot_attempts = 0
        self._successful_snapshots = 0
        self._snapshots_dropped = 0
        self._last_snapshot_utc = None
        self._first_snapshot_utc = None
        self._started_utc = None
        self._ended_utc = None
        self._present = {}
        self._baseline_done = False
        self._com_present = {}
        self._com_baseline_done = False
        self._target_instances = set()
        self._target_healthy_seen = False
        self._target_enum_failed = False
        self._baseline_non_target_count = 0
        self._non_target_arrivals = 0
        self._non_target_removals = 0
        self._non_target_instances = set()
        self._enum_failure_observations = 0
        self._target_com_ports = set()
        self._other_com_ports = set()
        self._events = BoundedJsonl(self.out_dir / "usb_events.jsonl", max_event_records)
        self._snapshots = BoundedJsonl(self.out_dir / "pnp_snapshots.jsonl", max_snapshot_records)

    def _safe_log(self, message: str) -> None:
        if self._log_cb is not None:
            try:
                self._log_cb(message)
            except Exception:
                pass

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._started_utc = utc_now()
        self._thread = threading.Thread(target=self._run, name="usb-pnp-event-monitor", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        terminal_error = False
        source = None
        try:
            source = self._source_factory(poll_interval=self.poll_interval)
            self._source = source
            if self._stop.is_set():
                return
            for message in source.stream():
                if self._stop.is_set():
                    break
                if not isinstance(message, dict):
                    self._record_warning("usb_monitor_non_object_message", str(message)[:500])
                    continue
                try:
                    self._handle_message(message)
                except Exception as exc:
                    self._record_error("usb_monitor_message_handler_failed", "%s: %s" % (type(exc).__name__, exc))
                if source.returncode == -1 and message.get("code") == "powershell_spawn_failed":
                    terminal_error = True
            if not self._stop.is_set() and not terminal_error:
                rc = getattr(source, "returncode", None)
                if rc is None and getattr(source, "proc", None) is not None:
                    rc = source.proc.poll()
                self._record_error("usb_monitor_backend_exited", "PowerShell WMI backend ended unexpectedly (returncode=%s)" % rc)
        except Exception as exc:
            self._record_error("usb_monitor_thread_failed", "%s: %s" % (type(exc).__name__, exc))
        finally:
            if source is not None:
                try:
                    source.close()
                except Exception:
                    pass

    def _record_warning(self, code: str, message: str) -> None:
        with self._summary_lock:
            self._warning_count += 1
            if len(self._warnings) < 100:
                entry = {"host_time": utc_now(), "code": code, "message": str(message)[:1200]}
                self._warnings.append(entry)
        self._safe_log("USB_MONITOR_WARNING code=%s message=%s" % (code, str(message)[:500]))

    def _record_error(self, code: str, message: str) -> None:
        with self._summary_lock:
            self._error_count += 1
            if len(self._errors) < 100:
                entry = {"host_time": utc_now(), "code": code, "message": str(message)[:1200]}
                self._errors.append(entry)
        self._safe_log("USB_MONITOR_ERROR code=%s message=%s" % (code, str(message)[:500]))

    def _handle_message(self, message: dict) -> None:
        kind = message.get("kind")
        if kind == "monitor_ready":
            with self._summary_lock:
                self._ready = True
                self._backend = message.get("backend")
                self._wmi_events_registered = list(message.get("wmi_events_registered") or [])
                self._wmi_events_requested = list(message.get("wmi_events_requested") or [])
            self._safe_log("USB_MONITOR_BACKEND_READY backend=%s pid=%s wmi_subscriptions=%d/%d" % (
                self._backend, message.get("backend_pid"), len(self._wmi_events_registered), len(self._wmi_events_requested)))
        elif kind == "wmi_subscriptions":
            with self._summary_lock:
                self._wmi_events_registered = list(message.get("registered") or [])
                requested = list(message.get("requested") or [])
                if requested:
                    self._wmi_events_requested = requested
            self._safe_log("USB_MONITOR_WMI_SUBSCRIPTIONS registered=%d/%d last_attempt=%s ok=%s" % (
                len(self._wmi_events_registered), len(self._wmi_events_requested),
                message.get("last_attempt"), str(bool(message.get("ok"))).lower()))
        elif kind == "snapshot":
            self.ingest_snapshot(message)
        elif kind == "wmi_event":
            self.ingest_wmi_event(message)
        elif kind == "monitor_warning":
            self._record_warning(str(message.get("code") or "backend_warning"), str(message.get("message") or ""))
        elif kind == "monitor_error":
            self._record_error(str(message.get("code") or "backend_error"), str(message.get("message") or ""))
        else:
            self._record_warning("usb_monitor_unknown_message", "kind=%s" % kind)

    def _next_event(self, event_type: str, record: dict, source: str, baseline=None, extra=None) -> dict:
        event = {"schema": USB_EVENTS_SCHEMA, "event_type": event_type, "snapshot": self._snapshot_attempts}
        event.update(host_timestamp_fields())
        event.update(record)
        event["source"] = source
        if baseline is not None:
            event["baseline"] = bool(baseline)
        if extra:
            event.update(extra)
        return event

    def _write_event(self, event: dict) -> None:
        self._events.append(event)
        event_type = event["event_type"]
        self._event_counts[event_type] = self._event_counts.get(event_type, 0) + 1

    def emit_present(self, record: dict, event_type: str, source: str, baseline=None) -> None:
        event = self._next_event(event_type, record, source, baseline=baseline)
        self._write_event(event)
        flag = "EVENT_BASELINE" if event_type == "baseline_present" else "EVENT_ARRIVAL"
        self._safe_log("USB_%s type=%s id=%s vid=%s pid=%s target=%s" % (
            flag, event_type, record.get("instance_id"), record.get("vid_hex"), record.get("pid_hex"), record.get("is_target")))
        if record.get("is_target"):
            self._target_instances.add(record.get("instance_id"))
            if event_type in ("arrival", "baseline_present") and not enumeration_failure(record)[0]:
                self._target_healthy_seen = True
        elif event_type == "arrival":
            self._non_target_arrivals += 1
            if record.get("instance_id"):
                self._non_target_instances.add(record.get("instance_id"))

    def emit_enum_failure(self, record: dict, source: str, reasons=None) -> None:
        failure, detected = enumeration_failure(record)
        if not failure:
            return
        self._enum_failure_observations += 1
        if record.get("is_target"):
            self._target_instances.add(record.get("instance_id"))
            self._target_enum_failed = True
        event = self._next_event("enum_failure", record, source, extra={
            "enumeration_failure_reasons": list(reasons or detected),
            "error_code_detail": {"code": record.get("error_code"), "name": record.get("error_code_name"),
                                  "description": record.get("error_code_description")}})
        self._write_event(event)
        self._safe_log("USB_EVENT_FAILURE type=enum_failure id=%s code=%s name=%s status=%s target=%s" % (
            record.get("instance_id"), record.get("error_code"), record.get("error_code_name"), record.get("status"), record.get("is_target")))

    def emit_removal(self, record: dict, source: str, extra=None) -> None:
        event = self._next_event("removal", record, source, extra=extra)
        self._write_event(event)
        self._safe_log("USB_EVENT_REMOVAL id=%s vid=%s pid=%s target=%s" % (
            record.get("instance_id"), record.get("vid_hex"), record.get("pid_hex"), record.get("is_target")))
        if not record.get("is_target"):
            self._non_target_removals += 1
            if record.get("instance_id"):
                self._non_target_instances.add(record.get("instance_id"))

    @staticmethod
    def _as_absent(record: dict) -> dict:
        result = dict(record)
        result.update({"present": False, "status": "Absent", "problem_code": None, "config_manager_error_code": None,
                       "problem_description": None, "error_code": None, "error_code_name": None,
                       "error_code_description": None})
        return result

    @staticmethod
    def _maybe_changed_failure(monitor, old: dict, new: dict, source: str) -> None:
        new_failure, new_reasons = enumeration_failure(new)
        if not new_failure:
            return
        old_failure, old_reasons = enumeration_failure(old)
        old_sig = (old.get("error_code"), old.get("status"), sorted(old_reasons))
        new_sig = (new.get("error_code"), new.get("status"), sorted(new_reasons))
        if not old_failure or old_sig != new_sig:
            monitor.emit_enum_failure(new, source, new_reasons)

    def _sync_usb_snapshot(self, current: dict, observed: dict) -> None:
        for instance_id in list(self._present):
            if instance_id not in current:
                cached = self._present.pop(instance_id)
                self.emit_removal(self._as_absent(cached), "snapshot", extra={"transition": "present_to_absent"})
        for instance_id, record in current.items():
            old = self._present.get(instance_id)
            self._present[instance_id] = record
            if old is None:
                if not self._baseline_done:
                    self.emit_present(record, "baseline_present", "snapshot", baseline=True)
                    failure, reasons = enumeration_failure(record)
                    if failure:
                        self.emit_enum_failure(record, "snapshot", reasons)
                else:
                    self.emit_present(record, "arrival", "snapshot")
                    failure, reasons = enumeration_failure(record)
                    if failure:
                        self.emit_enum_failure(record, "snapshot", reasons)
            else:
                self._maybe_changed_failure(self, old, record, "snapshot")
        if not self._baseline_done:
            self._baseline_non_target_count = sum(1 for record in current.values() if not record.get("is_target"))
            self._baseline_done = True

    def _emit_com(self, event_type: str, info: dict, source: str, baseline=None) -> None:
        event = {"schema": USB_EVENTS_SCHEMA, "event_type": event_type}
        event.update(host_timestamp_fields())
        event.update(info)
        event.update({"source": source, "com_port": info.get("device"), "instance_id": info.get("pnp_device_id"),
                      "baseline": bool(baseline), "snapshot": self._snapshot_attempts})
        self._write_event(event)
        self._safe_log("USB_EVENT_COM type=%s port=%s target=%s owner=%s" % (
            event_type, info.get("device"), info.get("is_target"), info.get("owner")))
        if info.get("is_target"):
            self._target_com_ports.add(info.get("device"))
        else:
            self._other_com_ports.add(info.get("device"))

    def _sync_com_snapshot(self, com_list: list) -> None:
        current = {item["device"]: dict(item) for item in com_list}
        first = not self._com_baseline_done
        for device, info in current.items():
            if device not in self._com_present:
                self._emit_com("com_arrival", info, "snapshot", baseline=first)
            elif info.get("is_target"):
                self._target_com_ports.add(device)
            elif device not in self._target_com_ports:
                self._other_com_ports.add(device)
        for device in list(self._com_present):
            if device not in current:
                old = self._com_present[device]
                self._emit_com("com_removal", old, "snapshot", baseline=False)
        self._com_present = current
        self._com_baseline_done = True

    def ingest_snapshot(self, message: dict) -> None:
        self._snapshot_attempts += 1
        raw_usb = message.get("usb_devices", message.get("usb", []))
        if isinstance(raw_usb, dict):
            raw_usb = [raw_usb]
        current = {}
        for raw in raw_usb or []:
            if not isinstance(raw, dict):
                continue
            record = normalize_pnp_device(raw)
            if not record["instance_id"].upper().startswith("USB\\"):
                continue
            if record["present"]:
                current[record["instance_id"]] = record
        com_list, normalized_serial, normalized_registry = build_com_state(
            message.get("win32_serial_ports") or message.get("serial_ports") or [],
            message.get("serialcomm") or [], list(current.values()))
        with self._summary_lock:
            snapshot = {"schema": PNP_SNAPSHOT_SCHEMA, "snapshot": self._snapshot_attempts}
            snapshot.update(host_timestamp_fields())
            snapshot.update({"source": message.get("source") or "windows-wmi-powershell",
                             "backend_time_local": message.get("observed_local"),
                             "wmi_events_registered": list(message.get("wmi_events_registered") or self._wmi_events_registered),
                             "usb_devices": list(current.values()), "com_ports": com_list,
                             "win32_serial_ports": normalized_serial, "serialcomm": normalized_registry})
            self._snapshots.append(snapshot)
            self._sync_usb_snapshot(current, message)
            self._sync_com_snapshot(com_list)
            self._successful_snapshots += 1
            stamp = utc_now()
            if self._first_snapshot_utc is None:
                self._first_snapshot_utc = stamp
            self._last_snapshot_utc = stamp
            self._first_snapshot.set()
            counts = {"usb_present": len(current), "target_usb_present": sum(1 for r in current.values() if r.get("is_target")),
                      "enum_failed_present": sum(1 for r in current.values() if enumeration_failure(r)[0]),
                      "com_ports": len(com_list)}
        self._safe_log("USB_PNP_SNAPSHOT n=%d %s" % (self._snapshot_attempts, json.dumps(counts, sort_keys=True)))

    def ingest_wmi_event(self, message: dict) -> None:
        kind = str(message.get("wmi_event_type") or "").lower()
        raw = message.get("device")
        if raw is None:
            raw = message
        record = normalize_pnp_device(raw)
        if not record["instance_id"].upper().startswith("USB\\"):
            return
        self._wmi_events_received += 1
        observed = {"observed_local": message.get("observed_local"), "wmi_event_time_local": message.get("event_time_local")}
        if kind == "deletion":
            with self._summary_lock:
                cached = self._present.pop(record["instance_id"], None)
                if cached is not None:
                    removal = dict(cached)
                    for key, value in record.items():
                        if value not in (None, ""):
                            removal[key] = value
                    removal["present"] = False
                    extra = dict(observed)
                    extra["prior_state"] = "present"
                else:
                    removal = record
                    removal["present"] = False
                    extra = dict(observed)
                    extra["prior_state"] = "unseen"
                self.emit_removal(removal, "wmi_event", extra=extra)
            return
        with self._summary_lock:
            if not record["present"]:
                cached = self._present.pop(record["instance_id"], None)
                removal = record
                if cached is not None:
                    removal = dict(cached)
                    for key, value in record.items():
                        if value not in (None, ""):
                            removal[key] = value
                    removal["present"] = False
                extra = dict(observed)
                extra["prior_state"] = "present" if cached is not None else "unseen"
                self.emit_removal(removal, "wmi_event", extra=extra)
                return
            old = self._present.get(record["instance_id"])
            self._present[record["instance_id"]] = record
            if old is None:
                extra = dict(observed)
                if not self._baseline_done:
                    extra["before_first_snapshot"] = True
                event = self._next_event("arrival", record, "wmi_event", extra=extra)
                self._write_event(event)
                self._safe_log("USB_EVENT_ARRIVAL type=arrival id=%s vid=%s pid=%s target=%s source=wmi_event" % (
                    record.get("instance_id"), record.get("vid_hex"), record.get("pid_hex"), record.get("is_target")))
                if record.get("is_target"):
                    self._target_instances.add(record.get("instance_id"))
                else:
                    self._non_target_arrivals += 1
                    self._non_target_instances.add(record.get("instance_id"))
                failure, reasons = enumeration_failure(record)
                if failure:
                    self.emit_enum_failure(record, "wmi_event", reasons)
                else:
                    if record.get("is_target"):
                        self._target_healthy_seen = True
            else:
                self._maybe_changed_failure(self, old, record, "wmi_event")

    def wait_for_first_snapshot(self, timeout: float) -> bool:
        return self._first_snapshot.wait(max(0.0, float(timeout)))

    def stop(self, timeout: float = 5.0) -> dict:
        with self._summary_lock:
            if self._stopped:
                return self.build_summary()
            self._stop.set()
            source = getattr(self, "_source", None)
            if source is not None:
                try:
                    source.terminate()
                except Exception:
                    pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        if thread is not None and thread.is_alive():
            self._record_error("usb_monitor_thread_did_not_stop", "monitor thread still alive after %.1fs" % timeout)
        self._events.close()
        self._snapshots.close()
        with self._summary_lock:
            self._ended_utc = utc_now()
            self._stopped = True
            summary = self.build_summary()
        # Standalone users of UsbEventMonitor.stop() get the summary artifact
        # too.  RunContext.finish() later enriches the same JSON with the
        # session classification and manifest-facing fields.
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "usb_event_summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return summary

    def build_summary(self) -> dict:
        current = sorted(self._present.values(), key=lambda item: item.get("instance_id") or "")
        com_ports = [self._com_present[key] for key in sorted(self._com_present)]
        with self._summary_lock:
            if not self._started and not self._stopped:
                status = "not_started"
            elif self._successful_snapshots == 0:
                status = "failed"
            elif self._error_count or self._warning_count:
                status = "degraded"
            else:
                status = "ok"
            count = lambda key: int(self._event_counts.get(key, 0) or 0)
            summary = {
                "schema": USB_EVENT_SUMMARY_SCHEMA,
                "tool": TOOL, "tool_version": VERSION,
                "enabled": True, "status": status,
                "passive_only": True, "serial_port_opened": False,
                "started_utc": self._started_utc, "ended_utc": self._ended_utc,
                "backend": self._backend or "windows-wmi-powershell",
                "poll_interval_s": self.poll_interval,
                "wmi_events_requested": list(self._wmi_events_requested),
                "wmi_events_registered": list(self._wmi_events_registered),
                "wmi_events_received": self._wmi_events_received,
                "event_log": "usb_events.jsonl", "event_log_limit": self._events.limit,
                "event_records_written": self._events.records, "event_records_dropped": self._events.dropped,
                "snapshot_log": "pnp_snapshots.jsonl", "snapshot_log_limit": self._snapshots.limit,
                "snapshot_records_written": self._snapshots.records, "snapshot_records_dropped": self._snapshots.dropped,
                "snapshot_attempts": self._snapshot_attempts, "snapshots_ok": self._successful_snapshots,
                "first_snapshot_utc": self._first_snapshot_utc, "last_snapshot_utc": self._last_snapshot_utc,
                "event_counts": {key: count(key) for key in ("arrival", "removal", "enum_failure", "baseline_present", "com_arrival", "com_removal")},
                "errors": list(self._errors), "warnings": list(self._warnings),
                "error_count": self._error_count, "warning_count": self._warning_count,
                "target": {
                    "identity_filter": {"vendor_id": TARGET_VID, "product_id": TARGET_PID,
                                        "serial_prefix": TARGET_SERIAL_PREFIX, "transport": TARGET_TRANSPORT},
                    "unrelated_serial_prefixes_excluded": ["redacted"],
                    "instances_observed": sorted(str(item) for item in self._target_instances if item),
                    "healthy_usb_seen": self._target_healthy_seen,
                    "enum_failed_observed": self._target_enum_failed,
                    "com_ports_observed": sorted(self._target_com_ports),
                    "current_usb": [item for item in current if item.get("is_target")],
                    "current_com": [item for item in com_ports if item.get("is_target")],
                },
                "non_target": {
                    "baseline_present_count": self._baseline_non_target_count,
                    "arrivals_observed": self._non_target_arrivals,
                    "removals_observed": self._non_target_removals,
                    "instances_observed": sorted(str(item) for item in self._non_target_instances if item),
                    "com_ports_observed": sorted(self._other_com_ports),
                    "protocol_requests_sent": 0,
                },
                "enum_failure_observations": self._enum_failure_observations,
                "current": {
                    "usb_devices": current,
                    "target_usb_devices": [item for item in current if item.get("is_target")],
                    "enum_failed_usb_devices": [item for item in current if enumeration_failure(item)[0]],
                    "com_ports": com_ports,
                },
            }
            return summary


def disabled_usb_summary(reason: str) -> dict:
    return {"schema": USB_EVENT_SUMMARY_SCHEMA, "tool": TOOL, "tool_version": VERSION, "enabled": False,
            "status": "disabled", "reason": reason, "passive_only": True, "serial_port_opened": False,
            "snapshot_attempts": 0, "snapshots_ok": 0, "errors": [], "warnings": [],
            "error_count": 0, "warning_count": 0, "event_counts": {},
            "current": {"usb_devices": [], "target_usb_devices": [], "enum_failed_usb_devices": [], "com_ports": []}}


def build_session_state(sessions) -> dict:
    """Describe only real, previously HELLO-validated protocol sessions."""
    items = []
    for session in sessions or []:
        if not isinstance(session, dict):
            continue
        frames_received = int(session.get("frames_received", session.get("line_count", 0)) or 0)
        hello_received = bool(session.get("hello_received"))
        items.append({"session_dir": session.get("session_dir"), "identity": session.get("identity"),
                      "hello_received": hello_received,
                      "frames_received": frames_received,
                      "rx_bytes": int(session.get("rx_bytes", 0) or 0),
                      "frames_sent": int(session.get("frames_sent", 0) or 0),
                      "tx_bytes": int(session.get("tx_bytes", 0) or 0),
                      "start_utc": session.get("start_utc"), "end_utc": session.get("end_utc")})
    # A real session has both an accepted HELLO and at least that frame
    # received; a bare flag or a candidate port can never satisfy this.
    verified = [item for item in items if item["hello_received"] and item["frames_received"] > 0]
    return {"verified_session": bool(verified), "verified_sessions": len(verified),
            "hello_received": bool(verified),
            "frames_received": sum(item["frames_received"] for item in verified),
            "rx_bytes": sum(item["rx_bytes"] for item in verified),
            "frames_sent": sum(item["frames_sent"] for item in verified),
            "tx_bytes": sum(item["tx_bytes"] for item in verified),
            "session_count": len(verified), "sessions": items}


def classify_usb_state(usb_summary: dict, sessions=None) -> str:
    """Classify a negative/positive USB diagnostic run from observed evidence."""
    session_state = build_session_state(sessions)
    if session_state["verified_session"]:
        return "verified_session"
    summary = usb_summary if isinstance(usb_summary, dict) else {}
    if summary.get("enabled") is False:
        return "usb_monitor_disabled"
    if int(summary.get("snapshots_ok") or 0) <= 0:
        return "monitor_unavailable"
    target = summary.get("target") or {}
    current = summary.get("current") or {}
    counts = summary.get("event_counts") or {}
    current_usb = current.get("usb_devices")
    current_failed = current.get("enum_failed_usb_devices")
    current_com = current.get("com_ports")
    if current_usb is None:
        current_usb = list(target.get("current_usb") or [])
    if current_failed is None:
        current_failed = [item for item in summary.get("usb_devices", []) if isinstance(item, dict) and enumeration_failure(item)[0]]
    if current_com is None:
        current_com = list(target.get("current_com") or [])
    observed_target = bool(target.get("instances_observed") or target.get("healthy_usb_seen") or target.get("enum_failed_observed") or
                           target.get("com_ports_observed") or target.get("current_usb") or target.get("current_com"))
    any_enum = int(summary.get("enum_failure_observations") or 0) > 0 or int(counts.get("enum_failure") or 0) > 0
    target_enum = bool(target.get("enum_failed_observed"))
    target_current_failed = any(item.get("is_target") for item in (current_failed or []) if isinstance(item, dict))
    target_healthy = bool(target.get("healthy_usb_seen"))
    target_com_ever = bool(target.get("com_ports_observed"))
    target_com_current = any(item.get("is_target") for item in (current_com or []) if isinstance(item, dict))
    non_target = summary.get("non_target") or {}
    non_activity = bool(non_target.get("arrivals_observed") or non_target.get("removals_observed") or
                        int(counts.get("arrival") or 0) > 0 or int(counts.get("removal") or 0) > 0)
    # A failed target is the strongest negative: a controller that never
    # enumerated cannot produce even an Unknown USB Device entry.
    if target_current_failed or target_enum:
        return "usb_arrived_but_enum_failed"
    if target_com_current or target_com_ever:
        return "com_present_no_protocol"
    if target_healthy or observed_target:
        return "enumerated_no_com"
    # With no healthy target or target COM evidence, a failed PnP node can be
    # the target after VID/PID loss (for example VID_0000/PID_0002).  Keep it
    # visible as an enumeration failure rather than reporting no USB activity.
    # Once a healthy target/COM is present, unrelated failures must not mask it.
    if any_enum:
        return "usb_arrived_but_enum_failed"
    if non_activity:
        return "non_target_usb_only"
    return "no_usb_event_seen"


def parse_preset_names(preset) -> list:
    """Resolve a --preset value (single name, comma list, full/staged/all)."""
    text = str(preset if preset is not None else DEFAULT_PRESET).strip().lower()
    if not text:
        text = DEFAULT_PRESET
    names = []
    for part in text.split(","):
        name = part.strip()
        if not name:
            continue
        if name == "auto":
            if len([p for p in text.split(",") if p.strip()]) != 1:
                raise ValueError("command preset 'auto' cannot be combined with stages")
            return ["auto"]
        if name in ("full", "staged", "all"):
            for group in STAGED_PRESET_ORDER:
                if group not in names:
                    names.append(group)
        elif name in COMMAND_PRESETS:
            if name not in names:
                names.append(name)
        else:
            raise ValueError("unknown command preset %r (choose from %s, full, staged, auto)" %
                             (name, ", ".join(COMMAND_PRESETS)))
    if not names:
        raise ValueError("empty command preset")
    return names


def build_command_plan(commands=None, preset=None, protocol=PROTO_VERSION) -> dict:
    """Build an ordered diagnostic command plan.

    ``commands='auto'`` keeps the historical pipelined burst exactly as in
    1.2.1 (v2: STATUS,REPORT; v3: V3_DEFAULT_COMMANDS).  Collector 1.3.0's
    default (``commands is None``) is the queued staged full preset: each
    group is one stage, appended in order inside the same accepted session.
    """
    proto = str(protocol or PROTO_VERSION)
    if commands is not None and preset is not None:
        raise ValueError("--commands and --preset/--stages are mutually exclusive")
    if commands is not None:
        text = str(commands).strip()
        low = text.lower()
        if low == "none" or not text:
            return {"mode": "none", "preset": "none", "protocol": proto, "stages": [],
                    "commands": [], "description": "no diagnostic commands"}
        if low == "auto":
            cmds = parse_commands(V3_DEFAULT_COMMANDS if proto == "3" else LEGACY_DEFAULT_COMMANDS)
            return {"mode": "legacy_pipelined", "preset": "auto", "protocol": proto,
                    "stages": [{"name": "legacy_auto", "commands": cmds}],
                    "commands": cmds,
                    "description": "collector 1.2.1 compatible pipelined burst (%s)" % low}
        cmds = parse_commands(text)
        if not cmds:
            return {"mode": "none", "preset": "none", "protocol": proto, "stages": [],
                    "commands": [], "description": "no diagnostic commands"}
        return {"mode": "queued", "preset": "custom", "protocol": proto,
                "stages": [{"name": "custom", "commands": cmds}], "commands": cmds,
                "description": "explicit command list, one at a time in order"}
    names = parse_preset_names(preset)
    if names == ["auto"]:
        return build_command_plan(commands="auto", preset=None, protocol=proto)
    stages = []
    all_cmds = []
    for name in names:
        group = list(COMMAND_PRESETS[name])
        stages.append({"name": name, "commands": group})
        all_cmds.extend(group)
    return {"mode": "queued", "preset": str(preset if preset is not None else DEFAULT_PRESET),
            "protocol": proto, "stages": stages, "commands": all_cmds,
            "description": "ordered staged command queue (%s)" % ",".join(names)}


def command_response_types(command: str) -> tuple:
    name = str(command or "").upper()
    return COMMAND_RESPONSES.get(name, (name,))


class CommandQueue:
    """Ordered diagnostic command queue with per-item result records.

    1.3.0 queued mode sends exactly one command at a time and never writes the
    next command before the current one produced a response or timed out.
    Legacy 'auto' mode records the historical pipelined burst per command
    without changing its wire timing.  Pure timing/accounting: the caller
    performs serial writes, so the same class is driven by a virtual clock in
    host tests and by time.monotonic() on a real session.
    """
    SCHEMA = COMMANDS_SCHEMA
    PERIODIC_HISTORY_LIMIT = 128

    def __init__(self, plan: dict, timeout: float = DEFAULT_COMMAND_TIMEOUT,
                 stage_interval: float = DEFAULT_STAGE_INTERVAL, on_record=None,
                 detail_timeout: float = DEFAULT_DETAIL_COMMAND_TIMEOUT,
                 detail_hard_timeout: float = DETAIL_COMMAND_HARD_TIMEOUT):
        self.plan = plan or {"mode": "none", "preset": "none", "stages": []}
        self.mode = self.plan.get("mode") or "none"
        self.preset = self.plan.get("preset")
        self.protocol = self.plan.get("protocol")
        self.description = self.plan.get("description")
        self.timeout_s = max(0.001, float(timeout))
        self.detail_timeout_s = max(self.timeout_s, float(detail_timeout))
        self.detail_hard_timeout_s = max(self.detail_timeout_s, float(detail_hard_timeout))
        self.detail_progress_events = 0
        self.stage_interval_s = max(0.0, float(stage_interval))
        self.on_record = on_record
        self.started_mono = None
        self.finished = False
        self.finished_mono = None
        self.finish_reason = None
        self.in_flight = None
        self.next_send_not_before = None
        self._prev_send_mono = None
        self.items = []
        self._next_item_index = 1
        self.periodic_items_dropped = 0
        self.stages = []
        for stage in (self.plan.get("stages") or []):
            st = {"name": stage.get("name"), "commands": list(stage.get("commands") or []),
                  "first_index": len(self.items) + 1, "begun": False,
                  "started_mono_s": None, "completed_mono_s": None,
                  "completed": False, "abandoned": False}
            idx = len(self.stages)
            self.stages.append(st)
            for cmd in st["commands"]:
                is_detail = str(cmd).upper() in P329_DETAIL_COMMANDS
                item_timeout_s = self.detail_timeout_s if is_detail else self.timeout_s
                self.items.append({
                    "_stage_idx": idx, "index": len(self.items) + 1,
                    "command": str(cmd).upper(), "stage": st["name"],
                    "sent": False, "sent_mono_s": None, "sent_utc": None,
                    "send_offset_ms": None, "interval_since_prev_send_ms": None,
                    "received": False, "received_mono_s": None, "received_utc": None,
                    "receive_offset_ms": None, "elapsed_ms": None, "waited_ms": None,
                    "timeout_ms": round(item_timeout_s * 1000.0, 3),
                    "timeout_s": item_timeout_s,
                    "timeout_policy": "detail_progress" if is_detail else "standard",
                    "deadline_mono_s": None, "hard_deadline_mono_s": None,
                    "progress_frames": 0, "progress_extensions": 0,
                    "last_progress_mono_s": None,
                    "timed_out": False, "result": "queued", "response_event": None,
                    "detail": None,
                    "expected_responses": list(command_response_types(cmd)),
                })
        for item in self.items:
            self._emit(item, "command_queued")
        self._next_item_index = len(self.items) + 1
        if self.items:
            self._emit_plan()

    def append_periodic(self, command, round_no, period_s):
        """Append one bounded periodic detail attempt after the initial sweep.

        Called by PeriodicDetailScheduler only when the queue is drained.  A
        periodic item has no preset stage, so it never changes the terminal
        accounting of the original stages.
        """
        if self.finished or self.mode != "queued":
            raise RuntimeError("periodic detail requires an active queued session")
        cmd = str(command).upper()
        while sum(1 for it in self.items if it.get("periodic")) >= self.PERIODIC_HISTORY_LIMIT:
            old = next((it for it in self.items if it.get("periodic")
                        and it.get("result") not in ("queued", "awaiting_response")), None)
            if old is None:
                break
            self.items.remove(old)
            self.periodic_items_dropped += 1
        item = {
            "_stage_idx": None, "index": self._next_item_index, "command": cmd,
            "stage": "periodic_detail", "periodic": True, "periodic_round": int(round_no),
            "period_seconds": float(period_s), "scheduled_due_mono_s": None,
            "sent": False, "sent_mono_s": None, "sent_utc": None,
            "send_offset_ms": None, "interval_since_prev_send_ms": None,
            "received": False, "received_mono_s": None, "received_utc": None,
            "receive_offset_ms": None, "elapsed_ms": None, "waited_ms": None,
            "timeout_ms": round(self.detail_timeout_s * 1000.0, 3),
            "timeout_s": self.detail_timeout_s, "timeout_policy": "detail_progress",
            "deadline_mono_s": None, "hard_deadline_mono_s": None,
            "progress_frames": 0, "progress_extensions": 0,
            "last_progress_mono_s": None, "timed_out": False, "result": "queued",
            "response_event": None, "detail": None,
            "expected_responses": list(command_response_types(cmd)),
        }
        self._next_item_index += 1
        self.items.append(item)
        self._emit(item, "periodic_queued")
        return item

    def _emit_plan(self):
        if self.on_record:
            try:
                self.on_record({"event": "command_plan", "mode": self.mode,
                                "preset": self.preset, "protocol": self.protocol,
                                "description": self.description,
                                "timeout_ms": round(self.timeout_s * 1000.0, 3),
                                "detail_command_timeout_ms": round(self.detail_timeout_s * 1000.0, 3),
                                "detail_command_hard_timeout_ms": round(self.detail_hard_timeout_s * 1000.0, 3),
                                "stage_interval_ms": round(self.stage_interval_s * 1000.0, 3),
                                "stages": [{"name": s["name"], "commands": s["commands"]}
                                           for s in self.stages]})
            except Exception:
                pass

    def _emit_stage(self, st, event, **extra):
        if not self.on_record:
            return
        rec = {"event": event, "stage": st["name"], "preset": self.preset, "mode": self.mode}
        rec.update(extra)
        try:
            self.on_record(rec)
        except Exception:
            pass

    def _emit(self, item, event, detail=None):
        if not self.on_record:
            return
        rec = {"event": event, "index": item["index"], "command": item["command"],
               "stage": item["stage"], "result": item["result"],
               "sent": item["sent"], "received": item["received"],
               "sent_utc": item["sent_utc"], "received_utc": item["received_utc"],
               "elapsed_ms": item["elapsed_ms"], "waited_ms": item["waited_ms"],
               "timeout_ms": item["timeout_ms"], "response_event": item["response_event"]}
        if item.get("periodic"):
            rec.update({"periodic": True, "periodic_round": item["periodic_round"],
                        "period_seconds": item["period_seconds"]})
        if detail is not None:
            rec["detail"] = detail
        try:
            self.on_record(rec)
        except Exception:
            pass

    def _stage_items(self, idx):
        st = self.stages[idx]
        return self.items[st["first_index"] - 1:st["first_index"] - 1 + len(st["commands"])]

    def _maybe_complete_stage(self, idx, now):
        if idx is None:
            return
        st = self.stages[idx]
        if st["completed"]:
            return
        items = self._stage_items(idx)
        if not items or not all(it["result"] in TERMINAL_COMMAND_RESULTS or it["result"] == "not_sent" for it in items):
            return
        st["completed"] = True
        st["completed_mono_s"] = float(now)
        responded = sum(1 for it in items if it["result"] == "response")
        timed_out = sum(1 for it in items if it["result"] == "timeout")
        unsupported = sum(1 for it in items if it["result"] == "unsupported")
        not_answered = len(items) - responded
        self._emit_stage(st, "stage_complete", responded=responded, timed_out=timed_out,
                         unsupported=unsupported,
                         not_answered=not_answered, total=len(items),
                         all_responded=bool(responded == len(items)),
                         elapsed_ms=round((float(now) - (st["started_mono_s"] if st["started_mono_s"] is not None else now)) * 1000.0, 3))
        if self.mode == "queued" and idx + 1 < len(self.stages):
            self.next_send_not_before = float(now) + self.stage_interval_s

    def static_send(self, now):
        """Return the next legacy burst item (all legacy items are sent at once)."""
        if self.mode == "legacy_pipelined":
            for it in self.items:
                if it["result"] == "queued":
                    return it
        return None

    def next_send(self, now):
        """Return the next item allowed to be written now (queued mode: at most one)."""
        if self.finished or self.mode != "queued":
            return None
        if self.in_flight is not None:
            return None
        item = next((it for it in self.items if it["result"] == "queued"), None)
        if item is None:
            return None
        if self.next_send_not_before is not None and float(now) + 1e-9 < self.next_send_not_before:
            return None
        return item

    def mark_sent(self, item, now):
        now = float(now)
        idx = item["_stage_idx"]
        if self.started_mono is None:
            self.started_mono = now
        if idx is not None and not self.stages[idx]["begun"]:
            st = self.stages[idx]
            st["begun"] = True
            st["started_mono_s"] = now
            planned_s = sum(it["timeout_s"] + self.stage_interval_s
                            for it in self._stage_items(idx))
            self._emit_stage(st, "stage_begin", commands=list(st["commands"]),
                             first_index=st["first_index"],
                             planned_duration_ms=round(planned_s * 1000.0, 3))
        item["sent"] = True
        item["sent_mono_s"] = now
        item["sent_utc"] = utc_now()
        item["deadline_mono_s"] = now + item["timeout_s"]
        item["hard_deadline_mono_s"] = now + (self.detail_hard_timeout_s
                                              if item["timeout_policy"] == "detail_progress"
                                              else item["timeout_s"])
        item["send_offset_ms"] = round((now - self.started_mono) * 1000.0, 3)
        if self._prev_send_mono is not None:
            item["interval_since_prev_send_ms"] = round((now - self._prev_send_mono) * 1000.0, 3)
        self._prev_send_mono = now
        item["result"] = "awaiting_response"
        if self.mode == "queued":
            self.in_flight = item
        self._emit(item, "command_sent")

    def note_detail_progress(self, command, now):
        """Extend a live detail command's deadline after validated progress.

        Only CRC/length-valid, previously unseen raw chunks (and accepted
        DECODED records / the initial META) are reported by DetailTracker.
        Duplicate, malformed, bad-CRC or unrelated frames never reach here.
        The extension is an idle window: every valid progress frame resets
        the deadline to now + the detail timeout, capped at an absolute
        DETAIL_COMMAND_HARD_TIMEOUT from the original send.  This keeps a
        large export on a slow PTY alive without allowing an endless trickle.
        """
        item = self.in_flight
        if (self.finished or self.mode != "queued" or item is None
                or item["result"] != "awaiting_response"
                or item.get("command") != str(command or "")):
            return False
        if item.get("timeout_policy") != "detail_progress":
            return False
        now = float(now)
        hard = item.get("hard_deadline_mono_s")
        if hard is None or now >= hard:
            return False
        new_deadline = min(now + self.detail_timeout_s, hard)
        old_deadline = item.get("deadline_mono_s")
        item["progress_frames"] += 1
        item["last_progress_mono_s"] = now
        if old_deadline is None or new_deadline > old_deadline + 1e-9:
            item["progress_extensions"] += 1
        item["deadline_mono_s"] = max(old_deadline or 0.0, new_deadline)
        self.detail_progress_events += 1
        return True

    def mark_write_failed(self, item, now, error):
        now = float(now)
        if item["sent_mono_s"] is None:
            if self.started_mono is None:
                self.started_mono = now
            item["sent"] = True
            item["sent_mono_s"] = now
            item["sent_utc"] = utc_now()
            item["send_offset_ms"] = round((now - self.started_mono) * 1000.0, 3)
            if self._prev_send_mono is not None:
                item["interval_since_prev_send_ms"] = round((now - self._prev_send_mono) * 1000.0, 3)
            self._prev_send_mono = now
        item["result"] = "write_failed"
        item["detail"] = str(error)[:300]
        if self.in_flight is item:
            self.in_flight = None
        self._emit(item, "command_write_failed", detail=item["detail"])
        self._maybe_complete_stage(item["_stage_idx"], now)

    def on_frame(self, frame_type, now, host_time=None, fields=None):
        """Resolve the single in-flight (or earliest legacy) matching command.

        P3-C.29: an explicit ``ERR code=UNSUPPORTED_COMMAND`` from an older
        init is a terminal per-command ``unsupported`` outcome.  It never
        aborts the stage: the next queued command is offered immediately and
        the stage still completes (but is not marked successful).
        """
        now = float(now)
        typ = str(frame_type or "")
        if not typ:
            return None
        if self.mode == "queued":
            candidates = [self.in_flight] if (self.in_flight is not None and self.in_flight["result"] == "awaiting_response") else []
        elif self.mode == "legacy_pipelined":
            candidates = [it for it in self.items if it["result"] == "awaiting_response"]
        else:
            return None
        if typ == "ERR":
            f = fields if isinstance(fields, dict) else {}
            code = str(f.get("code") or "")
            if code not in UNSUPPORTED_ERR_CODES:
                return None
            for item in candidates:
                item["received"] = False
                item["received_mono_s"] = now
                item["received_utc"] = utc_now()
                item["receive_offset_ms"] = round((now - (self.started_mono if self.started_mono is not None else now)) * 1000.0, 3)
                item["elapsed_ms"] = round(max(0.0, now - item["sent_mono_s"]) * 1000.0, 3)
                item["waited_ms"] = item["elapsed_ms"]
                item["result"] = "unsupported"
                item["timed_out"] = False
                item["response_event"] = "ERR"
                item["detail"] = "device replied ERR code=%s (old init without this command)" % (code or "UNSUPPORTED_COMMAND")
                if self.in_flight is item:
                    self.in_flight = None
                self._emit(item, "command_unsupported", detail=item["detail"])
                self._maybe_complete_stage(item["_stage_idx"], now)
                return item
            return None
        for item in candidates:
            if typ not in command_response_types(item["command"]):
                continue
            item["received"] = True
            item["received_mono_s"] = now
            item["received_utc"] = utc_now()
            item["receive_offset_ms"] = round((now - (self.started_mono if self.started_mono is not None else now)) * 1000.0, 3)
            item["elapsed_ms"] = round(max(0.0, now - item["sent_mono_s"]) * 1000.0, 3)
            item["waited_ms"] = item["elapsed_ms"]
            item["result"] = "response"
            item["timed_out"] = False
            item["response_event"] = typ
            if self.in_flight is item:
                self.in_flight = None
            self._emit(item, "command_response")
            self._maybe_complete_stage(item["_stage_idx"], now)
            return item
        return None

    def _timeout(self, item, now):
        now = float(now)
        item["result"] = "timeout"
        item["timed_out"] = True
        item["waited_ms"] = round(max(0.0, now - item["sent_mono_s"]) * 1000.0, 3)
        # No response was received; elapsed_ms is the observed wait until the
        # host classified the command as timed out (never a fabricated reply).
        item["elapsed_ms"] = item["waited_ms"]
        item["detail"] = "no matching response within %.3f ms" % item["timeout_ms"]
        if self.in_flight is item:
            self.in_flight = None
        self._emit(item, "command_timeout")
        self._maybe_complete_stage(item["_stage_idx"], now)

    def expire(self, now):
        """Classify in-flight commands whose response window elapsed as timeout."""
        if self.finished:
            return []
        now = float(now)
        expired = []
        if self.mode == "queued":
            it = self.in_flight
            if (it is not None and it["result"] == "awaiting_response"
                    and now + 1e-9 >= (it.get("deadline_mono_s")
                                       if it.get("deadline_mono_s") is not None
                                       else it["sent_mono_s"] + self.timeout_s)):
                self._timeout(it, now)
                expired.append(it)
        elif self.mode == "legacy_pipelined":
            for it in self.items:
                if (it["result"] == "awaiting_response"
                        and now + 1e-9 >= it["sent_mono_s"] + it["timeout_s"]):
                    self._timeout(it, now)
                    expired.append(it)
        return expired

    def finish(self, reason, now):
        """Freeze per-item outcomes when the session closes."""
        if self.finished:
            return self.status()
        now = float(now)
        reason = str(reason or "session_end")
        cancel_result = {
            "serial_error_disconnected": "cancelled_disconnect",
            "device_END_frame": "cancelled_session_end",
            "duration_reached": "cancelled_host_stopped",
            "max_session_duration": "cancelled_host_stopped",
            "host_stopped": "cancelled_host_stopped",
        }.get(reason, "cancelled_session_end")
        for item in self.items:
            if item["result"] == "awaiting_response":
                item["waited_ms"] = round(max(0.0, now - item["sent_mono_s"]) * 1000.0, 3)
                item["elapsed_ms"] = item["waited_ms"]
                if self.mode == "legacy_pipelined":
                    item["result"] = "no_response_before_close"
                else:
                    item["result"] = cancel_result
                item["detail"] = "session closed before response: %s" % reason
                self._emit(item, "command_cancelled", detail=item["detail"])
            elif item["result"] == "queued":
                item["result"] = "not_sent"
                item["detail"] = "session closed before command was sent: %s" % reason
                self._emit(item, "command_not_sent", detail=item["detail"])
        self.in_flight = None
        for idx, st in enumerate(self.stages):
            if not st["completed"]:
                st["abandoned"] = True
                st["completed"] = True
                st["completed_mono_s"] = now
                items = self._stage_items(idx)
                self._emit_stage(st, "stage_abandoned", responded=sum(1 for it in items if it["result"] == "response"),
                                 total=len(items), reason=reason)
        self.finished = True
        self.finished_mono = now
        self.finish_reason = reason
        return self.status()

    @staticmethod
    def _public(item):
        return {k: v for k, v in item.items() if not k.startswith("_")}

    def status(self) -> dict:
        items = self.items
        sent = [it for it in items if it["sent"]]
        responded = [it for it in items if it["result"] == "response"]
        timed_out = [it for it in items if it["result"] == "timeout"]
        unsupported = [it for it in items if it["result"] == "unsupported"]
        without = [it for it in sent if not it["received"]]
        last_success = responded[-1] if responded else None
        last_without = without[-1] if without else None
        last_any = sent[-1] if sent else None
        intervals = [it["interval_since_prev_send_ms"] for it in sent
                     if it["interval_since_prev_send_ms"] is not None]
        results = {}
        for it in items:
            results[it["result"]] = results.get(it["result"], 0) + 1
        stages_view = []
        for idx, st in enumerate(self.stages):
            sitems = self._stage_items(idx)
            stages_view.append({
                "name": st["name"], "commands": list(st["commands"]),
                "begun": st["begun"], "completed": st["completed"],
                "finished": st["completed"],
                "abandoned": st["abandoned"],
                "started_mono_s": st["started_mono_s"],
                "completed_mono_s": st["completed_mono_s"],
                "responded": sum(1 for it in sitems if it["result"] == "response"),
                "timed_out": sum(1 for it in sitems if it["result"] == "timeout"),
                "unsupported": sum(1 for it in sitems if it["result"] == "unsupported"),
                "total": len(sitems),
                "successful": bool(sitems and all(it["result"] == "response" for it in sitems)),
            })
        ok_stages = [st["name"] for st in stages_view if st["successful"]]
        all_terminal = bool(items) and all(it["result"] in TERMINAL_COMMAND_RESULTS or it["result"] == "not_sent" for it in items)
        return {
            "schema": self.SCHEMA,
            "mode": self.mode,
            "preset": self.preset,
            "protocol": self.protocol,
            "description": self.description,
            "command_timeout_s": self.timeout_s,
            "timeout_ms": round(self.timeout_s * 1000.0, 3),
            "detail_command_timeout_s": self.detail_timeout_s,
            "detail_command_hard_timeout_s": self.detail_hard_timeout_s,
            "periodic_history_limit": self.PERIODIC_HISTORY_LIMIT,
            "periodic_items_dropped": self.periodic_items_dropped,
            "periodic_items_retained": sum(1 for it in items if it.get("periodic")),
            "detail_progress_frames": self.detail_progress_events,
            "stage_interval_s": self.stage_interval_s,
            "started_mono_s": self.started_mono,
            "finished": self.finished,
            "finished_mono_s": self.finished_mono,
            "finish_reason": self.finish_reason,
            "completed": bool(all_terminal or (not items and self.finished)),
            "total": len(items),
            "sent_count": len(sent),
            "responded_count": len(responded),
            "timed_out_count": len(timed_out),
            "unsupported_count": len(unsupported),
            "without_response_count": len(without),
            "not_sent_count": sum(1 for it in items if it["result"] == "not_sent"),
            "awaiting_count": sum(1 for it in items if it["result"] == "awaiting_response"),
            "cancelled_count": sum(1 for it in items if it["result"].startswith("cancelled_") or it["result"] == "no_response_before_close"),
            "write_failed_count": sum(1 for it in items if it["result"] == "write_failed"),
            "results": results,
            "timeout_classification": {
                "response": len(responded), "timeout": len(timed_out),
                "cancelled": sum(1 for it in items if it["result"].startswith("cancelled_") or it["result"] == "no_response_before_close"),
                "write_failed": sum(1 for it in items if it["result"] == "write_failed"),
                "not_sent": sum(1 for it in items if it["result"] == "not_sent"),
                "unsupported": len(unsupported),
            },
            "command_interval_ms": ({
                "min": min(intervals), "max": max(intervals),
                "avg": round(sum(intervals) / len(intervals), 3), "count": len(intervals),
                "configured_timeout_ms": round(self.timeout_s * 1000.0, 3),
                "stage_interval_ms": round(self.stage_interval_s * 1000.0, 3),
            } if intervals else None),
            "last_successful_command": self._public(last_success) if last_success else None,
            "last_successful_stage": last_success["stage"] if last_success else None,
            "last_successful_stage_command_counts": {
                "last_completed_ok_stage": ok_stages[-1] if ok_stages else None,
                "stages_ok": ok_stages,
            },
            "last_sent_without_response": self._public(last_without) if last_without else None,
            "last_command": self._public(last_any) if last_any else None,
            "stages": stages_view,
            "commands": [self._public(it) for it in items],
        }


class KeepalivePolicy:
    """Host keepalive scheduler for one already-authenticated CDC session.

    After HELLO acceptance, before and independently of device traffic, emit a
    single read-only ``PING`` on the same already-open COM session every
    ``interval`` seconds on the monotonic clock.  It never sends HELLO again,
    never reopens the port, and a reconnect always creates a new policy after
    a fresh HELLO identity check.  This class is pure timing/accounting so it
    can be verified with a virtual clock.
    """
    SCHEMA = "begonia-usbdiag-keepalive/1"

    def __init__(self, interval: float = DEFAULT_PING_INTERVAL,
                 pong_timeout: float = DEFAULT_PONG_TIMEOUT,
                 enabled: bool = True):
        self.interval = max(0.05, float(interval))
        self.pong_timeout = max(0.05, float(pong_timeout))
        self.enabled = bool(enabled)
        self.started = None
        self.next_ping_at = None
        self.pings_sent = 0
        self.ping_write_failures = 0
        self.pongs_received = 0
        self.pongs_ok = 0
        self.pongs_late = 0
        self.unsolicited_pongs = 0
        self.pong_timeouts = 0
        self.busy_deferrals = 0
        self.deferred_busy_s = 0.0
        self.last_ping_at = None
        self.pending_ping_at = None
        self.last_rtt_ms = None
        self.max_rtt_ms = None
        self._rtt_total_ms = 0.0
        self.last_pong_ok_at = None

    def start(self, now: float) -> None:
        self.started = float(now)
        # First keepalive PING is due one full interval after HELLO acceptance.
        self.next_ping_at = (self.started + self.interval) if self.enabled else None

    def take_ping(self, now: float) -> bool:
        if self.started is None or not self.enabled:
            return False
        now = float(now)
        if self.next_ping_at is None or now + 1e-9 < self.next_ping_at:
            return False
        self.pings_sent += 1
        self.last_ping_at = now
        self.pending_ping_at = now
        # Monotonic fixed-rate schedule, but never burst a backlog: after a
        # paused process we send one PING now and schedule the next +interval.
        self.next_ping_at = now + self.interval
        return True

    def expire_pong(self, now: float) -> bool:
        if self.pending_ping_at is None:
            return False
        now = float(now)
        if now - self.pending_ping_at <= self.pong_timeout + 1e-9:
            return False
        self.pending_ping_at = None
        self.pong_timeouts += 1
        return True

    def defer_pending_while_busy(self, now: float) -> float:
        """Do not age a pending PONG deadline while the device is busy.

        The diagnostic MCU serves the command transport synchronously: while
        it emits a multi-frame command response (or a long legacy reply) it
        cannot read the next PING.  A PONG may therefore still be sitting
        behind data already sent for that command.  The collector suspends
        the pending-PONG countdown during host-observed command activity;
        the PONG is then judged against its full timeout once the device is
        idle again.  Returns the monotonic seconds deferred in this call.
        """
        if self.pending_ping_at is None:
            return 0.0
        now = float(now)
        delta = max(0.0, now - self.pending_ping_at) if self.pending_ping_at is not None else 0.0
        # pending_ping_at was already moved forward on the previous busy
        # iteration, so delta is only the time since that last hold; add it
        # to the diagnostic total without ever letting the deadline expire.
        if delta > 0.0:
            self.deferred_busy_s += delta
        self.busy_deferrals += 1
        self.pending_ping_at = now
        return delta

    def on_pong(self, now: float) -> tuple[str, float | None]:
        self.pongs_received += 1
        now = float(now)
        if self.last_ping_at is None:
            self.unsolicited_pongs += 1
            return "unsolicited", None
        rtt = round(max(0.0, (now - self.last_ping_at) * 1000.0), 3)
        if (self.pending_ping_at is not None and
                now - self.pending_ping_at <= self.pong_timeout + 1e-9):
            self.pending_ping_at = None
            self.pongs_ok += 1
            self.last_rtt_ms = rtt
            self._rtt_total_ms += rtt
            if self.max_rtt_ms is None or rtt > self.max_rtt_ms:
                self.max_rtt_ms = rtt
            self.last_pong_ok_at = now
            return "ok", rtt
        self.pongs_late += 1
        self.last_rtt_ms = rtt
        return "late", rtt

    def on_ping_write_failed(self) -> None:
        self.ping_write_failures += 1
        self.pending_ping_at = None
        self.last_ping_at = None

    def status(self) -> dict:
        avg = round(self._rtt_total_ms / self.pongs_ok, 3) if self.pongs_ok else None
        return {
            "schema": self.SCHEMA,
            "enabled": self.enabled,
            "command": "PING",
            "interval_s": self.interval,
            "pong_timeout_s": self.pong_timeout,
            "started_mono_s": self.started,
            "last_pong_ok_mono_s": self.last_pong_ok_at,
            "last_pong_ok_since_start_ms": (
                round((self.last_pong_ok_at - self.started) * 1000.0, 3)
                if self.last_pong_ok_at is not None and self.started is not None else None),
            "last_ping_mono_s": self.last_ping_at,
            "pending_ping": self.pending_ping_at is not None,
            "pings_sent": self.pings_sent,
            "ping_write_failures": self.ping_write_failures,
            "pongs_received": self.pongs_received,
            "pongs_ok": self.pongs_ok,
            "pongs_late": self.pongs_late,
            "unsolicited_pongs": self.unsolicited_pongs,
            "pong_timeouts": self.pong_timeouts,
            "busy_deferrals": self.busy_deferrals,
            "deferred_busy_s": round(self.deferred_busy_s, 3),
            "last_rtt_ms": self.last_rtt_ms,
            "max_rtt_ms": self.max_rtt_ms,
            "avg_rtt_ms": avg,
        }


class SessionWriter:
    """Per-connection evidence writer. Data is not persisted until HELLO validates."""
    def __init__(self, run_root: Path, session_no: int, port: str, baud: int,
                 simulated: bool = False):
        self.run_root = run_root
        self.session_no = session_no
        self.port = port
        self.baud = baud
        self.simulated = bool(simulated)
        # P3-C.29 additive detail telemetry (in-memory bounded reassembly;
        # persisted only after HELLO acceptance along with the raw evidence).
        self.detail = P329DetailTracker(simulated=self.simulated)
        self.detail_periodic: PeriodicDetailScheduler | None = None
        self._telemetry_dirty = False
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
        self._rx_bytes = 0
        self._tx_bytes = 0
        self._frames_sent = 0
        self.counts = collections.Counter()
        self.crc_errors = 0
        self.bad_frames = 0
        self._rx_session_id = None
        self._preamble_sid = None
        self._rx_errors = collections.Counter()
        self._rx_suffixes = collections.Counter()
        # P3-C.31: only an unterminated, plausible B3 prefix at the terminal
        # boundary is accounted here. It is never a validated/decoded frame.
        self.terminal_partial_frames = 0
        self._terminal_tail_boundary: dict | None = None
        self._terminal_unclassified_tail_bytes = 0
        self._terminal_drain: dict | None = None
        self._terminal_boundary_doc: dict | None = None
        self.dropped_frames = 0
        self.v3_frames = 0
        self.last_v3_seq = None
        self.end_event: dict | None = None
        self.hello_fields: dict = {}
        self.hello_challenges = 0
        self.challenge = HELLO_CHALLENGE
        self.fresh_reason = None
        self._cold = bytearray()
        self._cold_draining = False
        self._cold_oversize = 0
        self._cold_bytes = 0
        self._cold_lines = 0
        self._cold_hash = hashlib.sha256()
        self.hello_challenge_bytes = 0
        self.first_rx_utc: str | None = None
        self.hello_utc: str | None = None
        self.preamble_frames = 0
        self.preamble_bytes = 0
        self.preamble_types: collections.Counter = collections.Counter()
        self.preamble_replayed = 0
        self.handshake_events: list[dict] = []
        self._files = {}
        self._writers = {}
        self.keepalive = None
        self.keepalive_last_pong_ok_utc: str | None = None
        self.keepalive_last_ping_utc: str | None = None
        self.last_rx_mono: float | None = None
        self.last_valid_frame_mono: float | None = None
        self.last_valid_frame_seq = 0
        self.valid_frame_count = 0
        self.max_rx_gap_ms: float | None = None
        # Collector 1.3.0: command queue, active connected duration, reboot evidence.
        self.mode: str | None = None
        self.command_queue: CommandQueue | None = None
        self.accepted_mono: float | None = None
        self.connected_utc: str | None = None
        self.disconnected_mono: float | None = None
        self.final_summary: dict | None = None
        self.last_event_utc: str | None = None
        self.last_event_type: str | None = None
        self._first_uptime_ms: int | None = None
        self._last_uptime_ms: int | None = None
        self._last_uptime_utc: str | None = None
        self._boot_tokens: dict = {}
        self._boot_token_changes: list = []
        self._first_log_seq: int | None = None
        self._max_log_seq: int | None = None
        self._log_seq_resets: list = []
        self._hello_log_seq: int | None = self._as_int(self.hello_fields.get("log_seq") if isinstance(self.hello_fields, dict) else None)

    @staticmethod
    def _as_int(value):
        try:
            if value is None or isinstance(value, bool):
                return None
            text = str(value).strip()
            if not text or text in ("?", "-", "n/a"):
                return None
            return int(text, 0)
        except (TypeError, ValueError):
            return None

    def boot_evidence_status(self) -> dict:
        return {
            "first_uptime_ms": self._first_uptime_ms,
            "last_uptime_ms": self._last_uptime_ms,
            "last_uptime_utc": self._last_uptime_utc,
            "uptime_went_backwards": bool(self._first_uptime_ms is not None and
                                          self._last_uptime_ms is not None and
                                          self._last_uptime_ms < self._first_uptime_ms),
            "hello_log_seq": self._hello_log_seq,
            "first_log_seq": self._first_log_seq,
            "max_log_seq": self._max_log_seq,
            "log_seq_resets": list(self._log_seq_resets)[-8:],
            "boot_tokens": dict(self._boot_tokens),
            "boot_token_changes": list(self._boot_token_changes)[-8:],
        }

    def _note_evidence(self, typ: str, fields: dict) -> None:
        """Track only observed device identity/uptime evidence (never invented)."""
        f = fields if isinstance(fields, dict) else {}
        up = self._as_int(f.get("uptime_ms"))
        if up is None and typ in ("UPTIME", "HEARTBEAT", "STATUS"):
            sec = self._as_int(f.get("system_uptime_s"))
            if sec is not None:
                up = sec * 1000
        if up is not None:
            if self._first_uptime_ms is None:
                self._first_uptime_ms = up
            self._last_uptime_ms = up
            self._last_uptime_utc = utc_now()
        for key in BOOT_TOKEN_FIELDS:
            val = f.get(key)
            if val is None or val == "":
                continue
            val = str(val)
            if key not in self._boot_tokens:
                self._boot_tokens[key] = val
            elif self._boot_tokens[key] != val:
                self._boot_token_changes.append({"field": key, "from": self._boot_tokens[key],
                                                 "to": val, "event": typ})
                self._boot_tokens[key] = val
        seq = self._as_int(f.get("log_seq"))
        if seq is not None:
            if self._first_log_seq is None:
                self._first_log_seq = seq
            if self._max_log_seq is not None and seq < self._max_log_seq:
                self._log_seq_resets.append({"previous_max": self._max_log_seq, "observed": seq, "event": typ})
            if self._max_log_seq is None or seq > self._max_log_seq:
                self._max_log_seq = seq

    def note_command(self, record: dict) -> dict:
        """Append one host-side command queue accounting record."""
        rec = {"host_time": utc_now(),
               "host_mono_ms": round((time.monotonic() - self.t0) * 1000.0, 3),
               "session": self.session_no, "port": self.port}
        rec.update(record)
        fh = self._files.get("commands")
        if fh is not None and not fh.closed:
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
        return rec

    def arm_command_queue(self, plan: dict, timeout: float = DEFAULT_COMMAND_TIMEOUT,
                          stage_interval: float = DEFAULT_STAGE_INTERVAL,
                          detail_timeout: float = DEFAULT_DETAIL_COMMAND_TIMEOUT,
                          detail_hard_timeout: float = DETAIL_COMMAND_HARD_TIMEOUT,
                          periodic_config: dict | None = None) -> CommandQueue:
        """Attach the collector 1.3.0 ordered command queue to this session."""
        self.command_queue = CommandQueue(plan, timeout=timeout, stage_interval=stage_interval,
                                          on_record=self.note_command,
                                          detail_timeout=detail_timeout,
                                          detail_hard_timeout=detail_hard_timeout)
        if periodic_config is not None:
            self.detail_periodic = PeriodicDetailScheduler(
                periodic_config, self.accepted_mono if self.accepted_mono is not None else time.monotonic(),
                self.connected_utc)
        return self.command_queue

    def note_keepalive(self, event: str, **fields) -> dict:
        """Append one host-side keepalive accounting record (never device noise)."""
        rec = {"host_time": utc_now(),
               "host_mono_ms": round((time.monotonic() - self.t0) * 1000.0, 3),
               "event": event}
        rec.update(fields)
        if event == "ping_sent":
            self.keepalive_last_ping_utc = rec["host_time"]
        fh = self._files.get("keepalive")
        if fh is not None and not fh.closed:
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
        return rec

    def note_handshake(self, event: str, **fields) -> dict:
        rec = {"host_time": utc_now(),
               "host_mono_ms": round((time.monotonic() - self.t0) * 1000.0, 3),
               "event": event}
        rec.update(fields)
        self.handshake_events.append(rec)
        return rec

    def require_fresh_hello(self):
        # A correlation tag, not a credential. Retries on one open share it.
        if self.first_rx_utc or self.hello_challenges or self.fresh_reason:
            raise ValueError('fresh HELLO must be configured before I/O')
        tag = os.urandom(16).hex()
        self.challenge = ('\nHELLO ' + tag + '\n').encode('ascii')
        self.fresh_reason = 'cmd_hello_' + tag

    def note_challenge(self, attempt: int) -> None:
        self.hello_challenges += 1
        self.hello_challenge_bytes += len(self.challenge)
        self.note_handshake("hello_challenge_sent", attempt=attempt,
                            bytes=len(self.challenge), command="HELLO")

    def handshake_status(self) -> dict:
        return {
            "hello_received": self.accepted,
            "first_rx_utc": self.first_rx_utc,
            "hello_utc": self.hello_utc,
            "hello_mono_s": self.accepted_mono,
            "hello_challenges": self.hello_challenges,
            "hello_challenge_bytes": self.hello_challenge_bytes,
            "preamble_frames": self.preamble_frames,
            "preamble_bytes": self.preamble_bytes,
            "preamble_types": dict(sorted(self.preamble_types.items())),
            "preamble_replayed": self.preamble_replayed,
            "preamble_dropped": self._cold_lines,
            "oversize_preamble_started": self._cold_oversize,
            "draining_oversize_preamble": self._cold_draining,
            "fresh_hello_required": bool(self.fresh_reason),
            "quarantined_bytes": self._cold_bytes,
            "quarantined_sha256": self._cold_hash.hexdigest() if self._cold_bytes else None,
            "pending_boundary_bytes": len(self._cold),
            "events": list(self.handshake_events),
        }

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
        self._files["keepalive"] = open(self.tmp_dir / "keepalive.jsonl", "w", encoding="utf-8", newline="\n")
        self._files["commands"] = open(self.tmp_dir / "commands.jsonl", "w", encoding="utf-8", newline="\n")
        self._files["telemetry"] = open(self.tmp_dir / "telemetry.jsonl", "w", encoding="utf-8", newline="\n")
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
        self._tx_bytes += len(data)
        self._frames_sent += 1
        host = self._host_fields()
        self._raw_chunk("tx", data, host)
        if self.accepted:
            self._flush_chunks([self._pending_chunks.pop()])
        if command in P329_DETAIL_COMMANDS:
            if self.detail.expect(command) and self.accepted:
                self._write_telemetry_update()

    def telemetry_status(self) -> dict:
        """P3-C.29 derived diagnostic domain telemetry (never raw evidence)."""
        doc = self.detail.telemetry(simulated=bool(self.simulated or self.detail.simulated))
        if self.detail_periodic is not None:
            doc["periodic_detail"] = self.detail_periodic.status(time.monotonic())
        return doc

    def periodic_status(self, now=None) -> dict | None:
        if self.detail_periodic is None:
            return None
        return self.detail_periodic.status(time.monotonic() if now is None else now)

    def _write_telemetry_update(self) -> None:
        self._telemetry_dirty = True
        fh = self._files.get("telemetry")
        if fh is not None and not fh.closed:
            rec = {"host_time": utc_now(),
                   "host_mono_ms": round((time.monotonic() - self.t0) * 1000.0, 3),
                   "session": self.session_no,
                   "telemetry": self.telemetry_status()}
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()

    def _flush_chunks(self, chunks: list[dict]) -> None:
        for rec in chunks:
            self._files["chunks"].write(json.dumps(rec, separators=(",", ":")) + "\n")
        self._files["chunks"].flush()

    def _fresh_boundary(self, data):
        # Never splice a suffix into a valid frame. Quarantine ends only at a
        # whole, terminated, CRC-checked response to this open's challenge.
        pos = 0
        while pos < len(data):
            end = data.find(b'\n', pos)
            stop = len(data) if end < 0 else end + 1
            if self._cold_draining or len(self._cold) + stop - pos > 9000:
                # One stale record can span many reads. Hash it in place and
                # resume only AFTER LF; even a matching suffix is not a HELLO.
                if not self._cold_draining:
                    self._cold_oversize += 1
                    self._cold_draining = True
                    self._cold_hash.update(self._cold)
                    self._cold_bytes += len(self._cold)
                    self._cold.clear()
                self._cold_hash.update(memoryview(data)[pos:stop])
                self._cold_bytes += stop - pos
                pos = stop
                if end >= 0:
                    self._cold_lines += 1
                    self._cold_draining = False
                if self._cold_lines > MAX_PREAMBLE_FRAMES or self._cold_bytes > MAX_PREAMBLE_BYTES:
                    raise IdentityError('fresh_preamble_limit', 'BAD_FRAME', self._cold_bytes)
                continue
            self._cold.extend(data[pos:stop])
            pos = stop
            if end < 0:
                break
            line = bytes(self._cold)
            self._cold.clear()
            if line.startswith(b'B3|3|') and line.isascii() and b'\r' not in line:
                parsed = parse_protocol_line(line[:-1].decode('ascii'))
                h = parsed.get('v3', {})
                if parsed['type'] == 'HELLO' and h.get('crc_ok'):
                    ok, why = validate_hello(parsed)
                    if not ok:
                        raise IdentityError(why, 'HELLO', len(line))
                    if self.hello_challenges and parsed['fields'].get('reason') == self.fresh_reason:
                        payload = base64.b64decode(line[:-1].split(b'|', 8)[8], validate=True)
                        keys = [x.split(b'=',1)[0] for x in payload.split()[2:]]
                        if not (re.fullmatch('[0-9a-f]{8}', h['session_id']) and
                                int(h['session_id'], 16) and re.fullmatch('[1-9][0-9]{0,19}', h['seq']) and
                                re.fullmatch('[0-9]{1,20}', h['timestamp_ms']) and
                                payload.startswith(b'BEGONIA-DIAG HELLO ') and payload.endswith(b'\n') and
                                payload.count(b'\n') == 1 and all(32 <= c < 127 for c in payload[:-1]) and
                                not parsed.get('malformed_tail') and len(keys) == len(set(keys))):
                            raise IdentityError('fresh_header_invalid', 'HELLO', len(line))
                        return line + data[pos:]
            self._cold_hash.update(line)
            self._cold_lines += 1
            self._cold_bytes += len(line)
            if self._cold_lines > MAX_PREAMBLE_FRAMES or self._cold_bytes > MAX_PREAMBLE_BYTES:
                raise IdentityError('fresh_preamble_limit', 'BAD_FRAME', self._cold_bytes)
        return b''

    def fresh_rx_stalled(self, now: float) -> bool:
        # A fresh-HELLO device emits 1 Hz heartbeats. After ttyGS reopens,
        # its challenge gate stays silent until we open a new session.
        # Never splice a new handshake onto an incomplete detail transfer.
        return bool(self.accepted and self.fresh_reason and self.last_valid_frame_mono is not None
                    and now - self.last_valid_frame_mono >= FRESH_FRAME_LIMIT_S)

    def _note_valid_frame(self, parsed, line_bytes, terminated):
        # Liveness is narrower than event logging. Use the arrival of the
        # terminating chunk, not the time spent decoding or flushing a backlog.
        h = parsed.get('v3')
        if not (self.fresh_reason and self.accepted and terminated and h and
                h.get('crc_ok') is True and not h.get('error') and
                parsed['type'] not in ('BAD_FRAME', 'UNPARSED') and not parsed.get('malformed_tail') and
                h['session_id'] == self._rx_session_id and line_bytes.isascii() and b'\r' not in line_bytes and
                re.fullmatch('[1-9][0-9]{0,19}', h['seq']) and
                re.fullmatch('[0-9]{1,20}', h['timestamp_ms'])):
            return
        seq = int(h['seq'])
        if seq <= self.last_valid_frame_seq:
            return
        payload = base64.b64decode(line_bytes[:-1].split(b'|', 8)[8], validate=True)
        if not payload.endswith(b'\n') or payload.count(b'\n') != 1 or b'\r' in payload:
            return
        self.last_valid_frame_mono = self.last_rx_mono
        self.last_valid_frame_seq = seq
        self.valid_frame_count += 1

    def feed(self, data: bytes) -> None:
        if not data:
            return
        if self.first_rx_utc is None:
            self.first_rx_utc = utc_now()
        if self.fresh_reason and not self.accepted:
            data = self._fresh_boundary(data)
            if not data:
                return
        now_mono = time.monotonic()
        if self.last_rx_mono is not None:
            gap_ms = round((now_mono - self.last_rx_mono) * 1000.0, 3)
            if self.max_rx_gap_ms is None or gap_ms > self.max_rx_gap_ms:
                self.max_rx_gap_ms = gap_ms
        self.last_rx_mono = now_mono
        self._rx_bytes += len(data)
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
        # Once B3 has been negotiated, unframed text, another session's
        # traffic and EOF-only candidates cannot complete a command or END.
        if self.accepted and parsed['type'] not in ('BAD_FRAME', 'UNPARSED'):
            error = None
            if self._rx_session_id is not None:
                if not terminated:
                    error = 'missing_line_terminator'
                elif not parsed.get('v3'):
                    # Mixed-version peers can return legacy diagnostics or ERR.
                    if (parsed['type'] == 'ERR' or
                            (parsed['type'] in LEGACY_DIAG_TYPES and
                             parsed['fields'].get('proto') == '2' and
                             parsed['fields'].get('readonly') == '1')) and 'B3|' not in decoded:
                        self._emit(parsed, line_bytes, self._host_fields(), terminated)
                        return
                    error = 'unframed_in_b3_session'
                elif parsed['v3']['session_id'] != self._rx_session_id:
                    error = 'b3_session_mismatch'
            elif not terminated and parsed['type'] == 'END':
                error = 'missing_line_terminator'
            if error:
                parsed = {'type': 'UNPARSED', 'raw': parsed['raw'], 'fields': {}, 'error': error}
        host = self._host_fields()
        if parsed.get("type") == "BAD_FRAME":
            if not self.accepted:
                raise IdentityError(parsed.get("v3_error", "bad_frame"), "BAD_FRAME", len(line_bytes))
            self._emit(parsed, line_bytes, host, terminated)
            return
        if not self.accepted:
            if not decoded.strip():
                return
            # A valid HELLO is the identity gate. Because Windows may have
            # opened the ACM port before the collector, the device can have
            # emitted periodic HEARTBEAT/STATUS/LOG frames before our HELLO
            # challenge is answered. Hold those known v2 frames in memory
            # (never persisted) until a valid HELLO arrives or the handshake
            # times out. Unknown/foreign protocol lines still fail immediately.
            ok, reason = validate_hello(parsed)
            sid = parsed.get('v3', {}).get('session_id')
            if self._preamble_sid is not None and sid != self._preamble_sid:
                raise IdentityError('preamble_session_mismatch', parsed['type'], len(line_bytes))
            if ok:
                self.hello_fields = dict(parsed["fields"])
                self._rx_session_id = parsed.get('v3', {}).get('session_id')
                self._accept()
                self._emit(parsed, line_bytes, host, terminated)
                return
            # A late ACM open may catch the end of the boot log replay.
            # This marker is not identity: require a framed, CRC-checked
            # record and a subsequent HELLO from the same B3 session.
            replay_done = (parsed['type'] == 'LOG_REPLAY_DONE' and terminated and
                           sid is not None and parsed['v3'].get('crc_ok') is True)
            if parsed.get("type") in PREAMBLE_FRAME_TYPES or replay_done:
                if sid is not None:
                    self._preamble_sid = sid
                if (len(self._pending_events) >= MAX_PREAMBLE_FRAMES or
                        len(self._pending_raw) >= MAX_PREAMBLE_BYTES):
                    raise IdentityError("preamble_limit_exceeded", parsed["type"], len(line_bytes))
                self.preamble_frames += 1
                self.preamble_bytes += len(line_bytes)
                self.preamble_types[parsed["type"]] += 1
                self._emit(parsed, line_bytes, host, terminated)
                return
            raise IdentityError(reason, parsed["type"], len(line_bytes))
        self._emit(parsed, line_bytes, host, terminated)

    def _accept(self) -> None:
        self._open()
        self.accepted = True
        self.accepted_mono = time.monotonic()
        self.connected_utc = utc_now()
        self.hello_utc = utc_now()
        hello = self.hello_fields if isinstance(self.hello_fields, dict) else {}
        if (str(hello.get("simulated", "")).lower() in ("1", "true", "yes", "simulated")
                or str(hello.get("evidence_class", "")).upper() == "SIMULATED"):
            self.simulated = True
            self.detail.simulated = True
        self._hello_log_seq = self._as_int(hello.get("log_seq"))
        for key in BOOT_TOKEN_FIELDS:
            if hello.get(key) not in (None, ""):
                self._boot_tokens[key] = str(hello.get(key))
        self.preamble_replayed = len(self._pending_events)
        self.note_handshake("hello_accepted",
                            proto=self.hello_fields.get("proto"),
                            version=self.hello_fields.get("version"),
                            preamble_frames_replayed=self.preamble_replayed,
                            hello_mono_s=self.accepted_mono)
        self._flush_chunks(self._pending_chunks)
        self._pending_chunks.clear()
        # Replay any known v2 preamble frames that arrived before HELLO.
        # They were held in memory only, so nothing untrusted was persisted.
        for ev in self._pending_events:
            self._write_event(ev)
        self._pending_events.clear()

    def _emit(self, parsed: dict, line_bytes: bytes, host: dict, terminated: bool) -> None:
        self._note_valid_frame(parsed, line_bytes, terminated)
        event_type = parsed["type"]
        tail_meta = None
        if event_type == "BAD_FRAME" and not terminated:
            tail_meta = classify_unterminated_b3_tail(line_bytes)
            if tail_meta is not None:
                event_type = "TERMINAL_PARTIAL_FRAME"
                self._terminal_tail_boundary = copy.deepcopy(tail_meta)
        self._line_no += 1
        self.counts[event_type] += 1
        if self.accepted and parsed["type"] == "PONG" and self.keepalive is not None:
            outcome, rtt = self.keepalive.on_pong(time.monotonic())
            if outcome == "ok":
                self.keepalive_last_pong_ok_utc = utc_now()
                self.note_keepalive("pong_ok", rtt_ms=rtt, pings_ok=self.keepalive.pongs_ok)
            elif outcome == "late":
                self.note_keepalive("pong_late", rtt_ms=rtt, timeouts_total=self.keepalive.pong_timeouts)
            else:
                self.note_keepalive("pong_unsolicited", pongs_received=self.keepalive.pongs_received)
        if tail_meta is not None:
            # Not a frame: do not increment v3_frames, drop accounting, CRC or
            # bad_frames. The naive complete-line parser outcome is retained
            # only as provenance saying why this prefix could not be decoded.
            self.terminal_partial_frames += 1
        elif parsed["type"] == "BAD_FRAME":
            self.crc_errors += 1
            self.bad_frames += 1
        elif parsed.get("v3"):
            self.v3_frames += 1
            try:
                seq = int(parsed["v3"].get("seq", ""))
            except (TypeError, ValueError):
                seq = None
            if seq is not None:
                if self.last_v3_seq is not None and seq > self.last_v3_seq + 1:
                    self.dropped_frames += seq - self.last_v3_seq - 1
                if self.last_v3_seq is None or seq > self.last_v3_seq:
                    self.last_v3_seq = seq
        ev = {"host_time": host["host_time"], "host_unix_ms": host["host_unix_ms"],
              "host_mono_ms": host["host_mono_ms"], "session": self.session_no,
              "port": self.port, "line_no": self._line_no, "event": event_type,
              "raw": parsed["raw"],
              "fields": dict(tail_meta) if tail_meta is not None else parsed["fields"],
              "protocol": 3 if tail_meta is not None else parsed.get("protocol", 2)}
        if tail_meta is not None:
            ev["terminal_boundary"] = copy.deepcopy(tail_meta)
            ev["strict_parse_outcome_if_complete"] = {
                "result": "BAD_FRAME", "error": parsed.get("v3_error"),
                "meaning": "expected for an incomplete line; not counted as corruption",
            }
        elif parsed.get("v3"):
            ev["frame"] = parsed["v3"]
        if parsed["type"] == "BAD_FRAME" and parsed.get("v3_error"):
            ev["v3_error"] = parsed["v3_error"]
        if event_type in ('BAD_FRAME', 'UNPARSED'):
            issue = classify_rx_error(line_bytes, parsed, self._rx_session_id, self.hello_fields)
            issue['raw_offset'] = self._rx_bytes - len(self._buf) - len(line_bytes)
            ev['rx_error'] = issue
            self._rx_errors[issue['reason']] += 1
            if 'suffix_status' in issue:
                self._rx_suffixes[issue['suffix_status']] += 1
        if not terminated:
            ev["partial_at_eof"] = True
        if parsed.get("malformed_tail"):
            ev["malformed_tail"] = True
        if event_type == "END":
            self.end_event = ev
        detail_changed = bool(self.detail.ingest(parsed, ev))
        if self.accepted:
            # A preamble and HELLO can share a read. Never clear the pending
            # stream before identity acceptance, even across multiple lines.
            if self._pending_raw:
                self._files["raw"].write(self._pending_raw)
                self._pending_raw.clear()
            self._flush_chunks(self._pending_chunks)
            self._pending_chunks.clear()
            self._write_event(ev)
            self.last_event_utc = ev["host_time"]
            self.last_event_type = ev["event"]
            self._note_evidence(ev["event"], ev["fields"])
            if (ev["event"] == "ERR"
                    and str((ev.get("fields") or {}).get("code") or "") in UNSUPPORTED_ERR_CODES
                    and self.command_queue is not None):
                inflight = self.command_queue.in_flight
                if inflight is not None and self.detail.mark_unsupported(
                        inflight.get("command"), str((ev.get("fields") or {}).get("code")),
                        ev.get("raw")):
                    detail_changed = True
            if self.command_queue is not None:
                if (detail_changed and self.detail.last_progress
                        and self.command_queue.note_detail_progress(
                            self.detail.last_progress, time.monotonic())):
                    pass  # deadline extension is accounted on the queue item
                self.command_queue.on_frame(ev["event"], time.monotonic(), ev["host_time"],
                                            fields=ev["fields"])
            # Per-DECODED records can arrive hundreds of times for one export
            # (up to the 32768-record bound).  Serialising the whole growing
            # telemetry document after every one of them produced hundreds of
            # MB and starved the serial read loop.  Raw chunks, META, END and
            # command lifecycle changes are still journaled immediately; the
            # final telemetry.json (and live/latest in-memory snapshots, which
            # are recomputed on every publish) always contain every record.
            if detail_changed and not (ev["event"].endswith("_DECODED") and self.accepted):
                self._write_telemetry_update()
        else:
            self._pending_events.append(ev)

    def _write_event(self, ev: dict) -> None:
        self._files["events"].write(json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n")
        self._files["diag"].write("[%s] [session %d] %s\n" % (ev["host_time"], self.session_no, ev["raw"]))
        # Collector 1.3.0: flush per event so the read-only dashboard can show
        # an in-progress session while the collector is still connected.
        self._files["events"].flush()
        self._files["diag"].flush()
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

    def keepalive_status(self) -> dict:
        if self.keepalive is None:
            return {"schema": KeepalivePolicy.SCHEMA, "enabled": False,
                    "applicable": False, "reason": "no_live_keepalive_policy_attached"}
        st = self.keepalive.status()
        st["applicable"] = True
        st["last_ping_utc"] = self.keepalive_last_ping_utc
        st["last_pong_ok_utc"] = self.keepalive_last_pong_ok_utc
        st["max_rx_gap_ms"] = self.max_rx_gap_ms
        st["fresh_rx_stall_limit_s"] = FRESH_FRAME_LIMIT_S if self.fresh_reason else None
        if self.fresh_reason:
            end = self.disconnected_mono if self.disconnected_mono is not None else time.monotonic()
            st["valid_frame_count"] = self.valid_frame_count
            st["last_valid_frame_seq"] = self.last_valid_frame_seq
            st["valid_frame_age_s"] = (end - self.last_valid_frame_mono
                                       if self.last_valid_frame_mono is not None else None)
        st["reauthenticate_on_reconnect"] = True
        return st

    def note_terminal_drain(self, info: dict) -> None:
        """Record bounded host-stop draining for the session boundary document."""
        self._terminal_drain = copy.deepcopy(info)

    def _build_terminal_boundary(self, close_reason, ended_mono, ended_utc,
                                 inflight_before, stopped_unsent, commands_summary):
        reason = str(close_reason or "unknown")
        if reason in HOST_STOP_REASONS or reason == "operator_interrupt":
            trigger = "host_stop"
        elif reason == "device_END_frame":
            trigger = "device_session_end"
        elif reason.startswith("serial_error") or reason in ("rx_silence", "valid_frame_timeout", "device_reboot", "device_disconnect",
                                                              "usb_disconnect"):
            trigger = "peer_or_transport"
        else:
            trigger = "other_terminal_reason"
        tail = copy.deepcopy(self._terminal_tail_boundary)
        drain = copy.deepcopy(self._terminal_drain) or {
            "attempted": False, "outcome": "not_run_or_no_terminal_read",
            "reason": "drain_not_recorded_for_this_exit_path",
        }
        started_inflight = copy.deepcopy(drain.get("inflight_at_start") or inflight_before or [])
        drain_outcome = str(drain.get("outcome") or "")
        completed_in_drain = drain_outcome in ("inflight_command_completed", "inflight_command_ended")
        unresolved = bool(inflight_before)
        if tail is not None and trigger == "host_stop" and (started_inflight or unresolved):
            classification = "host_stop_inflight_with_truncated_b3_tail_prefix"
        elif tail is not None and trigger == "peer_or_transport":
            classification = "transport_disconnect_with_truncated_b3_tail_prefix"
        elif tail is not None:
            classification = "terminal_truncated_b3_tail_prefix"
        elif completed_in_drain and trigger == "host_stop":
            classification = "host_stop_inflight_completed_during_drain"
        elif unresolved and trigger == "host_stop":
            classification = "host_stop_inflight_unresolved_before_drain"
        elif unresolved and trigger == "peer_or_transport":
            classification = "transport_disconnect_inflight_unresolved"
        elif self._terminal_unclassified_tail_bytes:
            classification = "terminal_unclassified_unterminated_tail_not_reclassified"
        else:
            classification = "clean_complete_boundary"
        items = commands_summary.get("commands") if isinstance(commands_summary, dict) else None
        by_index = {it.get("index"): it for it in (items or []) if isinstance(it, dict)}
        resolution = []
        for old in started_inflight:
            now_item = by_index.get(old.get("index"), {})
            resolution.append({
                "index": old.get("index"), "command": old.get("command"),
                "stage": old.get("stage"), "periodic": bool(old.get("periodic")),
                "periodic_round": old.get("periodic_round"),
                "result_before_drain": old.get("result"),
                "result_at_close": now_item.get("result", old.get("result")),
                "sent_mono_s": old.get("sent_mono_s"), "sent_utc": old.get("sent_utc"),
                "received_mono_s": now_item.get("received_mono_s"),
                "received_utc": now_item.get("received_utc"),
            })
        # commands_summary is the post-finish queue view.  An item completed
        # by the drain is not "remaining"; an item cancelled by queue.finish is
        # reported with that terminal outcome rather than its stale pre-close
        # awaiting_response snapshot.
        remaining_at_close = []
        for old in inflight_before:
            now_item = by_index.get(old.get("index"))
            if now_item is None:
                now_item = old
            if now_item.get("result") not in ("response", "timeout", "unsupported", "write_failed"):
                remaining_at_close.append(copy.deepcopy(now_item))
        return {
            "schema": P331_BOUNDARY_SCHEMA,
            "trigger": trigger, "session_close_reason": reason,
            "classification": classification,
            "ended_mono_s": round(float(ended_mono), 6), "ended_utc": ended_utc,
            "tail": tail,
            "unclassified_unterminated_tail_bytes": self._terminal_unclassified_tail_bytes,
            "inflight_at_boundary_start": started_inflight,
            "inflight_remaining_at_close": remaining_at_close,
            "stopped_unsent_commands": stopped_unsent,
            "drain": drain,
            "inflight_resolution": resolution,
            "crc_accounting": {
                "normal_newline_frames": "strict parser unchanged; CRC/length/type errors always BAD_FRAME",
                "terminal_only_rule": "classifier invoked only for an unterminated plausible B3 prefix left in _buf at finalize",
                "incomplete_frame_checksum_evaluated": False,
                "incomplete_frame_counted_as_validated_frame": False,
                "crc_errors": self.crc_errors, "bad_frames": self.bad_frames,
                "terminal_partial_frames": self.terminal_partial_frames,
            },
            "retention": {
                "last_valid_detail_samples_preserved": True,
                "last_success_in_periodic_detail": True,
                "current_incomplete_interface_export": "still missing_end/incomplete; never promoted by this boundary",
                "note": "Existing validated captures are not rewritten. periodic_detail.sources[*].current is false after close; last_success remains historical evidence.",
            },
        }

    def live_status(self) -> dict:
        """Read-only snapshot used by the realtime dashboard (not evidence of a completed session)."""
        now = time.monotonic()
        connected = bool(self.accepted and self.disconnected_mono is None)
        base = self.accepted_mono if self.accepted_mono is not None else self.t0
        end_mono = now if self.disconnected_mono is None else self.disconnected_mono
        ka = self.keepalive_status()
        if self.command_queue is not None:
            cmds = self.command_queue.status()
        else:
            cmds = CommandQueue({"mode": "none", "preset": "none", "stages": []}).status()
        return {
            "session": self.session_no, "port": self.port, "baud": self.baud,
            "accepted": self.accepted, "connected": connected,
            "state": "connected" if connected else "disconnected",
            "started_utc": self.started_utc, "connected_utc": self.connected_utc,
            "t0_mono_s": self.t0, "accepted_mono_s": self.accepted_mono,
            "disconnected_utc": utc_now() if self.disconnected_mono is not None else None,
            "duration_s": round(max(0.0, end_mono - base), 3),
            "session_wall_duration_s": round(max(0.0, end_mono - self.t0), 3),
            "active_duration_s": round(max(0.0, end_mono - base), 3) if self.accepted else 0.0,
            "frames_received": self._line_no, "v3_frames": self.v3_frames,
            "crc_errors": self.crc_errors, "bad_frames": self.bad_frames,
            "rx_error_counts": dict(self._rx_errors), "rx_suffix_counts": dict(self._rx_suffixes),
            "terminal_partial_frames": self.terminal_partial_frames,
            "dropped_frames": self.dropped_frames,
            "rx_bytes": self._rx_bytes, "tx_bytes": self._tx_bytes, "frames_sent": self._frames_sent,
            "protocol_version": self.hello_fields.get("proto", PROTO_VERSION),
            "close_reason": None, "identity": dict(self.hello_fields),
            "handshake": {
                "hello_received": self.accepted, "first_rx_utc": self.first_rx_utc,
                "hello_utc": self.hello_utc, "hello_challenges": self.hello_challenges,
                "hello_mono_s": self.accepted_mono,
                "preamble_frames": self.preamble_frames, "preamble_replayed": self.preamble_replayed,
                "events": list(self.handshake_events),
            },
            "keepalive": ka, "commands": cmds,
            "event_counts": dict(sorted(self.counts.items())),
            "boot_evidence": self.boot_evidence_status(),
            "last_event_utc": self.last_event_utc, "last_event_type": self.last_event_type,
            "last_rx_mono_s": self.last_rx_mono, "max_rx_gap_ms": self.max_rx_gap_ms,
            "partial": True, "mode": self.mode,
            "simulated": bool(self.simulated or self.detail.simulated),
            "telemetry": self.telemetry_status(),
            "periodic_detail": self.periodic_status(now),
            "terminal_boundary": copy.deepcopy(self._terminal_boundary_doc),
        }

    def finalize(self, close_reason: str) -> dict | None:
        if not self.accepted:
            self.discard()
            return None
        # Retain an unterminated tail, if any, as an explicit partial event.
        if self._buf:
            line_bytes = bytes(self._buf)
            self._terminal_unclassified_tail_bytes = len(line_bytes)
            self._buf.clear()
            self._on_line(line_bytes, False)
            if self._terminal_tail_boundary is None:
                self._terminal_unclassified_tail_bytes = len(line_bytes)
            else:
                # It was classified as a probable truncated B3 prefix, not an
                # unclassified bad tail. The raw bytes stay in rx raw.bin only.
                self._terminal_unclassified_tail_bytes = 0
        ended_mono = time.monotonic()
        ended_utc = utc_now()
        self.disconnected_mono = ended_mono
        inflight_before = []
        stopped_unsent = 0
        if self.command_queue is not None:
            for it in self.command_queue.items:
                if it.get("result") == "awaiting_response":
                    inflight_before.append({
                        "index": it.get("index"), "command": it.get("command"),
                        "stage": it.get("stage"), "periodic": bool(it.get("periodic")),
                        "periodic_round": it.get("periodic_round"), "result": it.get("result"),
                        "sent_mono_s": it.get("sent_mono_s"), "sent_utc": it.get("sent_utc"),
                    })
                elif it.get("result") == "queued":
                    stopped_unsent += 1
        if self.command_queue is not None:
            commands_summary = self.command_queue.finish(close_reason, ended_mono)
        else:
            commands_summary = CommandQueue({"mode": "none", "preset": "none", "stages": []}).status()
        # P3-C.29: freeze detail reassembly (marks any unfinished export as
        # incomplete) and persist the final telemetry snapshot inside the
        # session directory before hashing files.
        self.detail.finalize(close_reason)
        if self.detail_periodic is not None:
            # Observe terminal initial/periodic attempts using finalized
            # telemetry, then freeze ages/counters at this session end.
            self.detail_periodic.finish(
                ended_mono, self.command_queue,
                self.detail.telemetry(simulated=bool(self.simulated or self.detail.simulated)),
                close_reason)
        self._terminal_boundary_doc = self._build_terminal_boundary(
            close_reason, ended_mono, ended_utc, inflight_before, stopped_unsent,
            commands_summary)
        self._write_telemetry_update()
        telemetry_doc = self.telemetry_status()
        (self.tmp_dir / "telemetry.json").write_text(
            json.dumps(telemetry_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self._files["raw"].flush()
        for key in ("chunks", "events", "diag", "csv", "keepalive", "commands", "telemetry"):
            self._files[key].flush()
            self._files[key].close()
        self._files["raw"].close()
        ended_utc = self._terminal_boundary_doc["ended_utc"]
        ended_ms = unix_ms()
        files = {}
        for name in ("raw.bin", "raw_chunks.jsonl", "events.jsonl", "status.csv", "diagnostics.log",
                     "keepalive.jsonl", "commands.jsonl", "telemetry.jsonl", "telemetry.json"):
            p = self.tmp_dir / name
            files[name] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
        summary = {
            "schema": SESSION_SCHEMA, "session": self.session_no, "port": self.port,
            "baud": self.baud, "identity": self.hello_fields,
            "started_utc": self.started_utc, "ended_utc": ended_utc,
            "started_unix_ms": self.started_ms, "ended_unix_ms": ended_ms,
            "duration_s": round(ended_ms / 1000.0 - self.started_ms / 1000.0, 3),
            "hello_received": True, "frames_received": self._line_no,
            "rx_bytes": self._rx_bytes, "tx_bytes": self._tx_bytes, "frames_sent": self._frames_sent,
            "close_reason": close_reason, "line_count": self._line_no,
            "protocol_version": self.hello_fields.get("proto", PROTO_VERSION),
            "v3_frames": self.v3_frames, "crc_errors": self.crc_errors,
            "rx_error_counts": dict(self._rx_errors), "rx_suffix_counts": dict(self._rx_suffixes),
            "bad_frames": self.bad_frames, "terminal_partial_frames": self.terminal_partial_frames,
            "dropped_frames": self.dropped_frames,
            "handshake": self.handshake_status(),
            "keepalive": self.keepalive_status(),
            "commands": commands_summary,
            "connected_utc": self.connected_utc,
            "disconnected_utc": ended_utc,
            "active_duration_s": round(max(0.0, ended_mono - self.accepted_mono), 3) if self.accepted_mono is not None else 0.0,
            "active_duration_ms": round(max(0.0, ended_mono - self.accepted_mono) * 1000.0, 3) if self.accepted_mono is not None else 0.0,
            "t0_mono_s": self.t0, "accepted_mono_s": self.accepted_mono,
            "disconnected_mono_s": self.disconnected_mono,
            "simulated": bool(self.simulated or self.detail.simulated),
            "telemetry_schema": P329_DETAIL_SCHEMA,
            "telemetry": telemetry_doc,
            "periodic_detail": self.periodic_status(ended_mono),
            "terminal_boundary": copy.deepcopy(self._terminal_boundary_doc),
            "boot_evidence": self.boot_evidence_status(),
            "event_counts": dict(sorted(self.counts.items())), "files": files,
            "win32_rx": copy.deepcopy(getattr(self, 'win32_rx', None)),
            "end_frame": self.end_event,
            "state": "disconnected",
        }
        (self.tmp_dir / "session_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        publish_session(self.tmp_dir, self.final_dir, files)
        self.final_summary = summary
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


DISCONNECT_CLASSES = ("usb_disconnect", "device_reboot", "protocol_error",
                      "device_timeout", "host_stopped", "device_session_end", "unknown")
HOST_STOP_REASONS = ("duration_reached", "max_events_reached", "heartbeat_target_reached",
                     "max_sessions_reached", "operator_interrupt", "host_stopped", "host_interrupt")
_BOOT_IDENTITY_TOKENS = ("boot_id", "boot_count", "boot_counter", "boot_seq")
_COM_RE = re.compile(r"COM\d+", re.IGNORECASE)


def load_usb_events(out_dir) -> list[dict]:
    """Read passive USB monitor records (never raises; empty when monitor disabled)."""
    path = Path(out_dir) / "usb_events.jsonl"
    rows: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    rows.append(rec)
    except OSError:
        pass
    return rows


def _iso_epoch(value) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.timestamp()


def _int_or_none(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _summary_identity(summary: dict) -> dict:
    for key in ("identity", "hello_fields"):
        value = summary.get(key)
        if isinstance(value, dict) and value:
            return value
    handshake = summary.get("handshake")
    if isinstance(handshake, dict) and isinstance(handshake.get("hello_fields"), dict):
        return handshake["hello_fields"]
    return {}


def classify_disconnect(summary: dict, previous: dict | None = None,
                        usb_events: list[dict] | None = None,
                        next_started_utc: str | None = None,
                        lookahead_s: float = 30.0) -> dict:
    """Classify why one accepted session ended, using only observed evidence.

    usb_reenumeration_observed comes from passive PnP/COM monitor records
    (target arrival/com_arrival after the session's disconnect).  No USB event
    is ever synthesised when the monitor was disabled or saw nothing.
    """
    summary = summary or {}
    reason = str(summary.get("close_reason") or "unknown")
    port = str(summary.get("port") or "").upper()
    started = _iso_epoch(summary.get("started_utc"))
    ended = _iso_epoch(summary.get("ended_utc"))
    if ended is None and started is not None:
        try:
            ended = started + float(summary.get("duration_s") or 0.0)
        except (TypeError, ValueError):
            ended = started
    next_started = _iso_epoch(next_started_utc)
    horizon = (ended + lookahead_s) if ended is not None else None
    if next_started is not None and horizon is not None:
        horizon = min(horizon, max(ended, next_started))

    removals: list[tuple[float, str]] = []
    arrivals: list[tuple[float, str, str, str]] = []
    if started is not None and ended is not None:
        for ev in usb_events or []:
            if not isinstance(ev, dict):
                continue
            if not (ev.get("target_match") is True or ev.get("is_target") is True):
                continue
            t = _iso_epoch(ev.get("host_time") or ev.get("timestamp_utc"))
            if t is None:
                continue
            etype = str(ev.get("event_type") or ev.get("type") or "")
            instance = str(ev.get("instance_id") or "")
            if etype in ("removal", "com_removal"):
                # Removal right at the transport drop (or just before Windows
                # reports it to the reader) belongs to this disconnect.
                if started <= t <= ended + 2.0:
                    removals.append((t, etype))
            elif etype in ("arrival", "com_arrival"):
                if horizon is not None and t >= ended - 0.25 and t <= horizon:
                    # Ignore the arrival that predates the live session.
                    arrival_text = " ".join(str(ev.get(k) or "") for k in
                                            ("com_port", "device", "friendly_name", "instance_id"))
                    ports = [m.upper() for m in _COM_RE.findall(arrival_text)]
                    new_port = any(p != port for p in ports) if port else False
                    arrivals.append((t, etype, instance, arrival_text))
    removals.sort(key=lambda x: x[0])
    arrivals.sort(key=lambda x: x[0])
    # A re-enumeration must follow the removal that ended the session.
    if removals:
        first_removed = removals[0][0]
        arrivals = [a for a in arrivals if a[0] >= first_removed]
    usb_removal_observed = bool(removals)
    usb_reenumeration_observed = bool(arrivals)
    reenum_com_ports = sorted({m.upper() for a in arrivals for m in _COM_RE.findall(a[3])})
    new_com_port_observed = any(p != port for p in reenum_com_ports) if port else False

    boot = summary.get("boot_evidence") if isinstance(summary.get("boot_evidence"), dict) else {}
    prev_boot = previous.get("boot_evidence") if isinstance(previous, dict) and isinstance(previous.get("boot_evidence"), dict) else {}
    prev_identity = _summary_identity(previous) if isinstance(previous, dict) else {}
    cur_identity = _summary_identity(summary)
    same_serial = True
    if prev_identity.get("serial") and cur_identity.get("serial"):
        same_serial = str(prev_identity.get("serial")) == str(cur_identity.get("serial"))

    uptime_reset_across = False
    uptime_reset_values = None
    if previous is not None and same_serial:
        prev_last = _int_or_none(prev_boot.get("last_uptime_ms"))
        cur_first = _int_or_none(boot.get("first_uptime_ms"))
        if prev_last is not None and cur_first is not None and cur_first < prev_last:
            uptime_reset_across = True
            uptime_reset_values = {"previous_last_uptime_ms": prev_last, "current_first_uptime_ms": cur_first}
    boot_tokens_changed: list[dict] = []
    other_boot_token_changes: list[dict] = []
    if previous is not None and same_serial:
        prev_tokens = prev_boot.get("boot_tokens") if isinstance(prev_boot.get("boot_tokens"), dict) else {}
        cur_tokens = boot.get("boot_tokens") if isinstance(boot.get("boot_tokens"), dict) else {}
        for key in sorted(set(prev_tokens) & set(cur_tokens)):
            if str(prev_tokens[key]) != str(cur_tokens[key]):
                change = {"field": key, "previous": prev_tokens[key], "current": cur_tokens[key]}
                (boot_tokens_changed if key in _BOOT_IDENTITY_TOKENS else other_boot_token_changes).append(change)
    other_boot_token_changes.extend(c for c in (boot.get("boot_token_changes") or [])
                                    if isinstance(c, dict) and c.get("field") not in _BOOT_IDENTITY_TOKENS)
    within_boot_changes = [c for c in (boot.get("boot_token_changes") or [])
                           if isinstance(c, dict) and c.get("field") in _BOOT_IDENTITY_TOKENS]
    uptime_went_backwards = bool(boot.get("uptime_went_backwards"))
    log_seq_resets = list(boot.get("log_seq_resets") or [])
    log_seq_reset_across = False
    log_seq_reset_values = None
    if previous is not None and same_serial:
        prev_max = _int_or_none(prev_boot.get("max_log_seq"))
        if prev_max is None:
            prev_max = _int_or_none(prev_boot.get("hello_log_seq"))
        cur_hello_seq = _int_or_none(boot.get("hello_log_seq"))
        if cur_hello_seq is None:
            cur_hello_seq = _int_or_none(cur_identity.get("log_seq"))
        if prev_max is not None and cur_hello_seq is not None and cur_hello_seq < prev_max:
            log_seq_reset_across = True
            log_seq_reset_values = {"previous_max_log_seq": prev_max, "current_hello_log_seq": cur_hello_seq}
    boot_reset_observed = bool(uptime_reset_across or uptime_went_backwards or
                               log_seq_reset_across or log_seq_resets or
                               boot_tokens_changed or within_boot_changes)

    keepalive = summary.get("keepalive") if isinstance(summary.get("keepalive"), dict) else {}
    commands = summary.get("commands") if isinstance(summary.get("commands"), dict) else {}
    pong_timeouts = _int_or_none(keepalive.get("pong_timeouts")) or 0
    command_timeouts = _int_or_none(commands.get("timed_out_count")) or 0
    last_cmd = commands.get("last_sent_without_response") if isinstance(commands.get("last_sent_without_response"), dict) else None
    last_cmd_result = str(last_cmd.get("result")) if last_cmd else None
    command_timed_out = command_timeouts > 0
    timeout_evidence = bool(pong_timeouts > 0 or command_timed_out or
                            last_cmd_result == "timeout" or
                            reason in ("device_timeout", "pong_timeout", "keepalive_timeout", "ping_timeout"))
    crc_errors = _int_or_none(summary.get("crc_errors")) or 0
    bad_frames = _int_or_none(summary.get("bad_frames")) or 0
    protocol_evidence = bool(reason.lower().startswith("protocol") or
                             reason in ("identity_error", "crc_error", "framing_error", "malformed_frame", "serial_error_protocol") or
                             crc_errors > 0 or bad_frames > 0)

    signals: list[str] = []
    if usb_removal_observed:
        signals.append("usb_target_removal_observed")
    if usb_reenumeration_observed:
        signals.append("usb_target_reenumeration_observed_after_disconnect")
    if new_com_port_observed:
        signals.append("usb_target_reappeared_on_different_com_port")
    if uptime_reset_across:
        signals.append("uptime_reset_between_sessions")
    if uptime_went_backwards:
        signals.append("uptime_went_backwards_within_session")
    if log_seq_reset_across or log_seq_resets:
        signals.append("device_log_sequence_reset")
    if boot_tokens_changed or within_boot_changes:
        signals.append("boot_identity_token_changed")
    if crc_errors or bad_frames or protocol_evidence:
        signals.append("frame_protocol_errors")
    if pong_timeouts:
        signals.append("keepalive_pong_timeout")
    if command_timed_out or last_cmd_result == "timeout":
        signals.append("command_response_timeout")
    if reason == "serial_error_disconnected":
        signals.append("serial_transport_disconnected")

    cls = "unknown"
    if reason in HOST_STOP_REASONS:
        cls = "host_stopped"
    elif reason in ("device_session_end", "device_END_frame", "device_end_frame"):
        cls = "device_session_end"
    elif reason in ("device_reboot", "usb_reenumeration"):
        cls = "device_reboot"
    elif boot_reset_observed or usb_reenumeration_observed:
        cls = "device_reboot"
    elif protocol_evidence:
        cls = "protocol_error"
    elif timeout_evidence:
        cls = "device_timeout"
    elif usb_removal_observed or reason in ("usb_disconnect", "serial_error_disconnected", "serial_error"):
        cls = "usb_disconnect"
    elif reason == "device_timeout":
        cls = "device_timeout"

    explanation = {
        "host_stopped": "host ended collection deliberately (duration/limit/interrupt)",
        "device_session_end": "device sent its END frame; session completed normally",
        "device_reboot": "target re-enumerated on USB or a device boot token/uptime/log sequence reset",
        "usb_disconnect": "USB target/COM removed or serial transport dropped without re-enumeration",
        "protocol_error": "frame CRC/parse errors or a protocol error close reason were recorded",
        "device_timeout": "keepalive PONG or command response timed out",
        "unknown": "no classification evidence matched the recorded close reason",
    }[cls]
    return {
        "schema": "begonia-usbdiag-disconnect-classification/1",
        "class": cls, "close_reason": reason, "port": summary.get("port"),
        "session": summary.get("session"),
        "signals": signals, "explanation": explanation,
        "usb_removal_observed": usb_removal_observed,
        "usb_removal_utc": dt.datetime.fromtimestamp(removals[0][0], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z" if removals else None,
        "usb_reenumeration_observed": usb_reenumeration_observed,
        "usb_reenumeration_utc": dt.datetime.fromtimestamp(arrivals[0][0], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z" if arrivals else None,
        "new_com_port_observed": new_com_port_observed,
        "reenum_com_ports": reenum_com_ports,
        "uptime_reset_across_sessions": uptime_reset_across, "uptime_reset_values": uptime_reset_values,
        "uptime_went_backwards": uptime_went_backwards,
        "log_seq_reset_across_sessions": log_seq_reset_across, "log_seq_reset_values": log_seq_reset_values,
        "log_seq_resets_within_session": log_seq_resets,
        "boot_tokens_changed": boot_tokens_changed,
        "other_boot_token_changes": other_boot_token_changes,
        "within_session_boot_identity_changes": within_boot_changes,
        "keepalive_pong_timeouts": pong_timeouts,
        "command_timeouts": command_timeouts, "last_command_result": last_cmd_result,
        "crc_errors": crc_errors, "bad_frames": bad_frames,
        "usb_events_available": bool(usb_events),
    }


def classify_sessions(sessions: list[dict], usb_events: list[dict] | None = None) -> list[dict]:
    """Classify every accepted session in order (previous accepted session gives boot baseline)."""
    out: list[dict] = []
    for idx, summary in enumerate(sessions):
        prev = sessions[idx - 1] if idx > 0 else None
        nxt = sessions[idx + 1] if idx + 1 < len(sessions) else None
        out.append(classify_disconnect(summary, previous=prev, usb_events=usb_events,
                                       next_started_utc=(nxt or {}).get("started_utc")))
    return out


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
        self.usb_monitor = None
        self.live_writers: list[SessionWriter] = []
        self.current_writer: SessionWriter | None = None
        self.last_status_publish_mono: float = 0.0
        self.status_published = False
        self.status_last_error: str | None = None
        self.command_plan = getattr(args, "_command_plan", None)
        self.simulated = bool(getattr(args, "simulated", False))
        self._log_lock = threading.Lock()
        self.log_fh = open(self.out_dir / "collector.log", "a", encoding="utf-8", newline="\n")

    def log(self, message: str, also_stdout: bool = True) -> None:
        line = "[%s] %s" % (utc_now(), message)
        with self._log_lock:
            if not self.log_fh.closed:
                self.log_fh.write(line + "\n")
                self.log_fh.flush()
            if also_stdout:
                print(line, flush=True)

    def start_usb_monitor(self, poll_interval: float = DEFAULT_USB_POLL_INTERVAL):
        """Start passive PnP/COM observation.  Never opens a COM port."""
        if self.usb_monitor is not None:
            return self.usb_monitor
        monitor = UsbEventMonitor(self.out_dir, poll_interval=poll_interval, log=lambda m: self.log(m))
        self.usb_monitor = monitor
        self.log("USB_EVENTS_MONITOR enabled=1 passive=1 serial_port_opened=0 backend=windows-wmi-powershell poll_interval_s=%.3f outputs=usb_events.jsonl,pnp_snapshots.jsonl,usb_event_summary.json" % monitor.poll_interval)
        monitor.start()
        return monitor

    def wait_usb_monitor_ready(self, timeout: float) -> bool:
        if self.usb_monitor is None:
            return False
        ready = self.usb_monitor.wait_for_first_snapshot(timeout)
        if not ready:
            self.log("USB_MONITOR_NO_INITIAL_SNAPSHOT wait_s=%.2f; continuing and preserving errors for usb_event_summary.json" % timeout)
        return ready

    def new_session(self, port: str, baud: int) -> SessionWriter:
        self.session_counter += 1
        writer = SessionWriter(self.out_dir, self.session_counter, port, baud,
                               simulated=self.simulated)
        writer.mode = self.mode
        self.live_writers.append(writer)
        self.current_writer = writer
        return writer

    def publish_status(self, finished: bool = False, exit_reason: str | None = None,
                       exit_code: int | None = None, sessions_override: list[dict] | None = None,
                       force: bool = False, min_interval_s: float = 0.1) -> bool:
        """Atomically publish host-only live telemetry for the realtime dashboard.

        This is a derived view (never raw device evidence and never a claim that
        an in-progress session is complete).  Failure to publish never stops
        collection.
        """
        now = time.monotonic()
        if not force and not finished and self.status_published and now - self.last_status_publish_mono < min_interval_s:
            return False
        try:
            if sessions_override is not None:
                entries = [dict(s) for s in sessions_override]
            else:
                entries = []
                for w in self.live_writers:
                    final = getattr(w, "final_summary", None)
                    if isinstance(final, dict):
                        entry = dict(final)
                        entry["state"] = "disconnected"
                        entry["connected"] = False
                    else:
                        entry = w.live_status()
                    entries.append(entry)
            active_session = None
            if not finished:
                for entry in reversed(entries):
                    if entry.get("connected") is True or entry.get("state") == "connected":
                        active_session = entry.get("session")
                        break
            usb_meta = None
            if self.usb_monitor is not None:
                usb_meta = {"enabled": True, "status": getattr(self.usb_monitor, "status", None)}
            # Fixed-schema latest telemetry: newest connected session, else
            # the most recently closed/known session; never mixes sessions.
            latest_entry = None
            for entry in reversed(entries):
                if entry.get("connected") is True or entry.get("state") == "connected":
                    latest_entry = entry
                    break
            if latest_entry is None and entries:
                latest_entry = entries[-1]
            tel_entry = latest_entry or {}
            tel_source = tel_entry.get("telemetry")
            tel_doc = (tel_source if isinstance(tel_source, dict) and tel_source.get("schema") == P329_DETAIL_SCHEMA
                       else p329_empty_telemetry(self.simulated))
            sim = bool(self.simulated or tel_doc.get("simulated") or tel_entry.get("simulated"))
            published_utc = utc_now()
            latest = p329_make_latest_telemetry(
                tel_doc, mode=self.mode, out_dir=self.out_dir, finished=bool(finished),
                exit_reason=exit_reason, exit_code=exit_code,
                active_session=active_session, updated_utc=published_utc,
                updated_mono_s=now, run_simulated=sim,
                session=tel_entry.get("session"),
                session_state=tel_entry.get("state"),
                connected=bool(tel_entry.get("connected")))
            latest["tool"] = TOOL
            latest["version"] = VERSION
            latest["periodic_detail"] = copy.deepcopy(tel_doc.get("periodic_detail"))
            latest["terminal_boundary"] = copy.deepcopy(tel_entry.get("terminal_boundary"))
            latest["terminal_partial_frames"] = tel_entry.get("terminal_partial_frames")
            doc = {
                "schema": LIVE_STATUS_SCHEMA, "tool": TOOL, "version": VERSION,
                "mode": self.mode, "out_dir": str(self.out_dir),
                "started_utc": self.started_utc, "updated_utc": published_utc,
                "updated_unix_ms": unix_ms(), "updated_mono_s": now,
                "finished": bool(finished), "exit_reason": exit_reason, "exit_code": exit_code,
                "active": active_session is not None, "active_session": active_session,
                "sessions": entries, "usb_monitor": usb_meta,
                "simulated": sim,
                "latest_telemetry": {"schema": P329_LATEST_TELEMETRY_SCHEMA,
                                     "path": "latest_telemetry.json",
                                     "session": tel_entry.get("session"),
                                     "interfaces": tel_doc.get("states", {})},
                "periodic_detail": copy.deepcopy(tel_doc.get("periodic_detail")),
                "terminal_boundary": copy.deepcopy(tel_entry.get("terminal_boundary")),
                "note": "host-derived realtime view; an incomplete session (partial=true) is LIVE only while connected",
            }
            tmp = self.out_dir / ".live_status.json.tmp"
            tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
            os.replace(tmp, self.out_dir / "live_status.json")
            tmp2 = self.out_dir / ".latest_telemetry.json.tmp"
            tmp2.write_text(json.dumps(latest, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
            os.replace(tmp2, self.out_dir / "latest_telemetry.json")
            self.last_status_publish_mono = now
            self.status_published = True
            self.status_last_error = None
            return True
        except Exception as exc:  # never let telemetry break evidence collection
            self.status_last_error = "%s: %s" % (type(exc).__name__, exc)
            return False

    def reject(self, writer: SessionWriter, reason: str, observed_type: str = "", raw_len: int = 0,
               handshake: dict | None = None) -> None:
        handshake_state = writer.handshake_status()
        if handshake:
            handshake_state = dict(handshake_state)
            handshake_state.update(handshake)
        rec = {"host_time": utc_now(), "host_unix_ms": unix_ms(), "port": writer.port,
               "session_attempt": writer.session_no, "reason": reason,
               "observed_type": observed_type, "rejected_bytes_not_saved": raw_len,
               "handshake": handshake_state}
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
        # Collector 1.3.0: classify every accepted session from observed evidence.
        usb_records = load_usb_events(self.out_dir)
        classifications = classify_sessions(self.sessions, usb_records) if self.mode == "collect-live" else []
        if classifications:
            for s, c in zip(self.sessions, classifications):
                s["disconnect_class"] = c["class"]
                s["disconnect_classification"] = c
                summary_path = self.out_dir / ("session_%03d" % int(s["session"])) / "session_summary.json"
                try:
                    if summary_path.is_file():
                        on_disk = json.loads(summary_path.read_text(encoding="utf-8"))
                        on_disk["disconnect_class"] = c["class"]
                        on_disk["disconnect_classification"] = c
                        summary_path.write_text(json.dumps(on_disk, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                except Exception as exc:
                    self.log("DISCONNECT_CLASS_SUMMARY_UPDATE_FAILED session=%s error=%s" % (s.get("session"), exc))
                self.log("DISCONNECT_CLASS session=%s port=%s class=%s signals=%s" %
                         (s.get("session"), s.get("port"), c["class"], ",".join(c["signals"]) or "-"))
            by_class = collections.Counter(s["disconnect_class"] for s in self.sessions)
            class_totals = dict(sorted(by_class.items()))
        else:
            class_totals = {}
        if self.usb_monitor is not None:
            usb_summary = self.usb_monitor.stop()
        else:
            if self.mode == "replay":
                reason = "replay_offline"
            elif getattr(self.args, "no_usb_events", False):
                reason = "disabled_by_no_usb_events"
            else:
                reason = "not_started"
            usb_summary = disabled_usb_summary(reason)
        session_state = build_session_state(self.sessions)
        classification = classify_usb_state(usb_summary, self.sessions)
        usb_summary["classification"] = classification
        usb_summary["device_session"] = session_state["verified_session"]
        usb_summary["session_state"] = session_state
        if self.usb_monitor is not None:
            (self.out_dir / "usb_event_summary.json").write_text(
                json.dumps(usb_summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self.log("SESSION_STATE device_session=%s verified_sessions=%d hello_received=%s frames_received=%d rx_bytes=%d tx_bytes=%d" % (
            str(session_state["verified_session"]).lower(), session_state["verified_sessions"],
            str(session_state["hello_received"]).lower(), session_state["frames_received"],
            session_state["rx_bytes"], session_state["tx_bytes"]))
        self.log("CLASSIFICATION %s device_session=%s usb_monitor_status=%s usb_monitor_enabled=%s snapshots_ok=%s" % (
            classification, str(session_state["verified_session"]).lower(), usb_summary.get("status"),
            str(bool(usb_summary.get("enabled"))).lower(), usb_summary.get("snapshots_ok")))
        # Publish the final live/latest documents BEFORE hashing the run
        # directory, so their bytes in manifest["files"] are final.
        self.publish_status(finished=True, exit_reason=exit_reason, exit_code=exit_code,
                            sessions_override=self.sessions, force=True)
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
                              "proto": PROTO_VERSION,
                              "protocols_supported": list(SUPPORTED_PROTO_VERSIONS)},
            "keepalive_policy": {
                "enabled": not bool(getattr(self.args, "no_keepalive", False)),
                "command": "PING",
                "interval_s": float(getattr(self.args, "ping_interval", DEFAULT_PING_INTERVAL)),
                "pong_timeout_s": float(getattr(self.args, "pong_timeout", DEFAULT_PONG_TIMEOUT)),
                "same_open_com_session": True,
                "reauthenticate_on_reconnect": True,
                "hello_after_acceptance": False,
            },
            "handshake_policy": {
                "hello_challenge_enabled": not bool(getattr(self.args, "no_hello_challenge", False)),
                "hello_retries": int(getattr(self.args, "hello_retries", DEFAULT_HELLO_RETRIES)),
                "hello_retry_interval_s": float(getattr(self.args, "hello_retry_interval",
                                                        DEFAULT_HELLO_RETRY_INTERVAL)),
                "handshake_timeout_s": float(getattr(self.args, "handshake_timeout", 4.0)),
                "rx_purge_on_open": False,
            },
            "sessions": self.sessions, "rejected_attempts": self.rejected,
            "totals": {"sessions": len(self.sessions), "events": dict(sorted(totals.items())),
                       "accepted_lines": sum(s["line_count"] for s in self.sessions),
                       "active_duration_s": round(sum(float(s.get("active_duration_s") or 0.0) for s in self.sessions), 3),
                       "disconnect_classes": class_totals},
            "collector_version": VERSION,
            "collector_capabilities": list(COLLECTOR_CAPABILITIES),
            "commands_schema": COMMANDS_SCHEMA,
            "live_status_schema": LIVE_STATUS_SCHEMA,
            "live_status_path": "live_status.json",
            "simulated": bool(self.simulated),
            "evidence_class": "SIMULATED" if self.simulated else "REAL_DEVICE",
            "detail_telemetry_schema": P329_DETAIL_SCHEMA,
            "latest_telemetry_schema": P329_LATEST_TELEMETRY_SCHEMA,
            "latest_telemetry_path": "latest_telemetry.json",
            "detail_commands": list(P329_DETAIL_COMMANDS),
            "command_policy": {
                "one_in_flight": True, "ordered": True, "no_overlapping_writes": True,
                "default_preset": DEFAULT_PRESET,
                "presets": {k: list(v) for k, v in COMMAND_PRESETS.items()},
                "staged_preset_order": list(STAGED_PRESET_ORDER),
                "default_command_timeout_s": DEFAULT_COMMAND_TIMEOUT,
                "default_detail_command_timeout_s": DEFAULT_DETAIL_COMMAND_TIMEOUT,
                "detail_command_hard_timeout_s": DETAIL_COMMAND_HARD_TIMEOUT,
                "detail_timeout_policy": "per-command; validated META/chunk/DECODED progress extends the deadline up to the hard cap",
                "keepalive_while_command_busy": "PING send and pending-PONG expiry deferred until no command is awaiting_response",
                "default_keepalive_interval_s": DEFAULT_PING_INTERVAL,
                "default_pong_timeout_s": DEFAULT_PONG_TIMEOUT,
                "same_session_for_all_stages": True,
                "detail_periodic": {
                    "mode": (getattr(self.args, "_periodic_config", None) or {}).get("mode", "auto"),
                    "enabled": (getattr(self.args, "_periodic_config", None) or {}).get("enabled", False),
                    "reason": (getattr(self.args, "_periodic_config", None) or {}).get("reason", "not_configured"),
                    "periods_s": (getattr(self.args, "_periodic_config", None) or {}).get("periods", {}),
                    "stale_after_periods": (getattr(self.args, "_periodic_config", None) or {}).get(
                        "stale_after_periods", DEFAULT_STALE_AFTER_PERIODS),
                    "max_pending_per_source": 1, "max_in_flight": 1, "no_catch_up": True,
                },
            },
            "command_plan": self.command_plan,
            "disconnect_classifications": [
                {"session": s.get("session"), "port": s.get("port"), **(s.get("disconnect_classification") or {})}
                for s in self.sessions],
            "classification": classification,
            "device_session": session_state["verified_session"],
            "no_usb_event_observed": classification == "no_usb_event_seen",
            "session_state": session_state,
            "usb_events": usb_summary,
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


TERMINAL_DRAIN_MAX_S = 1.5
_TERMINAL_DRAIN_REASONS = ("duration_reached", "max_events_reached", "heartbeat_target_reached")


def drain_inflight_at_terminal(ser, writer, command_queue, ctx, port, budget_s, reason):
    """After a host stop, read only; let at most one already-sent command finish.

    Never sends a request, starts a scheduler round, extends a command deadline,
    or changes the requested session close reason.  The deadline is wall-clock
    monotonic and applies even if the transport returns EOF/empty immediately.
    """
    now = time.monotonic()
    inflight = [{
        "index": it.get("index"), "command": it.get("command"), "stage": it.get("stage"),
        "periodic": bool(it.get("periodic")), "periodic_round": it.get("periodic_round"),
        "result": it.get("result"), "sent_mono_s": it.get("sent_mono_s"), "sent_utc": it.get("sent_utc"),
    } for it in command_queue.items if it.get("result") == "awaiting_response"]
    budget = max(0.0, float(budget_s))
    info = {"attempted": bool(inflight), "reason": str(reason), "budget_s": budget,
            "started_mono_s": round(now, 6), "ended_mono_s": round(now, 6),
            "inflight_at_start": inflight, "bytes_read": 0, "read_calls": 0,
            "outcome": "no_inflight_command" if not inflight else "draining"}
    if not inflight:
        writer.note_terminal_drain(info)
        ctx.log("TERMINAL_DRAIN port=%s reason=%s attempted=0 outcome=no_inflight_command budget_s=%.3f" %
                (port, reason, budget))
        return info
    deadline = now + budget
    while any(it.get("result") == "awaiting_response" for it in command_queue.items):
        now = time.monotonic()
        if now >= deadline:
            info["outcome"] = "deadline_reached_inflight_still_pending"
            break
        try:
            data = ser.read(4096)
            info["read_calls"] += 1
        except SerialAccessError as exc:
            info["outcome"] = "transport_error_during_drain"
            info["transport_error"] = str(exc)
            info["transport_disconnected"] = bool(getattr(exc, "disconnected", False))
            ctx.log("TERMINAL_DRAIN_TRANSPORT_ERROR port=%s error=%s" % (port, exc))
            break
        except OSError as exc:
            info["outcome"] = "transport_error_during_drain"
            info["transport_error"] = str(exc)
            ctx.log("TERMINAL_DRAIN_TRANSPORT_ERROR port=%s error=%s" % (port, exc))
            break
        if data:
            info["bytes_read"] += len(data)
            writer.feed(data)
            if writer.end_event is not None:
                info["outcome"] = "device_end_frame_during_drain"
                break
    else:
        info["outcome"] = "inflight_command_completed"
    if info["outcome"] == "draining":
        info["outcome"] = "inflight_command_completed"
    now = time.monotonic()
    info["ended_mono_s"] = round(now, 6)
    info["elapsed_s"] = round(max(0.0, now - float(info["started_mono_s"])), 6)
    info["budget_overrun_s"] = round(max(0.0, now - deadline), 6)
    info["bytes_read"] = int(info["bytes_read"])
    writer.note_terminal_drain(info)
    ctx.log("TERMINAL_DRAIN port=%s reason=%s attempted=1 outcome=%s budget_s=%.3f elapsed_s=%.3f bytes_read=%d inflight_remaining=%d" %
            (port, reason, info["outcome"], budget, info["elapsed_s"], info["bytes_read"],
             sum(1 for it in command_queue.items if it.get("result") == "awaiting_response")))
    return info


def collect_live(args: argparse.Namespace, *, bound_serial=None) -> int:
    if not IS_WINDOWS and not getattr(args, "port", None):
        print("collect on POSIX requires an explicit --port (e.g. a pty slave for offline/simulated E2E); "
              "Windows auto-discovery is unavailable here; replay and self-test run everywhere", file=sys.stderr)
        return 2
    try:
        command_plan = build_command_plan(commands=getattr(args, "commands", None),
                                          preset=getattr(args, "preset", None))
    except ValueError as exc:
        print("invalid command plan: %s" % exc, file=sys.stderr)
        return 2
    # E5: queued VERSION was lost while the host was reading a stale ACM
    # HELLO. Do not infer bidirectional readiness from replayable LOG/HELLO.
    wait_pong = getattr(args, 'require_initial_pong', False)
    if wait_pong and (command_plan['mode'] != 'queued' or getattr(args, 'no_keepalive', False)):
        print('--require-initial-pong needs a queued preset and keepalive', file=sys.stderr)
        return 2
    args._command_plan = command_plan
    try:
        periodic_periods = {cmd: getattr(args, opt) for cmd, opt in DETAIL_PERIOD_OPTIONS.items()}
        periodic_config = make_periodic_config(
            getattr(args, "detail_periodic", "auto"), command_plan, periodic_periods,
            getattr(args, "detail_stale_after_periods", DEFAULT_STALE_AFTER_PERIODS))
    except ValueError as exc:
        print("invalid periodic detail configuration: %s" % exc, file=sys.stderr)
        return 2
    args._periodic_config = periodic_config
    try:
        terminal_drain_budget = float(getattr(args, "terminal_drain_timeout", TERMINAL_DRAIN_MAX_S))
    except (TypeError, ValueError):
        terminal_drain_budget = -1.0
    if not (terminal_drain_budget >= 0.0 and terminal_drain_budget < float("inf")):
        print("invalid terminal drain timeout: must be finite and >= 0", file=sys.stderr)
        return 2
    auto_commands = command_plan["mode"] == "legacy_pipelined"
    commands = list(command_plan["commands"])
    explicit = ((normalize_port(args.port) if IS_WINDOWS else args.port.strip())
                if args.port else None)
    serial_cls = Win32Serial if IS_WINDOWS else PosixSerial
    if bound_serial is not None:
        if not (IS_WINDOWS and TARGET_PID == COMPOSITE_PID and explicit and
                args.no_usb_events and not args.reconnect and args.max_sessions == 1 and
                args.fresh_hello and wait_pong and issubclass(bound_serial, Win32Serial) and
                bound_serial._device_path is not Win32Serial._device_path):
            raise ValueError('invalid bound ACM capture')
        serial_cls = bound_serial
    out = Path(args.out).resolve()
    ctx = RunContext(out, "collect-live", args)
    ctx.log("%s %s target VID=%s PID=%s serial_prefix=%s explicit_port=%s" %
            (TOOL, VERSION, TARGET_VID, TARGET_PID, TARGET_SERIAL_PREFIX, explicit or "auto-discovery"))
    ctx.log("COMMAND_PLAN_CONFIG requested_commands=%s requested_preset=%s mode=%s preset=%s protocol_plan=%s commands=%d description=%s" %
            (getattr(args, "commands", None), getattr(args, "preset", None), command_plan["mode"],
             command_plan.get("preset"), command_plan.get("protocol"), len(commands), command_plan.get("description")))
    ctx.log("DETAIL_PERIODIC_CONFIG mode=%s enabled=%d reason=%s periods_s=%s stale_after_periods=%.3f" %
            (periodic_config["mode"], int(periodic_config["enabled"]), periodic_config["reason"],
             json.dumps(periodic_periods, sort_keys=True), periodic_config["stale_after_periods"]))
    run_deadline = time.monotonic() + args.duration if args.duration > 0 else None
    if not getattr(args, "no_usb_events", False):
        ctx.start_usb_monitor(getattr(args, "usb_poll_interval", DEFAULT_USB_POLL_INTERVAL))
        wait_budget = 4.0 if run_deadline is None else min(4.0, max(0.0, run_deadline - time.monotonic()))
        if wait_budget > 0:
            ctx.wait_usb_monitor_ready(wait_budget)
    else:
        ctx.log("USB_EVENTS_MONITOR enabled=0 reason=--no-usb-events (passive PnP/COM monitor disabled)")
    exit_reason, exit_code = "unknown", 1
    try:
        while True:
            if run_deadline is not None and time.monotonic() >= run_deadline:
                exit_reason, exit_code = "duration_reached", 0
                break
            if args.max_sessions and len(ctx.sessions) >= args.max_sessions:
                exit_reason, exit_code = "max_sessions_reached", 0
                break
            if bound_serial is not None:
                candidates = [{'port': explicit, 'pnp_device_id': 'BOUND_COMPOSITE_INTERFACE'}]
            elif explicit and TARGET_PID != COMPOSITE_PID:
                candidates = [{"port": explicit, "name": "explicit --port", "pnp_device_id": "EXPLICIT_UNVERIFIED",
                               "target_match": True}]
            else:
                try:
                    candidates = discover_windows_ports()
                    if TARGET_PID == COMPOSITE_PID:
                        if explicit:
                            candidates = [c for c in candidates if c['port'].upper() == explicit.upper()]
                        if len(candidates) > 1:
                            raise ValueError('ambiguous composite interfaces; specify one --port')
                except Exception as exc:
                    ctx.log("DISCOVERY_ERROR %s" % exc)
                    candidates = []
                ctx.log("DISCOVERY candidates=%s" % ",".join(c["port"] for c in candidates) if candidates else "DISCOVERY candidates=none")
            has_prior_session = bool(ctx.sessions)
            if not candidates:
                if run_deadline is None and not has_prior_session:
                    ctx.log("NO_DEVICE no matching COM port for 18d1:%s" % TARGET_PID[2:])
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
                    ser = serial_cls(port, args.baud)
                except SerialAccessError as exc:
                    ctx.log("OPEN_FAILED %s" % exc)
                    continue
                writer = ctx.new_session(port, args.baud)
                if getattr(args, 'fresh_hello', False):
                    writer.require_fresh_hello()
                writer.win32_rx = getattr(ser, 'rx_stats', None)
                ctx.log("PORT_OPEN port=%s baud=%d pnp=%s awaiting HELLO identity" % (port, args.baud, cand.get("pnp_device_id")))
                opened = time.monotonic()
                policy = HandshakePolicy(
                    args.handshake_timeout,
                    challenge_enabled=not getattr(args, "no_hello_challenge", False),
                    retries=getattr(args, "hello_retries", DEFAULT_HELLO_RETRIES),
                    interval=getattr(args, "hello_retry_interval", DEFAULT_HELLO_RETRY_INTERVAL))
                policy.start(opened)
                keepalive = KeepalivePolicy(
                    interval=getattr(args, "ping_interval", DEFAULT_PING_INTERVAL),
                    pong_timeout=getattr(args, "pong_timeout", DEFAULT_PONG_TIMEOUT),
                    enabled=not getattr(args, "no_keepalive", False))
                session_reason = "unknown"
                commands_sent = False
                command_queue = None
                logged_command_responses: set[int] = set()
                logged_command_unsupported: set[int] = set()
                identity_rejected = False
                try:
                    while True:
                        now = time.monotonic()
                        if run_deadline is not None and now >= run_deadline:
                            session_reason = "duration_reached"
                            if (writer.accepted and commands_sent and command_queue is not None
                                    and command_queue.mode == "queued"):
                                drain_inflight_at_terminal(ser, writer, command_queue, ctx, port,
                                                           terminal_drain_budget, session_reason)
                            break
                        if not writer.accepted:
                            if policy.expired(now):
                                writer.note_handshake("handshake_timeout",
                                                      elapsed_ms=round((now - opened) * 1000.0, 3))
                                ctx.reject(writer, "handshake_timeout", "",
                                           len(writer._pending_raw) + len(writer._buf),
                                           handshake=policy.status())
                                identity_rejected = True
                                break
                            if policy.take_challenge(now):
                                attempt = policy.challenges_sent
                                try:
                                    ser.write(writer.challenge)
                                    writer.record_tx(writer.challenge[:-1].decode('ascii'))
                                    writer.note_challenge(attempt)
                                    ctx.log("HELLO_CHALLENGE_SENT port=%s attempt=%d/%d bytes=%d" %
                                            (port, attempt, policy.max_challenges, len(writer.challenge)))
                                except SerialAccessError as exc:
                                    writer.note_handshake("hello_challenge_failed", attempt=attempt,
                                                          error=str(exc))
                                    ctx.log("HELLO_CHALLENGE_FAILED port=%s attempt=%d error=%s" %
                                            (port, attempt, exc))
                                    if exc.disconnected:
                                        raise
                                except OSError as exc:
                                    writer.note_handshake("hello_challenge_failed", attempt=attempt,
                                                          error=str(exc))
                                    ctx.log("HELLO_CHALLENGE_FAILED port=%s attempt=%d error=%s" %
                                            (port, attempt, exc))
                        command_busy = bool(command_queue is not None and any(
                            it.get("result") == "awaiting_response" for it in command_queue.items))
                        if writer.accepted and keepalive.started is not None:
                            if command_busy:
                                # The MCU serves commands synchronously.  While
                                # any command is awaiting its response (a long
                                # detail export in particular) neither send a
                                # new PING nor age an already-pending PONG
                                # deadline: it may be queued behind that data.
                                keepalive.defer_pending_while_busy(now)
                            elif keepalive.expire_pong(now):
                                writer.note_keepalive("pong_timeout",
                                                      pong_timeout_s=keepalive.pong_timeout,
                                                      timeouts_total=keepalive.pong_timeouts)
                                ctx.log("KEEPALIVE_PONG_TIMEOUT port=%s timeouts=%d" %
                                        (port, keepalive.pong_timeouts))
                            if not command_busy and not writer.fresh_rx_stalled(now) and keepalive.take_ping(now):
                                try:
                                    ser.write(PING_COMMAND)
                                except SerialAccessError as exc:
                                    keepalive.on_ping_write_failed()
                                    writer.note_keepalive("ping_write_failed", error=str(exc),
                                                          failures_total=keepalive.ping_write_failures)
                                    ctx.log("KEEPALIVE_PING_FAILED port=%s error=%s" % (port, exc))
                                    if exc.disconnected:
                                        raise
                                except OSError as exc:
                                    keepalive.on_ping_write_failed()
                                    writer.note_keepalive("ping_write_failed", error=str(exc),
                                                          failures_total=keepalive.ping_write_failures)
                                    ctx.log("KEEPALIVE_PING_FAILED port=%s error=%s" % (port, exc))
                                else:
                                    writer.record_tx("PING")
                                    writer.note_keepalive("ping_sent", ping_index=keepalive.pings_sent,
                                                          interval_s=keepalive.interval,
                                                          pong_timeout_s=keepalive.pong_timeout)
                                    ctx.log("KEEPALIVE_PING port=%s index=%d interval_s=%.3f" %
                                            (port, keepalive.pings_sent, keepalive.interval))
                        data = ser.read(4096)
                        if data:
                            writer.feed(data)
                            if command_queue is not None:
                                for done_item in command_queue.items:
                                    if done_item.get("received") and done_item["index"] not in logged_command_responses:
                                        logged_command_responses.add(done_item["index"])
                                        ctx.log("COMMAND_RESPONSE port=%s index=%d/%d stage=%s command=%s response_event=%s result=response send_utc=%s receive_utc=%s elapsed_ms=%.3f" %
                                                (port, done_item["index"], len(command_queue.items), done_item["stage"],
                                                 done_item["command"], done_item.get("response_event"),
                                                 done_item.get("sent_utc"), done_item.get("received_utc"),
                                                 done_item.get("elapsed_ms") or 0.0))
                                    elif done_item.get("result") == "unsupported" and done_item["index"] not in logged_command_unsupported:
                                        logged_command_unsupported.add(done_item["index"])
                                        ctx.log("COMMAND_UNSUPPORTED port=%s index=%d/%d stage=%s command=%s response_event=ERR result=unsupported waiting_for_next=1" %
                                                (port, done_item["index"], len(command_queue.items), done_item["stage"],
                                                 done_item["command"]))
                            if writer.accepted and not commands_sent:
                                send_commands = list(commands)
                                queue_plan = command_plan
                                if auto_commands:
                                    runtime_proto = "3" if writer.hello_fields.get("proto") == "3" else "2"
                                    send_commands = parse_commands(V3_DEFAULT_COMMANDS if runtime_proto == "3"
                                                                   else LEGACY_DEFAULT_COMMANDS)
                                    queue_plan = build_command_plan(commands="auto", protocol=runtime_proto)
                                elif command_plan["mode"] == "queued":
                                    # Informational protocol tag only; the wire shape is unchanged.
                                    queue_plan = dict(command_plan)
                                    queue_plan["protocol"] = str(writer.hello_fields.get("proto") or
                                                                 command_plan.get("protocol") or PROTO_VERSION)
                                if queue_plan["mode"] in ("queued", "legacy_pipelined"):
                                    command_queue = writer.arm_command_queue(
                                        queue_plan,
                                        timeout=getattr(args, "command_timeout", DEFAULT_COMMAND_TIMEOUT),
                                        stage_interval=getattr(args, "stage_interval", DEFAULT_STAGE_INTERVAL),
                                        detail_timeout=getattr(args, "detail_command_timeout", DEFAULT_DETAIL_COMMAND_TIMEOUT),
                                        detail_hard_timeout=getattr(args, "detail_hard_timeout", DETAIL_COMMAND_HARD_TIMEOUT),
                                        periodic_config=periodic_config if queue_plan["mode"] == "queued" else None)
                                    ctx.log("COMMAND_PLAN port=%s mode=%s preset=%s protocol=%s stages=%d commands=%d one_in_flight=%d same_session=1 command_timeout_s=%.3f stage_interval_s=%.3f" %
                                            (port, queue_plan["mode"], queue_plan.get("preset"), writer.hello_fields.get("proto"),
                                             len(queue_plan["stages"]), len(send_commands),
                                             1 if queue_plan["mode"] == "queued" else 0,
                                             command_queue.timeout_s, command_queue.stage_interval_s))
                                    if queue_plan["mode"] == "queued":
                                        for idx, st in enumerate(queue_plan["stages"], 1):
                                            ctx.log("COMMAND_STAGE_PLAN port=%s stage_index=%d/%d stage=%s commands=%s" %
                                                    (port, idx, len(queue_plan["stages"]), st["name"], ",".join(st["commands"])))
                                        commands_log = "staged:%s[%d]" % (queue_plan.get("preset"), len(send_commands))
                                    else:
                                        # --commands auto: preserve the 1.2.1 pipelined burst on the
                                        # wire, but account for each command in the queue record.
                                        commands_log = ",".join(send_commands) or "none"
                                        write_now = time.monotonic()
                                        while True:
                                            item = command_queue.static_send(write_now)
                                            if item is None:
                                                break
                                            cmd = item["command"]
                                            try:
                                                ser.write((cmd + "\n").encode("ascii"))
                                            except SerialAccessError as exc:
                                                command_queue.mark_write_failed(item, write_now, str(exc))
                                                ctx.log("COMMAND_WRITE_FAILED port=%s mode=legacy_pipelined command=%s error=%s" %
                                                        (port, cmd, exc))
                                                raise
                                            except OSError as exc:
                                                command_queue.mark_write_failed(item, write_now, str(exc))
                                                ctx.log("COMMAND_WRITE_FAILED port=%s mode=legacy_pipelined command=%s error=%s" %
                                                        (port, cmd, exc))
                                                break
                                            writer.record_tx(cmd)
                                            command_queue.mark_sent(item, write_now)
                                            ctx.log("COMMAND_SENT port=%s mode=legacy_pipelined index=%d/%d command=%s pipelined=1" %
                                                    (port, item["index"], len(command_queue.items), cmd))
                                elif auto_commands:
                                    # Defensive fallback; queue_plan above always arm the legacy record.
                                    for cmd in send_commands:
                                        ser.write((cmd + "\n").encode("ascii"))
                                        writer.record_tx(cmd)
                                        ctx.log("COMMAND_SENT port=%s mode=legacy_pipelined command=%s pipelined=1" % (port, cmd))
                                    commands_log = ",".join(send_commands) or "none"
                                else:
                                    # --commands none (or no items): keepalive only.
                                    commands_log = "none"
                                commands_sent = True
                                keepalive.start(time.monotonic())
                                writer.keepalive = keepalive
                                if hasattr(ctx, "_reconnect_deadline"):
                                    delattr(ctx, "_reconnect_deadline")
                                ctx.log("HANDSHAKE_OK port=%s serial=%s proto=%s version=%s "
                                        "hello_challenges=%d preamble_replayed=%d commands=%s "
                                        "keepalive=%s ping_interval_s=%.3f pong_timeout_s=%.3f" %
                                        (port, writer.hello_fields.get("serial"), writer.hello_fields.get("proto"),
                                         writer.hello_fields.get("version"), writer.hello_challenges,
                                         writer.preamble_replayed, commands_log,
                                         "PING" if keepalive.enabled else "disabled",
                                         keepalive.interval, keepalive.pong_timeout))
                            if args.max_events and sum(writer.counts.values()) >= args.max_events:
                                session_reason = "max_events_reached"
                                if (writer.accepted and commands_sent and command_queue is not None
                                        and command_queue.mode == "queued"):
                                    drain_inflight_at_terminal(ser, writer, command_queue, ctx, port,
                                                               terminal_drain_budget, session_reason)
                                break
                            if args.heartbeats and writer.counts["HEARTBEAT"] >= args.heartbeats:
                                session_reason = "heartbeat_target_reached"
                                if (writer.accepted and commands_sent and command_queue is not None
                                        and command_queue.mode == "queued"):
                                    drain_inflight_at_terminal(ser, writer, command_queue, ctx, port,
                                                               terminal_drain_budget, session_reason)
                                break
                            if writer.end_event is not None:
                                session_reason = "device_END_frame"
                                break
                        # Collector 1.3.0 queued command pump: strictly one
                        # in-flight command, response/timeout before the next.
                        pump_now = time.monotonic()
                        if commands_sent and writer.fresh_rx_stalled(pump_now):
                            rx_gap = pump_now - writer.last_rx_mono
                            session_reason = "rx_silence" if rx_gap >= FRESH_FRAME_LIMIT_S else "valid_frame_timeout"
                            ctx.log("%s port=%s gap_s=%.3f valid_frame_gap_s=%.3f close_for_fresh_hello=1" %
                                    (session_reason.upper(), port, rx_gap, pump_now - writer.last_valid_frame_mono))
                            break
                        if (writer.accepted and commands_sent and command_queue is not None
                                and (not wait_pong or keepalive.pongs_ok > 0)):
                            # A paced regulator dump can take several seconds. Do
                            # not start another periodic batch at a long run's
                            # stop boundary. Still drain, pump the initial queue,
                            # service PINGs and validate every incoming frame.
                            if (writer.detail_periodic is not None and
                                    (run_deadline is None or pump_now - opened < 60 or
                                     run_deadline - pump_now > 10.0)):
                                writer.detail_periodic.tick(
                                    pump_now, command_queue, writer.telemetry_status(),
                                    keepalive=keepalive)
                            while True:
                                item = command_queue.next_send(pump_now)
                                if item is None:
                                    break
                                cmd = item["command"]
                                try:
                                    ser.write((cmd + "\n").encode("ascii"))
                                except SerialAccessError as exc:
                                    command_queue.mark_write_failed(item, pump_now, str(exc))
                                    ctx.log("COMMAND_WRITE_FAILED port=%s index=%d/%d stage=%s command=%s error=%s" %
                                            (port, item["index"], len(command_queue.items), item["stage"], cmd, exc))
                                    if exc.disconnected:
                                        raise
                                    break
                                except OSError as exc:
                                    command_queue.mark_write_failed(item, pump_now, str(exc))
                                    ctx.log("COMMAND_WRITE_FAILED port=%s index=%d/%d stage=%s command=%s error=%s" %
                                            (port, item["index"], len(command_queue.items), item["stage"], cmd, exc))
                                    break
                                writer.record_tx(cmd)
                                command_queue.mark_sent(item, pump_now)
                                ctx.log("COMMAND_SENT port=%s index=%d/%d stage=%s command=%s timeout_s=%.3f interval_since_prev_send_ms=%s" %
                                        (port, item["index"], len(command_queue.items), item["stage"], cmd,
                                         command_queue.timeout_s, item.get("interval_since_prev_send_ms")))
                            expired_items = command_queue.expire(pump_now)
                            for timed_out in expired_items:
                                ctx.log("COMMAND_TIMEOUT port=%s index=%d/%d stage=%s command=%s elapsed_ms=%.3f timeout_ms=%.3f progress_frames=%d progress_extensions=%d classification=timeout waiting_for_next=1" %
                                        (port, timed_out["index"], len(command_queue.items), timed_out["stage"],
                                         timed_out["command"], timed_out.get("elapsed_ms") or 0.0,
                                         timed_out.get("timeout_ms") or command_queue.timeout_s * 1000.0,
                                         timed_out.get("progress_frames") or 0,
                                         timed_out.get("progress_extensions") or 0))
                        ctx.publish_status()
                except IdentityError as exc:
                    ctx.reject(writer, exc.reason, exc.observed_type, exc.raw_len,
                               handshake=policy.status())
                    identity_rejected = True
                except SerialAccessError as exc:
                    session_reason = "serial_error_disconnected" if exc.disconnected else "serial_error"
                    ctx.log("SERIAL_ERROR port=%s %s" % (port, exc))
                    if not writer.accepted:
                        ctx.reject(writer, session_reason, "", len(writer._pending_raw),
                                   handshake=policy.status())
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
                    if session_reason in ("rx_silence", "valid_frame_timeout"):
                        exit_reason, exit_code = session_reason, 2
                    else:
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


def watch_usb_events(args: argparse.Namespace) -> int:
    """Passive-only entry point: watch PnP/COM state, never open a serial port."""
    if os.name != "nt":
        print("watch is Windows-only in this build", file=sys.stderr)
        return 2
    out = Path(args.out).resolve()
    ctx = RunContext(out, "watch-usb-events", args)
    ctx.log("%s %s mode=watch passive_only=1 serial_port_opened=0 protocol_requests=0" % (TOOL, VERSION))
    run_deadline = time.monotonic() + args.duration if args.duration > 0 else None
    monitor = ctx.start_usb_monitor(args.usb_poll_interval)
    wait_budget = 4.0 if run_deadline is None else min(4.0, max(0.0, run_deadline - time.monotonic()))
    ready = ctx.wait_usb_monitor_ready(wait_budget) if wait_budget > 0 else False
    ctx.log("WATCH_STARTED duration_s=%s poll_interval_s=%.3f initial_snapshot=%s" % (
        args.duration if args.duration > 0 else "until_interrupt", monitor.poll_interval, str(ready).lower()))
    exit_reason, exit_code = "unknown", 0
    try:
        while True:
            if run_deadline is not None and time.monotonic() >= run_deadline:
                exit_reason, exit_code = "duration_reached", 0
                break
            thread = monitor._thread
            if thread is not None and not thread.is_alive():
                exit_reason, exit_code = "usb_monitor_unavailable", 2
                break
            time.sleep(0.05)
    except KeyboardInterrupt:
        exit_reason, exit_code = "operator_interrupt", 0
    ctx.log("USB_WATCH_EXIT reason=%s code=%d (passive monitor only; no serial port opened)" % (exit_reason, exit_code))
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
SELFTEST_FOREIGN = b"HELLO proto=2 version=other vid=0x2717 pid=0x9039 serial=EXAMPLE-USB-0001 transport=adb readonly=0\nSTATUS proto=2 seq=1 uptime_ms=1 kernel=should-not-be-retained\n"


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
        foreign = td_path / "foreign_adb_EXAMPLE-USB-0001.txt"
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
    c.add_argument("--commands", default=None,
                   help="comma-separated read-only whitelist commands after HELLO, 'auto' for the 1.2.1-compatible pipelined burst (v2 STATUS,REPORT; v3 %s), or 'none'. Omit --commands to use the new staged --preset flow (default preset: %s)" % (V3_DEFAULT_COMMANDS, DEFAULT_PRESET))
    c.add_argument("--preset", "--stages", dest="preset", default=None, metavar="NAME",
                   help="collector 1.3.0 staged diagnostic flow inside ONE accepted session: minimal, system, power, touch, extras, full/staged/all, or a comma-separated list in order (preset names: %s). Each stage/command is queued one at a time. Mutually exclusive with --commands. Default when neither option is given: %s (minimal -> system -> power -> touch -> extras)" % (", ".join(COMMAND_PRESETS), DEFAULT_PRESET))
    c.add_argument("--command-timeout", type=float, default=DEFAULT_COMMAND_TIMEOUT, metavar="SECONDS",
                   help="per-command response timeout for ordinary queued commands in queued/preset mode; a timeout is classified separately from a late or valid response (default %.1f). P3-C.29 detail commands use --detail-command-timeout instead" % DEFAULT_COMMAND_TIMEOUT)
    c.add_argument("--detail-command-timeout", type=float, default=DEFAULT_DETAIL_COMMAND_TIMEOUT, metavar="SECONDS",
                   help="initial and per-progress idle timeout for WDT_DETAIL/REGULATOR_DETAIL/BATTERY_DETAIL/MT6360/VBIF/TOUCH_DETAIL/ANDROID_OBS in queued mode; every validated META/chunk/DECODED extends it (default %.1f)" % DEFAULT_DETAIL_COMMAND_TIMEOUT)
    c.add_argument("--detail-hard-timeout", type=float, default=DETAIL_COMMAND_HARD_TIMEOUT, metavar="SECONDS",
                   help="absolute cap from send time for a progress-extended detail command (default %.1f)" % DETAIL_COMMAND_HARD_TIMEOUT)
    c.add_argument("--detail-periodic", choices=("auto", "on", "off"), default="auto",
                   help="bounded periodic resampling of detail commands after the first sweep; auto enables for queued full/staged/all/detail plans, off for legacy/custom/minimal (default auto)")
    for _cmd, _option in DETAIL_PERIOD_OPTIONS.items():
        _flag = "--detail-" + _cmd.lower().replace("_detail", "").replace("_", "-") + "-period"
        _dest = _option
        c.add_argument(_flag, dest=_dest, type=float, default=DEFAULT_DETAIL_PERIODS[_cmd], metavar="SECONDS",
                       help="host seconds between %s samples (strictly > 0; default %.1f)" % (_cmd, DEFAULT_DETAIL_PERIODS[_cmd]))
    c.add_argument("--detail-stale-after-periods", type=float, default=DEFAULT_STALE_AFTER_PERIODS, metavar="MULTIPLIER",
                   help="freshness threshold = source period * multiplier; stale/closed samples are never current (default %.1f)" % DEFAULT_STALE_AFTER_PERIODS)
    c.add_argument("--stage-interval", type=float, default=DEFAULT_STAGE_INTERVAL, metavar="SECONDS",
                   help="optional gap between completed stages of the same session; 0 = next stage immediately after the previous stage's last response/timeout (default %.1f)" % DEFAULT_STAGE_INTERVAL)
    gate = c.add_mutually_exclusive_group()
    gate.add_argument("--no-hello-challenge", action="store_true", help="do not send read-only HELLO challenges after opening a candidate port")
    gate.add_argument('--fresh-hello', action='store_true', help='C99 B3 only: require per-open HELLO echo, no legacy fallback')
    c.add_argument("--hello-retries", type=int, default=DEFAULT_HELLO_RETRIES,
                   help="additional read-only HELLO challenges before handshake timeout (default %d)" % DEFAULT_HELLO_RETRIES)
    c.add_argument("--hello-retry-interval", type=float, default=DEFAULT_HELLO_RETRY_INTERVAL,
                   help="seconds between HELLO challenges (default %.1f)" % DEFAULT_HELLO_RETRY_INTERVAL)
    c.add_argument('--require-initial-pong', action='store_true',
                   help='Hold the queued preset until the first timely keepalive PONG (no command retries)')
    c.add_argument("--ping-interval", type=float, default=DEFAULT_PING_INTERVAL, metavar="SECONDS",
                   help="after HELLO acceptance send PING on the same open COM session every N monotonic seconds while no command is awaiting a response; PING send and pending-PONG expiry are deferred while the device is busy answering a command (default %.1f)" % DEFAULT_PING_INTERVAL)
    c.add_argument("--pong-timeout", type=float, default=DEFAULT_PONG_TIMEOUT, metavar="SECONDS",
                   help="seconds to wait for PONG before recording a keepalive timeout (default %.1f)" % DEFAULT_PONG_TIMEOUT)
    c.add_argument("--no-keepalive", action="store_true",
                   help="disable post-handshake PING keepalive (diagnostic negative control only; handshake and identity gate stay active)")
    c.add_argument("--duration", type=float, default=0.0, help="overall seconds to collect; 0 = until END/stop condition")
    c.add_argument("--terminal-drain-timeout", type=float, default=TERMINAL_DRAIN_MAX_S, metavar="SECONDS",
                   help="after a host stop (duration/max-events/heartbeat target), read-only drain time for one already-sent queued command before cancelling it; no new requests are sent (default %.1f)" % TERMINAL_DRAIN_MAX_S)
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
    c.add_argument("--no-usb-events", action="store_true", help="disable the passive USB PnP/COM event monitor (no usb_events.jsonl, pnp_snapshots.jsonl or usb_event_summary.json)")
    c.add_argument("--simulated", action="store_true",
                   help="mark this run as SIMULATED (fixture/PTY/init.sim evidence); propagated to live_status.json, latest_telemetry.json and manifest.json. Never inferred from a version string.")
    c.add_argument("--usb-poll-interval", type=float, default=DEFAULT_USB_POLL_INTERVAL, metavar="SECONDS", help="passive WMI snapshot interval in seconds, 0.1..60 (default %(default)s)")
    w = sub.add_parser("watch", help="passively watch USB PnP/COM events only; never opens a serial port")
    w.add_argument("--out", required=True, help="new output directory for passive event logs and summary")
    w.add_argument("--duration", type=float, default=0.0, help="seconds to watch; 0 = until Ctrl-C (default)")
    w.add_argument("--usb-poll-interval", type=float, default=DEFAULT_USB_POLL_INTERVAL, metavar="SECONDS", help="passive WMI snapshot interval in seconds, 0.1..60 (default %(default)s)")
    r = sub.add_parser("replay", help="run the same parser/identity/evidence pipeline on transcript files")
    r.add_argument("--input", action="append", required=True, help="raw transcript file; repeat to simulate reconnect sessions")
    r.add_argument("--out", required=True)
    r.add_argument("--baud", type=int, default=115200)
    r.add_argument("--chunk-size", type=int, default=37, help="deliberately split reads into small chunks to exercise line buffering")
    r.add_argument("--simulated", action="store_true",
                   help="mark replayed fixture transcript evidence as SIMULATED")
    l = sub.add_parser("list", help="list Windows COM ports mapped to the begonia diagnostic VID/PID")
    l.add_argument("--all", action="store_true", help="show every COM PnP port, marking target matches")
    l.add_argument("--json", action="store_true")
    for action in (c, w, r, l):
        action.add_argument('--usb-profile', choices=('acm', 'composite'), default='acm',
                            help='ACM d6d6 (default) or C92 composite d6d8 MI_01 with mandatory B3')
    sub.add_parser("self-test", help="hermetic replay/parser/evidence self-test (no hardware required)")
    return ap


def main() -> int:
    global TARGET_PID
    args = build_parser().parse_args()
    TARGET_PID = COMPOSITE_PID if getattr(args, 'usb_profile', 'acm') == 'composite' else '0xd6d6'
    try:
        if args.cmd == "collect":
            return collect_live(args)
        if args.cmd == "replay":
            rc, _ = replay(args)
            return rc
        if args.cmd == "list":
            return list_ports(args)
        if args.cmd == "watch":
            return watch_usb_events(args)
        if args.cmd == "self-test":
            return self_test()
    except ValueError as exc:
        print("collector: %s" % exc, file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
