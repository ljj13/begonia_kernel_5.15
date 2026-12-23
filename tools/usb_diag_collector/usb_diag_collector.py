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
import subprocess
import sys
import tempfile
import threading
import time
import zlib

TOOL = "begonia-usbdiag-collector"
VERSION = "1.2.1"
MANIFEST_SCHEMA = "begonia-usbdiag-collector-manifest/1"
SESSION_SCHEMA = "begonia-usbdiag-collector-session/1"
USB_EVENTS_SCHEMA = "begonia-usbdiag-usb-events/1"
PNP_SNAPSHOT_SCHEMA = "begonia-usbdiag-pnp-snapshot/1"
USB_EVENT_SUMMARY_SCHEMA = "begonia-usbdiag-usb-event-summary/1"
TARGET_VID = "0x18d1"
TARGET_PID = "0xd6d6"
TARGET_SERIAL_PREFIX = "BEGONIA-P3D6-"
TARGET_TRANSPORT = "cdc-acm"
PROTO_VERSION = "2"
SUPPORTED_PROTO_VERSIONS = ("2", "3")
UNRELATED_USB_SERIALS = ("3FYBB24914202624",)
DEFAULT_USB_POLL_INTERVAL = 1.0
MAX_USB_EVENT_RECORDS = 10000
MAX_PNP_SNAPSHOT_RECORDS = 600
WHITELIST = ("PING", "STATUS", "HELLO", "VERSION", "LOGS", "REPORT", "HELP",
             "SCREEN", "UPTIME", "HEARTBEAT", "KERNEL_LOG", "BOOT_STAGE",
             "WATCHDOG", "REGULATOR", "BATTERY", "THERMAL", "UFS", "USB",
             "RTC", "TOUCH", "DRIVER_STATUS", "REBOOT_REASON", "ERROR",
             "SUMMARY")
LEGACY_DEFAULT_COMMANDS = "STATUS,REPORT"
V3_DEFAULT_COMMANDS = ("VERSION,UPTIME,HEARTBEAT,BOOT_STAGE,USB,UFS,"
                       "WATCHDOG,BATTERY,REGULATOR,THERMAL,RTC,TOUCH,"
                       "DRIVER_STATUS,REBOOT_REASON,ERROR,SUMMARY")
