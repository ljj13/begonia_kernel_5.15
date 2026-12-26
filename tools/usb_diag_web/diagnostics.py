"""Read-only projection of P3-C.29 diagnostic exports into typed, navigable facts.

Nothing here manufactures a measurement. Every fact carries its own state,
source and raw token. UNKNOWN / UNAVAILABLE / NOT_ENABLED / NOT_READ are never
coerced to numeric zero. The module is stdlib-only and safe beside the collector.
"""
from __future__ import annotations

import base64
import binascii
import math
import re
import zlib
from datetime import datetime, timezone
from urllib.parse import unquote

SCHEMA = "begonia-usbdiag-diagnostics/1"
TOKEN_RE = re.compile(r"(?<![\w.-])([A-Za-z_][A-Za-z0-9_]*)=([^\s]+)")
WIRE_RE = re.compile(r"^(WDT_DETAIL|REGULATOR_DETAIL|BATTERY_DETAIL|VBIF|MT6360|TOUCH_DETAIL|ANDROID_OBS)_(META|CHUNK|DECODED|END)$")
DIRECT_KINDS = {"WDT_DETAIL": "wdt", "REGULATOR_DETAIL": "regulator", "BATTERY_DETAIL": "battery",
                "VBIF": "analog", "MT6360": "mt6360", "TOUCH_DETAIL": "touch", "ANDROID_OBS": "android"}
_MISSING_WORDS = {
    "UNKNOWN": "UNKNOWN", "UNAVAILABLE": "UNAVAILABLE", "NOT_ENABLED": "NOT_ENABLED",
    "NOT_ENABLED_BY_POLICY": "NOT_ENABLED", "DISABLED": "NOT_ENABLED",
    "NOT_AVAILABLE": "UNAVAILABLE", "N/A": "UNAVAILABLE", "NA": "UNAVAILABLE", "NONE": "UNAVAILABLE",
    "NULL": "UNAVAILABLE", "-": "UNAVAILABLE", "NOT_MEASURED": "UNAVAILABLE",
    "NOT_SUPPORTED": "UNAVAILABLE", "NOT_IMPLEMENTED": "UNAVAILABLE",
    "NOT_REGISTERED": "NOT_ENABLED", "NOT_READ": "UNAVAILABLE", "NOT_REQUESTED": "NOT_ENABLED",
    "NOT_PRESENT": "UNAVAILABLE", "EMPTY": "UNAVAILABLE",
}
_NO_VALUE_STATES = {"UNKNOWN", "UNAVAILABLE", "NOT_ENABLED", "INVALID", "NOT_OBSERVED", "UNBOUND", "NOT_READ", "ABSENT", "ERROR"}


def utc_iso(ts):
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError, OSError, TypeError):
        return None


def _parse_float(text):
    if isinstance(text, bool) or text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if math.isfinite(float(text)) else None
    s = str(text).strip()
    if not s or not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", s):
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def parse_token(raw):
    """Return (value, state). Missing words and UNKNOWN:N are never numbers."""
    if raw is None:
        return None, "UNAVAILABLE"
    if isinstance(raw, bool):
        return raw, "REAL"
    if isinstance(raw, (int, float)):
        if isinstance(raw, float) and not math.isfinite(raw):
            return None, "UNAVAILABLE"
        return raw, "REAL"
    s = str(raw).strip()
    if not s:
        return None, "UNAVAILABLE"
    upper = s.upper()
    if upper in _MISSING_WORDS:
        return None, _MISSING_WORDS[upper]
    if upper.startswith("UNKNOWN:"):
        return None, "UNKNOWN"
    if upper.startswith("UNAVAILABLE:"):
        return None, "UNAVAILABLE"
    if upper.startswith("NOT_ENABLED:"):
        return None, "NOT_ENABLED"
    if re.fullmatch(r"[+-]?\d+", s):
        try:
            return int(s), "REAL"
        except ValueError:
            pass
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?", s) or re.fullmatch(r"[+-]?\d+[eE][+-]?\d+", s):
        v = _parse_float(s)
        return (v, "REAL") if v is not None else (None, "INVALID")
    return s, "REAL"


def tokens(text):
    """Last-wins key=value extraction; preserves raw token strings."""
    out = {}
    if isinstance(text, str):
        for m in TOKEN_RE.finditer(text):
            out[m.group(1)] = m.group(2).rstrip(",;")
    elif isinstance(text, dict):
        for k, v in text.items():
            if isinstance(v, (str, int, float, bool)) or v is None:
                out[str(k)] = v
    return out


def _format_value(value, unit):
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str):
        return value
    if not isinstance(value, (int, float)):
        return None
    if unit == "uV":
        return f"{value / 1000:.1f} mV ({value} µV)"
    if unit == "uA":
        return f"{value / 1000:+.3f} mA ({value} µA)"
    if unit == "uAh":
        return f"{value / 1000:+.3f} mAh"
    if unit == "permille":
        return f"{value / 10:.1f}%"
    if unit == "centi_degC":
        return f"{value / 10:.1f} °C"
    if unit == "milli_degC":
        return f"{value / 1000:.2f} °C"
    if unit == "ohm":
        return f"{value:,} Ω"
    if unit == "ns":
        return f"{value / 1e9:.6f} s"
    if unit == "ms":
        return f"{value:,} ms"
    if unit == "s":
        return f"{value:,} s"
    if unit == "bytes":
        if value >= 1024 ** 3:
            return f"{value / 1024 ** 3:.2f} GiB"
        if value >= 1024 ** 2:
            return f"{value / 1024 ** 2:.1f} MiB"
        if value >= 1024:
            return f"{value / 1024:.1f} KiB"
    return f"{value:,} {unit}".strip() if isinstance(value, int) else f"{value} {unit}".strip()


def metric(key, label, raw=None, *, unit="", source, state=None, quality=None,
           reason=None, raw_token=None, keep_value=False, **extra):
    """One honest fact. Missing numeric states never retain a numeric value."""
    if state is not None:
        value = raw
    else:
        value, state = parse_token(raw)
        raw_token = str(raw) if raw_token is None and raw is not None else raw_token
    if state == "REAL" and isinstance(value, str) and value.upper() in _MISSING_WORDS and unit != "text":
        value, state = None, _MISSING_WORDS[value.upper()]
    if state == "REAL" and value is None:
        state = "UNAVAILABLE"
    if state in _NO_VALUE_STATES and not keep_value:
        value = None
    shown = state in ("REAL", "ESTIMATED", "NOMINAL") or (keep_value and state in _NO_VALUE_STATES)
    fact = {"key": key, "label": label, "value": value, "unit": unit, "state": state,
            "display": _format_value(value, unit) if shown else None, "source": source}
    if quality:
        fact["quality"] = quality
    if reason:
        fact["reason"] = reason
    if raw_token is not None:
        fact["raw_token"] = str(raw_token)
    for k, v in extra.items():
        if v is not None:
            fact[k] = v
    return fact


def missing(key, label, *, unit="", source, state="UNAVAILABLE", reason=None, **extra):
    return metric(key, label, None, unit=unit, source=source, state=state, reason=reason, **extra)


def _tok(t, key, label, src, *, unit="", missing_state="UNAVAILABLE", reason=None,
         quality_keys=(), reason_keys=(), force_state=None, keep_value=False, aliases=()):
    found = next((k for k in (key,) + tuple(aliases) if k in t and t[k] is not None and str(t[k]).strip() != ""), None)
    if found is None:
        return missing(key, label, unit=unit, source=src, state=missing_state,
                       reason=reason or "field not reported by this producer")
    raw = t[found]
    q = " · ".join(f"{k}={t[k]}" for k in quality_keys if t.get(k) not in (None, "")) or None
    rs = next((str(t[k]) for k in reason_keys if t.get(k) not in (None, "", "0", "none")), None) or reason
    if isinstance(raw, str):
        v, st = parse_token(raw)
        rt = raw
    else:
        v, st = raw, "REAL"
        rt = None
    if force_state and st == "REAL":
        st = force_state
    suffix = "" if found == key else f" (as {found})"
    return metric(key, label, v, unit=("text" if isinstance(v, str) else unit), source=f"{src}.{found}{suffix}",
                  state=st, quality=q, reason=rs, raw_token=rt, keep_value=keep_value)


def _errno_text(raw):
    if raw is None or str(raw).strip() == "":
        return None
    s = str(raw).strip()
    names = {"-1": "-EPERM", "-2": "-ENOENT", "-5": "-EIO", "-6": "-ENXIO", "-11": "-EAGAIN",
             "-12": "-ENOMEM", "-16": "-EBUSY", "-17": "-EEXIST", "-19": "-ENODEV", "-22": "-EINVAL",
             "-38": "-ENOSYS", "-62": "-ETIME", "-95": "-EOPNOTSUPP", "-110": "-ETIMEDOUT",
             "-121": "-EREMOTEIO", "-125": "-ECANCELED"}
    return f"{s} ({names[s]})" if s in names else s


def new_state():
    return {"latest": {}, "system": [], "wire": {}, "invalid": {}, "rejected": {}}


def _meta_from_ev(typ, fields, ev):
    meta = {"event": typ}
    if isinstance(ev, dict):
        for k in ("host_time", "host_unix_ms", "host_mono_ms", "session", "line_no"):
            if ev.get(k) is not None:
                meta[k] = ev[k]
    return meta


def _merge_meta(typ, fields, ev, extra=None):
    meta = _meta_from_ev(typ, fields, ev)
    for k in ("source", "requested", "present", "errno", "validity", "capture_complete", "complete", "truncated",
              "truncated_reason", "total_len", "total_crc32", "chunks", "chunks_sent", "started_ms", "ended_ms",
              "fallback_used", "xfer", "encoding", "error", "reason", "truncated_at_bytes", "http_status"):
        if k in fields:
            meta[k] = fields[k]
    if extra:
        meta.update(extra)
    return meta


def _accept(state, kind, event, text, meta, fields=None):
    state.setdefault("latest", {})[kind] = {"event": event, "text": text or "", "fields": fields or {},
                                            "meta": meta, "accepted_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")}


