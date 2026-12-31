#!/usr/bin/env python3
"""Begonia USB Diagnostic Dashboard 3.0 (read-only local web viewer).

The dashboard is a *reader*: it opens no serial port, invokes no adb/fastboot
or hardware command, and never archives or edits collector output.  It binds
only to 127.0.0.1 and only GET/HEAD are allowed.

State is deliberately explicit and mutually exclusive:
  LIVE        fresh collector heartbeat, connected, not finished; fresh-HELLO also requires frame progress
  REPLAY      archived/replayed recording (never presented as live)
  SIMULATED   synthetic/demo/long-run fixture (never presented as live)
  DISCONNECTED fresh collector said the session ended; readings are stale
  STALE       no fresh heartbeat / archived static output; last data retained
  NO_DATA     nothing readable yet
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import diagnostics as diag_engine  # noqa: E402  (sibling module, stdlib-only)

VERSION = "3.2.0"
DASHBOARD_SCHEMA = "begonia-usbdiag-dashboard/3"
DASHBOARD_VERSION = VERSION
COLLECTOR_TARGET_VERSION = "1.6.0"
LOOPBACK_HOST = "127.0.0.1"
HOST = LOOPBACK_HOST
DEFAULT_PORT = 8765
PORT = DEFAULT_PORT
MILESTONES = (60, 120, 180, 240, 300, 600)
DEFAULT_STALE_AFTER_S = 15.0
# Monotonic and UTC elapsed for one anchor must agree to this tolerance.
# Larger differences indicate a different host's monotonic epoch or clock skew.
CAPTURE_CLOCK_TOLERANCE_S = 5.0
TOPOLOGY = ("usb_phy", "mtu3", "udc", "gadget")

_UI_PATH = Path(__file__).resolve().with_name("ui.html")
_INDEX_HTML_FALLBACK = (
    "<!doctype html><meta charset='utf-8'><title>Begonia USB Diagnostics</title>"
    "<body><h1>Begonia USB Diagnostic Dashboard 3.0</h1>"
    "<p>read-only host viewer — dashboard_ui_missing: install ui.html beside server.py</p></body>"
)


def _ui_html() -> str:
    try:
        return _UI_PATH.read_text(encoding="utf-8")
    except OSError:
        return _INDEX_HTML_FALLBACK


def _utc_iso(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_utc(value):
    """Best-effort UTC epoch seconds; None when absent/unparseable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        if v > 1e12:
            v /= 1000.0
        return v if v > 0 else None
    s = str(value).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        pass
    try:
        v = float(s)
        return v / 1000.0 if v > 1e12 else v
    except ValueError:
        return None


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        s = value.strip()
        try:
            return int(s, 0)
        except ValueError:
            try:
                return float(s)
            except ValueError:
                return None
    return None


def _int(value, default=0):
    n = _num(value)
    if n is None:
        return default
    try:
        return int(n)
    except (ValueError, OverflowError):
        return default


def _float(value, default=None):
    n = _num(value)
    if n is None:
        return default
    try:
        return float(n)
    except (ValueError, OverflowError):
        return default