DEFAULT_COMMANDS = "auto"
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
    if any(serial in text for serial in UNRELATED_USB_SERIALS):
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
        "unrelated_serial_match": any(serial in instance_id.upper() for serial in UNRELATED_USB_SERIALS),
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
                    "unrelated_serial_prefixes_excluded": list(UNRELATED_USB_SERIALS),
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
            "last_rtt_ms": self.last_rtt_ms,
            "max_rtt_ms": self.max_rtt_ms,
            "avg_rtt_ms": avg,
        }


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
        self._rx_bytes = 0
        self._tx_bytes = 0
        self._frames_sent = 0
        self.counts = collections.Counter()
        self.crc_errors = 0
        self.bad_frames = 0
        self.dropped_frames = 0
        self.v3_frames = 0
        self.last_v3_seq = None
        self.end_event: dict | None = None
        self.hello_fields: dict = {}
        self.hello_challenges = 0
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
        self.last_rx_mono: float | None = None
        self.max_rx_gap_ms: float | None = None

    def note_keepalive(self, event: str, **fields) -> dict:
        """Append one host-side keepalive accounting record (never device noise)."""
        rec = {"host_time": utc_now(),
               "host_mono_ms": round((time.monotonic() - self.t0) * 1000.0, 3),
               "event": event}
        rec.update(fields)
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

    def note_challenge(self, attempt: int) -> None:
        self.hello_challenges += 1
        self.hello_challenge_bytes += len(HELLO_CHALLENGE)
        self.note_handshake("hello_challenge_sent", attempt=attempt,
                            bytes=len(HELLO_CHALLENGE), command="HELLO")

    def handshake_status(self) -> dict:
        return {
            "hello_received": self.accepted,
            "first_rx_utc": self.first_rx_utc,
            "hello_utc": self.hello_utc,
            "hello_challenges": self.hello_challenges,
            "hello_challenge_bytes": self.hello_challenge_bytes,
            "preamble_frames": self.preamble_frames,
            "preamble_bytes": self.preamble_bytes,
            "preamble_types": dict(sorted(self.preamble_types.items())),
            "preamble_replayed": self.preamble_replayed,
            "preamble_dropped": 0,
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

    def _flush_chunks(self, chunks: list[dict]) -> None:
        for rec in chunks:
            self._files["chunks"].write(json.dumps(rec, separators=(",", ":")) + "\n")
        self._files["chunks"].flush()

    def feed(self, data: bytes) -> None:
        if not data:
            return
        if self.first_rx_utc is None:
            self.first_rx_utc = utc_now()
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
            if ok:
                self.hello_fields = dict(parsed["fields"])
                self._accept()
                self._emit(parsed, line_bytes, host, terminated)
                return
            if parsed.get("type") in PREAMBLE_FRAME_TYPES:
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
        self.hello_utc = utc_now()
        self.preamble_replayed = len(self._pending_events)
        self.note_handshake("hello_accepted",
                            proto=self.hello_fields.get("proto"),
                            version=self.hello_fields.get("version"),
                            preamble_frames_replayed=self.preamble_replayed)
        self._flush_chunks(self._pending_chunks)
        self._pending_chunks.clear()
        # Replay any known v2 preamble frames that arrived before HELLO.
        # They were held in memory only, so nothing untrusted was persisted.
        for ev in self._pending_events:
            self._write_event(ev)
        self._pending_events.clear()

    def _emit(self, parsed: dict, line_bytes: bytes, host: dict, terminated: bool) -> None:
        self._line_no += 1
        self.counts[parsed["type"]] += 1
        if self.accepted and parsed["type"] == "PONG" and self.keepalive is not None:
            outcome, rtt = self.keepalive.on_pong(time.monotonic())
            if outcome == "ok":
                self.keepalive_last_pong_ok_utc = utc_now()
                self.note_keepalive("pong_ok", rtt_ms=rtt, pings_ok=self.keepalive.pongs_ok)
            elif outcome == "late":
                self.note_keepalive("pong_late", rtt_ms=rtt, timeouts_total=self.keepalive.pong_timeouts)
            else:
                self.note_keepalive("pong_unsolicited", pongs_received=self.keepalive.pongs_received)
        if parsed["type"] == "BAD_FRAME":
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
        pending_raw = bytes(self._pending_raw)
        self._pending_raw.clear()
        ev = {"host_time": host["host_time"], "host_unix_ms": host["host_unix_ms"],
              "host_mono_ms": host["host_mono_ms"], "session": self.session_no,
              "port": self.port, "line_no": self._line_no, "event": parsed["type"],
              "raw": parsed["raw"], "fields": parsed["fields"],
              "protocol": parsed.get("protocol", 2)}
        if parsed.get("v3"):
            ev["frame"] = parsed["v3"]
        if parsed["type"] == "BAD_FRAME" and parsed.get("v3_error"):
            ev["v3_error"] = parsed["v3_error"]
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

    def keepalive_status(self) -> dict:
        if self.keepalive is None:
            return {"schema": KeepalivePolicy.SCHEMA, "enabled": False,
                    "applicable": False, "reason": "no_live_keepalive_policy_attached"}
        st = self.keepalive.status()
        st["applicable"] = True
        st["last_pong_ok_utc"] = self.keepalive_last_pong_ok_utc
        st["max_rx_gap_ms"] = self.max_rx_gap_ms
        st["reauthenticate_on_reconnect"] = True
        return st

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
        for key in ("chunks", "events", "diag", "csv", "keepalive"):
            self._files[key].flush()
            self._files[key].close()
        self._files["raw"].close()
        ended_utc, ended_ms = utc_now(), unix_ms()
        files = {}
        for name in ("raw.bin", "raw_chunks.jsonl", "events.jsonl", "status.csv", "diagnostics.log", "keepalive.jsonl"):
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
            "bad_frames": self.bad_frames, "dropped_frames": self.dropped_frames,
            "handshake": self.handshake_status(),
            "keepalive": self.keepalive_status(),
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
        self.usb_monitor = None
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
        return SessionWriter(self.out_dir, self.session_counter, port, baud)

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
                       "accepted_lines": sum(s["line_count"] for s in self.sessions)},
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