def _wire_event(state, typ, fields, ev):
    m = WIRE_RE.match(typ)
    if not m:
        return False
    cmd, phase = m.groups()
    xfer = str(fields.get("xfer", ""))
    key = cmd + ":" + xfer
    wires = state.setdefault("wire", {})
    w = wires.setdefault(key, {"cmd": cmd, "chunks": {}, "decoded": [], "errors": [], "meta": None})
    clean = {str(k): v for k, v in fields.items() if k not in ("data", "raw", "text")}
    if phase == "META":
        w["meta"] = {k: (unquote(v) if isinstance(v, str) and k in ("source", "requested") else v) for k, v in clean.items()}
    elif phase == "DECODED":
        if len(w["decoded"]) < 20000:
            w["decoded"].append(clean)
    elif phase == "CHUNK":
        try:
            seq = int(str(fields.get("seq", "")))
            raw = base64.b64decode(str(fields.get("data", "")), validate=True)
            if "len" in fields and int(str(fields["len"])) != len(raw):
                w["errors"].append(f"chunk seq={seq}: len mismatch")
            if "crc32" in fields and str(fields["crc32"]).strip().lower() != f"{zlib.crc32(raw) & 0xffffffff:08x}":
                w["errors"].append(f"chunk seq={seq}: crc32 mismatch")
            if seq in w["chunks"]:
                w["errors"].append(f"chunk seq={seq}: duplicate")
            w["chunks"][seq] = raw
        except (ValueError, TypeError, binascii.Error) as exc:
            w["errors"].append(f"invalid chunk: {type(exc).__name__}")
    elif phase == "END":
        wires.pop(key, None)
        meta = dict(w.get("meta") or {})
        for k, v in clean.items():
            if k in ("source", "requested"):
                v = unquote(v) if isinstance(v, str) else v
            meta[k] = v
        meta["wire_decode"] = {"chunks_received": len(w["chunks"]), "decoded_records": len(w["decoded"]),
                               "errors": list(w["errors"])[:16]}
        try:
            expected = int(str(meta.get("chunks", len(w["chunks"]))))
        except ValueError:
            expected = len(w["chunks"])
        error = None
        raw = b""
        if w["errors"]:
            error = "; ".join(w["errors"][:4])
        elif sorted(w["chunks"]) != list(range(expected)):
            error = f"chunk sequence incomplete: got {sorted(w['chunks'])}, expected 0..{expected - 1}"
        else:
            raw = b"".join(w["chunks"][i] for i in range(expected))
            if "total_len" in meta and str(meta["total_len"]).isdigit() and int(str(meta["total_len"])) != len(raw):
                error = f"total_len mismatch: END {meta['total_len']} vs {len(raw)}"
            if "total_crc32" in meta and str(meta["total_crc32"]).strip().lower() != f"{zlib.crc32(raw) & 0xffffffff:08x}":
                error = f"total_crc32 mismatch: END {meta['total_crc32']} vs {zlib.crc32(raw) & 0xffffffff:08x}"
        if error:
            meta["validity"] = "INTEGRITY_ERROR"
            meta["error"] = error
            raw = b""
        meta["wire_complete"] = bool(str(meta.get("complete", "0")) == "1") and error is None
        kind = DIRECT_KINDS[cmd]
        _accept(state, kind, typ, raw.decode("latin1"), _merge_meta(typ, meta, ev), {"decoded": w["decoded"]})
    return True


def _direct_kind(typ, text):
    up = typ.upper()
    if up in DIRECT_KINDS:
        return DIRECT_KINDS[up]
    low = text.lower()
    if "begonia-wdt-values" in low or "begonia-wdt-diag" in low:
        return "wdt"
    if "begonia-regulator-diag" in low or "key_rails vs1=" in low:
        return "regulator"
    if any(x in low for x in ("vbif_mv_measured=", "raw_adc0=", "ntc_resistance_ohm_measured=", "ocv_estimate_permille=")):
        return "battery"
    if "driver=begonia_mt6360_vbus" in low or "mt6360_status=" in low:
        return "mt6360"
    if "begonia_touch_diag" in low or re.search(r"(?m)^\s*ladder\s+T\d\d:", text):
        return "touch"
    return None


def ingest(state, typ, fields, ev=None):
    """Consume one collector event row. Returns the section kind, or None."""
    typ = str(typ or "")
    if not isinstance(fields, dict):
        fields = {}
    if _wire_event(state, typ, fields, ev):
        return "wire"
    text = ""
    for alias in ("text", "body", "output"):
        if isinstance(fields.get(alias), str):
            text = fields[alias]
            break
    kind = _direct_kind(typ, text)
    if kind is None:
        # Unknown human-readable kernel/application lines are retained by server.
        return None
    src = fields.get("source")
    meta = _merge_meta(typ, fields, ev)
    if isinstance(src, str):
        meta["source"] = unquote(src)
    meta["validity"] = str(fields.get("validity") or ("VALID" if text else "EMPTY")).upper()
    for k in ("complete", "capture_complete", "present"):
        if k in fields and isinstance(fields[k], bool):
            meta[k] = int(fields[k])
    payload = {k: v for k, v in fields.items() if k not in ("text", "body", "output")}
    if str(meta.get("validity")) in ("ABSENT", "READ_ERROR", "INTEGRITY_ERROR", "HTTP_ERROR"):
        state.setdefault("invalid", {})[kind] = meta
        _accept(state, kind, typ, "", meta, payload)
    else:
        _accept(state, kind, typ, text, meta, payload)
    return kind


def _evidence(state, kind):
    rec = state.get("latest", {}).get(kind)
    if not rec:
        return {"available": False, "state": "NOT_OBSERVED", "event": None, "meta": {}}
    meta = dict(rec.get("meta") or {})
    validity = str(meta.get("validity") or "VALID").upper()
    flags = {"validity": validity, "present": meta.get("present"), "errno": meta.get("errno"),
             "errno_text": _errno_text(meta.get("errno")), "truncated": str(meta.get("truncated", "0")) in ("1", "True", "true"),
             "complete": meta.get("complete"), "capture_complete": meta.get("capture_complete"),
             "total_len": meta.get("total_len"), "chunks": meta.get("chunks"), "source": meta.get("source"),
             "requested": meta.get("requested"), "fallback_used": meta.get("fallback_used"),
             "started_ms": meta.get("started_ms"), "ended_ms": meta.get("ended_ms"),
             "error": meta.get("error"), "wire_decode": meta.get("wire_decode")}
    flags = {k: v for k, v in flags.items() if v is not None}
    flags["valid"] = validity in ("VALID", "TRUNCATED")
    flags["has_values"] = bool(rec.get("text")) and validity not in ("ABSENT", "READ_ERROR", "INTEGRITY_ERROR", "HTTP_ERROR")
    return {"available": True, "state": "OBSERVED", "event": rec["event"],
            "validity": validity, "truncated": flags["truncated"], "observed": flags["has_values"],
            "meta": meta, "flags": flags, "accepted_utc": rec.get("accepted_utc")}


def _evidence_line(ev):
    if not ev.get("available"):
        return "NOT OBSERVED · no complete diagnostic event with this source has been consumed"
    f = ev.get("flags", {})
    bits = [str(ev.get("event")), "validity=" + str(f.get("validity", "?"))]
    if f.get("truncated"):
        bits.append("TRUNCATED capture")
    for k in ("present", "errno_text", "total_len"):
        if f.get(k) is not None:
            bits.append(f"{k}={f[k]}")
    if f.get("complete") is not None:
        bits.append("complete=" + str(f.get("complete")))
    if f.get("error"):
        bits.append("error=" + str(f["error"]))
    return " · ".join(bits)


def _pack(section_id, title, ev, metrics, **extra):
    reason = None
    f = ev.get("flags", {})
    if ev.get("available") and ev.get("validity") in ("ABSENT", "READ_ERROR", "INTEGRITY_ERROR", "HTTP_ERROR"):
        reason = f"{ev['validity']} (errno={f.get('errno_text', f.get('errno', 'n/a'))}); no values from this snapshot are shown"
    elif ev.get("available") and ev.get("validity") == "EMPTY":
        reason = f"EMPTY source (present={f.get('present', '?')}, errno={f.get('errno_text', f.get('errno', '0'))}); no fields produced"
    elif not ev.get("available"):
        reason = "This production snapshot has not reported it (NOT OBSERVED). No fixture values are substituted."
    out = {"id": section_id, "title": title, "ev": ev, "evidence": ev,
           "observed": bool(ev.get("observed")), "valid": ev.get("available") and ev.get("validity") in ("VALID", "TRUNCATED", "EMPTY"),
           "truncated": bool(ev.get("truncated")), "validity": ev.get("validity") if ev.get("available") else "NOT_OBSERVED",
           "evidence_line": _evidence_line(ev), "metrics": metrics}
    if reason:
        out["reason"] = reason
    out.update(extra)
    return out


def _snapshot_text(state, kind):
    rec = state.get("latest", {}).get(kind)
    if not rec:
        return ""
    ev = _evidence(state, kind)
    return rec.get("text", "") if ev.get("flags", {}).get("has_values") else ""


def _src(kind, state):
    rec = state.get("latest", {}).get(kind)
    return str(rec.get("event")) if rec else f"awaiting {kind} diagnostic event"