def _read_json(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _tail_jsonl(path: Path, limit: int):
    """Return up to the last *limit* valid objects. Corrupt tails are skipped."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    for line in reversed(text.splitlines()):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
            if len(out) >= limit:
                break
    out.reverse()
    return out


_KEY_SESSION_EVENTS = frozenset((
    "HELLO", "VERSION", "UPTIME", "BOOT_STAGE", "USB", "UFS", "WATCHDOG",
    "RTC", "REGULATOR", "BATTERY", "THERMAL", "TOUCH", "DRIVER_STATUS",
    "REBOOT_REASON", "ERROR", "SUMMARY",
))
_STREAM_SESSION_EVENTS = frozenset(("HEARTBEAT", "KLOG", "LOG", "SCREEN", "STATUS", "PING", "PONG"))


def _model_events(path: Path, limit: int):
    """Last *limit* events plus every one-shot diagnostic response.

    A long session emits thousands of HEARTBEAT/KLOG/STATUS rows after the
    initial command burst.  Taking only the tail would silently drop BATTERY,
    TOUCH, DRIVER_STATUS, RTC and REGULATOR responses from the Dashboard.
    Keep those events regardless of age, de-duplicated by line index.
    """
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    tail = []
    tail_idx = set()
    keyed = {}
    for idx in range(len(lines) - 1, -1, -1):
        line = lines[idx]
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if len(tail) < limit:
            tail.append(row)
            tail_idx.add(idx)
        # Keep every one-shot response, including additive diagnostic META /
        # CHUNK / DECODED / END frames whose names this reader may not know yet.
        # Only the high-rate streams are bounded by the tail window.
        event_name = str(row.get("event") or "")
        if event_name in _KEY_SESSION_EVENTS or event_name not in _STREAM_SESSION_EVENTS:
            keyed[idx] = row
    tail.reverse()
    prefix = [row for idx, row in sorted(keyed.items()) if idx not in tail_idx]
    return prefix + tail


def _merge_sessions(manifest, status):
    """Merge manifest summaries with realtime session entries by session id."""
    merged = {}
    sources = []
    if manifest:
        sources.append(manifest.get("sessions"))
    if status:
        sources.append(status.get("sessions"))
    for source in sources:
        if not isinstance(source, list):
            continue
        for entry in source:
            if not isinstance(entry, dict):
                continue
            try:
                no = int(entry.get("session"))
            except (TypeError, ValueError):
                continue
            base = merged.get(no, {})
            updated = dict(base)
            updated.update(entry)
            updated["session"] = no
            merged[no] = updated
    return [merged[k] for k in sorted(merged)]


def _session_dir(root: Path, no: int):
    for name in ("session_%03d" % no, ".session_%03d.partial" % no,
                 "session_%03d.partial" % no, "session_%d" % no):
        candidate = root / name
        if candidate.is_dir():
            return candidate
    return None


def _is_error_text(text: str) -> bool:
    s = str(text).lower()
    # Benign numeric zero diagnostics are common in status/klog lines.
    s = re.sub(r"\b(errors?|warnings?|last_errno|errno|err|ret|retval|fail|fails|failed|timeouts?)\s*[=:]\s*0\b", " ", s)
    return bool(re.search(r"\b(error|failed|failure|timeout|timed out|panic|oops|bug:|unable|fault|underrun|overrun|watchdog reset)\b", s))


def _normalize_battery_text(telemetry: dict, text: str):
    kv = dict(re.findall(r"([A-Za-z0-9_]+)=([^\s]+)", text))
    def put(name, value):
        if value is not None and value != "":
            telemetry[name] = value
    if "POWER_SUPPLY_CAPACITY" in kv:
        put("battery_percent", _int(kv["POWER_SUPPLY_CAPACITY"], None))
    if "POWER_SUPPLY_VOLTAGE_NOW" in kv:
        put("battery_voltage_uv", _int(kv["POWER_SUPPLY_VOLTAGE_NOW"], None))
    if "POWER_SUPPLY_CURRENT_NOW" in kv:
        put("battery_current_ua", _int(kv["POWER_SUPPLY_CURRENT_NOW"], None))
    if "POWER_SUPPLY_CURRENT_AVG" in kv:
        put("battery_current_avg_ua", _int(kv["POWER_SUPPLY_CURRENT_AVG"], None))
    if "POWER_SUPPLY_TEMP" in kv:
        raw = _float(kv["POWER_SUPPLY_TEMP"])
        if raw is not None:
            put("battery_temp_c", round(raw / 10.0, 1))
    for src, dst in (("POWER_SUPPLY_STATUS", "battery_status"),
                     ("POWER_SUPPLY_HEALTH", "battery_health"),
                     ("POWER_SUPPLY_TECHNOLOGY", "battery_technology"),
                     ("POWER_SUPPLY_NAME", "battery_name"),
                     ("POWER_SUPPLY_TYPE", "battery_type"),
                     ("POWER_SUPPLY_PRESENT", "battery_present"),
                     ("POWER_SUPPLY_CHARGE_COUNTER", "battery_charge_counter"),
                     ("POWER_SUPPLY_CHARGE_FULL_DESIGN", "battery_charge_full_design_ua")):
        if src in kv:
            put(dst, kv[src])


def _normalize_temperature(telemetry: dict, raw):
    val = _float(raw)
    if val is None:
        return
    a = abs(val)
    if a >= 1000:
        c = val / 1000.0
        telemetry["temperature_mc"] = int(round(val))
    elif a >= 100:
        c = val / 10.0
        telemetry["temperature_mc"] = int(round(val * 100))
    else:
        c = val
        telemetry["temperature_mc"] = int(round(val * 1000))
    telemetry["temperature_c"] = round(c, 2)


_DIRECT_FIELDS = (
    "version", "proto", "kernel", "udc", "udc_state", "gadget", "gadget_ready",
    "speed", "usb", "ufs", "ufs_driver", "watchdog", "wdt_identity",
    "wdt_timeout", "wdt_timeleft", "wdt_keepalive", "boot_stage", "battery",
    "battery_voltage_uv", "battery_current_ua", "battery_percent",
    "temperature", "temperature_c", "wdt_pings", "reset_reason",
    "reboot_reason", "last_reboot_reason", "uptime_ms", "system_uptime_s",
    "usb_phy", "mtu3", "drm", "acm", "ttygs", "acm_sessions", "host_seen",
    "host_idle_ms", "host_cmds", "bad_cmds", "errors", "warnings", "touch",
    "driver_status", "rtc", "regulator", "udc_status", "udc_ready",
    "fb_ready", "dashboard_ready", "last_errno", "configured",
    "host_connected", "rx", "tx",
    # P1 (P3-C.28): unified tri-state rails + dash2-grammar touch state
    "vs1", "vs2", "vcore", "touch_driver",
)


# P1 (P3-C.28) bounded pagination for long read-only text commands.  init.c's
# send_text_command emits a single legacy frame when the flattened output fits
# one chunk and otherwise numbered chunks (<TYPE> ... chunks=N chunk=i ...).
# The reassembler below is bounded in both count and characters per chunk so a
# malformed or hostile stream cannot grow the read-only model without limit.
REGULATOR_MAX_CHUNKS = 64
REGULATOR_MAX_CHUNK_CHARS = 8192
_REGULATOR_CHUNK_META = ("regulator_chunks", "regulator_truncated", "regulator_incomplete",
                         "regulator_expected_chunks", "regulator_received_chunks", "regulator_chars")


def _absorb_regulator(telemetry: dict, ev: dict, fields: dict, reg_state):
    """Fold REGULATOR frames into one snapshot; bounded chunk reassembly."""
    present = fields.get("present")
    text = fields.get("text")
    chunks_raw = fields.get("chunks")
    if chunks_raw is None:
        # Legacy single-frame snapshot (or a fresh one-frame reply): it is
        # complete on arrival and cancels any partial chunk run before it.
        if reg_state is not None:
            reg_state.clear()
        for meta in _REGULATOR_CHUNK_META:
            telemetry.pop(meta, None)
        if present in (0, "0", False, "false", "False"):
            telemetry["regulator"] = "unavailable"
        elif isinstance(text, str) and text.strip():
            telemetry["regulator"] = text.strip()
        elif present is not None:
            telemetry["regulator"] = "present"
        return
    if reg_state is None:
        return
    try:
        total = int(str(chunks_raw))
        index = int(str(fields.get("chunk")))
    except (TypeError, ValueError):
        reg_state["malformed"] = _int(reg_state.get("malformed"), 0) + 1
        return
    if total < 1 or total > REGULATOR_MAX_CHUNKS or index < 0 or index >= total:
        reg_state["malformed"] = _int(reg_state.get("malformed"), 0) + 1
        return
    if not isinstance(text, str):
        reg_state["malformed"] = _int(reg_state.get("malformed"), 0) + 1
        return
    text = text.rstrip("\r\n")
    if len(text) > REGULATOR_MAX_CHUNK_CHARS:
        reg_state["oversize"] = _int(reg_state.get("oversize"), 0) + 1
        return
    session = ev.get("session")
    if index == 0:
        # index 0 always starts a new transmission; a partial predecessor is
        # discarded and can never be spliced into this one.
        reg_state.clear()
        reg_state.update({"session": session, "total": total, "parts": {},
                          "truncated": str(fields.get("truncated", "0")).lower() in ("1", "true"),
                          "present": present})
        telemetry["regulator_expected_chunks"] = total
        telemetry.pop("regulator_incomplete", None)
        telemetry.pop("regulator_received_chunks", None)
        telemetry.pop("regulator_truncated", None)
        telemetry.pop("regulator_chunks", None)
        telemetry.pop("regulator_chars", None)
    if not reg_state or reg_state.get("total") != total or reg_state.get("session") != session:
        # Orphan/late chunk that does not belong to the active run.
        return
    reg_state["parts"][index] = text
    parts = reg_state["parts"]
    received = len([i for i in range(total) if i in parts])
    if received == total:
        assembled = "".join(parts[i] for i in range(total))
        telemetry["regulator"] = assembled.strip() or ("unavailable" if str(reg_state.get("present")) in ("0", "False", "false") else "present")
        telemetry["regulator_chunks"] = total
        telemetry["regulator_truncated"] = bool(reg_state.get("truncated"))
        telemetry["regulator_chars"] = len(assembled)
        telemetry.pop("regulator_expected_chunks", None)
        telemetry.pop("regulator_incomplete", None)
        telemetry.pop("regulator_received_chunks", None)
        reg_state.clear()
    else:
        telemetry["regulator_incomplete"] = True
        telemetry["regulator_received_chunks"] = received


def _absorb_event(telemetry: dict, ev: dict, kernel_log: list, error_log: list, touch_seen: list, driver_seen: list, reg_state: dict = None, diag_state: dict = None):
    typ = str(ev.get("event") or "")
    fields = ev.get("fields") if isinstance(ev.get("fields"), dict) else {}
    host_time = ev.get("host_time")
    # Ring/kernel log lines carry their own log timestamps (and may contain
    # status-like words); they are evidence for the log viewer, never a source
    # of live telemetry fields.
    if typ in ("KLOG", "LOG", "KLOG_END"):
        if isinstance(fields.get("text"), str):
            entry = {"host_time": host_time, "event": typ, "text": fields["text"]}
            kernel_log.append(entry)
            if _is_error_text(fields["text"]):
                error_log.append(entry)
        return
    diag_kind = None
    if diag_state is not None:
        diag_kind = diag_engine.ingest(diag_state, typ, fields, ev)
        # Wire/diagnostic snapshots are structured evidence, not human ring-log lines.
        if diag_kind is not None:
            # Legacy REGULATOR text is also a structured diagnostic sample.
            # Keep feeding the bounded chunk reassembler used by telemetry, so
            # the diagnostics view does not make the legacy API field vanish.
            if typ == "REGULATOR" and isinstance(fields, dict) and fields:
                _absorb_regulator(telemetry, ev, fields, reg_state)
            return
    if fields:
        previous_udc = telemetry.get("udc")
        for key in _DIRECT_FIELDS:
            if key in fields and fields[key] is not None and not isinstance(fields[key], (dict, list)):
                telemetry[key] = fields[key]
        # P1: STATUS/HEARTBEAT carry touch=PASS|WAIT|FAIL|unknown (dash2 grammar).
        # Prefer it for the badge; keep any richer TOUCH text under "touch".
        if typ in ("STATUS", "HEARTBEAT") and fields.get("touch") is not None:
            telemetry["touch_state"] = str(fields["touch"]).upper()
            if fields.get("touch_driver"):
                telemetry["touch_driver"] = str(fields["touch_driver"])
            touch_seen.append({"host_time": host_time, "event": typ + ":touch"})
        # Status/SCREEN evidence: never let a READY state overwrite the UDC controller name.
        if "udc" in fields and typ in ("SCREEN", "STATUS"):
            # Some firmware reports UDC as a bare readiness word ("READY"), while
            # newer STATUS records also carry the controller name in ``udc`` plus
            # an explicit ``udc_ready``.  In that case keep the explicit readiness
            # for the topology card; never replace it with the controller name.
            if fields.get("udc_status") is None and fields.get("udc_ready") is None:
                telemetry["udc_status"] = fields.get("udc")
                telemetry["udc_ready"] = fields.get("udc")
        if typ == "SCREEN":
            if previous_udc is not None:
                telemetry["udc"] = previous_udc
            elif telemetry.get("udc") in ("READY", "ready"):
                telemetry.pop("udc", None)
            if fields.get("last_stage") is not None:
                telemetry["boot_last_stage"] = fields.get("last_stage")
        if typ == "WATCHDOG":
            for src, dst in (("state", "watchdog"), ("identity", "wdt_identity"),
                             ("timeout", "wdt_timeout"), ("timeleft", "wdt_timeleft"),
                             ("keepalive", "wdt_keepalive"), ("wdt_identity", "wdt_identity")):
                if fields.get(src) is not None:
                    telemetry[dst] = fields[src]
        if typ == "UFS":
            for src, dst in (("state", "ufs"), ("driver", "ufs_driver")):
                if fields.get(src) is not None:
                    telemetry[dst] = fields[src]
        if typ == "BATTERY":
            if isinstance(fields.get("text"), str) and "POWER_SUPPLY_" in fields["text"]:
                _normalize_battery_text(telemetry, fields["text"])
            for key in ("battery_voltage_uv", "battery_current_ua"):
                if fields.get(key) is not None:
                    telemetry[key] = fields[key]
        if typ == "THERMAL":
            raw = fields.get("temperature", fields.get("temperature_c", fields.get("text")))
            _normalize_temperature(telemetry, raw)
        if typ == "RTC":
            raw = fields.get("rtc", fields.get("text"))
            epoch = _float(raw)
            if epoch is not None:
                telemetry["rtc"] = int(epoch) if epoch.is_integer() else epoch
                telemetry["rtc_epoch_s"] = int(epoch)
                telemetry["rtc_iso"] = _utc_iso(epoch)
                telemetry.pop("rtc_parse_error", None)
            elif raw is not None and str(raw).strip() not in ("", "unavailable"):
                telemetry["rtc"] = str(raw)
        if typ == "REGULATOR":
            _absorb_regulator(telemetry, ev, fields, reg_state)
        if typ == "BOOT_STAGE" and isinstance(fields.get("text"), str):
            text = fields["text"]
            m = re.search(r"\bstage=([A-Za-z0-9_.-]+)", text)
            if m:
                telemetry["boot_state_stage"] = m.group(1)
            subs = re.findall(r"subsystem\s+([A-Za-z0-9_]+)\s+([A-Za-z0-9_-]+)", text)
            if subs:
                telemetry["boot_subsystems"] = {name: state for name, state in subs}
        if typ == "TOUCH":
            scalars = {k: v for k, v in fields.items()
                       if k not in ("proto", "readonly", "reason", "source", "len", "text", "touch", "state")
                       and isinstance(v, (str, int, float, bool))}
            raw_text = fields.get("text")
            if isinstance(raw_text, str) and raw_text.strip():
                text = raw_text.strip()
                telemetry["touch"] = text
                m_conn = re.search(r"\bconnected\s*=\s*([A-Za-z0-9_-]+)", text)
                if m_conn:
                    telemetry["touch_connected"] = m_conn.group(1)
                    if "touch_state" not in telemetry:
                        telemetry["touch_state"] = "yes" if m_conn.group(1).lower() == "yes" else "no"
                m_drv = re.search(r"\bdriver:\s*([^\s]+)", text)
                if m_drv:
                    telemetry["touch_driver"] = m_drv.group(1)
                if fields.get("present") is not None:
                    telemetry["touch_present"] = fields.get("present")
            elif fields.get("touch") is not None:
                telemetry["touch"] = fields["touch"]
            elif fields.get("state") is not None:
                telemetry["touch"] = fields["state"]
            elif scalars:
                telemetry["touch"] = "; ".join("%s=%s" % (k, v) for k, v in scalars.items())
            elif isinstance(fields.get("text"), str) and fields["text"].strip():
                telemetry["touch"] = fields["text"].strip()
            if fields.get("state") is not None:
                telemetry["touch_state"] = fields["state"]
            for k, v in scalars.items():
                telemetry["touch_" + k] = v
            if any(k in telemetry for k in ("touch", "touch_state")) or scalars:
                touch_seen.append({"host_time": host_time, "event": typ})
        if typ == "DRIVER_STATUS":
            scalars = {k: v for k, v in fields.items()
                       if k not in ("proto", "readonly", "reason", "source", "len", "text", "driver_status", "status")
                       and isinstance(v, (str, int, float, bool))}
            raw_text = fields.get("text")
            if isinstance(raw_text, str) and raw_text.strip():
                telemetry["driver_status"] = raw_text.strip()
            elif fields.get("driver_status") is not None:
                telemetry["driver_status"] = fields["driver_status"]
            elif fields.get("status") is not None:
                telemetry["driver_status"] = fields["status"]
            elif scalars:
                telemetry["driver_status"] = "; ".join("%s=%s" % (k, v) for k, v in scalars.items())
            elif isinstance(fields.get("text"), str) and fields["text"].strip():
                telemetry["driver_status"] = fields["text"].strip()
            for k, v in scalars.items():
                telemetry["driver_" + k] = v
            if telemetry.get("driver_status") is not None or scalars:
                driver_seen.append({"host_time": host_time, "event": typ})
        # Human-readable kernel/application ring lines only (not binary-ish telemetry blobs).
        if typ not in ("BOOT_STAGE", "BATTERY", "THERMAL", "RTC", "REGULATOR") and isinstance(fields.get("text"), str):
            entry = {"host_time": host_time, "event": typ, "text": fields["text"]}
            kernel_log.append(entry)
            if _is_error_text(fields["text"]):
                error_log.append(entry)


def _close_abnormal(reason):
    if not reason:
        return False
    r = str(reason).lower()
    if r in ("eof", "device_end_frame", "end_frame", "complete", "completed", "normal",
             "duration", "duration_reached", "max_duration", "max_session_duration",
             "host_stopped", "host_stop", "operator_stop", "operator_interrupt",
             "heartbeat_target_reached", "target_duration", "planned_complete"):
        return False
    if r.startswith(("duration", "host_stop", "host_stopped", "operator_")):
        return False
    return True


def _keepalive_model(current):
    raw = current.get("keepalive") if isinstance(current.get("keepalive"), dict) else None
    k = raw or {}
    return {
        "attached": raw is not None,
        "enabled": bool(k.get("enabled", False)) if raw is not None else False,
        "command": k.get("command", "PING"),
        "interval_s": _float(k.get("interval_s"), 20.0 if raw is not None else None),
        "pong_timeout_s": _float(k.get("pong_timeout_s"), 5.0 if raw is not None else None),
        "pings_sent": _int(k.get("pings_sent"), 0) if raw is not None else None,
        "pongs_received": _int(k.get("pongs_received"), 0) if raw is not None else None,
        "pongs_ok": _int(k.get("pongs_ok"), 0) if raw is not None else None,
        "pongs_late": _int(k.get("pongs_late"), 0) if raw is not None else None,
        "unsolicited_pongs": _int(k.get("unsolicited_pongs"), 0) if raw is not None else None,
        "ping_write_failures": _int(k.get("ping_write_failures"), 0) if raw is not None else None,
        "pong_timeouts": _int(k.get("pong_timeouts"), 0) if raw is not None else None,
        "last_rtt_ms": _float(k.get("last_rtt_ms", k.get("last_rtt")), None),
        "avg_rtt_ms": _float(k.get("avg_rtt_ms"), None),
        "max_rtt_ms": _float(k.get("max_rtt_ms"), None),
        "last_pong_ok_utc": k.get("last_pong_ok_utc"),
        "pending_ping": k.get("pending_ping"),
        "last_ping_utc": k.get("last_ping_utc"),
        "raw": raw,
    }


def _commands_model(current):
    raw = current.get("commands") if isinstance(current.get("commands"), dict) else None
    if not raw:
        return {
            "available": False, "reason": "this session did not persist per-command results (legacy collector output)",
            "mode": None, "preset": None, "protocol": None, "timeout_ms": None,
            "completed": None, "total": None, "sent_count": None, "responded_count": None,
            "timed_out_count": None, "without_response_count": None, "cancelled_count": None,
            "write_failed_count": None, "not_sent_count": None,
            "last_successful_command": None, "last_sent_without_response": None,
            "last_command": None, "last_successful_stage": None,
            "default_flow": None, "stages": [], "commands": [], "raw": None,
        }
    return {
        "available": True, "reason": None,
        "mode": raw.get("mode"), "preset": raw.get("preset"), "protocol": raw.get("protocol"),
        "description": raw.get("description"), "timeout_ms": raw.get("timeout_ms"),
        "stage_interval_s": raw.get("stage_interval_s"),
        "started_mono_s": raw.get("started_mono_s"), "finished": raw.get("finished"),
        "finish_reason": raw.get("finish_reason"),
        "completed": _int(raw.get("completed"), 0), "total": _int(raw.get("total"), 0),
        "sent_count": _int(raw.get("sent_count"), 0),
        "responded_count": _int(raw.get("responded_count"), 0),
        "timed_out_count": _int(raw.get("timed_out_count"), 0),
        "without_response_count": _int(raw.get("without_response_count"), 0),
        "cancelled_count": _int(raw.get("cancelled_count"), 0),
        "write_failed_count": _int(raw.get("write_failed_count"), 0),
        "not_sent_count": _int(raw.get("not_sent_count"), 0),
        "awaiting_count": _int(raw.get("awaiting_count"), 0),
        "timeout_classification": raw.get("timeout_classification") or {},
        "command_interval_ms": raw.get("command_interval_ms") or {},
        "last_successful_command": raw.get("last_successful_command"),
        "last_sent_without_response": raw.get("last_sent_without_response"),
        "last_command": raw.get("last_command"),
        "last_successful_stage": raw.get("last_successful_stage"),
        "last_successful_stage_command_counts": raw.get("last_successful_stage_command_counts") or {},
        "default_flow": raw.get("default_flow"),
        "stages": raw.get("stages") if isinstance(raw.get("stages"), list) else [],
        "commands": raw.get("commands") if isinstance(raw.get("commands"), list) else [],
        "raw": raw,
    }


def _summarize_subsystems(t: dict, first: dict):
    """Second-screen facts only from observed telemetry; missing is None."""
    def val(*keys):
        for k in keys:
            v = t.get(k)
            if v is not None and v != "":
                return v
        return None
    usb = {
        "phy": val("usb_phy"),
        "mtu3": val("mtu3"),
        "udc": val("udc"),
        "udc_state": val("udc_state"),
        "udc_status": val("udc_status", "udc_ready"),
        "gadget": val("gadget"),
        "gadget_ready": val("gadget_ready"),
        "usb": val("usb"),
        "speed": val("speed"),
        "acm": val("acm"),
        "ttygs": val("ttygs"),
        "host_connected": val("host_connected"),
        "host_seen": val("host_seen"),
    }
    return {
        "usb": usb,
        "ufs": {"state": val("ufs"), "driver": val("ufs_driver")},
        "rtc": {"epoch_s": val("rtc_epoch_s", "rtc"), "iso": val("rtc_iso")},
        "wdt": {"state": val("watchdog"), "identity": val("wdt_identity"),
                "timeout": val("wdt_timeout"), "timeleft": val("wdt_timeleft"),
                "keepalive": val("wdt_keepalive"), "pings": val("wdt_pings")},
        "regulator": {"summary": val("regulator"),
                      "vs1": val("vs1"), "vs2": val("vs2"), "vcore": val("vcore")},
        "battery": {"percent": val("battery_percent"), "voltage_uv": val("battery_voltage_uv"),
                    "current_ua": val("battery_current_ua"),
                    "temp_c": val("battery_temp_c"), "status": val("battery_status"),
                    "health": val("battery_health"), "technology": val("battery_technology")},
        "temperature": {"c": val("temperature_c"), "millideg_c": val("temperature_mc")},
        "touch": {"state": val("touch_state", "touch"), "present": val("touch_present"),
                  "connected": val("touch_connected"),
                  "driver": val("touch_driver", "touch_chip", "touch_device"),
                  "driver_status": val("driver_status")},
        "android_stage": {"boot_stage": val("boot_stage"), "boot_state_stage": val("boot_state_stage"),
                          "drm": val("drm"), "system_uptime_s": val("system_uptime_s")},
    }


def _replay_session_count(model):
    c = model.get("collector") if isinstance(model, dict) else None
    return _int(c.get("sessions"), 0) if isinstance(c, dict) else 0


def _capture_clock(ordered_events, sessions, status, now_unix, now_mono):
    """Attribute a run to its first *accepted* HELLO, never to runner start.

    Preference order for elapsed time: an explicit host monotonic field on the
    accepted handshake; a projection onto the collector's published monotonic
    heartbeat clock; UTC as a last resort (explicitly labelled). Restarting a
    runner therefore cannot reset the schedule, and a later HELLO cannot win.
    """
    candidates = []
    for ev in ordered_events:
        if str(ev.get("event") or "") != "HELLO":
            continue
        fields = ev.get("fields") if isinstance(ev.get("fields"), dict) else {}
        epoch = _float(ev.get("host_unix_ms"), None)
        if epoch is not None and epoch > 1e12:
            epoch /= 1000.0
        if epoch is None:
            epoch = _parse_utc(ev.get("host_time"))
        if epoch is None:
            continue
        mono = next((_float(fields.get(k), None) for k in
                     ("hello_mono_s", "accepted_mono_s", "host_monotonic_s") if _float(fields.get(k), None) is not None), None)
        candidates.append({"epoch": epoch, "hello_utc": _utc_iso(epoch), "hello_mono_s": mono,
                           "session": ev.get("session"), "line_no": ev.get("line_no"),
                           "source": "events.jsonl HELLO (accepted identity gate)"})
    if not candidates:
        # A heartbeat can outlive an unavailable events file; only explicit
        # accepted handshake identity is eligible here.
        for s in sessions or []:
            hs = s.get("handshake") if isinstance(s.get("handshake"), dict) else {}
            if not (hs.get("hello_received") or hs.get("accepted")):
                continue
            epoch = _parse_utc(hs.get("hello_utc"))
            if epoch is None:
                continue
            mono = next((_float(v, None) for v in (hs.get("hello_mono_s"), hs.get("accepted_mono_s"), s.get("accepted_mono_s")) if _float(v, None) is not None), None)
            candidates.append({"epoch": epoch, "hello_utc": _utc_iso(epoch), "hello_mono_s": mono,
                               "session": s.get("session"), "line_no": None,
                               "source": "collector session handshake"})
    # The collector persists the accepted handshake's absolute monotonic
    # timestamp. Prefer it over a wall-clock projection when the event row
    # itself only carries relative host_mono_ms.
    for c in candidates:
        if c.get("hello_mono_s") is not None:
            continue
        for s in sessions or []:
            if s.get("session") != c.get("session"):
                continue
            hs = s.get("handshake") if isinstance(s.get("handshake"), dict) else {}
            if not (hs.get("hello_received") or hs.get("accepted") or s.get("accepted_mono_s") is not None):
                continue
            hs_epoch = _parse_utc(hs.get("hello_utc"))
            if hs_epoch is not None and abs(hs_epoch - c["epoch"]) > 2.0:
                continue  # A different handshake in the same reused session is not this HELLO.
            mono = next((_float(v, None) for v in (hs.get("hello_mono_s"), hs.get("accepted_mono_s"), s.get("accepted_mono_s")) if _float(v, None) is not None), None)
            if mono is not None:
                c["hello_mono_s"] = mono
                c["source"] = "events.jsonl HELLO + collector accepted handshake monotonic anchor"
                break
    if not candidates:
        return {"status": "NOT_OBSERVED", "valid": False, "reason": "no accepted HELLO with a host timestamp observed",
                "elapsed_s": None, "hello_utc": None, "hello_mono_s": None, "basis": None}
    anchor = min(candidates, key=lambda c: (c["epoch"], _int(c.get("session"), 0)))
    st = status if isinstance(status, dict) else {}
    mono = anchor.get("hello_mono_s")
    basis = "monotonic (explicit accepted handshake)" if mono is not None else None
    if mono is None:
        heartbeat_mono = _float(st.get("updated_mono_s"), None)
        heartbeat_wall = _float(st.get("updated_unix_ms"), None)
        if heartbeat_wall is not None and heartbeat_wall > 1e12:
            heartbeat_wall /= 1000.0
        if heartbeat_wall is None:
            heartbeat_wall = _parse_utc(st.get("updated_utc"))
        if heartbeat_mono is not None and heartbeat_wall is not None and heartbeat_mono >= 0:
            # Same-host pairing from one atomic heartbeat document. This is a
            # projection (not a fabricated exact sample); UTC remains carried.
            mono = heartbeat_mono - max(0.0, heartbeat_wall - anchor["epoch"])
            basis = "monotonic (projected with collector heartbeat updated_mono_s)"
    # A monotonic clock is meaningful only inside its own boot/kernel clock
    # domain.  In particular, a WSL collector's CLOCK_MONOTONIC and a Windows
    # browser/server's time.monotonic have unrelated origins.  Pair the
    # collector's anchor with the same HELLO's UTC wall timestamp and refuse
    # to subtract a local monotonic reading unless the two elapsed times
    # agree.  This catches both cross-host reads and a rebooted clock domain.
    wall_elapsed = max(0.0, float(now_unix) - anchor["epoch"])
    clock_guard = {"checked": False, "accepted": False, "tolerance_s": CAPTURE_CLOCK_TOLERANCE_S}
    reported_mono = mono
    elapsed = wall_elapsed
    basis_s = "utc"
    if mono is not None and now_mono is not None:
        mono_elapsed = float(now_mono) - float(mono)
        delta = abs(mono_elapsed - wall_elapsed)
        clock_guard = {"checked": True, "accepted": False, "tolerance_s": CAPTURE_CLOCK_TOLERANCE_S,
                       "monotonic_elapsed_s": round(mono_elapsed, 3), "wall_elapsed_s": round(wall_elapsed, 3),
                       "difference_s": round(delta, 3)}
        if mono_elapsed >= 0 and delta <= CAPTURE_CLOCK_TOLERANCE_S:
            elapsed = mono_elapsed
            basis_s = "monotonic"
            clock_guard["accepted"] = True
            clock_guard["reason"] = "monotonic elapsed agrees with UTC elapsed for the same accepted HELLO"
        else:
            # Never expose an incompatible collector monotonic value as this
            # viewer's clock.  Keep the reported evidence separately.
            mono = None
            clock_guard["reason"] = ("monotonic anchor is from another clock domain or has excessive clock skew; "
                                     "raw monotonic elapsed differs from UTC elapsed for the same HELLO")
            basis = "UTC host wall clock (monotonic clock-domain guard rejected cross-host/rebooted anchor)"
    else:
        mono = None
        basis = "UTC host wall clock (collector monotonic anchor unavailable)"
    return {"status": "ANCHORED", "valid": True, "hello_utc": anchor["hello_utc"],
            "hello_unix_ms": int(round(anchor["epoch"] * 1000)), "hello_mono_s": mono,
            "reported_hello_mono_s": reported_mono, "clock_guard": clock_guard,
            "elapsed_s": round(elapsed, 3), "basis": basis, "basis_kind": basis_s,
            "source": anchor["source"], "session": anchor["session"], "line_no": anchor.get("line_no"),
            "generated_utc": _utc_iso(now_unix), "generated_mono_s": now_mono}


def collect_telemetry(out_dir, simulation=False, replay=False, poll_ms=1000, now_unix=None,
                      stale_after_s=None, now_mono=None):
    """Build the read-only model. No I/O outside *out_dir*; no device access."""
    root = Path(out_dir)
    now = _float(now_unix, None)
    if now is None:
        now = time.time()
    if now_mono is None:
        now_mono = time.monotonic()
    stale_after = _float(stale_after_s, DEFAULT_STALE_AFTER_S)
    if stale_after is None or stale_after <= 0:
        stale_after = DEFAULT_STALE_AFTER_S

    manifest = _read_json(root / "manifest.json")
    status = _read_json(root / "live_status.json")
    summary_doc = _read_json(root / "usb_event_summary.json")
    latest_doc = _read_json(root / "latest_telemetry.json")
    if not (isinstance(latest_doc, dict)
            and latest_doc.get("schema") == "begonia-usbdiag-latest-telemetry/1"
            and str(latest_doc.get("tool") or "") in ("usb_diag_collector", "begonia-usbdiag-collector")):
        # Never trust an arbitrary JSON file merely because of its filename.
        latest_doc = None
    # A live collector 1.3 publishes live_status.json every ~0.5s and writes
    # manifest.json only when it shuts down. Treat a schema-valid heartbeat as
    # live provenance too; archived captures without a fresh unfinalised
    # heartbeat stay STALE/DISCONNECTED below.
    status_provenance = bool(
        isinstance(status, dict)
        and status.get("schema") == "begonia-usbdiag-live-status/1"
        and str(status.get("tool") or "") in ("usb_diag_collector", "begonia-usbdiag-collector")
    )
    mf = manifest if isinstance(manifest, dict) else {}
    st = status if isinstance(status, dict) else {}
    mode = str(mf.get("mode") or (st.get("mode") if status_provenance else "") or "") if (mf or status_provenance) else ""
    tool = str(mf.get("tool") or (st.get("tool") if status_provenance else "") or "") if (mf or status_provenance) else ""
    collector_version = str(mf.get("version") or (st.get("version") if status_provenance else "") or "") if (mf or status_provenance) else ""

    live_provenance = status_provenance or (bool(manifest) and (
        status is not None or mode in ("collect", "collect-live", "live", "collector", "replay", "simulated", "simulation", "synthetic")
        or tool in ("usb_diag_collector", "begonia-usbdiag-collector")
    ))
    latest_sim = bool(latest_doc and (latest_doc.get("simulated") is True
                                      or latest_doc.get("evidence_class") == "SIMULATED"))
    sim_flag = bool(simulation) or latest_sim or mode in ("simulated", "simulation", "synthetic") or bool(manifest and (manifest.get("simulated") is True or manifest.get("synthetic") is True))
    replay_flag = bool(replay) or mode == "replay" or bool(manifest and (manifest.get("replay") is True or manifest.get("replay_of") is not None))
    auto_replay = False
    if not sim_flag and not replay_flag and live_provenance and status is None \
            and mode == "collect-live" and manifest.get("ended_utc"):
        # E2 archive: a real 1.2.x collector recording ended before live_status.json existed.
        replay_flag = True
        auto_replay = True
    if sim_flag:
        replay_flag = False
    if not manifest and status is None:
        live_provenance = False

    sessions = _merge_sessions(manifest, status)
    current = sessions[-1] if sessions else None
    events = []
    telemetry = {}
    kernel_log = []
    error_log = []
    touch_seen = []
    driver_seen = []
    reg_state = {}
    diag_state = diag_engine.new_state()
    last_fields_epoch = None
    last_fields_raw = None
    event_order = 0
    for s in sessions:
        no = s["session"]
        sdir = _session_dir(root, no)
        if sdir is None:
            continue
        rows = _model_events(sdir / "events.jsonl", 400)
        for idx, ev in enumerate(rows):
            ev = dict(ev)
            ev.setdefault("session", no)
            epoch = _parse_utc(ev.get("host_time"))
            if epoch is None and ev.get("host_unix_ms") is not None:
                epoch = _float(ev.get("host_unix_ms"), 0) / 1000.0
            events.append((epoch if epoch is not None else -1.0, no, _int(ev.get("line_no"), idx), event_order, ev))
            event_order += 1
    events.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    ordered_events = [item[4] for item in events]
    for ev in ordered_events:
        _absorb_event(telemetry, ev, kernel_log, error_log, touch_seen, driver_seen, reg_state, diag_state)
        fields = ev.get("fields")
        if isinstance(fields, dict) and fields:
            ep = _parse_utc(ev.get("host_time"))
            if ep is not None and (last_fields_epoch is None or ep >= last_fields_epoch):
                last_fields_epoch = ep
                last_fields_raw = ev.get("host_time")
    if reg_state and telemetry and reg_state.get("parts") and len(reg_state["parts"]) < _int(reg_state.get("total"), 0):
        # Loop ended while a chunked REGULATOR run was still missing pieces.
        telemetry["regulator_incomplete"] = True
        telemetry["regulator_received_chunks"] = len(reg_state.get("parts") or {})
    if telemetry:
        if last_fields_raw:
            telemetry["observed_utc"] = last_fields_raw
        telemetry["observations"] = {
            "sessions_read": len(sessions), "events_read": len(ordered_events),
            "touch_events": len(touch_seen), "driver_status_events": len(driver_seen),
        }
        if telemetry.get("boot_state_stage") is not None:
            telemetry["boot_subsystems"] = telemetry.get("boot_subsystems", {})

    # Last valid data timestamp: actual collector-observed event, not the dashboard's clock.
    last_event_pair = None
    for _, _, _, _, ev in events:
        ep = _parse_utc(ev.get("host_time"))
        if ep is not None:
            last_event_pair = (ep, ev.get("host_time"))
    status_epoch = None
    if status is not None:
        status_epoch = _float(status.get("updated_unix_ms"), None)
        if status_epoch is not None and status_epoch > 1e12:
            status_epoch /= 1000.0
        if status_epoch is None:
            status_epoch = _parse_utc(status.get("updated_utc"))
        if status_epoch is None:
            try:
                status_epoch = os.stat(root / "live_status.json").st_mtime
            except OSError:
                status_epoch = None
    if last_event_pair is not None:
        last_update_epoch, last_update_raw = last_event_pair
    elif status_epoch is not None:
        last_update_epoch = status_epoch
        last_update_raw = status.get("updated_utc") or _utc_iso(status_epoch)
    elif current is not None:
        last_update_epoch = _parse_utc(current.get("last_event_utc") or current.get("connected_utc") or current.get("started_utc") or current.get("hello_utc"))
        last_update_raw = current.get("last_event_utc") or current.get("connected_utc") or current.get("started_utc")
        if last_update_epoch is None and (manifest and manifest.get("started_utc")):
            last_update_epoch = _parse_utc(manifest.get("started_utc"))
            last_update_raw = manifest.get("started_utc")
    elif manifest is not None:
        last_update_epoch = _parse_utc(manifest.get("ended_utc") or manifest.get("started_utc"))
        last_update_raw = manifest.get("ended_utc") or manifest.get("started_utc")
    else:
        last_update_epoch, last_update_raw = None, None
    last_update_utc = _format_event_time(last_update_raw, last_update_epoch)
    last_update_unix_ms = int(round(last_update_epoch * 1000)) if last_update_epoch is not None else None
    data_age_s = max(0.0, now - last_update_epoch) if last_update_epoch is not None else None
    heartbeat_age_s = max(0.0, now - status_epoch) if status_epoch is not None else None
    # A collector can keep publishing while its port receives only noise.
    # Never borrow frame progress from a manifest or a previous session.
    ka = (current or {}).get('keepalive') or {}
    identity = (current or {}).get('identity') or {}
    guarded = ((isinstance(ka, dict) and (ka.get('fresh_rx_stall_limit_s') is not None or
                                         'valid_frame_age_s' in ka)) or
               (isinstance(identity, dict) and str(identity.get('reason')).startswith('cmd_hello_')))
    valid_frame_age_s = None
    if guarded and status and heartbeat_age_s is not None:
        active_id = status.get('active_session')
        if active_id == current.get('session'):
            for entry in reversed(status.get('sessions') or []):
                if not isinstance(entry, dict) or entry.get('session') != active_id:
                    continue
                live_ka = entry.get('keepalive')
                age = live_ka.get('valid_frame_age_s') if isinstance(live_ka, dict) else None
                if type(age) in (int, float) and 0 <= age < 1e12:
                    valid_frame_age_s = age + heartbeat_age_s
                break

    # --- authoritative state classification ------------------------------------------------
    latest_connected = False
    if current is not None:
        latest_connected = bool(current.get("connected")) or current.get("state") == "connected" or (
            status is not None and status.get("active") is True and status.get("active_session") in (None, current.get("session"))
        )
    finish_reason = None
    state_reason = None
    if sim_flag:
        state = "SIMULATED"
        state_reason = "synthetic/demo input; never hardware evidence"
    elif replay_flag:
        state = "REPLAY"
        state_reason = "archived capture replay; not a live connection"
    elif not manifest and status is None:
        state = "NO_DATA"
        state_reason = "no collector output"
    elif not live_provenance or not sessions and status is None:
        state = "NO_DATA" if not manifest else "STALE"
        state_reason = "no verified live provenance"
    else:
        if status is not None:
            finished = bool(status.get("finished"))
            active = status.get("active")
            if finished:
                state = "STALE"
                finish_reason = status.get("exit_reason")
                state_reason = "collector heartbeat says finished (%s)" % (finish_reason or "ended")
            elif heartbeat_age_s is not None and heartbeat_age_s > stale_after:
                state = "STALE"
                state_reason = "collector heartbeat is %.1fs old (limit %.1fs)" % (heartbeat_age_s, stale_after)
            elif active is True and latest_connected and guarded and (
                    valid_frame_age_s is None or valid_frame_age_s >= min(15.0, stale_after)):
                state = "STALE"
                state_reason = ("no verified valid frame age for active session" if valid_frame_age_s is None else
                                "last valid same-session B3 frame is %.1fs old" % valid_frame_age_s)
            elif active is True and latest_connected:
                state = "LIVE"
                state_reason = "fresh connected collector heartbeat"
            elif active is False or (current is not None and not latest_connected):
                state = "DISCONNECTED"
                finish_reason = (current or {}).get("close_reason") or status.get("exit_reason") or "collector reports no connected session"
                state_reason = "collector heartbeat is fresh but no session is connected"
            else:
                state = "STALE"
                state_reason = "connected state could not be confirmed from the heartbeat"
        else:
            # A live collector always publishes live_status.json; without it we cannot prove LIVE.
            state = "STALE"
            state_reason = "static/archived output has no live heartbeat"
            if manifest and manifest.get("ended_utc"):
                finish_reason = manifest.get("exit_reason") or "ended"
    stale = state in ("STALE", "DISCONNECTED")
    fresh = state == "LIVE"
    if state == "LIVE":
        notice = "LIVE - fresh collector heartbeat %.1fs ago; connected session is active." % (heartbeat_age_s or 0.0)
        if guarded:
            notice += " Last valid same-session B3 frame %.1fs ago." % valid_frame_age_s
    elif state == "STALE":
        notice = "STALE - %s. Showing last valid data from %s. NOT LIVE." % (state_reason or "no fresh heartbeat", last_update_utc or "unknown time")
    elif state == "DISCONNECTED":
        notice = "DISCONNECTED - STALE snapshot, not receiving live updates; showing last valid data from %s. NOT LIVE." % (last_update_utc or "unknown time")
    elif state == "REPLAY":
        notice = "REPLAY - archived recorded data; not a live connection. %s" % ("Auto-identified archived 1.2.x capture." if auto_replay else "Replay requested or marked in source.")
    elif state == "SIMULATED":
        notice = "SIMULATED - synthetic/demo stream for dashboard testing; not hardware evidence and NOT LIVE."
    else:
        notice = "NO_DATA - no readable collector output at this path; fields are not invented."

    # --- collector/session aggregates ------------------------------------------------------
    # Aggregates are real only when at least one session actually published
    # the counter.  An empty/missing producer must not look like a clean link
    # with zero errors.  A present zero from a session remains a real zero.
    def _session_counter(name):
        vals = [_int(s.get(name), None) for s in sessions if isinstance(s, dict) and s.get(name) is not None]
        vals = [v for v in vals if v is not None]
        return sum(vals) if vals else None

    frames_total = _session_counter("frames_received")
    crc_errors = _session_counter("crc_errors")
    bad_frames = _session_counter("bad_frames")
    dropped_frames = _session_counter("dropped_frames")
    reconnect_count = max(0, len(sessions) - 1) if sessions else None
    target_port = None
    target_baud = None
    for s in reversed(sessions):
        if s.get("port"):
            target_port = s.get("port")
            target_baud = s.get("baud")
            break
    if target_port is None and status and isinstance(status.get("active_session"), dict):
        target_port = status["active_session"].get("port")
        target_baud = status["active_session"].get("baud")
    target_source = "session"
    if target_port is None and summary_doc:
        coms = ((summary_doc.get("target") or {}).get("com_ports_observed") or [])
        if coms:
            target_port = coms[-1]
            target_source = "usb_event_summary.target.com_ports_observed"
    if target_port is None and current and isinstance(current.get("identity"), dict):
        target_port = current["identity"].get("port")
        target_source = "identity" if target_port else target_source
    target = {"port": target_port, "baud": target_baud, "source": target_source if target_port is not None else None}

    # --- duration, milestones --------------------------------------------------------------
    duration_raw = current.get("active_duration_s") if current else None
    duration_basis = "active_duration_s"
    if duration_raw is None and current is not None:
        duration_raw = current.get("duration_s")
        duration_basis = "session_duration_s"
    if duration_raw is None and current is not None:
        duration_raw = current.get("session_wall_duration_s")
        duration_basis = "session_wall_duration_s"
    current_duration = _float(duration_raw, None)
    milestones = []
    reached_ints = []
    for m in MILESTONES:
        reached = current_duration is not None and current_duration + 1e-9 >= m
        if reached:
            reached_ints.append(m)
        milestones.append({"seconds": m, "label": "%ds" % m, "reached": reached})
    next_ms = next((m for m in MILESTONES if not (current_duration is not None and current_duration + 1e-9 >= m)), None)

    keepalive = _keepalive_model(current or {})
    commands = _commands_model(current or {})
    identity = (current or {}).get("identity") if isinstance((current or {}).get("identity"), dict) else {}
    handshake = (current or {}).get("handshake") if isinstance((current or {}).get("handshake"), dict) else {}
    hello_received = bool(handshake.get("hello_received")) or bool(handshake.get("accepted"))
    if not hello_received and any(str(ev.get("event")) == "HELLO" for ev in ordered_events):
        hello_received = True
    hello_accepted = hello_received or bool((current or {}).get("accepted"))
    hello_status = "HELLO_OK" if hello_received else ("HELLO_PENDING" if state == "LIVE" else "NOT_OBSERVED")
    image_version = telemetry.get("version") or identity.get("version")
    kernel_version = telemetry.get("kernel")
    uptime_ms = _int(telemetry.get("uptime_ms"), None)
    uptime_s = _int(telemetry.get("system_uptime_s"), None)
    if uptime_s is None and uptime_ms is not None:
        uptime_s = int(uptime_ms // 1000)
    if uptime_ms is None and uptime_s is not None:
        uptime_ms = uptime_s * 1000

    # --- evidence-driven anomalies ---------------------------------------------------------
    anomalies = []
    timeline = []

    def add_anomaly(severity, kind, title, detail, utc=None, session=None):
        entry = {"severity": severity, "kind": kind, "title": title, "detail": detail,
                 "utc": utc, "session": session}
        anomalies.append(entry)
        timeline.append({"utc": utc, "kind": kind, "title": title, "detail": detail,
                         "severity": severity, "session": session})

    for s in sessions:
        no = s["session"]
        port = s.get("port") or target_port
        pv = s.get("protocol_version")
        started = s.get("started_utc") or s.get("connected_utc") or s.get("hello_utc")
        timeline.append({"utc": started, "kind": "session_start", "severity": "info", "session": no,
                         "title": "Session %d connected%s" % (no, (" on %s" % port) if port else ""),
                         "detail": "protocol v%s%s%s" % (pv if pv is not None else "?", "; HELLO accepted" if s.get("accepted") or handshake.get("hello_received") or s is current and hello_received else "",
                                                          ("; %s" % identity.get("version")) if identity.get("version") else "")})
        reason = s.get("close_reason")
        ended = s.get("disconnected_utc") or s.get("ended_utc")
        cls = s.get("disconnect_class") or s.get("disconnect") if isinstance(s.get("disconnect_class") or s.get("disconnect"), str) else None
        if s.get("connected") is True and not reason and no != (status or {}).get("finished_session"):
            pass
        if ended or reason or s.get("connected") is False or s.get("state") == "disconnected":
            timeline.append({"utc": ended, "kind": "session_end", "severity": "warn" if _close_abnormal(reason) else "info",
                             "session": no, "title": "Session %d ended%s" % (no, (": %s" % reason) if reason else ""),
                             "detail": "connected %ss; %d frames; disconnect class: %s" % (
                                 s.get("active_duration_s", s.get("duration_s", "?")), _int(s.get("frames_received"), 0), cls or "not recorded")})
        corrupt = _int(s.get("crc_errors"), 0) + _int(s.get("bad_frames"), 0) + _int(s.get("dropped_frames"), 0)
        if corrupt:
            add_anomaly("error" if _int(s.get("crc_errors"), 0) else "warn", "framing",
                        "Session %d framing integrity" % no,
                        "crc_errors=%d bad_frames=%d dropped_frames=%d" % (_int(s.get("crc_errors"), 0), _int(s.get("bad_frames"), 0), _int(s.get("dropped_frames"), 0)),
                        utc=ended or started, session=no)
        if _close_abnormal(reason):
            add_anomaly("warn", "disconnect",
                        "Session %d ended without a clean close: %s" % (no, reason),
                        "disconnect class: %s. Last valid frame count %d; retained as evidence, not hidden." % (
                            cls or "not recorded by this collector version", _int(s.get("frames_received"), 0)),
                        utc=ended or started, session=no)
        k = s.get("keepalive") if isinstance(s.get("keepalive"), dict) else None
        if k:
            bad_pong = _int(k.get("pong_timeouts"), 0) + _int(k.get("ping_write_failures"), 0)
            if bad_pong:
                add_anomaly("warn", "keepalive", "Session %d keepalive issue" % no,
                            "pong_timeouts=%d ping_write_failures=%d pongs_ok=%d" % (_int(k.get("pong_timeouts"), 0), _int(k.get("ping_write_failures"), 0), _int(k.get("pongs_ok"), 0)),
                            utc=ended or started, session=no)
        c = s.get("commands") if isinstance(s.get("commands"), dict) else None
        if c:
            if _int(c.get("timed_out_count"), 0) or _int(c.get("write_failed_count"), 0):
                add_anomaly("warn" if not _int(c.get("write_failed_count"), 0) else "error", "command",
                            "Session %d command queue: %d timeout(s), %d write failure(s)" % (no, _int(c.get("timed_out_count"), 0), _int(c.get("write_failed_count"), 0)),
                            "responded=%d cancelled=%d not_sent=%d; timeout is classified separately from a response" % (_int(c.get("responded_count"), 0), _int(c.get("cancelled_count"), 0), _int(c.get("not_sent_count"), 0)),
                            utc=ended or started, session=no)
            for item in (c.get("commands") if isinstance(c.get("commands"), list) else []):
                if not isinstance(item, dict):
                    continue
                cmd = str(item.get("command") or "?")
                stage = item.get("stage") or "?"
                result = item.get("result")
                when = item.get("received_utc") or item.get("sent_utc")
                if result == "response":
                    timeline.append({"utc": when, "kind": "command_response", "severity": "ok", "session": no,
                                     "title": "%s responded" % cmd,
                                     "detail": "stage %s; elapsed %s ms; sent %s; received %s" % (stage, _fmt_ms(item.get("elapsed_ms")), item.get("sent_utc") or "-", item.get("received_utc") or "-")})
                elif result == "timeout":
                    timeline.append({"utc": item.get("sent_utc"), "kind": "command_timeout", "severity": "warn", "session": no,
                                     "title": "%s timed out" % cmd,
                                     "detail": "stage %s; waited %s ms; timeout classified as no response" % (stage, _fmt_ms(item.get("waited_ms", item.get("elapsed_ms"))))})
                    add_anomaly("warn", "command_timeout", "Session %d %s timed out after %s ms" % (no, cmd, _fmt_ms(item.get("waited_ms", item.get("elapsed_ms")))),
                                "stage %s; timeout is not a response; last sent-without-response is tracked separately" % stage,
                                utc=item.get("sent_utc"), session=no)
                elif result and str(result).startswith("write_failed"):
                    add_anomaly("error", "command_write", "Session %d %s write failed" % (no, cmd),
                                "stage %s; result=%s" % (stage, result), utc=item.get("sent_utc"), session=no)
                elif result == "cancelled_disconnect" or result == "cancelled_host_stopped":
                    add_anomaly("info", "command_cancelled", "Session %d %s cancelled (%s)" % (no, cmd, result),
                                "stage %s; command was queued/awaiting when collection stopped" % stage,
                                utc=item.get("sent_utc") or ended, session=no)
    # Device-reported warning/error counters.
    if telemetry.get("errors") is not None and _int(telemetry.get("errors"), 0) > 0:
        add_anomaly("error", "device_error", "Device reported errors=%s" % telemetry.get("errors"),
                    "Observed in the latest status telemetry from the device.", utc=last_update_utc, session=(current or {}).get("session"))
    if telemetry.get("warnings") is not None and _int(telemetry.get("warnings"), 0) > 0:
        add_anomaly("warn", "device_warning", "Device reported warnings=%s" % telemetry.get("warnings"),
                    "Observed in the latest status telemetry from the device.", utc=last_update_utc, session=(current or {}).get("session"))
    if state in ("STALE", "DISCONNECTED"):
        add_anomaly("warn", "freshness", "Telemetry is %s - NOT LIVE" % state,
                    "%s. Last valid update retained: %s" % (state_reason or state, last_update_utc or "unknown"),
                    utc=_utc_iso(now), session=(current or {}).get("session"))
    # Log lines with genuine error keywords are present as anomalies too (bounded).
    for entry in error_log[-12:]:
        add_anomaly("warn", "log", "Log anomaly keyword: %s" % str(entry.get("text"))[:110],
                    str(entry.get("text"))[:500], utc=entry.get("host_time"), session=(current or {}).get("session"))

    # Milestones reached by current continuous session (derived time when a start is known).
    ms_base = None
    if current is not None:
        ms_base = _parse_utc(current.get("connected_utc") or current.get("started_utc"))
    for m in MILESTONES:
        if m in reached_ints:
            at = _utc_iso(ms_base + m) if ms_base is not None else None
            timeline.append({"utc": at, "kind": "milestone", "severity": "milestone", "session": (current or {}).get("session"),
                             "title": "Milestone %ds reached" % m,
                             "detail": "continuous active session time %.1fs" % (current_duration or 0.0)})
    # Sort timeline chronologically; unknown timestamps stay at the end in insertion order.
    timeline_sorted = sorted(enumerate(timeline), key=lambda pair: ((_parse_utc(pair[1].get("utc")) if _parse_utc(pair[1].get("utc")) is not None else float("inf")), pair[0]))
    timeline = [entry for _, entry in timeline_sorted]

    subsystems = _summarize_subsystems(telemetry, {})
    last_success = commands.get("last_successful_command")
    overview = {
        "image_version": image_version,
        "kernel_version": kernel_version,
        "state": state,
        "device_uptime_ms": uptime_ms,
        "device_uptime_s": uptime_s,
        "current_session_duration_s": current_duration,
        "current_session_duration_basis": duration_basis if current_duration is not None else None,
        "hello_status": hello_status,
        "hello_received": hello_received,
        "last_successful_command": last_success,
        "last_successful_stage": commands.get("last_successful_stage"),
        "keepalive": keepalive,
        "frames_received": frames_total,
        "crc_errors": crc_errors,
        "bad_frames": bad_frames,
        "dropped_frames": dropped_frames,
        "reconnect_count": reconnect_count,
        "target_com_port": target_port,
        "source": ("SIMULATED" if sim_flag else "REPLAY" if replay_flag else "LIVE_COLLECTOR" if live_provenance else "NO_DATA"),
        "last_update_utc": last_update_utc,
        "last_update_unix_ms": last_update_unix_ms,
        "data_age_s": round(data_age_s, 3) if data_age_s is not None else None,
        "stale": stale,
    }

    hello = {
        "status": hello_status, "received": hello_received, "accepted": bool(hello_accepted),
        "hello_utc": handshake.get("hello_utc") or current.get("hello_utc") if current else None,
        "first_rx_utc": handshake.get("first_rx_utc"),
        "challenges": handshake.get("hello_challenges"),
        "attempts": _int(handshake.get("hello_attempts"), None) if handshake else None,
        "protocol": (current or {}).get("protocol_version") or (identity.get("proto") if identity else telemetry.get("proto")),
        "identity_version": identity.get("version"),
    }

    notices = [notice]
    if not sim_flag and not replay_flag and current is None and manifest is not None:
        notices.append("No accepted session is recorded yet.")
    if (replay_flag or sim_flag) and stale:
        notices.append("Source is not live.")

    capture_clock = _capture_clock(ordered_events, sessions, status, now, now_mono)
    stack_base = {"capture_clock": capture_clock, "telemetry": telemetry, "sessions": sessions,
                  "keepalive": keepalive, "kernel_log": kernel_log, "anomalies": anomalies,
                  "timeline": timeline, "heartbeat_age_s": heartbeat_age_s}
    # P3-C.30 periodic detail samples: prefer latest_telemetry.json, fall back to
    # a session-aligned live_status.json. A live status that has already moved
    # to a newer session than latest_telemetry.json suppresses the old doc so a
    # device/session restart can never show the previous session's details.
    periodic_meta, periodic_session, periodic_origin, periodic_note = diag_engine.select_periodic(
        latest_doc, status if status_provenance else None)
    sampling_session_mismatch = periodic_note == "session_mismatch"
    diagnostics = diag_engine.build(
        diag_state, stack_base, None if sampling_session_mismatch else latest_doc,
        periodic=periodic_meta, periodic_session=periodic_session,
        periodic_origin=periodic_origin, periodic_note=periodic_note)
    latest_finished = latest_doc.get("finished") if latest_doc and isinstance(latest_doc.get("finished"), bool) else None
    heartbeat_finished = status.get("finished") if status is not None and isinstance(status.get("finished"), bool) else None
    experiment_finished = True if (latest_finished is True or heartbeat_finished is True) else (
        False if (latest_finished is False or heartbeat_finished is False) else None)
    raw = {
        "schema": "begonia-usbdiag-dashboard-raw/3", "generated_utc": _utc_iso(now),
        "telemetry": telemetry, "kernel_log": kernel_log, "error_log": error_log,
        "sessions": sessions, "manifest": manifest, "live_status": status,
        "diagnostics": diag_state,
        "latest_telemetry": latest_doc,
    }

    model = {
        "schema": DASHBOARD_SCHEMA,
        "dashboard_version": VERSION,
        "collector_version_target": COLLECTOR_TARGET_VERSION,
        "generated_utc": _utc_iso(now),
        "generated_unix_ms": int(round(now * 1000)),
        "poll_ms": max(250, _int(poll_ms, 1000)),
        "state": state,
        "stale": stale,
        "fresh": fresh,
        "notice": " ".join(notices),
        "source": {
            "out_dir": str(root),
            "label": ("SIMULATED" if sim_flag else "REPLAY" if replay_flag else "LIVE_COLLECTOR" if live_provenance else "NO_DATA"),
            "simulated": bool(sim_flag),
            "replay": bool(replay_flag),
            "auto_replay": bool(auto_replay),
            "live": state == "LIVE",
            "legacy_live_provenance": bool(live_provenance and not sim_flag and not replay_flag),
            "readonly": True,
            "hardware_commands": False,
            "collector_version": collector_version or None,
            "collector_tool": tool or None,
            "collector_mode": mode or None,
            "stale_after_s": stale_after,
            "heartbeat_age_s": round(heartbeat_age_s, 3) if heartbeat_age_s is not None else None,
            "valid_frame_age_s": round(valid_frame_age_s, 3) if valid_frame_age_s is not None else None,
            "data_age_s": round(data_age_s, 3) if data_age_s is not None else None,
            "has_live_status": status is not None,
            "files": {"manifest": manifest is not None, "live_status": status is not None,
                      "usb_event_summary": summary_doc is not None,
                      "latest_telemetry": latest_doc is not None},
        },
        "collector": {
            "tool": tool or None, "version": collector_version or None, "mode": mode or None,
            "out_dir": str(root), "sessions": len(sessions), "frames": frames_total,
            "events": len(ordered_events), "crc_errors": crc_errors, "bad_frames": bad_frames,
            "dropped_frames": dropped_frames, "reconnect_count": reconnect_count,
            "exit_reason": (manifest or {}).get("exit_reason"),
            "finished": status.get("finished") if status is not None else None,
            "session_duration_basis": duration_basis if current_duration is not None else None,
            "traffic": {"rx_bytes": sum(_int(s.get("rx_bytes"), 0) for s in sessions),
                        "tx_bytes": sum(_int(s.get("tx_bytes"), 0) for s in sessions),
                        "frames_sent": sum(_int(s.get("frames_sent"), 0) for s in sessions)},
            "rejected_attempts": len(((manifest or {}).get("rejected_attempts") or [])) if isinstance((manifest or {}).get("rejected_attempts"), list) else 0,
        },
        "telemetry": telemetry,
        "diagnostics": diagnostics,
        "sampling": diagnostics["sampling"],
        "capture_clock": capture_clock,
        "experiment_finished": experiment_finished,
        "latest_telemetry": {
            "validated": latest_doc is not None,
            "updated_utc": latest_doc.get("updated_utc") if latest_doc else None,
            "updated_mono_s": latest_doc.get("updated_mono_s") if latest_doc else None,
            "finished": latest_finished,
            "exit_reason": latest_doc.get("exit_reason") if latest_doc else None,
            "evidence_class": latest_doc.get("evidence_class") if latest_doc else None,
            "interfaces": sorted((latest_doc.get("interfaces") or {}).keys()) if latest_doc else [],
        },
        "overview": overview,
        "first_screen": overview,
        # Convenient top-level aliases used by clients/tests.
        "image_version": image_version,
        "kernel_version": kernel_version,
        "device_uptime_ms": uptime_ms,
        "device_uptime_s": uptime_s,
        "current_session_duration_s": current_duration,
        "hello": hello,
        "hello_status": hello_status,
        "last_successful_command": last_success,
        "last_successful_stage": commands.get("last_successful_stage"),
        "last_sent_without_response": commands.get("last_sent_without_response"),
        "keepalive": keepalive,
        "ping_pong": keepalive,
        "commands": commands,
        "frames_received": frames_total,
        "crc_errors": crc_errors,
        "bad_frames": bad_frames,
        "dropped_frames": dropped_frames,
        "reconnect_count": reconnect_count,
        "target_port": target_port,
        "target_com_port": target_port,
        "target": target,
        "last_update_utc": last_update_utc,
        "last_update_unix_ms": last_update_unix_ms,
        "data_age_s": round(data_age_s, 3) if data_age_s is not None else None,
        "status_updated_utc": status.get("updated_utc") if status is not None else None,
        "status_updated_unix_ms": int(round(status_epoch * 1000)) if status_epoch is not None else None,
        "heartbeat_age_s": round(heartbeat_age_s, 3) if heartbeat_age_s is not None else None,
        "state_reason": state_reason,
        "finish_reason": finish_reason,
        "milestones": milestones,
        "milestones_reached": reached_ints,
        "next_milestone_s": next_ms,
        "current_session": current,
        "sessions": sessions,
        "subsystems": subsystems,
        "sections": {"overview": overview, "subsystems": subsystems,
                     "recent_log": kernel_log[-80:], "timeline": timeline, "anomalies": anomalies,
                     "diagnostics": diagnostics["sections"], "kernel_alerts": diagnostics["kernel_alerts"]},
        "timeline": timeline,
        "anomalies": anomalies,
        "recent_log": kernel_log[-80:],
        "kernel_log": kernel_log,
        "errors": error_log,
        "telemetry_fields": sorted(telemetry.keys()),
    }
    # Duplicate references are fine for read-only JSON serving; raw is built on export.
    model["_raw"] = raw
    return model


def _format_event_time(raw, epoch):
    if raw is not None and str(raw).strip():
        return str(raw)
    return _utc_iso(epoch) if epoch is not None else None


def _fmt_ms(value):
    n = _float(value, None)
    if n is None:
        return "?"
    return ("%.3f" % n).rstrip("0").rstrip(".")


def _public_model(model):
    """Remove the private raw payload before serving /api/status."""
    return {k: v for k, v in model.items() if not str(k).startswith("_")}


# Backward-compatible alias used by existing integrations/tests.
snapshot = collect_telemetry


def _raw_export(model):
    raw = model.get("_raw")
    if isinstance(raw, dict):
        return {k: v for k, v in raw.items()}
    return {"telemetry": model.get("telemetry", {}), "kernel_log": model.get("kernel_log", []),
            "error_log": model.get("errors", []), "sessions": model.get("sessions", [])}


def make_handler(out_dir, simulation=False, poll_ms=1000, replay=False, stale_after_s=None):
    root = Path(out_dir)
    state = {"simulation": bool(simulation), "replay": bool(replay), "poll_ms": poll_ms,
             "stale_after_s": stale_after_s}

    class Handler(BaseHTTPRequestHandler):
        server_version = "BegoniaDiagDashboard/" + VERSION
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("[dashboard] %s - %s\n" % (self.address_string(), fmt % args))

        def _send(self, code, body, content_type="application/json; charset=utf-8", extra=None, head=False):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def _model(self):
            return collect_telemetry(root, simulation=state["simulation"], replay=state["replay"],
                                     poll_ms=state["poll_ms"], stale_after_s=state["stale_after_s"])

        def _handle(self, head=False):
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                if path == "/" or path == "/ui.html":
                    # Both the dashboard root and its self-named source route serve the
                    # same sanitized inline UI with the server-owned poll placeholder resolved.
                    html = _ui_html().replace("__POLL_MS__", str(max(250, _int(state["poll_ms"], 1000))))
                    self._send(200, html, "text/html; charset=utf-8", head=head)
                elif path == "/ui_live_model.js":
                    # P3-C.30: same-origin, read-only view-model helpers (freshness
                    # presentation + same-session deltas). No data, no hardware
                    # access; CSP script-src 'self' permits this static asset.
                    asset = Path(__file__).with_name("ui_live_model.js").read_bytes()
                    self._send(200, asset, "application/javascript; charset=utf-8", head=head)
                elif path == "/api/status":
                    model = _public_model(self._model())
                    self._send(200, json.dumps(model, ensure_ascii=False), head=head)
                elif path == "/api/export.json":
                    model = self._model()
                    q = parse_qs(parsed.query)
                    if q.get("raw", ["0"])[0] in ("1", "true", "yes"):
                        payload = _raw_export(model)
                    else:
                        payload = _public_model(model)
                    self._send(200, json.dumps(payload, ensure_ascii=False, indent=2),
                               extra={"Content-Disposition": 'attachment; filename="begonia_usb_diag_export.json"'}, head=head)
                elif path == "/api/health":
                    payload = {"status": "ok", "dashboard_version": VERSION, "readonly": True,
                               "hardware_commands": False, "host": LOOPBACK_HOST, "loopback_only": True,
                               "methods": ["GET", "HEAD"], "schema": DASHBOARD_SCHEMA}
                    self._send(200, json.dumps(payload), head=head)
                elif path == "/favicon.ico":
                    self._send(204, b"", "image/x-icon", head=head)
                else:
                    self._send(404, json.dumps({"error": "not_found", "path": path}), head=head)
            except BrokenPipeError:
                pass
            except Exception as exc:  # keep the read-only viewer alive; report a JSON error
                self._send(500, json.dumps({"error": "internal_error", "detail": str(exc)}), head=head)

        def do_GET(self):
            self._handle(head=False)

        def do_HEAD(self):
            self._handle(head=True)

        def _method_not_allowed(self):
            # Drain a bounded request body before closing. Leaving bytes
            # unread makes Windows reset the socket, hiding the honest 405
            # response from clients. Never process the submitted body.
            try:
                pending = min(65536, max(0, int(self.headers.get("Content-Length") or 0)))
                if pending:
                    self.rfile.read(pending)
            except (ValueError, OSError):
                pass
            self.close_connection = True
            self._send(405, json.dumps({"error": "method_not_allowed", "allowed": ["GET", "HEAD"]}),
                       extra={"Allow": "GET, HEAD", "Connection": "close"})

        do_POST = _method_not_allowed
        do_PUT = _method_not_allowed
        do_DELETE = _method_not_allowed
        do_PATCH = _method_not_allowed
        do_OPTIONS = _method_not_allowed
        do_TRACE = _method_not_allowed
        do_CONNECT = _method_not_allowed

    return Handler


def create_server(out_dir, port=DEFAULT_PORT, simulation=False, poll_ms=1000, replay=False,
                  stale_after_s=None, host=LOOPBACK_HOST):
    """Create a threaded server bound to 127.0.0.1 only (non-loopback hosts refused)."""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("dashboard is loopback-only; refusing to bind %r" % (host,))
    bind_host = "127.0.0.1"
    handler = make_handler(out_dir, simulation=simulation, poll_ms=poll_ms, replay=replay,
                           stale_after_s=stale_after_s)
    httpd = ThreadingHTTPServer((bind_host, int(port)), handler)
    httpd.daemon_threads = True
    httpd.dashboard_root = str(Path(out_dir))
    return httpd


# -------------------------------------------------------------------------------------------------
# Synthetic long-run stream helper. Every generated artifact says synthetic; the dashboard also
# receives simulation=True so even a copied directory can never be shown as LIVE hardware evidence.
# -------------------------------------------------------------------------------------------------

def _synthetic_events(start_epoch, duration_s, port):
    rows = []

    def add(offset, typ, fields):
        t = start_epoch + offset
        rows.append({"host_time": _utc_iso(t), "host_unix_ms": int(round(t * 1000)),
                     "host_mono_ms": int(round(offset * 1000)), "session": 1, "port": port,
                     "line_no": len(rows) + 1, "event": typ, "fields": fields})

    add(0.20, "HELLO", {"proto": "3", "version": "p3d7-usbdiag-3.0-SIMULATED"})
    add(0.40, "VERSION", {"proto": "3", "version": "p3d7-usbdiag-3.0-SIMULATED", "readonly": "1"})
    for tick in range(1, int(duration_s) + 1):
        if tick in (1, 60, 120, 180, 240, 300, 600, int(duration_s)):
            add(tick, "STATUS", {"proto": "3", "reason": "synthetic", "kernel": "5.15.216-synthetic",
                                 "uptime_ms": str(int(tick * 1000 + 18000)), "system_uptime_s": str(int(tick + 18)),
                                 "boot_stage": "configured", "usb": "configured", "udc": "musb-hdrc",
                                 "udc_state": "configured", "usb_phy": "READY", "mtu3": "READY",
                                 "udc_ready": "READY", "gadget": "configured", "drm": "ready",
                                 "ufs": "bound", "ufs_driver": "ufshcd-mtk", "watchdog": "bound",
                                 "wdt_identity": "mtk-wdt", "wdt_timeout": "30", "wdt_timeleft": "17",
                                 "wdt_keepalive": "ok", "wdt_pings": str(tick // 20),
                                 "errors": "0", "warnings": "0"})
        if tick % 20 == 0:
            add(tick + 0.1, "REGULATOR", {"proto": "3", "present": "1", "text": "VDD_USB_3P3 3300mV enabled SIMULATED"})
    add(duration_s + 0.2, "RTC", {"proto": "3", "source": "/sys/class/rtc/rtc0/since_epoch", "present": "1",
                                  "text": str(int(start_epoch + duration_s))})
    add(duration_s + 0.3, "WATCHDOG", {"state": "bound", "identity": "mtk-wdt", "timeout": "30", "timeleft": "17", "keepalive": "ok"})
    add(duration_s + 0.4, "UFS", {"state": "bound", "driver": "ufshcd-mtk"})
    add(duration_s + 0.5, "THERMAL", {"source": "/sys/class/thermal/thermal_zone0/temp", "present": "1", "text": "36800"})
    add(duration_s + 0.6, "BATTERY", {"present": "1", "text": "POWER_SUPPLY_NAME=battery POWER_SUPPLY_TYPE=Battery POWER_SUPPLY_STATUS=Charging POWER_SUPPLY_VOLTAGE_NOW=4290000 POWER_SUPPLY_CURRENT_NOW=510000 POWER_SUPPLY_TEMP=224 POWER_SUPPLY_CAPACITY=81 POWER_SUPPLY_HEALTH=Good POWER_SUPPLY_TECHNOLOGY=Li-ion"})
    add(duration_s + 0.7, "TOUCH", {"state": "ready", "driver": "synaptics_tcm", "device": "i2c-mt6360", "present": "1", "synthetic": "1"})
    add(duration_s + 0.8, "DRIVER_STATUS", {"touch": "ready", "ufs": "bound", "usb": "configured", "wdt": "bound", "synthetic": "1"})
    add(duration_s + 0.9, "BOOT_STAGE", {"text": "# synthetic long-run stream; stage=late subsystem usb_phy READY subsystem mtu3 READY subsystem udc READY subsystem gadget configured"})
    add(duration_s + 1.0, "LOG", {"text": "SYNTHETIC long-run milestone stream: 600s continuous active session; NOT hardware evidence"})
    return rows


def write_simulated_stream(out_dir, duration_s=612.0, port="COM7", seed_time=None):
    """Write a synthetic long-run (>=600s by default) collector-shaped stream.

    Explicitly synthetic: version suffix -SIMULATED, mode simulated, and a note.
    """
    duration_s = float(duration_s)
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    # End the synthetic trace near the present so "last update" and data age stay realistic.
    start = float(seed_time) if seed_time is not None else time.time() - duration_s - 1.5
    port_label = str(port)
    rows = _synthetic_events(start, duration_s, port_label)
    sdir = root / "session_001"
    sdir.mkdir(exist_ok=True)
    (sdir / "events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    # Mirrors Collector 1.3.0's full preset: five stages, sixteen commands, one session.
    stages = [
        {"name": "minimal", "commands": ["VERSION", "UPTIME", "HEARTBEAT", "BOOT_STAGE"]},
        {"name": "system", "commands": ["USB", "UFS", "WATCHDOG", "RTC", "REGULATOR"]},
        {"name": "power", "commands": ["BATTERY", "THERMAL"]},
        {"name": "touch", "commands": ["TOUCH", "DRIVER_STATUS"]},
        {"name": "extras", "commands": ["REBOOT_REASON", "ERROR", "SUMMARY"]},
    ]
    command_items = []
    idx = 0
    for stage in stages:
        for cmd in stage["commands"]:
            idx += 1
            sent_ep = start + 1.0 + idx * 1.25
            elapsed = 8.5 + (idx % 5) * 1.75
            recv_ep = sent_ep + elapsed / 1000.0
            command_items.append({
                "index": idx, "command": cmd, "stage": stage["name"], "sent": True,
                "sent_mono_s": 1.0 + idx * 1.25, "sent_utc": _utc_iso(sent_ep),
                "send_offset_ms": round((1.0 + idx * 1.25) * 1000), "interval_since_prev_send_ms": 1250.0,
                "received": True, "received_mono_s": 1.0 + idx * 1.25 + elapsed / 1000.0,
                "received_utc": _utc_iso(recv_ep), "receive_offset_ms": round((1.0 + idx * 1.25) * 1000 + elapsed),
                "elapsed_ms": elapsed, "waited_ms": elapsed, "timeout_ms": 5000,
                "timed_out": False, "result": "response", "response_event": cmd,
                "detail": "SIMULATED response", "expected_responses": [cmd],
            })
    for st in stages:
        st["began"] = True
        st["completed"] = True
        st["abandoned"] = False
        st["responded"] = len(st["commands"])
        st["timed_out"] = 0
        items = [i for i in command_items if i["stage"] == st["name"]]
        st["total"] = len(items)
        st["successful"] = len(items)
        st["started_mono_s"] = items[0]["sent_mono_s"]
        st["completed_mono_s"] = items[-1]["received_mono_s"]
    last = command_items[-1]
    # Last successful stage is "extras" (SUMMARY) using this synthetic ordering.
    commands = {
        "schema": "begonia-usbdiag-commands/1", "mode": "queued", "preset": "full", "protocol": 3,
        "description": "SIMULATED full preset staged in one session", "timeout_ms": 5000,
        "stage_interval_s": 0.2, "started_mono_s": 0.5, "finished": True, "finish_reason": "simulated_stream_complete",
        "completed": len(command_items), "total": len(command_items), "sent_count": len(command_items),
        "responded_count": len(command_items), "timed_out_count": 0, "without_response_count": 0,
        "not_sent_count": 0, "awaiting_count": 0, "cancelled_count": 0, "write_failed_count": 0,
        "results": {"response": len(command_items)},
        "timeout_classification": {"response": len(command_items), "timeout": 0, "cancelled": 0, "write_failed": 0, "not_sent": 0},
        "command_interval_ms": {"min": 1250.0, "max": 1250.0, "avg": 1250.0, "count": len(command_items) - 1,
                                "configured_timeout_ms": 5000, "stage_interval_ms": 200.0},
        "last_successful_command": last, "last_successful_stage": last["stage"],
        "last_successful_stage_command_counts": {"last_completed_ok_stage": last["stage"],
                                                   "stages_ok": {s["name"]: s["successful"] for s in stages}},
        "last_sent_without_response": None, "last_command": last, "stages": stages,
        "commands": command_items,
    }
    keepalive = {
        "enabled": True, "command": "PING", "interval_s": 20, "pong_timeout_s": 5,
        "started_mono_s": 0.2, "last_pong_ok_mono_s": duration_s - 1.0,
        "last_pong_ok_since_start_ms": round((duration_s - 1.2) * 1000),
        "last_ping_mono_s": duration_s - 2.0, "pending_ping": None,
        "pings_sent": int(duration_s // 20), "ping_write_failures": 0,
        "pongs_received": int(duration_s // 20), "pongs_ok": int(duration_s // 20),
        "pongs_late": 0, "unsolicited_pongs": 0, "pong_timeouts": 0,
        "last_rtt_ms": 12.4, "max_rtt_ms": 18.7, "avg_rtt_ms": 13.2,
        "last_pong_ok_utc": _utc_iso(start + duration_s - 1.2),
    }
    handshake = {"hello_received": True, "hello_utc": _utc_iso(start + 0.20), "first_rx_utc": _utc_iso(start + 0.05),
                 "hello_challenges": 1, "preamble_frames": 1, "preamble_replayed": 0, "events": ["HELLO", "VERSION"]}
    session = {
        "session": 1, "port": port_label, "baud": 115200, "accepted": True, "connected": True,
        "state": "connected", "started_utc": _utc_iso(start), "connected_utc": _utc_iso(start + 0.20),
        "duration_s": duration_s, "session_wall_duration_s": duration_s + 0.25, "active_duration_s": duration_s,
        "frames_received": len(rows), "v3_frames": len(rows), "crc_errors": 0, "bad_frames": 0,
        "dropped_frames": 0, "rx_bytes": 480000, "tx_bytes": 1800, "frames_sent": len(command_items),
        "protocol_version": 3, "identity": {"proto": 3, "version": "p3d7-usbdiag-3.0-SIMULATED",
                                             "serial": "SYNTHETIC-NOT-A-DEVICE", "vid": "0x18d1", "pid": "0xd6d6"},
        "handshake": handshake, "keepalive": keepalive, "commands": commands,
        "event_counts": {}, "last_event_utc": rows[-1]["host_time"], "last_event_type": rows[-1]["event"],
        "partial": True, "mode": "simulated", "disconnect_class": None, "close_reason": None,
    }
    ended = _utc_iso(start + duration_s + 1.0)
    status = {
        "schema": "begonia-usbdiag-live-status/1", "tool": "begonia-usbdiag-collector", "version": "1.3.0-simulated",
        "mode": "simulated", "out_dir": str(root), "started_utc": _utc_iso(start),
        "updated_utc": ended, "updated_unix_ms": int(round((start + duration_s + 1.0) * 1000)),
        "finished": False, "exit_reason": None, "exit_code": None, "active": True,
        "active_session": 1, "sessions": [session],
    }
    manifest = {
        "schema": "begonia-usbdiag-collector-manifest/1", "tool": "begonia-usbdiag-collector",
        "version": "1.3.0-simulated", "mode": "simulated", "simulated": True,
        "note": "SYNTHETIC long-run dashboard test fixture. NOT hardware evidence. Mode simulated.",
        "started_utc": _utc_iso(start), "ended_utc": None, "exit_reason": None,
        "classification": "synthetic_stream", "device_session": False,
        "rejected_attempts": [], "sessions": [],
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (root / "live_status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    (root / "usb_event_summary.json").write_text(json.dumps({"status": "simulated", "synthetic": True,
                                                             "event_counts": {r["event"]: 1 for r in rows},
                                                             "target": {"com_ports_observed": [port_label]}}, indent=2), encoding="utf-8")
    return {"out_dir": str(root), "duration_s": duration_s, "events": len(rows), "commands": len(command_items)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Begonia read-only USB Diagnostic Dashboard 3.0")
    ap.add_argument("--out", type=Path, default=Path("."), help="collector output directory (read-only)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--simulated", action="store_true", help="explicitly mark any input as SIMULATED (demo fixture)")
    ap.add_argument("--replay", action="store_true", help="explicitly replay archived data, labelled REPLAY")
    ap.add_argument("--stale-after", type=float, default=DEFAULT_STALE_AFTER_S, help="heartbeat freshness limit in seconds")
    ap.add_argument("--poll-ms", type=int, default=1000, help="browser refresh interval")
    ap.add_argument("--dump", action="store_true", help="print one JSON snapshot and exit (no server)")
    ap.add_argument("--raw", action="store_true", help="with --dump, print raw sessions/logs instead")
    ap.add_argument("--make-simulated", type=Path, metavar="DIR", help="write a labelled synthetic long-run stream to DIR and exit")
    ap.add_argument("--duration", type=float, default=612.0, help="synthetic stream duration (default 612 >= 600 milestone)")
    args = ap.parse_args(argv)
    if args.make_simulated is not None:
        info = write_simulated_stream(args.make_simulated, duration_s=args.duration)
        print(json.dumps(info, indent=2))
        return 0
    if args.simulated and args.replay:
        ap.error("--simulated and --replay are mutually exclusive")
    if args.dump or args.raw:
        model = collect_telemetry(args.out, simulation=args.simulated, replay=args.replay,
                                  poll_ms=args.poll_ms, stale_after_s=args.stale_after)
        print(json.dumps(_raw_export(model) if args.raw else _public_model(model), ensure_ascii=False, indent=2))
        return 0
    httpd = create_server(args.out, port=args.port, simulation=args.simulated, replay=args.replay,
                          poll_ms=args.poll_ms, stale_after_s=args.stale_after)
    host, port = httpd.server_address[:2]
    print("Begonia USB Dashboard %s (read-only host viewer)" % VERSION)
    print("Serving %s on http://%s:%d/  [GET/HEAD only; loopback only]" % (args.out, host, port))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