def collect_live(args: argparse.Namespace) -> int:
    if not IS_WINDOWS:
        print("collect is Windows-only in this build; replay and self-test run everywhere", file=sys.stderr)
        return 2
    auto_commands = args.commands.strip().lower() == "auto"
    commands = [] if auto_commands else parse_commands(args.commands)
    explicit = normalize_port(args.port) if args.port else None
    out = Path(args.out).resolve()
    ctx = RunContext(out, "collect-live", args)
    ctx.log("%s %s target VID=%s PID=%s serial_prefix=%s explicit_port=%s" %
            (TOOL, VERSION, TARGET_VID, TARGET_PID, TARGET_SERIAL_PREFIX, explicit or "auto-discovery"))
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
                identity_rejected = False
                try:
                    while True:
                        now = time.monotonic()
                        if run_deadline is not None and now >= run_deadline:
                            session_reason = "duration_reached"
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
                                    ser.write(HELLO_CHALLENGE)
                                    writer.record_tx("HELLO")
                                    writer.note_challenge(attempt)
                                    ctx.log("HELLO_CHALLENGE_SENT port=%s attempt=%d/%d bytes=%d" %
                                            (port, attempt, policy.max_challenges, len(HELLO_CHALLENGE)))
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
                        if writer.accepted and keepalive.started is not None:
                            if keepalive.expire_pong(now):
                                writer.note_keepalive("pong_timeout",
                                                      pong_timeout_s=keepalive.pong_timeout,
                                                      timeouts_total=keepalive.pong_timeouts)
                                ctx.log("KEEPALIVE_PONG_TIMEOUT port=%s timeouts=%d" %
                                        (port, keepalive.pong_timeouts))
                            if keepalive.take_ping(now):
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
                            if writer.accepted and not commands_sent:
                                send_commands = list(commands)
                                if auto_commands:
                                    if writer.hello_fields.get("proto") == "3":
                                        send_commands = parse_commands(V3_DEFAULT_COMMANDS)
                                    else:
                                        send_commands = parse_commands(LEGACY_DEFAULT_COMMANDS)
                                for cmd in send_commands:
                                    ser.write((cmd + "\n").encode("ascii"))
                                    writer.record_tx(cmd)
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
                                         writer.preamble_replayed, ",".join(send_commands) or "none",
                                         "PING" if keepalive.enabled else "disabled",
                                         keepalive.interval, keepalive.pong_timeout))
                            if args.max_events and sum(writer.counts.values()) >= args.max_events:
                                session_reason = "max_events_reached"
                                break
                            if args.heartbeats and writer.counts["HEARTBEAT"] >= args.heartbeats:
                                session_reason = "heartbeat_target_reached"
                                break
                            if writer.end_event is not None:
                                session_reason = "device_END_frame"
                                break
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
    c.add_argument("--no-hello-challenge", action="store_true", help="do not send read-only HELLO challenges after opening a candidate port")
    c.add_argument("--hello-retries", type=int, default=DEFAULT_HELLO_RETRIES,
                   help="additional read-only HELLO challenges before handshake timeout (default %d)" % DEFAULT_HELLO_RETRIES)
    c.add_argument("--hello-retry-interval", type=float, default=DEFAULT_HELLO_RETRY_INTERVAL,
                   help="seconds between HELLO challenges (default %.1f)" % DEFAULT_HELLO_RETRY_INTERVAL)
    c.add_argument("--ping-interval", type=float, default=DEFAULT_PING_INTERVAL, metavar="SECONDS",
                   help="after HELLO acceptance send PING on the same open COM session every N monotonic seconds (default %.1f)" % DEFAULT_PING_INTERVAL)
    c.add_argument("--pong-timeout", type=float, default=DEFAULT_PONG_TIMEOUT, metavar="SECONDS",
                   help="seconds to wait for PONG before recording a keepalive timeout (default %.1f)" % DEFAULT_PONG_TIMEOUT)
    c.add_argument("--no-keepalive", action="store_true",
                   help="disable post-handshake PING keepalive (diagnostic negative control only; handshake and identity gate stay active)")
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
    c.add_argument("--no-usb-events", action="store_true", help="disable the passive USB PnP/COM event monitor (no usb_events.jsonl, pnp_snapshots.jsonl or usb_event_summary.json)")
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