# ----------------------------------------------------------------------------- WDT
def parse_wdt(state):
    ev = _evidence(state, "wdt")
    text = _snapshot_text(state, "wdt")
    t = tokens(text)
    b = state.get("latest", {}).get("wdt", {}).get("fields", {}) or {}
    for k, v in b.items():
        if isinstance(v, (str, int, float, bool)) and k not in t and k not in ("decoded",):
            t[k] = v
    src = _src("wdt", state)
    vals = {}
    for line in text.splitlines():
        if "begonia-wdt-values" in line:
            vals = tokens(line)
            break
    if not vals:
        vals = {k: t[k] for k in ("registered_count", "timeout_s", "timeleft_s", "pings", "hw_running", "active", "pretimeout_s", "last_ping_ms") if k in t}
    diag = {}
    for line in text.splitlines():
        if "begonia-wdt-diag" in line:
            diag = tokens(line)
            break
    # Explicitly typed collector payload wins over a raw placeholder only when numeric.
    for k, v in b.items():
        if k in ("registered_count", "timeout_s", "timeleft_s", "pings", "hw_running", "active", "pretimeout_s", "last_ping_ms") and isinstance(v, (int, float, bool)):
            vals[k] = v
        if k in ("binding", "state", "timeout_source", "timeleft_source", "count_source", "timeout_reason", "timeleft_reason", "count_reason") and k not in diag:
            diag[k] = v
    m = []
    reg = vals.get("registered_count", diag.get("registered_count"))
    binding = diag.get("binding") or vals.get("binding")
    regv, regst = parse_token(reg) if reg is not None else (None, "UNAVAILABLE")
    m.append(metric("registered_count", "Registered watchdog devices", regv, source=f"{src}.registered_count", state=regst, raw_token=str(reg) if reg is not None else None))
    if binding is None:
        if regv == 0:
            m.append(metric("binding", "Driver binding", "unavailable (registered_count=0)", unit="text", source=f"{src}.binding", state="REAL"))
        else:
            m.append(missing("binding", "Driver binding", source=src))
    else:
        bs = str(binding)
        st = "REAL"
        m.append(metric("binding", "Driver binding", bs, unit="text", source=f"{src}.binding", state=st))
    def diagval(key, label, unit):
        if key not in vals:
            dval = diag.get(key)
            if dval is not None and str(dval).lower() not in ("unknown", "unavailable", "not_enabled", "none", ""):
                v, st = parse_token(dval)
                m.append(metric(key, label, v, unit=("text" if isinstance(v, str) else unit), source=f"{src}.{key}", state=st, quality=diag.get(key + "_source"), raw_token=str(dval)))
            else:
                rs = diag.get(key + "_reason") or t.get(key + "_reason") or "not reported"
                m.append(missing(key, label, unit=unit, source=src, reason=str(rs)))
            return
        raw = vals[key]
        v, st = parse_token(raw)
        quality = next((str(diag[q]) for q in (key + "_source",) if diag.get(q)), None)
        rs = diag.get(key + "_reason")
        m.append(metric(key, label, v, unit=("text" if isinstance(v, str) else unit), source=f"{src}.{key}", state=st,
                        quality=quality, reason=str(rs) if rs and st in _NO_VALUE_STATES else None,
                        raw_token=str(raw) if isinstance(raw, str) else None))
    diagval("timeout_s", "Watchdog timeout", "s")
    if "ping_count" in vals and "pings" not in vals:
        vals["pings"] = vals["ping_count"]
    diagval("timeleft_s", "Watchdog time left", "s")
    diagval("pings", "Watchdog ping / feed count", "")
    diagval("last_ping_ms", "Last successful feed (driver timestamp)", "ms")
    for k, label, unit in (("state", "Watchdog state", "text"), ("hw_running", "Hardware running", ""),
                           ("active", "Active", ""), ("pretimeout_s", "Pretimeout", "s")):
        if k in vals:
            v, st = parse_token(vals[k])
            m.append(metric(k, label, v, unit=("text" if isinstance(v, str) else unit), source=f"{src}.{k}", state=st, raw_token=str(vals[k]) if isinstance(vals[k], str) else None))
    notes = []
    for k in ("timeout_source", "timeleft_source", "count_source", "timeout_reason", "timeleft_reason", "count_reason"):
        if diag.get(k):
            notes.append(f"{k}={diag[k]}")
    if vals.get("last_ping_ms") is not None:
        notes.append("last_ping_ms is the driver's monotonic timestamp; it is only meaningful when its state is REAL.")
    if any(str(x).startswith("UNKNOWN:") for x in vals.values()):
        notes.append("UNKNOWN:0 sentinel retained as UNKNOWN, never shown as a zero-valued measurement.")
    return _pack("watchdog", "Watchdog · timeout / feeds", ev, m, notes=notes)


# ----------------------------------------------------------------------------- regulator
def parse_regulator(state):
    ev = _evidence(state, "regulator")
    text = _snapshot_text(state, "regulator")
    src = _src("regulator", state)
    t = tokens(text)
    # Header counts come from the magic line, not from an audit line.
    header = {}
    mh = re.search(r"begonia-regulator-diag[^\n]*", text)
    if mh:
        header = tokens(mh.group(0))
    m = []
    reg_count = header.get("registered")
    if reg_count is not None:
        v, st = parse_token(reg_count)
        m.append(metric("registered", "Registered regulators (live regulator core)", v, source=f"{src}.registered", state=st, raw_token=reg_count))
    else:
        m.append(missing("registered", "Registered regulators (live regulator core)", source=src, reason="header not present in snapshot"))
    for k in ("legacy_registered_events", "legacy_initial_consumer_supplies", "legacy_always_on"):
        if k in header:
            v, st = parse_token(header[k])
            m.append(metric(k, k.replace("_", " ") + " (not live count)", v, source=f"{src}.{k}", state=st, quality="legacy counter; never used as total/consumer count", raw_token=header[k]))
    rails = []
    for key, label in (("vs1", "VS1"), ("vs2", "VS2"), ("vcore", "Vcore")):
        raw = t.get(key)
        rc = t.get(key + "_rc")
        if raw is None and rc is None:
            rails.append({"key": key, "label": label, "state": "UNAVAILABLE", "display": None, "rc": None})
            continue
        v, st = parse_token(raw) if raw is not None else (None, "UNAVAILABLE")
        raw_num, raw_st = parse_token(rc) if rc is not None else (None, "UNAVAILABLE")
        rails.append({"key": key, "label": label, "state": st, "value": v, "display": str(v) if st == "REAL" else None,
                      "rc": raw_num, "rc_display": _errno_text(raw_num) if raw_num is not None else None,
                      "source": f"{src}.{key}", "raw_token": str(raw) if raw is not None else None})
    regs = []
    relations = []
    trunc = []
    # Raw lines are preserved; parse records from either newline or flattened text.
    parts = re.split(r"(?=\bregulator\s+index=)", text)
    for part in parts[1:]:
        rt = tokens(part)
        name = rt.get("name")
        if not name or ("enabled" not in rt and "use_count" not in rt):
            continue
        rfields = {}
        for k in ("index", "name", "enabled", "state", "enabled_rc", "use_count", "open_count", "bypass_count",
                  "constraints", "boot_on", "always_on", "valid_ops_mask", "supply_regulator", "supply_lookup", "relations",
                  "external", "internal", "audit_state", "audit_reason", "audit_enabled"):
            if k in rt:
                rfields[k] = rt[k]
        regs.append(rfields)
    for rx in re.finditer(r"(?<![\w])relation\s+regulator=(\S+)\s+supply=(\S+)\s+device=(\S+)\s+kind=(\S+)\s+enable_count=(\S+)", text):
        rname, supply, device, rkind, count = rx.groups()
        relations.append({"regulator": rname, "supply": supply, "device": device, "kind": rkind, "enable_count": parse_token(count)[0], "enable_raw": count})
    for rx in re.finditer(r"relation_truncated\s+regulator=(\S+)\s+shown=(\d+)\s+total=(\d+)", text):
        trunc.append({"regulator": rx.group(1), "shown": int(rx.group(2)), "total": int(rx.group(3))})
    consumers = [r for r in relations if r["kind"] == "external_consumer"]
    internal = [r for r in relations if r["kind"] != "external_consumer"]
    if relations:
        m.append(metric("external_consumer_relations_observed", "Live external-consumer relations observed",
                        len(consumers), source=src + ".relation", quality="count of reported external_consumer records" + ("; list truncated, count is a lower bound" if trunc else "")))
        m.append(metric("internal_supply_relations_observed", "Internal supply relations observed",
                        len(internal), source=src + ".relation", quality="not external consumers" + ("; list truncated, count is a lower bound" if trunc else "")))
    elif ev.get("observed"):
        m.append(metric("external_consumer_relations_observed", "Live external-consumer relations observed", 0,
                        source=src + ".relation", quality="snapshot was observed and contained no external_consumer relation records"))
    return _pack("regulator", "Regulator · live rails & consumers", ev, m, key_rails=rails, regulators=regs,
                 relations=relations, consumers=consumers, internal_relations=internal, relations_truncated=trunc,
                 legacy_warning="legacy_initial_consumer_supplies / legacy_always_on are boot counters, not live consumers. relation_truncated means the displayed list is partial.")


# ----------------------------------------------------------------------------- battery / analog
_BATTERY_MISSING = "field not reported by this producer"


def parse_battery(state):
    ev = _evidence(state, "battery")
    text = _snapshot_text(state, "battery")
    t = tokens(text)
    # Collector may persist a lossless typed payload instead of text; preserve it.
    rec = state.get("latest", {}).get("battery", {})
    for k, v in (rec.get("fields") or {}).items():
        if not k.startswith("_") and k not in ("decoded",) and (isinstance(v, (str, int, float, bool)) or v is None) and k not in t:
            t[k] = v
    src = (_src("battery", state) + " · " + str(ev.get("flags", {}).get("source") or "battery_diag")) if ev.get("available") else _src("battery", state)
    def g(key, label, unit="", quality_keys=(), reason_keys=(), force_state=None, display_unit=None, raw_override=None):
        # Prefer exact producer field names; source label always includes path when metadata supplies it.
        f = _tok(t, key, label, src, unit=unit, reason=_BATTERY_MISSING, quality_keys=quality_keys, reason_keys=reason_keys, force_state=force_state)
        if display_unit and f.get("display") and f.get("state") in ("REAL", "ESTIMATED", "NOMINAL"):
            # Unit conversion only when raw field's unit differs from desired display.
            pass
        return f
    b = []
    b.append(g("voltage_mv", "Battery voltage", "mV", ("voltage_quality",)))
    b.append(g("current_uA", "Battery current (+ charging)", "uA", ("current_direction", "current_scale", "vendor_confirmed")))
    b.append(g("ocv_estimate_permille", "Estimated SOC · OCV", "permille", ("ocv_quality",), ("ocv_ms",), force_state="ESTIMATED"))
    b.append(g("coulomb_estimate_permille", "Estimated SOC · Coulomb diagnostic", "permille", ("coulomb_quality",), ("coulomb_eval_rc",), force_state="ESTIMATED"))
    b.append(g("coulomb_remaining_uAh_diagnostic", "Coulomb remaining diagnostic", "uAh", ("coulomb_quality",), ("coulomb_eval_rc",), force_state="ESTIMATED"))
    b.append(g("calibration", "Calibration state", "text"))
    # reason= contains underscores/no spaces; show the producer's exact calibration why.
    if t.get("reason"):
        b.append(metric("reason", "Calibration / estimate reason", str(t["reason"]), unit="text", source=f"{src}.reason"))
    else:
        b.append(missing("reason", "Calibration / estimate reason", source=src, reason=_BATTERY_MISSING))
    for key, label in (("driver", "Power driver"), ("driver_ready", "Driver ready"), ("power_diag_rev", "Power diag revision"),
                       ("power_diag_access", "Power diag access"), ("power_diag_writes", "Power diag writes"),
                       ("register_writes", "Register writes"), ("attach", "Attach state"), ("last_err", "Last error")):
        if key in t:
            v, st = parse_token(t[key])
            b.append(metric(key, label, v if not isinstance(v, str) else v, unit="text" if isinstance(v, str) else "", source=f"{src}.{key}", state=st, raw_token=str(t[key])))
    # SOC fields may be absent on an older producer; keep explicit missing rows.
    return _pack("battery", "Battery · voltage / current / estimated SOC", ev, b,
                 warning="OCV and Coulomb values are uncalibrated estimates, not fuel-gauge truth. No single SOC is fabricated. CAPACITY is not a calibrated capacity reading.")


def parse_analog(state):
    # VBIF is an independent command and must not overwrite BATTERY_DETAIL.
    # Both read the same battery_diag producer in production; merge their
    # observed tokens, preferring a dedicated VBIF snapshot for the evidence.
    ev = _evidence(state, "analog")
    source_kind = "analog"
    if not ev.get("available"):
        ev = _evidence(state, "battery")
        source_kind = "battery"
    text = "\n".join(_snapshot_text(state, k) for k in ("analog", "battery"))
    t = tokens(text)
    for kind in ("analog", "battery"):
        rec = state.get("latest", {}).get(kind, {})
        for k, v in (rec.get("fields") or {}).items():
            if not k.startswith("_") and k not in ("decoded",) and (isinstance(v, (str, int, float, bool)) or v is None) and k not in t:
                t[k] = v
    src = (_src(source_kind, state) + " · " + str(ev.get("flags", {}).get("source") or "battery_diag")) if ev.get("available") else _src(source_kind, state)
    def f(key, label, unit="", **kw):
        return _tok(t, key, label, src, unit=unit, reason=_BATTERY_MISSING, **kw)
    a = []
    vbif_status = t.get("vbif_measured_status", "")
    vbif_raw = t.get("vbif_mv_measured")
    if vbif_raw is not None:
        v, st = parse_token(vbif_raw)
        if st == "REAL" and str(vbif_status).upper() not in ("MEASURED_VALID", "VALID", "MEASURED"):
            st, v = "INVALID", None
        elif st == "REAL":
            st = "REAL"
        a.append(metric("vbif_mv_measured", "VBIF measured", v, unit="mV", source=f"{src}.vbif_mv_measured", state=st,
                        quality=t.get("vbif_measurement_quality"), reason=(_errno_text(t.get("vbif_measured_errno")) if st != "REAL" and t.get("vbif_measured_errno") not in (None, "0") else (vbif_status if st != "REAL" else None)),
                        raw_token=str(vbif_raw)))
    else:
        a.append(missing("vbif_mv_measured", "VBIF measured", unit="mV", source=src, reason=_BATTERY_MISSING))
    # Nominal model values are displayed but explicitly labelled, never promoted to measured.
    if "vbif_mv_nominal" in t:
        v, st = parse_token(t["vbif_mv_nominal"])
        a.append(metric("vbif_mv_nominal", "VBIF nominal model · NOT A READING", v, unit="mV", source=f"{src}.vbif_mv_nominal", state=("NOMINAL" if st == "REAL" else st), quality=t.get("vbif_nominal_quality"), raw_token=str(t["vbif_mv_nominal"])))
    else:
        a.append(missing("vbif_mv_nominal", "VBIF nominal model · NOT A READING", unit="mV", source=src, reason=_BATTERY_MISSING))
    for key, label, unit in (("vbif_measured_status", "VBIF validity status", "text"), ("vbif_calibration", "VBIF calibration", "text"),
                             ("vbif_calibration_status", "VBIF calibration status", "text"), ("vbif_state", "VBIF sampling state", "text"),
                             ("vbif_provider", "VBIF provider", "text"), ("provider", "ADC provider", "text")):
        if key in t:
            v, st = parse_token(t[key])
            a.append(metric(key, label, v, unit="text" if isinstance(v, str) else "", source=f"{src}.{key}", state=st, raw_token=str(t[key])))
    for key, label, unit in (("vbif_raw_word", "VBIF raw ADC word", ""), ("vbif_raw", "VBIF raw sample", ""), ("vbif_rdy", "VBIF ready", ""),
                             ("vbif_ms", "VBIF sample timestamp", "ms"), ("vbif_sample_age_ms", "VBIF sample age", "ms"),
                             ("vbif_ratio_num", "VBIF ratio numerator", ""), ("vbif_ratio_den", "VBIF ratio denominator", ""),
                             ("vbif_measured_errno", "VBIF measured errno", "")):
        if key in t:
            a.append(f(key, label, unit))
    # The original nominal battery ADC path.
    for key, label, unit in (("raw_adc0_word", "Battery ADC0 raw word", ""), ("raw_adc0", "Battery ADC0 code", ""),
                             ("adc_rdy", "Battery ADC0 ready", ""), ("adc_ms", "Battery ADC0 timestamp", "ms")):
        a.append(f(key, label, unit))
    # NTC / board temperature from measured path only.
    ntc_status = str(t.get("ntc_measured_status", "")).upper()
    for key, label, unit in (("ntc_resistance_ohm_measured", "NTC resistance measured", "ohm"),
                             ("temp_tenths_measured", "NTC temperature measured", "centi_degC")):
        raw = t.get(key)
        if raw is None:
            a.append(missing(key, label, unit=unit, source=src, reason=_BATTERY_MISSING))
            continue
        v, st = parse_token(raw)
        if st == "REAL" and ntc_status not in ("MEASURED_VALID", "VALID", "MEASURED"):
            v, st = None, "INVALID"
        rs = _errno_text(t.get("ntc_measured_errno")) if st != "REAL" and t.get("ntc_measured_errno") not in (None, "0") else (ntc_status if st != "REAL" else None)
        a.append(metric(key, label, v, unit=unit, source=f"{src}.{key}", state=st, quality=t.get("calibration_source") or t.get("ntc_measured_quality"), reason=rs, raw_token=str(raw)))
    for key, label, unit in (("ntc_measured_status", "NTC measurement status", "text"), ("calibration_source", "NTC conversion source", "text"),
                             ("ntc_pullup_ohm", "NTC pull-up", "ohm"), ("ntc_measured_errno", "NTC errno", "")):
        if key in t:
            a.append(f(key, label, unit))
    for key, label, unit in (("raw_adc3_word", "Original ADC3 raw word", ""), ("raw_adc3", "Original ADC3 code", ""),
                             ("bat_temp_rdy", "Original battery temperature ready", ""), ("temp_ms", "Original temperature timestamp", "ms")):
        if key in t:
            a.append(f(key, label, unit))
    if "temp_tenths_nominal" in t:
        v, st = parse_token(t["temp_tenths_nominal"])
        a.append(metric("temp_tenths_nominal", "Original temp model · NOMINAL, not measured", v, unit="centi_degC", source=f"{src}.temp_tenths_nominal", state=("NOMINAL" if st == "REAL" else st), quality=t.get("temp_quality"), raw_token=str(t["temp_tenths_nominal"])))
    for key, label, unit in (("bat_temp_diag_raw_word", "Diag board-temp ADC raw word", ""), ("bat_temp_diag_raw", "Diag board-temp ADC code", ""),
                             ("bat_temp_diag_rdy", "Diag board-temp ready", ""), ("bat_temp_diag_ms", "Diag board-temp timestamp", "ms"),
                             ("bat_temp_diag_sample_age_ms", "Diag board-temp sample age", "ms"), ("bat_temp_diag_state", "Diag board-temp state", "text"),
                             ("bat_temp_diag_errno", "Diag board-temp errno", "")):
        if key in t:
            a.append(f(key, label, unit))
    return _pack("analog", "VBIF / NTC / raw ADC · measured ≠ nominal", ev, a,
                 warning="Nominal VBIF/temperature model values are not readings. Measured values require MEASURED_VALID and remain uncalibrated where stated. Available raw words are evidence, not temperature or voltage.")


# ----------------------------------------------------------------------------- MT6360
def parse_mt6360(state):
    ev = _evidence(state, "mt6360")
    text = _snapshot_text(state, "mt6360")
    t = tokens(text)
    src = _src("mt6360", state)
    m = []
    def add(key, label, unit="", **kw):
        m.append(_tok(t, key, label, src, unit=unit, reason="field not reported by this producer", **kw))
    for key, label in (("driver", "Charger driver"), ("state", "Driver state"), ("mt6360_status", "MT6360 status"),
                       ("attach_attempts", "Attach attempts"), ("last_error", "Last attach error"), ("bus_scans", "Bus scans"),
                       ("register_writes", "Register writes"), ("read_only", "Read only")):
        if key in t:
            v, st = parse_token(t[key])
            if key in ("last_error", "mt6360_status_errno"):
                m.append(metric(key, label, _errno_text(t[key]), unit="text", source=f"{src}.{key}", state=st, raw_token=str(t[key])))
            else:
                m.append(metric(key, label, v, unit="text" if isinstance(v, str) else "", source=f"{src}.{key}", state=st, raw_token=str(t[key]) if isinstance(t[key], str) else None))
    # Chip identity: raw ID kept with vendor-valid state, no fabricated 0x50.
    chip_raw = t.get("chip_id_raw")
    vendor_valid = parse_token(t.get("chip_id_vendor_valid"))[0] if "chip_id_vendor_valid" in t else None
    if chip_raw is not None:
        v, st = parse_token(chip_raw)
        if st == "REAL":
            if vendor_valid in (0, False):
                st = "INVALID"
            elif vendor_valid in (1, True):
                st = "REAL"
            else:
                st = "UNKNOWN"
        m.append(metric("chip_id_raw", "MT6360 chip ID raw", v, unit=("" if st == "REAL" else "text"), source=f"{src}.chip_id_raw", state=st, quality=("vendor_valid=" + str(t.get("chip_id_vendor_valid")) if t.get("chip_id_vendor_valid") is not None else None), keep_value=True, raw_token=str(chip_raw)))
    else:
        m.append(missing("chip_id_raw", "MT6360 chip ID raw", source=src, reason="not reported / chip ID not read"))
    for key, label in (("chip_id_reg", "Chip ID register"), ("chip_id_vendor_valid", "Vendor ID valid"), ("chip_id_revision", "Chip revision"),
                       ("chip_valid", "Chip valid"), ("revision", "Revision"), ("chip_id_expected", "Expected vendor ID"),
                       ("client_present", "I2C client present"), ("power_supply", "Power supply registered"), ("source", "I2C client source")):
        if key in t:
            v, st = parse_token(t[key])
            if key == "chip_id_vendor_valid" and st == "REAL" and v == 0 and vendor_valid == 0:
                # Numeric 0 is real here: vendor validity flag is explicitly false, not missing.
                pass
            m.append(metric(key, label, v, unit="text" if isinstance(v, str) else "", source=f"{src}.{key}", state=st, raw_token=str(t[key]) if isinstance(t[key], str) else None))
    for key, label in (("adapter_bus", "I2C adapter bus number (display only)"), ("adapter_nr", "I2C adapter nr (display only)"),
                       ("adapter_name", "I2C adapter name"), ("adapter_present", "I2C adapter present"),
                       ("adapter_of_node", "I2C adapter OF node"), ("adapter_of", "Adapter OF"),
                       ("adapter_identity_proven", "Adapter identity proven"), ("adapter_identity_method", "Adapter identity method"),
                       ("adapter_bus_nr_role", "Bus number role"), ("chip_id_attempts", "Chip ID attempts")):
        if key in t:
            v, st = parse_token(t[key])
            m.append(metric(key, label, v, unit="text" if isinstance(v, str) else "text" if key in ("adapter_name", "adapter_of_node", "adapter_of", "adapter_identity_method", "adapter_bus_nr_role") else "", source=f"{src}.{key}", state=st, raw_token=str(t[key]) if isinstance(t[key], str) else None))
        elif key in ("adapter_nr", "adapter_name", "adapter_identity_proven"):
            m.append(missing(key, label, source=src, reason="field not reported by this producer"))
    if "adapter_identity_proven" in t:
        proven = parse_token(t["adapter_identity_proven"])[0]
        m.append(metric("adapter_identity_summary", "Adapter identity", "proven" if proven in (1, True) else "not proven", unit="text", source=src, state="REAL"))
    # VBUS / charger online: distinguish explicit 0 from unknown/unavailable.
    vbus_err = t.get("vbus_error")
    online_raw = t.get("charger_online")
    if online_raw is not None:
        v, st = parse_token(online_raw)
        rs = None
        if st != "REAL":
            rs = "errno=" + str(_errno_text(t.get("charger_online_errno") or vbus_err or "unknown"))
        elif v == 1:
            v, st = "online", "REAL"
        elif v == 0:
            v, st = "offline", "REAL"
        else:
            st = "UNKNOWN"
        m.append(metric("charger_online", "VBUS / charger online", v, unit="text", source=f"{src}.charger_online", state=st, quality=t.get("charger_online_source") or t.get("vbus_source"), reason=rs, raw_token=str(online_raw)))
    else:
        m.append(missing("charger_online", "VBUS / charger online", source=src, reason="charger_online not reported · errno=" + str(_errno_text(vbus_err or "unknown"))))
    for key, label in (("vbus_status_raw", "VBUS status raw"), ("vbus_present", "VBUS present raw"), ("vbus_source", "VBUS source"),
                       ("fod_stat", "FOD status"), ("vbus_error", "VBUS error"), ("charger_online_errno", "Charger online errno"),
                       ("usb_status1", "USB status1"), ("usb_type_code", "USB type code"), ("usb_type", "USB type"),
                       ("chg_stat", "Charger state raw"), ("charge_state_name", "Charger state"), ("vbat_lvl", "VBAT level raw"),
                       ("mt6360_status_errno", "MT6360 status errno")):
        if key in t:
            v, st = parse_token(t[key])
            m.append(metric(key, label, v, unit="text" if isinstance(v, str) else "", source=f"{src}.{key}", state=st, raw_token=str(t[key]) if isinstance(t[key], str) else None))
    # Include any new producer fields not explicitly labelled above as raw facts; keep real state labels.
    known = {x["key"] for x in m}
    for key, raw in t.items():
        if key not in known and key not in ("begonia_mt6360_vbus",) and not key.startswith("_") and isinstance(raw, (str, int, float, bool)):
            v, st = parse_token(raw)
            m.append(metric(key, key.replace("_", " "), v, unit="text" if isinstance(v, str) else "", source=f"{src}.{key}", state=st, raw_token=str(raw) if isinstance(raw, str) else None))
    return _pack("mt6360", "MT6360 · chip ID / I²C adapter / VBUS", ev, m,
                 warning="adapter_bus/adapter_nr is a display-only number unless adapter_identity_proven=1. Absent or unread fields remain UNKNOWN/UNAVAILABLE, not a guessed chip 0x50.")


# ----------------------------------------------------------------------------- touch
_STAGES = [f"T{i:02d}" for i in range(18)]


def parse_touch(state):
    ev = _evidence(state, "touch")
    text = _snapshot_text(state, "touch")
    src = _src("touch", state)
    def one(pattern, flags=0):
        mm = re.search(pattern, text, flags)
        return mm.groups() if mm else None
    stages = {}
    for mm in re.finditer(r"(?m)(?:^|\s)ladder\s+(T\d\d):\s*(\S+)\s+status=(\S+)\s+errno=(\S+)\s+at_ns=(\S+)\s+first_ns=(\S+)\s+reason=(\S+)", text):
        stg, name, status, errno, at_ns, first_ns, reason = mm.groups()
        if stg in _STAGES:
            stages[stg] = {"stage": stg, "observed": True, "kind": "ladder", "name": name, "status": status.upper(), "errno": errno, "rc": errno, "at_ns": at_ns, "first_ns": first_ns, "reason": reason, "source": src + ".ladder"}
    for mm in re.finditer(r"(?m)(?:^|\s)stage\s+(T\d\d):\s*(\S+)\s+state=(\S+)", text):
        stg, name, status = mm.groups()
        if stg in _STAGES and stg not in stages:
            tail = text[mm.start():]
            end = re.search(r"\s(?:stage|touch:|chip:|events:|last_frame:|last_coords:)\b", tail[len(mm.group(0)):])
            seg = tail[:len(mm.group(0)) + (end.start() if end else 500)]
            rt = tokens(seg)
            stages[stg] = {"stage": stg, "observed": True, "kind": "stage", "name": name, "status": status.upper(),
                           "errno": rt.get("last_error", rt.get("errno")), "rc": rt.get("rc"), "last_error": rt.get("last_error"),
                           "at_ns": rt.get("at_ns"), "attempts": rt.get("attempts"), "errors": rt.get("errors"),
                           "deferred": rt.get("deferred"), "first_error": rt.get("first_error"), "last_error_ns": rt.get("last_error_ns"),
                           "first_error_ns": rt.get("first_error_ns"), "detail": rt.get("detail"), "source": src + ".stage"}
    stage_list = []
    for s in _STAGES:
        if s in stages:
            stage_list.append(stages[s])
        elif not text and not ev.get("available"):
            stage_list.append({"stage": s, "observed": False, "status": "NOT_OBSERVED", "available": False, "reason": "diagnostic not observed"})
        elif ev.get("observed"):
            stage_list.append({"stage": s, "observed": False, "status": "NOT_REPORTED", "reason": "not present in this snapshot; not fabricated"})
        else:
            stage_list.append({"stage": s, "observed": False, "status": "NOT_OBSERVED", "available": False, "reason": "no captured raw text"})
    m = []
    driver = one(r"\bdriver[:=]\s*([^\s]+)")
    bound = one(r"\bdriver_bound[:=]\s*([^\s]+)(?:\s*\(rc=([^)]+)\))?")
    if bound and bound[0] in ("0", "1"):
        bound = ("yes" if bound[0] == "1" else "no", bound[1])
    handler = one(r"\bhandler:\s*([^\s]+)(?:\s*\(rc=([^)]+)\))?\s*connected=([^\s]+)")
    if not handler:
        hh = one(r"\bhandler=([^\s]+)")
        if hh:
            handler = (hh[0], None, "not reported")
    input_reg = one(r"\binput_registered[:=]\s*([^\s]+)")
    firmware = one(r"(?m)^\s*firmware:\s*([^\n]+)")
    if not firmware:
        firmware = one(r"(?m)^\s*firmware=([^\n]+)")
        if firmware and re.search(r"\sboard=", firmware[0]):
            firmware = (re.split(r"\s+board=", firmware[0], maxsplit=1)[0],)
    probe = one(r"\bprobe:\s*state=([^\s]+)\s+active=([^\s]+)\s+attempts=([^\s]+)\s+rc=([^\s]+)")
    probe_compact = None if probe else one(r"\bprobe=([^\s]+)")
    if driver:
        m.append(metric("driver", "Touch driver", driver[0], unit="text", source=src + ".driver"))
    else:
        m.append(missing("driver", "Touch driver", source=src, reason="driver: not reported"))
    if bound:
        m.append(metric("driver_bound", "Driver bound", bound[0], unit="text", source=src + ".driver_bound", reason=("rc=" + bound[1]) if bound[1] else None))
    else:
        m.append(missing("driver_bound", "Driver bound", source=src, reason="driver_bound: not reported"))
    if handler:
        m.append(metric("handler", "Input handler", handler[0], unit="text", source=src + ".handler", quality="connected=" + handler[2], reason=("rc=" + handler[1]) if handler[1] else None))
    else:
        m.append(missing("handler", "Input handler", source=src, reason="handler: not reported"))
    if input_reg:
        ir_text = {"1": "yes", "0": "no"}.get(input_reg[0].lower(), input_reg[0])
        m.append(metric("input_registered", "Input device registered", ir_text, unit="text", source=src + ".input_registered"))
    if firmware:
        m.append(metric("firmware", "Firmware state", firmware[0].strip(), unit="text", source=src + ".firmware"))
    else:
        m.append(missing("firmware", "Firmware state", source=src, reason="firmware: not reported"))
    if probe:
        m.append(metric("probe_state", "Probe state", probe[0], unit="text", source=src + ".probe", quality=f"active={probe[1]} attempts={probe[2]} rc={probe[3]}"))
    elif probe_compact:
        pe = one(r"\bpipeline_error=(\d+)")
        m.append(metric("probe_state", "Probe state", probe_compact[0], unit="text", source=src + ".probe",
                        quality=("pipeline_error=" + pe[0]) if pe else None))
    # Chip / trim. Use dedicated lines so last-wins tokens cannot cross records.
    chip = {}
    cm = re.search(r"(?m)(?:^|\s)chip:\s*(.*?)(?=\s+(?:touch:|stage\s+T|events:|last_frame:|last_coords:|chip_id:)|$)", text, re.S)
    if not cm:
        cm = re.search(r"(?m)^\s*chip\s+raw=([^\n]+)", text)
        if cm:
            chip = tokens("raw=" + cm.group(1))
            cm = None
    if cm and len(cm.group(1)) < 800:
        chip = tokens(cm.group(1).split("\n")[0])
    chipid = one(r"\bchip_id:\s*([^\s]+)(?:\s+valid=([^\s]+)\s+attempts=([^\s]+)\s+rc=([^\s]+))?")
    if not chipid and not chip:
        chipid = one(r"(?m)^\s*chip_id\s+raw=([^\s]+)(?:\s+valid=([^\s]+))?(?:\s+attempts=([^\s]+))?(?:\s+rc=([^\s]+))?")
    id_raw = chip.get("raw")
    id_valid = chip.get("valid")
    trim_entry = chip.get("trim_entry", chip.get("trim"))
    if id_raw is None and chipid:
        id_raw, id_valid = chipid[0], chipid[1]
    if id_raw is not None:
        up = str(id_raw).upper().replace("0X", "")
        is_ff = len(up) >= 8 and bool(re.fullmatch(r"F+", up))
        is_zero = len(up) >= 8 and bool(re.fullmatch(r"0+", up))
        chip_state = "ALL_FF" if is_ff else ("ALL_00" if is_zero else ("REAL" if str(id_valid).lower() in ("yes", "true", "1") else ("NOT_READ" if str(id_raw).lower() in ("not_read", "unavailable") else "INVALID_ID")))
        m.append(metric("chip_id", "Touch chip / boot ID raw", str(id_raw), unit="text", source=src + ".chip.raw", state=chip_state, raw_token=str(id_raw), quality=f"valid={id_valid}" if id_valid is not None else None))
    else:
        chip_state = "NOT_OBSERVED"
        m.append(missing("chip_id", "Touch chip / boot ID raw", source=src, reason="chip raw not reported"))
    if trim_entry is not None:
        tv, ts = parse_token(trim_entry)
        m.append(metric("trim_entry", "Touch trim entry", tv, source=src + ".chip.trim_entry", state=("INVALID" if tv == -1 else ts), raw_token=str(trim_entry)))
    else:
        m.append(missing("trim_entry", "Touch trim entry", source=src, reason="trim_entry not reported"))
    for k, label in (("id_gate", "ID gate"), ("attempts", "Chip probe attempts"), ("rc", "Chip probe rc")):
        if k in chip:
            v, st = parse_token(chip[k])
            m.append(metric("chip_" + k, label, v, unit="text" if isinstance(v, str) else "", source=src + ".chip." + k, state=st, raw_token=str(chip[k]) if isinstance(chip[k], str) else None))
    irq = one(r"\birq:\s*number=([^\s]+)\s+trigger=([^\s]+)\s+requested=([^\s]+)\s+enabled=([^\s]+)")
    irq_info = {}
    if irq:
        irq_info = {"number": irq[0], "trigger": irq[1], "requested": irq[2], "enabled": irq[3]}
        m.append(metric("irq", "Touch IRQ", f"num {irq[0]} · trigger {irq[1]}", unit="text", source=src + ".irq", quality=f"requested={irq[2]} enabled={irq[3]}"))
    elif chip.get("id_gate"):
        # Newer live driver output does not expose a Linux IRQ number.  Do not
        # invent requested/enabled state; only retain what the source claims.
        m.append(missing("irq", "Touch IRQ", source=src, reason="IRQ number/requested/enabled not reported; id_gate=" + str(chip.get("id_gate")) + " is not IRQ activation evidence"))
    else:
        m.append(missing("irq", "Touch IRQ", source=src, reason="irq: not reported"))
    touch = one(r"\btouch:\s*([^\s]+)\s+points=(\d+)\s+events=(\d+)\s+down=(\d+)\s+up=(\d+)")
    touch_info = {}
    if touch:
        touch_info = {"state": touch[0], "points": int(touch[1]), "events": int(touch[2]), "down": int(touch[3]), "up": int(touch[4])}
        m.append(metric("touch_phase", "Last touch phase", touch[0], unit="text", source=src + ".touch", quality=f"points={touch[1]} events={touch[2]} down={touch[3]} up={touch[4]}"))
    events = one(r"\bevents(?::\s*|\s+)frames=(\d+)\s+touches=(\d+)\s+errors=(\d+)\s+crc_errors=(\d+)\s+short_reads=(\d+)\s+timeouts=(\d+)\s+transfers=(\d+)")
    event_info = {}
    if events:
        keys = ("frames", "touches", "errors", "crc_errors", "short_reads", "timeouts", "transfers")
        event_info = dict(zip(keys, map(int, events)))
        for k in keys:
            m.append(metric(k, "Touch " + k, int(event_info[k]), source=src + ".events." + k))
    else:
        for k, label in (("frames", "Touch frames"), ("touches", "Touch reports"), ("errors", "Touch errors"), ("crc_errors", "Touch CRC errors")):
            m.append(missing(k, label, source=src, reason="events: not reported"))
    coords = one(r"\blast_coords(?::\s*|\s+)x=(\d+)\s+y=(\d+)\s+points=(\d+)")
    pos = one(r"\bposition:\s*x=(-?\d+)\s+y=(-?\d+)")
    last_coords_none = bool(re.search(r"\blast_coords:\s*none", text))
    coord = None
    if coords:
        coord = {"x": int(coords[0]), "y": int(coords[1]), "points": int(coords[2]), "source_line": "last_coords"}
    elif pos:
        coord = {"x": int(pos[0]), "y": int(pos[1]), "points": 1, "source_line": "position"}
    if coord:
        m.append(metric("coords", "Actual touch coordinates (controller)", f"x={coord['x']}, y={coord['y']} · points={coord['points']}", unit="text", source=src + "." + coord["source_line"], quality="controller coordinates; no display transform applied"))
    else:
        m.append(missing("coords", "Actual touch coordinates (controller)", source=src, state="NOT_OBSERVED" if last_coords_none or not text else "UNAVAILABLE", reason="last_coords: none / no position reported; no (0,0) fabricated"))
    decoded = one(r"\blast_frame(?::\s*|\s+)[^\n]*?decode_ok=([^\s]+)")
    if decoded:
        m.append(metric("last_frame_decode", "Last frame decode_ok", decoded[0], unit="text", source=src + ".last_frame"))
    for k, label in (("pipeline_error_count", "Pipeline error count"),):
        pe = one(r"\bpipeline_error:\s*count=(\d+)") or one(r"\bpipeline_error=(\d+)")
        if pe:
            m.append(metric(k, label, int(pe[0]), source=src + ".pipeline_error"))
    # Classification: observed, explicit evidence only.
    fu = str(firmware[0] if firmware else "").lower()
    firmware_req = one(r"\bfirmware_request:\s*name=([^\s]+)\s+tried=([^\s]+)\s+loaded=([^\s]+)\s+rc=([^\s]+)")
    if not firmware_req:
        fsq = one(r"\bfirmware_select:\s*([^\n]+)")
        if fsq:
            ft = tokens(fsq[0])
            if ft.get("request_ok") is not None:
                firmware_req = (ft.get("name", "request_firmware"), ft.get("tried", "?"),
                                ft.get("request_ok"), ft.get("rc", "0"))
    direct_bound_no = bool(bound and str(bound[0]).lower() in ("no", "false", "0"))
    direct_bound_yes = bool(bound and str(bound[0]).lower() in ("yes", "true", "1"))
    probe_state = (probe[0].lower() if probe else "")
    if probe_compact:
        probe_state = probe_compact[0].lower()
    stage_fail = any(v.get("status") in ("FAIL", "FAILED", "ERROR") for v in stages.values())
    explicit_irq = bool(irq_info and str(irq_info.get("requested", "")).lower() in ("yes", "true", "1", "enabled") and str(irq_info.get("enabled", "")).lower() in ("yes", "true", "1", "enabled"))
    down = int(touch_info.get("down", 0))
    has_real_coords = bool(coord and int(coord.get("points", 0)) > 0)
    classification = "UNKNOWN"
    why = []
    if not ev.get("observed") and not ev.get("available"):
        classification = "NOT_OBSERVED"
        why.append("no TOUCH_DETAIL / diagnostic raw snapshot received")
    elif not text:
        classification = "UNKNOWN"
        why.append("snapshot carries no values: " + str(ev.get("validity")))
    else:
        # Root-cause precedence: binding, obvious bus fault, firmware, probe, then IRQ/touch evidence.
        if direct_bound_no or (driver and str(driver[0]).lower() == "none" and not direct_bound_yes):
            classification = "UNBOUND"
            why.append("driver_bound=no/driver=none: touch driver is not bound")
        if chip_state in ("ALL_FF", "ALL_00"):
            classification = chip_state
            why.append(f"controller raw ID is {chip_state}: invalid bus/id data, not a touch")
        no_fw = False
        if firmware_req and str(firmware_req[2]).lower() in ("no", "false", "0"):
            no_fw = True
            why.append(f"firmware_request name={firmware_req[0]} loaded=no rc={firmware_req[3]}")
        if re.search(r"firmware[^\n]*(fail|error|missing|not found|rc=[-])", fu) or re.search(r"\bfirmware_request:[^\n]*loaded=(?:no|false|0)\b", text, re.I):
            no_fw = True
            why.append("firmware line/request reports no loaded firmware")
        fs = one(r"\bfirmware_select:\s*name=([^\s]+)\s+reason=([^\s]+)")
        if fs and str(fs[0]).lower() in ("none", "no_firmware", "not_found"):
            no_fw = True
            why.append("firmware_select name=" + fs[0])
        if no_fw and classification not in ("UNBOUND", "ALL_FF", "ALL_00"):
            classification = "NO_FIRMWARE"
        failed_probe = stage_fail or probe_state in ("failed", "fail", "error", "timeout", "timed_out") or bool(re.search(r"\bprobe:\s*state=[^\s]*fail", text, re.I))
        if failed_probe and classification not in ("UNBOUND", "ALL_FF", "ALL_00", "NO_FIRMWARE"):
            classification = "PROBE_FAIL"
            why.append("explicit probe/stage failure status in snapshot")
        real_touch = down > 0 and has_real_coords
        if classification == "UNKNOWN" and real_touch:
            classification = "REAL_TOUCH"
            why.append(f"touch DOWN/point evidence: down={down}, coords={coord['x']},{coord['y']}")
        elif classification == "UNKNOWN" and explicit_irq and not real_touch and not stage_fail and event_info.get("touches", 0) == 0 and down == 0:
            classification = "IRQ_NOT_TRIGGERED"
            why.append("driver bound, IRQ requested+enabled, but zero touch reports/down and no actual coordinates observed")
        elif classification == "UNKNOWN" and touch_info and down == 0 and not has_real_coords:
            if not irq_info:
                why.append("no touch down and IRQ configuration not observed")
            elif not explicit_irq:
                why.append("no touch down; IRQ not requested/enabled")
    if not why:
        why.append("snapshot does not yet prove a more specific state; available evidence shown without inference")
    # Notes from state lines preserve reason/errno.
    classifier = {"id": "touch_state", "label": "Touch phase / evidence classification", "value": classification, "state": classification, "display": classification, "source": src, "why": why}
    return _pack("touch", "Touch · T00–T17 bring-up ladder & real coordinates", ev, m, stages=stage_list, stages_observed=sum(1 for x in stage_list if x["observed"]),
                 classification=classification, classification_why=why, irq_info=irq_info, touch_info=touch_info, coords=coord,
                 chip_state=chip_state, classifier=classifier, probe_state=probe_state)


# ----------------------------------------------------------------------------- Android / other
def parse_android(state):
    ev = _evidence(state, "android")
    text = _snapshot_text(state, "android")
    rows = []
    for line in text.splitlines():
        if "\t" in line:
            cells = line.split("\t")
            rows.append({"line": line.strip(), "tag": cells[0], "cells": cells})
    src = _src("android", state)
    # Rows are raw source evidence; status text is never promoted to HW values here.
    return _pack("android", "Android observation tables (verbatim cells)", ev, [], rows=rows[-80:], row_count=len(rows))


def parse_watchdog_alias(state):
    return parse_wdt(state)


def _latest_interfaces(latest):
    """Only schema-validated snapshots reach here; re-check the trust boundary."""
    if not (isinstance(latest, dict)
            and latest.get("schema") == "begonia-usbdiag-latest-telemetry/1"
            and str(latest.get("tool") or "") in ("usb_diag_collector", "begonia-usbdiag-collector")):
        return {}, None
    interfaces = latest.get("interfaces")
    if not isinstance(interfaces, dict):
        interfaces = (latest.get("telemetry") or {}).get("interfaces")
    if not isinstance(interfaces, dict):
        interfaces = {}
    allowed = ("complete", "empty", "truncated", "read_error")
    out = {}
    for command, value in interfaces.items():
        if command not in DIRECT_KINDS or not isinstance(value, dict):
            continue
        if value.get("state") not in allowed:
            continue
        validity = value.get("validity") if isinstance(value.get("validity"), dict) else {}
        flag = str(validity.get("flag") or "").upper()
        if value.get("state") != "empty" and not (validity.get("valid") is True or flag in ("VALID", "TRUNCATED", "READ_ERROR", "EMPTY")):
            continue
        row = {"command": command, "kind": DIRECT_KINDS[command], "state": value.get("state"),
               "validity": flag or None, "complete": value.get("complete"), "truncated": value.get("truncated") is True,
               "source": value.get("source"), "present": value.get("present"), "errno": value.get("errno"),
               "raw_available": value.get("raw_available") is True, "raw_length": value.get("raw_length"),
               "raw_sha256": value.get("raw_sha256"), "simulated": value.get("simulated") is True,
               "errors": value.get("errors") if isinstance(value.get("errors"), list) else [],
               "warnings": value.get("warnings") if isinstance(value.get("warnings"), list) else []}
        out[DIRECT_KINDS[command]] = row
    return out, latest


def _adopt_latest(state, latest):
    """Prefer the collector's final, integrity-checked raw snapshot.

    Event wire rows are lossless too, but an event may have been captured while
    a detail command was still being retried.  The final latest snapshot lets a
    late-opening dashboard show the last completed read.  Metadata-only or
    synthetic unit-test records are deliberately ignored: without assembled
    raw bytes the already-consumed raw event remains the evidence.
    """
    interfaces, _ = _latest_interfaces(latest)
    adopted = []
    for kind, row in interfaces.items():
        command = row.get("command")
        record = ((latest.get("interfaces") or {}).get(command)
                  if isinstance(latest.get("interfaces"), dict) else None)
        if not isinstance(record, dict):
            continue
        validity = record.get("validity") if isinstance(record.get("validity"), dict) else {}
        flag = str(validity.get("flag") or row.get("validity") or "").upper()
        raw = record.get("raw")
        if not (record.get("assembled") is True and record.get("raw_available") is True
                and isinstance(raw, str) and flag in ("VALID", "TRUNCATED")):
            continue
        if row.get("state") not in ("complete", "truncated"):
            continue
        meta = {"event": "latest_telemetry.interfaces." + str(command), "source_kind": "collector_latest_snapshot",
                "source": record.get("source"), "validity": flag, "complete": record.get("complete"),
                "truncated": record.get("truncated"), "raw_length": record.get("raw_length"),
                "raw_sha256": record.get("raw_sha256"), "present": record.get("present"),
                "errno": record.get("errno"), "capture_complete": validity.get("capture_complete"),
                "updated_utc": latest.get("updated_utc")}
        if meta.get("source") is None and isinstance(record.get("requested_source"), str):
            meta["source"] = record.get("requested_source")
        _accept(state, kind, meta["event"], raw, meta, {"decoded_records": len(record.get("decoded_records") or [])})
        adopted.append({"kind": kind, "command": command, "validity": flag, "raw_length": len(raw),
                        "truncated": bool(row.get("truncated")), "updated_utc": latest.get("updated_utc")})
    state["latest_adopted"] = adopted


def build(state, base, latest=None):
    """Return complete diagnostics block. `base` supplies host observations.

    Raw event wire is the lossless primary evidence. The collector's typed
    latest snapshot is cross-checked and surfaced independently; it is never
    trusted when incomplete, invalid, or mismatched in provenance.
    """
    _adopt_latest(state, latest)
    clock = base.get("capture_clock") or {}
    tel = base.get("telemetry") or {}
    sections = {
        "liveness": build_liveness(state, base), "usb": build_usb(state, base),
        "watchdog": parse_wdt(state), "regulator": parse_regulator(state),
        "battery": parse_battery(state), "analog": parse_analog(state),
        "mt6360": parse_mt6360(state), "touch": parse_touch(state),
        "other": build_other(state, base), "android": parse_android(state),
    }
    interfaces, validated_latest = _latest_interfaces(latest)
    return {"schema": SCHEMA, "readonly": True, "sections": sections,
            "order": ["liveness", "usb", "watchdog", "regulator", "battery", "analog", "mt6360", "touch", "other", "android"],
            "clock": clock,
            "collector_snapshot": {
                "validated": validated_latest is not None,
                "updated_utc": validated_latest.get("updated_utc") if validated_latest else None,
                "updated_mono_s": validated_latest.get("updated_mono_s") if validated_latest else None,
                "finished": validated_latest.get("finished") if validated_latest else None,
                "exit_reason": validated_latest.get("exit_reason") if validated_latest else None,
                "evidence_class": validated_latest.get("evidence_class") if validated_latest else None,
                "interfaces": interfaces,
                "adopted_raw": list(state.get("latest_adopted") or []),
                "trust": "Only schema/tool-validated interface records in complete/empty/truncated/read_error states with validity metadata are listed. Complete assembled latest raw snapshots are preferred over earlier event wire snapshots; invalid, incomplete and metadata-only records never replace observed raw evidence.",
            },
            "semantics": {"missing": "UNKNOWN/UNAVAILABLE/NOT_ENABLED/NOT_READ are never substituted with zero or nominal values.",
                          "estimated": "ESTIMATED values are explicitly uncalibrated/provisional diagnostics.",
                          "nominal": "NOMINAL values are model constants, not measurements.",
                          "evidence": "Raw diagnostic text is retained under evidence; snapshot validity/truncated metadata is preserved."},
            "kernel_alerts": build_kernel_alerts(base)}


def _base_metric(base, tel, key, label, tel_keys, *, unit="", source, quality=None, state=None):
    for tk in tel_keys:
        if tk in tel and tel.get(tk) is not None and str(tel.get(tk)).strip() != "":
            return metric(key, label, tel[tk], unit=unit, source=f"{source}.{tk}", quality=quality)
    return missing(key, label, unit=unit, source=source, reason="field not reported; no estimated or default value substituted")


def build_liveness(state, base):
    tel = base.get("telemetry") or {}
    clock = base.get("capture_clock") or {}
    m = []
    # Uptime: prefer a monotonic numeric ms value, otherwise explicit uptime seconds; words stay missing.
    if tel.get("uptime_ms") is not None:
        m.append(metric("uptime", "Device uptime (device monotonic clock)", tel.get("uptime_ms"), unit="ms", source="telemetry.uptime_ms"))
    elif tel.get("uptime_s") is not None:
        m.append(metric("uptime", "Device uptime (device monotonic clock)", tel.get("uptime_s"), unit="s", source="telemetry.uptime_s"))
    else:
        m.append(missing("uptime", "Device uptime (device monotonic clock)", unit="ms", source="telemetry", reason="no numeric uptime_ms/uptime_s observed from STATUS/HEARTBEAT"))
    # Device heartbeat sequence if the producer exposes it.
    if tel.get("heartbeat") is not None:
        m.append(metric("heartbeat_seq", "Device heartbeat sequence", tel.get("heartbeat"), source="telemetry.heartbeat"))
    else:
        m.append(missing("heartbeat_seq", "Device heartbeat sequence", source="telemetry", reason="heartbeat sequence not reported by STATUS/HEARTBEAT payload"))
    # Collector heartbeat freshness is an independent host observation.
    if base.get("heartbeat_age_s") is not None:
        m.append(metric("collector_heartbeat_age", "Collector heartbeat age", int(float(base["heartbeat_age_s"]) * 1000), unit="ms", source="live_status.updated_utc", quality="mental age at status generation" if False else "host wall-clock age at /api/status generation"))
    else:
        m.append(missing("collector_heartbeat_age", "Collector heartbeat age", unit="ms", source="live_status", reason="collector heartbeat timestamp not observed"))
    if clock.get("elapsed_s") is not None:
        m.append(metric("session_elapsed", "Elapsed since first valid HELLO", clock["elapsed_s"], unit="s", source="capture_clock.first_valid_hello", quality="host elapsed; anchored to first valid HELLO, not runner start"))
    else:
        m.append(missing("session_elapsed", "Elapsed since first valid HELLO", unit="s", source="capture_clock", reason="no valid HELLO observed yet"))
    # Optional real resource telemetry from an additive CPU/MEM event. No made-up CPU%.
    sysrec = state.get("system") or []
    vals = {}
    for rec in sysrec[-4:]:
        vals.update(tokens(rec.get("text") or ""))
    syssrc = sysrec[-1].get("event") if sysrec else "system telemetry"
    for key, label, unit, aliases in (("cpu_percent", "CPU utilisation", "%", ("cpu_usage_percent", "cpu_pct")),
                                      ("load1", "Load average 1 min", "", ("load_avg_1m", "load_1m")),
                                      ("load5", "Load average 5 min", "", ("load_avg_5m",)), ("load15", "Load average 15 min", "", ("load_avg_15m",))):
        raw = next((vals[a] if a in vals else tel.get(a) for a in (key,) + aliases if vals.get(a, tel.get(a)) is not None), None)
        if raw is not None:
            v, st = parse_token(raw)
            m.append(metric(key, label, v, unit=unit, source=f"{syssrc}.{key}", state=st, quality="reported by device resource sample" if st == "REAL" else None, raw_token=str(raw) if isinstance(raw, str) else None))
        else:
            m.append(missing(key, label, unit=unit, source="CPU/resource telemetry", reason="no CPU/load observation in production Collector payload"))
    # Memory fields: kB in raw -> bytes display; do not synthesize a used percentage.
    for key, label, aliases in (("mem_total", "Memory total", ("mem_total", "mem_total_bytes", "memtotal", "MemTotal")), ("mem_available", "Memory available", ("mem_available", "mem_available_bytes", "memavailable", "MemAvailable")), ("mem_free", "Memory free", ("mem_free", "mem_free_bytes", "memfree", "MemFree"))):
        raw = next((vals[a] if a in vals else tel.get(a) for a in aliases if vals.get(a, tel.get(a)) is not None), None)
        if raw is not None:
            v, st = parse_token(raw)
            if st == "REAL" and isinstance(v, int) and key not in ("mem_total",):
                # /proc/meminfo values are kB; only translate with explicit unit context.
                pass
            unit = "bytes" if str(next((a for a in aliases if vals.get(a, tel.get(a)) is not None), "")).endswith("bytes") else "kB_value"
            m.append(metric(key, label, v, unit=unit, source=f"{syssrc}.{key}", state=st, raw_token=str(raw) if isinstance(raw, str) else None))
        else:
            m.append(missing(key, label, unit="bytes", source="CPU/memory telemetry", reason="no memory observation in production Collector payload"))
    if sysrec and not any(x.get("state") in ("REAL", "ESTIMATED", "NOMINAL") for x in m[4:]):
        m.append(missing("cpu_observed", "Resource sample", source=syssrc, state="UNAVAILABLE", reason="sample received but no recognised CPU/memory metrics; raw left in evidence"))
    live_seen = bool(sysrec) or next((x.get("state") for x in m if x.get("key") == "uptime"), None) in ("REAL", "ESTIMATED", "NOMINAL")
    ev = {"available": live_seen, "validity": "VALID" if live_seen else "NOT_OBSERVED", "truncated": False, "observed": live_seen,
          "flags": {"validity": "VALID" if live_seen else "NOT_OBSERVED"}}
    return _pack("liveness", "Device uptime · heartbeat · CPU / memory", ev, m,
                 evidence_text=[rec.get("text", "")[:4000] for rec in sysrec[-2:]],
                 warning="CPU load/memory are shown only when a real system resource event supplies them; otherwise each is explicitly UNAVAILABLE. Elapsed HELLO time and collector heartbeat are host observations.")


def build_usb(state, base):
    tel = base.get("telemetry") or {}
    sessions = base.get("sessions") or []
    m = []
    m.append(_base_metric(base, tel, "usb_state", "USB gadget state", ("usb",), source="telemetry", quality="device-reported"))
    m.append(_base_metric(base, tel, "udc", "UDC controller", ("udc",), source="telemetry"))
    m.append(_base_metric(base, tel, "udc_status", "UDC ready status", ("udc_status", "udc_ready"), source="telemetry"))
    m.append(_base_metric(base, tel, "speed", "USB speed", ("speed",), source="telemetry"))
    def sum_field(key, label, unit=""):
        present = [s for s in sessions if isinstance(s, dict) and s.get(key) is not None]
        nums = [parse_token(s.get(key))[0] for s in present]
        nums = [x for x in nums if isinstance(x, (int, float)) and not isinstance(x, bool)]
        if present and len(nums) == len(present):
            return metric(key, label, sum(nums), unit=unit, source="live_status.sessions[].%s" % key, quality=f"sum over {len(nums)} session(s)")
        if present:
            return missing(key, label, unit=unit, source="live_status.sessions[].%s" % key, state="UNKNOWN", reason="one or more session counters are non-numeric/missing")
        return missing(key, label, unit=unit, source="live_status.sessions[].%s" % key, reason="no session reported this counter")
    m.append(sum_field("frames_received", "Frames received (host logical frames)"))
    m.append(sum_field("crc_errors", "CRC errors"))
    m.append(sum_field("bad_frames", "Bad frames"))
    m.append(sum_field("dropped_frames", "Dropped frames"))
    m.append(sum_field("reconnect_count", "Reconnects"))
    ka = base.get("keepalive") or {}
    if ka.get("last_rtt_ms") is not None:
        m.append(metric("rtt_ms", "PING/PONG RTT (last measured)", ka["last_rtt_ms"], unit="ms", source="live_status.keepalive.last_rtt_ms", quality="host measured round-trip"))
    else:
        m.append(missing("rtt_ms", "PING/PONG RTT", unit="ms", source="live_status.keepalive.last_rtt_ms", reason="no measured RTT; static firmware ping RTT estimates are not used"))
    for key, label in (("pings_sent", "Keepalive PINGs sent"), ("pongs_ok", "Keepalive PONGs OK"), ("pongs_late", "Late PONGs"), ("pong_timeouts", "PONG timeouts"), ("ping_write_failures", "PING write failures")):
        v = ka.get(key)
        if v is None:
            m.append(missing(key, label, source="live_status.keepalive." + key, reason="keepalive counters not attached"))
        else:
            m.append(metric(key, label, v, source="live_status.keepalive." + key))
    usb_seen = any(x.get("state") == "REAL" for x in m)
    ev = {"available": usb_seen, "observed": usb_seen, "validity": "VALID" if usb_seen else "NOT_OBSERVED", "truncated": False,
          "flags": {"validity": "VALID" if usb_seen else "NOT_OBSERVED"}}
    return _pack("usb", "USB · state / frames / integrity / RTT", ev, m,
                 warning="Frame counters are host-received logical frames, not a hardware USB packet counter. RTT is shown only when host PING/PONG measured it.")


def build_other(state, base):
    tel = base.get("telemetry") or {}
    m = []
    m.append(_base_metric(base, tel, "rtc_epoch_s", "RTC epoch (seconds)", ("rtc_epoch_s", "rtc"), unit="s", source="telemetry"))
    m.append(_base_metric(base, tel, "rtc_iso", "RTC ISO time", ("rtc_iso",), source="telemetry"))
    m.append(_base_metric(base, tel, "ufs_state", "UFS state", ("ufs",), source="telemetry"))
    m.append(_base_metric(base, tel, "ufs_driver", "UFS driver", ("ufs_driver",), source="telemetry"))
    m.append(_base_metric(base, tel, "boot_stage", "Android boot stage", ("boot_stage", "boot_state_stage"), source="telemetry"))
    m.append(_base_metric(base, tel, "system_uptime_s", "Android system uptime", ("system_uptime_s",), unit="s", source="telemetry"))
    m.append(_base_metric(base, tel, "image_version", "Image version", ("version",), source="telemetry"))
    m.append(_base_metric(base, tel, "kernel_version", "Kernel version", ("kernel",), source="telemetry"))
    valid = any(x.get("state") == "REAL" for x in m)
    ev = {"available": valid, "observed": valid, "validity": "VALID" if valid else "NOT_OBSERVED", "truncated": False,
          "flags": {"validity": "VALID" if valid else "NOT_OBSERVED"}}
    return _pack("other", "RTC · UFS · Android / other subsystems", ev, m,
                 warning="Subsystem facts come only from the current Collector telemetry; older legacy summaries stay visible in Overview. Missing fields remain UNAVAILABLE.")


# ----------------------------------------------------------------------------- kernel timeline
_KWARN = re.compile(r"\b(warn(?:ing)?|warning:|warn_on|call trace|hung task|soft lockup|hard lockup|rcu stall|throttl(?:ing|ed)|under[- ]voltage|thermal trip|watchdog reset)\b", re.I)
_KERR = re.compile(r"\b(panic|kernel panic|oops|BUG:|general protection fault|unable to handle kernel|segfault|fatal|emerg|alert|critical)\b", re.I)


def build_kernel_alerts(base):
    """Derive classified kernel alert rows from retained raw lines; never invent timestamps."""
    rows = []
    seen = set()
    for entry in base.get("kernel_log") or []:
        text = str(entry.get("text") or "")
        low = text.lower()
        sev = "error" if _KERR.search(text) else ("warn" if _KWARN.search(text) else None)
        if sev is None:
            continue
        key = (entry.get("host_time"), text)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"utc": entry.get("host_time"), "severity": sev, "text": text[:900], "event": entry.get("event"), "class": "panic/oops/fatal" if sev == "error" else "kernel warning/throttle"})
    # Anomalies already detected by the server are host/session/command evidence.
    for a in base.get("anomalies") or []:
        sev = str(a.get("severity") or "warn").lower()
        rows.append({"utc": a.get("utc"), "severity": sev, "text": str(a.get("title") or "") + (" — " + str(a.get("detail") or "") if a.get("detail") else ""),
                     "event": a.get("kind"), "host": True, "class": "collector/session anomaly"})
    # Timeline carries real command/device/session observations; surface warning/error and device lifecycle entries.
    for e in base.get("timeline") or []:
        sev = str(e.get("severity") or "").lower()
        kind = str(e.get("kind") or "")
        if sev in ("warn", "error", "warning", "critical") or kind in ("device_error", "device_warning"):
            title = str(e.get("title") or "")
            detail = str(e.get("detail") or "")
            txt = title + (" — " + detail if detail else "")
            if any(r["text"] == txt or r["text"].startswith(title + " — ") for r in rows):
                continue
            rows.append({"utc": e.get("utc"), "severity": sev or "warn", "text": txt, "event": kind, "host": True, "class": "timeline anomaly", "session": e.get("session")})
    # Stable chronological sort, unknown timestamps retained at the end.
    rows.sort(key=lambda r: (r.get("utc") is None, str(r.get("utc") or "")))
    return {"rows": rows[-200:], "total": len(rows), "source": "retained KLOG/LOG rows + server anomalies/timeline",
            "notice": "This is a keyword-derived alert view, not a claim that every kernel message was captured. Missing WARNING/PANIC lines mean none were observed in retained logs, not that none occurred."}
