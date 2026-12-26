#!/usr/bin/env python3
"""P3-C.29 diagnostic detail transport for the begonia USB collector.

Implements the additive ``<CMD>_META / _CHUNK / _DECODED / _END`` wire
contract documented in ``_scratch/p329_wire_handoff.md`` for the seven new
read-only commands (WDT_DETAIL, REGULATOR_DETAIL, BATTERY_DETAIL, MT6360,
VBIF, TOUCH_DETAIL, ANDROID_OBS), plus bounded reassembly of the legacy
``REGULATOR`` / ``BATTERY`` / ``TOUCH`` / ``WATCHDOG`` text frames.

Pure standard library; no serial port or device access.  Raw bytes are kept
byte-exact (base64 decoded from CHUNK.data), and a payload is exposed as
``raw`` only after every declared chunk arrived exactly once with matching
sequence/offset/length/per-chunk CRC32 and the whole-payload CRC32 matches.
"""
from __future__ import annotations

import base64
import binascii
import collections
import datetime as _dt
import hashlib
import re
import time
import zlib

DETAIL_SCHEMA = "begonia-usbdiag-detail-telemetry/1"
LATEST_TELEMETRY_SCHEMA = "begonia-usbdiag-latest-telemetry/1"

DETAIL_COMMANDS = ("WDT_DETAIL", "REGULATOR_DETAIL", "BATTERY_DETAIL",
                   "MT6360", "VBIF", "TOUCH_DETAIL", "ANDROID_OBS")
DETAIL_ROLES = ("META", "CHUNK", "DECODED", "END")
DETAIL_FRAME_TYPES = tuple(cmd + "_" + role for cmd in DETAIL_COMMANDS for role in DETAIL_ROLES)
LEGACY_DIAG_TYPES = ("WATCHDOG", "REGULATOR", "BATTERY", "TOUCH")
LEGACY_KEY = {"WATCHDOG": "WATCHDOG", "REGULATOR": "REGULATOR",
              "BATTERY": "BATTERY", "TOUCH": "TOUCH"}
INTERFACE_ORDER = DETAIL_COMMANDS + LEGACY_DIAG_TYPES

# Contract: captured raw is capped by init at 256 KiB with a one-byte
# overflow probe; chunk_size is 2048.  The collector enforces the same hard
# bounds before allocating any storage, so a malicious META cannot cause a
# huge allocation or an unbounded cache.
DETAIL_MAX_RAW_BYTES = 256 * 1024
DETAIL_MAX_CHUNK_BYTES = 2048
DETAIL_MAX_CHUNKS = 128
DETAIL_MAX_DECODED_RECORDS = 32768
DETAIL_MAX_TELEMETRY_DECODED = 512
DETAIL_MAX_STREAMS = 32
VALIDITY_VALUES = ("VALID", "EMPTY", "TRUNCATED", "READ_ERROR", "ABSENT")
DECODED_AVAILABILITY = ("AVAILABLE", "UNKNOWN", "UNAVAILABLE", "NOT_ENABLED",
                        "NOT_READ", "EMPTY")
HEX8_RE = re.compile(r"^[0-9a-fA-F]{8}$")
UINT_RE = re.compile(r"^[0-9]+$")
SINT_RE = re.compile(r"^-?[0-9]+$")
TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)=([^\s]*)")
PERCENT_LITERAL = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _mono() -> float:
    return time.monotonic()


def _crc32(data: bytes) -> str:
    return "%08x" % (zlib.crc32(data) & 0xffffffff)


def percent_decode_bytes(text: str) -> bytes:
    """Strict wire percent-decoding (literal A-Za-z0-9-._~, %HH elsewhere)."""
    out = bytearray()
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "%":
            if i + 2 >= n:
                raise ValueError("truncated_percent_escape")
            h = text[i + 1:i + 3]
            if not re.fullmatch(r"[0-9A-Fa-f]{2}", h):
                raise ValueError("invalid_percent_escape")
            out.append(int(h, 16))
            i += 3
        else:
            o = ord(ch)
            if o > 0x7f:
                raise ValueError("non_ascii_literal")
            out.append(o)
            i += 1
    return bytes(out)


def percent_decode_text(text: str) -> str:
    return percent_decode_bytes(text).decode("utf-8", errors="replace")


def classify_availability(raw: str) -> str:
    """Same literal classification as init's DECODED availability."""
    if raw == "":
        return "EMPTY"
    if raw in ("UNAVAILABLE", "NOT_ENABLED", "NOT_READ"):
        return raw
    if raw == "UNKNOWN" or raw.startswith("UNKNOWN:"):
        return "UNKNOWN"
    return "AVAILABLE"


def detail_frame_role(frame_type: str):
    """Return (CMD, ROLE) for a new detail frame type, else None."""
    text = str(frame_type or "")
    for cmd in DETAIL_COMMANDS:
        prefix = cmd + "_"
        if text.startswith(prefix):
            role = text[len(prefix):]
            if role in DETAIL_ROLES:
                return cmd, role
    return None


def _as_uint(raw):
    if raw is None or not isinstance(raw, str) or not UINT_RE.match(raw):
        return None
    try:
        return int(raw, 10)
    except ValueError:
        return None


def _as_sint(raw):
    if raw is None or not isinstance(raw, str) or not SINT_RE.match(raw):
        return None
    try:
        return int(raw, 10)
    except ValueError:
        return None


def _is_bit(raw):
    return raw in ("0", "1")


def _hex8(raw):
    return isinstance(raw, str) and bool(HEX8_RE.match(raw))


def _bit(raw):
    if raw == "1":
        return 1
    if raw == "0":
        return 0
    return None


def norm_token(raw):
    """Normalise one literal k=v value without ever turning UNKNOWN into 0."""
    raw = "" if raw is None else str(raw)
    av = classify_availability(raw)
    value = None
    vtype = "str"
    if av == "AVAILABLE":
        if re.fullmatch(r"-?(?:0x[0-9A-Fa-f]+|[0-9]+)", raw):
            try:
                value = int(raw, 0)
                vtype = "int"
            except ValueError:
                value = raw
        else:
            value = raw
    return {"raw": raw, "availability": av, "value": value, "type": vtype}


def _kv_tokens(text):
    return [(m.group(1), m.group(2)) for m in TOKEN_RE.finditer(text or "")]


def _kv_first(text):
    out = {}
    for k, v in _kv_tokens(text):
        if k not in out:
            out[k] = v
    return out


def _generic_decoded(text):
    """Literal key=value token table with availability; never defaults values."""
    fields = {}
    duplicates = collections.defaultdict(list)
    values = {}
    absent = {}
    for k, v in _kv_tokens(text or ""):
        if k in fields:
            duplicates[k].append(v)
            continue
        n = norm_token(v)
        fields[k] = n
        if n["availability"] == "AVAILABLE":
            values[k] = n["value"]
        else:
            absent[k] = n["availability"]
    return {"fields": fields, "values": values, "absent": absent,
            "duplicates": {k: v for k, v in duplicates.items()}}


def _int_value(normalized):
    if not isinstance(normalized, dict):
        return None
    if normalized.get("availability") != "AVAILABLE":
        return None
    v = normalized.get("value")
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _tri_bool(raw):
    if raw is None:
        return None
    s = str(raw).lower()
    if s in ("1", "yes", "true", "on", "enabled", "real"):
        return True
    if s in ("0", "no", "false", "off", "disabled"):
        return False
    return None


# ---------------------------------------------------------------------------
# Domain decoders.  They consume the exact assembled raw capture and always
# retain the literal token table (fields/values/absent).  Derived labels are
# explicitly named "derived".
# ---------------------------------------------------------------------------

def decode_wdt(text, ctx=None):
    gen = _generic_decoded(text)
    diag_seg, sep, vals_seg = (text or "").partition("begonia-wdt-values")
    diag = _kv_first(diag_seg)
    vals = _kv_first(vals_seg if sep else "")
    binding = diag.get("binding")
    if binding is None:
        # unavailable-binding diag wording has no binding= key; infer only
        # from the explicit registered_count=0 / timeout_reason=not_registered.
        if diag.get("registered_count") == "0" and diag.get("timeout_reason") == "not_registered":
            binding = "unavailable"
    registered_count = _as_uint(vals.get("registered_count", diag.get("registered_count")))
    unavailable = binding in ("unavailable", "not_registered") or registered_count == 0

    def _real(raw, state_flag=None):
        """Return int only when the companion state says real and raw numeric."""
        if state_flag is not None and state_flag != "real":
            return None
        if raw is None or raw.startswith("UNKNOWN:") or classify_availability(raw) != "AVAILABLE":
            return None
        return _as_uint(raw) if UINT_RE.match(raw or "") else None

    timeout_s = None if unavailable else _real(vals.get("timeout_s"), diag.get("timeout_s"))
    timeleft_s = None if unavailable else _real(vals.get("timeleft_s"), diag.get("timeleft"))
    pings = None if unavailable else _real(vals.get("pings"), diag.get("count"))
    last_ping_ms = None if unavailable else _real(vals.get("last_ping_ms"), diag.get("last_ping"))
    hw_running = None
    if vals.get("hw_running") in ("0", "1"):
        hw_running = int(vals["hw_running"])
    active = None
    if vals.get("active") in ("0", "1"):
        active = int(vals["active"])
    elif diag.get("active") in ("0", "1") and not unavailable:
        active = int(diag["active"])
    pretimeout_s = _real(vals.get("pretimeout_s")) if vals.get("pretimeout_s") is not None else _as_uint(diag.get("pretimeout_s"))
    if unavailable:
        pretimeout_s = None
    timeout_state = "unavailable" if unavailable else ("real" if timeout_s is not None else str(diag.get("timeout_s") or "unknown"))
    timeleft_state = "unavailable" if unavailable else ("real" if timeleft_s is not None else str(diag.get("timeleft") or "unknown"))
    pings_state = "unavailable" if unavailable else ("real" if pings is not None else str(diag.get("count") or "unknown"))
    last_ping_state = "unavailable" if unavailable else ("real" if last_ping_ms is not None else str(diag.get("last_ping") or "unknown"))
    last_ping_age_ms = None
    age_basis = None
    cap_ms = None
    if isinstance(ctx, dict):
        cap_ms = ctx.get("capture_ended_ms")
    if isinstance(cap_ms, int) and last_ping_ms is not None and cap_ms >= last_ping_ms:
        last_ping_age_ms = cap_ms - last_ping_ms
        age_basis = "meta.ended_ms - last_ping_ms (derived, same CLOCK_MONOTONIC ms unit)"
    summary = {
        "source": diag.get("source") or "mtk_wdt_driver",
        "binding": binding, "registered": bool(not unavailable),
        "registered_count": registered_count,
        "state": diag.get("state"),
        "hw_running": hw_running, "hw_running_raw": vals.get("hw_running"),
        "active": active,
        "readonly": _tri_bool(diag.get("readonly")),
        "timeout_s": timeout_s, "timeout_state": timeout_state,
        "timeout_source": diag.get("timeout_source") or ("not_registered" if unavailable else None),
        "pretimeout_s": pretimeout_s,
        "timeleft_s": timeleft_s, "timeleft_state": timeleft_state,
        "timeleft_source": diag.get("timeleft_source") or ("not_registered" if unavailable else None),
        "ping_count": pings, "ping_count_state": pings_state,
        "ping_count_source": diag.get("count_source") or ("not_registered" if unavailable else None),
        "last_ping_ms": last_ping_ms, "last_ping_state": last_ping_state,
        "last_ping_age_ms_derived": last_ping_age_ms, "last_ping_age_basis": age_basis,
        "timeleft_known": timeleft_s is not None,
        "explanations": {
            "timeleft": "UNKNOWN when the watchdog driver has no get_timeleft callback; never decoded from WDT_COUNTER",
            "unavailable_value": "UNKNOWN:0 / UNKNOWN sentinels are kept as None, never as a real zero",
        },
    }
    out = {"kind": "wdt", "summary": summary, "diag_fields": diag, "values_fields": vals}
    out.update(gen)
    return out


def decode_regulator(text, ctx=None):
    gen = _generic_decoded(text)
    toks = _kv_first(text)
    norm = re.sub(r"\s+", " ", text or "")
    header = {}
    m = re.search(r"begonia-regulator-diag\s+(.*?)(?=\baudit\s+|\bnotice\s+|\bkey_rails\s+|\bregulator\s+index=|\brelation\s+regulator=|\bEND\b|$)", norm)
    if m:
        header = _kv_first(m.group(1))
        header.setdefault("marker", "begonia-regulator-diag")
    elif "regulator_summary" in toks or "regulator" in norm.lower():
        header = {}
    audits = {}
    m = re.search(r"\baudit\s+((?:enabled|audit_mode|skipped|disabled|failed|examined|legacy_always_on|cleanup_pending)=.*?)(?=\bnotice\s+|\bkey_rails\s+|\bregulator\s+index=|\brelation\s+regulator=|\bEND\b|$)", norm)
    if m:
        audits = _kv_first(m.group(1))
    key_rails = {}
    m = re.search(r"\bkey_rails\s+(vs1=\S+)\s+(vs1_rc=\S+)\s+(vs2=\S+)\s+(vs2_rc=\S+)\s+(vcore=\S+)\s+(vcore_rc=\S+)", norm)
    if m:
        for i, name in enumerate(("vs1", "vs2", "vcore")):
            # The capture groups include the "vs1=" prefix; expose the value
            # itself and the signed errno as separate decoded fields.
            state = m.group(1 + 2 * i).rsplit("=", 1)[-1]
            rc = _as_sint(m.group(2 + 2 * i).rsplit("=", 1)[-1])
            key_rails[name] = {"state": state, "rc": rc,
                               "enabled": True if state == "ENABLED" else (False if state == "DISABLED" else None)}
    regulators = []
    rel_by_reg = collections.defaultdict(list)
    rel_trunc = []
    for m in re.finditer(r"\bregulator\s+index=([0-9]+)\s+(.*?)(?=\bregulator\s+index=|\brelation\s+regulator=|\brelation_truncated\s+regulator=|\bEND\b|$)", norm):
        idx = _as_uint(m.group(1))
        body = m.group(2)
        body = re.split(r"\brelation\s+regulator=|\brelation_truncated\s+regulator=", body)[0]
        kv = _kv_first(body)
        entry = {"index": idx, "name": kv.get("name"),
                 "enabled": _tri_bool(kv.get("enabled")), "enabled_raw": kv.get("enabled"),
                 "state": kv.get("state"), "enabled_rc": _as_sint(kv.get("enabled_rc")),
                 "use_count": _as_uint(kv.get("use_count")),
                 "open_count": _as_uint(kv.get("open_count")),
                 "bypass_count": _as_uint(kv.get("bypass_count")),
                 "constraints": kv.get("constraints"),
                 "boot_on": _tri_bool(kv.get("boot_on")), "always_on": _tri_bool(kv.get("always_on")),
                 "valid_ops_mask": (int(kv["valid_ops_mask"], 0) if kv.get("valid_ops_mask", "").startswith("0x") else None),
                 "supply_regulator": kv.get("supply_regulator"),
                 "supply_lookup": kv.get("supply_lookup"),
                 "relations": _as_uint(kv.get("relations")),
                 "external": _as_uint(kv.get("external")),
                 "internal": _as_uint(kv.get("internal")),
                 "audit_state": kv.get("audit_state"), "audit_reason": kv.get("audit_reason"),
                 "audit_enabled": _tri_bool(kv.get("audit_enabled")),
                 "raw_tokens": kv}
        regulators.append(entry)
    for m in re.finditer(r"\brelation\s+regulator=(\S+)\s+supply=(\S+)\s+device=(\S+)\s+kind=(\S+)\s+enable_count=(\S+)", norm):
        rel = {"regulator": m.group(1), "supply": m.group(2), "device": m.group(3),
               "kind": m.group(4), "enable_count": _as_uint(m.group(5)),
               "enable_count_raw": m.group(5),
               "is_live_external_consumer": m.group(4) == "external_consumer"}
        rel_by_reg[rel["regulator"]].append(rel)
    for m in re.finditer(r"\brelation_truncated\s+regulator=(\S+)\s+shown=(\S+)\s+total=(\S+)", norm):
        rel_trunc.append({"regulator": m.group(1), "shown": _as_uint(m.group(2)),
                          "total": _as_uint(m.group(3))})
    for entry in regulators:
        entry["consumers"] = rel_by_reg.get(entry.get("name"), [])
    relations = [r for rs in rel_by_reg.values() for r in rs]
    external = [r for r in relations if r["kind"] == "external_consumer"]
    internal = [r for r in relations if r["kind"] != "external_consumer"]
    registered = _as_uint(header.get("registered"))
    notice_m = re.search(r"\bnotice\s+(.*?)(?=\bkey_rails\s+|\bregulator\s+index=|\brelation\s+regulator=|\bEND\b|$)", norm)
    summary = {
        "header": header,
        "registered": registered,
        "total_regulators": registered if registered is not None else len(regulators),
        "regulators_listed": len(regulators),
        "legacy_registered_events": _as_uint(header.get("legacy_registered_events")),
        "legacy_initial_consumer_supplies_declared_only": _as_uint(header.get("legacy_initial_consumer_supplies")),
        "legacy_always_on": _as_uint(header.get("legacy_always_on")),
        "notice": notice_m.group(1).strip() if notice_m else None,
        "audit": audits,
        "key_rails": key_rails,
        "regulators": regulators,
        "relations": relations,
        "real_consumers": external,
        "internal_supplies": internal,
        "consumer_count": len(external),
        "relation_count_seen": len(relations),
        "relation_truncated": rel_trunc,
        "end_marker_seen": bool(re.search(r"(?:^|\s)END(?:\s|$)", norm)),
        "format": "begonia-regulator-diag-v1" if header.get("marker") else "legacy_or_unparsed",
    }
    out = {"kind": "regulator", "summary": summary}
    out.update(gen)
    return out


def _battery_summary(text):
    gen = _generic_decoded(text)
    f = gen["fields"]

    def iv(key):
        return _int_value(f.get(key))

    def rawv(key):
        return f.get(key, {}).get("raw") if key in f else None

    def avail(key):
        return f.get(key, {}).get("availability") if key in f else None

    calibration = rawv("calibration")
    model_calibrated = _tri_bool(rawv("model_calibrated"))
    calibration_calibrated = (True if str(calibration or "").lower() in ("calibrated", "factory_calibrated", "true", "1")
                              else (False if calibration is not None else None))
    soc = {
        "ocv_permille": iv("ocv_estimate_permille"),
        "ocv_percent_derived": (round(iv("ocv_estimate_permille") / 10.0, 1) if iv("ocv_estimate_permille") is not None else None),
        "ocv_quality": rawv("ocv_quality"), "ocv_ms": iv("ocv_ms"),
        "coulomb_permille": iv("coulomb_estimate_permille"),
        "coulomb_percent_derived": (round(iv("coulomb_estimate_permille") / 10.0, 1) if iv("coulomb_estimate_permille") is not None else None),
        "coulomb_remaining_uAh_diagnostic": iv("coulomb_remaining_uAh_diagnostic"),
        "coulomb_eval_rc": iv("coulomb_eval_rc"), "coulomb_quality": rawv("coulomb_quality"),
        "capacity": iv("CAPACITY"), "capacity_raw": rawv("CAPACITY"),
        "charge_counter": iv("CHARGE_COUNTER"), "charge_counter_raw": rawv("CHARGE_COUNTER"),
        "calibration": calibration, "calibration_state": calibration,
        "calibrated": bool(calibration_calibrated and model_calibrated is not False),
        "model_calibrated": model_calibrated,
        "model_anchored": _tri_bool(rawv("model_anchored")),
        "model_continuity": _tri_bool(rawv("model_continuity")),
        "model_invalid": _tri_bool(rawv("model_invalid")),
        "note": "OCV/coulomb permille estimates are uncalibrated diagnostic estimates, not a fuel-gauge SOC",
    }
    vbif = {
        "source": rawv("provider") or rawv("vbif_ratio_source"),
        "provider": rawv("provider"),
        "ratio_source": rawv("vbif_ratio_source"),
        "raw_word": iv("vbif_raw_word"), "rdy": _tri_bool(rawv("vbif_rdy")),
        "raw": iv("vbif_raw"), "ms": iv("vbif_ms"), "sample_age_ms": iv("vbif_sample_age_ms"),
        "sample_state": rawv("vbif_state"), "read_errno": iv("vbif_read_errno"),
        "nominal_mv": iv("vbif_mv_nominal"), "nominal_quality": rawv("vbif_nominal_quality"),
        "nominal_is_measurement": False,
        "measured_mv": iv("vbif_mv_measured"), "measured_raw": rawv("vbif_mv_measured"),
        "measured_status": rawv("vbif_measured_status"),
        "measured_errno": iv("vbif_measured_errno"),
        "measurement_quality": rawv("vbif_measurement_quality"),
        "ratio_num": iv("vbif_ratio_num"), "ratio_den": iv("vbif_ratio_den"),
        "formula": rawv("vbif_formula"),
        "calibration": rawv("vbif_calibration"), "calibration_status": rawv("vbif_calibration_status"),
        "legacy_fields": {k: rawv(k) for k in ("vbif_mv_measured", "vbif_measured_status", "vbif_measured_errno")},
    }
    ntc = {
        "raw_word": iv("bat_temp_diag_raw_word"), "raw_code": iv("bat_temp_diag_raw"),
        "raw_rdy": _tri_bool(rawv("bat_temp_diag_rdy")),
        "raw_word_s": rawv("raw_adc3_word"), "raw_code_s": rawv("raw_adc3"),
        "raw_rdy_s": rawv("bat_temp_rdy"), "raw_ms": iv("temp_ms"),
        "bat_temp_diag_ms": iv("bat_temp_diag_ms"),
        "sample_age_ms": iv("bat_temp_diag_sample_age_ms"),
        "sample_state": rawv("bat_temp_diag_state"), "errno": iv("bat_temp_diag_errno"),
        "resistance_ohm_measured": iv("ntc_resistance_ohm_measured"),
        "resistance_raw": rawv("ntc_resistance_ohm_measured"),
        "temp_tenths_measured": iv("temp_tenths_measured"),
        "temp_millidegC_measured": iv("temp_millidegC_measured"),
        "measured_status": rawv("ntc_measured_status"), "measured_errno": iv("ntc_measured_errno"),
        "temp_tenths_nominal": iv("temp_tenths_nominal"), "temp_quality": rawv("temp_quality"),
        "pullup_ohm": iv("ntc_pullup_ohm"), "formula": rawv("ntc_formula"),
        "calibration_source": rawv("calibration_source"),
        "note": "raw_adc3/temp_tenths_nominal belong to the nominal battery-temperature path; measured NTC fields are separate and stay None when UNAVAILABLE",
    }
    adc = {
        "raw_adc0_word": rawv("raw_adc0_word"), "raw_adc0": iv("raw_adc0"),
        "adc_rdy": _tri_bool(rawv("adc_rdy")), "adc_ms": iv("adc_ms"),
        "raw_adc3_word": rawv("raw_adc3_word"), "raw_adc3": iv("raw_adc3"),
        "bat_temp_rdy": rawv("bat_temp_rdy"),
        "raw_cur_con0": rawv("raw_cur_con0"), "raw_cur_signed": iv("raw_cur_signed"), "cur_ms": iv("cur_ms"),
        "raw_car_lo": rawv("raw_car_lo"), "raw_car_hi": rawv("raw_car_hi"),
        "raw_car": rawv("raw_car"), "raw_car_decimal": iv("raw_car_decimal"), "car_ms": iv("car_ms"),
    }
    summary = {
        "driver": rawv("driver"), "version": rawv("version"),
        "clock": rawv("clock"), "ns_timestamp_ms_raw": rawv("ns_timestamp_ms"),
        "driver_ready": _tri_bool(rawv("driver_ready")),
        "sampling": rawv("sampling"),
        "reason": rawv("reason"),
        "calibration": calibration, "calibration_state": calibration,
        "calibrated": bool(calibration_calibrated and model_calibrated is not False),
        "voltage_mv": iv("voltage_mv"), "voltage_quality": rawv("voltage_quality"),
        "voltage_valid": iv("voltage_mv") is not None,
        "current_uA": iv("current_uA"), "current_direction": rawv("current_direction"),
        "current_scale": rawv("current_scale"),
        "current_valid": iv("current_uA") is not None,
        "temp_tenths_nominal": iv("temp_tenths_nominal"), "temp_quality": rawv("temp_quality"),
        "soc": soc, "vbif": vbif, "ntc": ntc, "adc": adc,
        "r_fg": iv("r_fg"), "profile_qmax_uAh": iv("profile_qmax_uAh"),
        "profile_source": rawv("profile_source"),
        "anchor": {"ms": iv("anchor_ms"), "base_permille": iv("anchor_base_permille"),
                   "base_car": iv("anchor_base_car"), "delta_uah": iv("delta_uah"),
                   "ttl_ms": iv("anchor_ttl_ms")},
        "last_err": iv("last_err"), "max_age_ms": iv("max_age_ms"),
        "max_car_gap_ms": iv("max_car_gap_ms"),
        "relaxed_anchor_current_abs_uA": iv("relaxed_anchor_current_abs_uA"),
        "register_writes": iv("register_writes"),
        "power_diag_rev": rawv("power_diag_rev"),
        "power_diag_access": rawv("power_diag_access"), "power_diag_writes": rawv("power_diag_writes"),
        "health": rawv("HEALTH"), "capacity": soc["capacity"], "capacity_raw": soc["capacity_raw"],
        "charge_counter_raw": soc["charge_counter_raw"], "temp_raw": rawv("TEMP"),
        "mcu_charge_counter_raw": rawv("mcu_charge_counter_raw"),
    }
    return gen, summary


def decode_battery(text, ctx=None):
    gen, summary = _battery_summary(text)
    out = {"kind": "battery", "summary": summary}
    out.update(gen)
    return out


def decode_vbif(text, ctx=None):
    gen, summary = _battery_summary(text)
    subset = {
        "source": summary["vbif"]["source"], "provider": summary["vbif"]["provider"],
        "clock": summary["clock"], "ns_timestamp_ms_raw": summary["ns_timestamp_ms_raw"],
        "driver_ready": summary["driver_ready"],
        "vbif": summary["vbif"], "ntc": summary["ntc"], "adc": summary["adc"],
        "temperature": {"temp_tenths_nominal": summary["temp_tenths_nominal"],
                        "temp_quality": summary["temp_quality"],
                        "measured_tenths": summary["ntc"]["temp_tenths_measured"],
                        "measured_milliC": summary["ntc"]["temp_millidegC_measured"],
                        "measured_status": summary["ntc"]["measured_status"],
                        "measured_errno": summary["ntc"]["measured_errno"]},
        "calibration": summary["calibration"],
        "note": "VBIF command reads the same battery_diag file as BATTERY_DETAIL; no invented values",
    }
    out = {"kind": "vbif", "summary": subset, "battery_summary_ref": summary}
    out.update(gen)
    return out


def decode_mt6360(text, ctx=None):
    gen = _generic_decoded(text)
    f = gen["fields"]

    def rawv(key):
        return f.get(key, {}).get("raw") if key in f else None

    def iv(key):
        return _int_value(f.get(key))

    chip_raw = rawv("chip_id_raw")
    vendor_valid = _tri_bool(rawv("chip_id_vendor_valid"))
    chip_valid = _tri_bool(rawv("chip_valid"))
    chip_id_match = None
    if chip_raw is not None and rawv("chip_id_raw") == "UNAVAILABLE":
        chip_id_match = False if vendor_valid is False else None
    elif vendor_valid is not None:
        chip_id_match = bool(vendor_valid)
    elif chip_valid is not None:
        chip_id_match = bool(chip_valid)
    summary = {
        "driver": rawv("driver"), "version": rawv("version"), "state": rawv("state"),
        "chip_id": {
            "raw": chip_raw, "raw_int": iv("chip_id_raw"),
            "register": rawv("chip_id_reg"), "addr": rawv("mt6360_addr"),
            "vendor_valid": vendor_valid, "vendor_valid_raw": rawv("chip_id_vendor_valid"),
            "revision": rawv("chip_id_revision"), "chip_valid": chip_valid,
            "match": chip_id_match,
            "status": rawv("mt6360_status"), "status_errno": iv("mt6360_status_errno"),
            "read_errno": iv("chip_id_read_errno"), "dev_info": rawv("dev_info"),
            "dev_info_error": iv("dev_info_error"), "id_probe_error": iv("last_error"),
            "proven": chip_id_match is True,
        },
        "i2c": {
            "adapter_bus": iv("adapter_bus"), "adapter_present": _tri_bool(rawv("adapter_present")),
            "adapter_nr": iv("adapter_nr"), "adapter_name": rawv("adapter_name"),
            "adapter_of": rawv("adapter_of"), "adapter_of_node": rawv("adapter_of_node"),
            "identity_proven": _tri_bool(rawv("adapter_identity_proven")),
            "identity_method": rawv("adapter_identity_method"),
            "reg_base": rawv("adapter_reg_base"), "controller_phandle": rawv("adapter_controller_phandle"),
            "parent_of_node_phandle": rawv("adapter_parent_of_node_phandle"),
            "parent_phandle_value": rawv("adapter_parent_phandle_value"),
            "client_present": _tri_bool(rawv("client_present")),
            "source": rawv("source"), "mt6360_addr": rawv("mt6360_addr"),
            "bus_scans": iv("bus_scans"), "register_writes": iv("register_writes"),
            "read_only": _tri_bool(rawv("read_only")), "power_supply": rawv("power_supply"),
        },
        "vbus": {
            "online": _tri_bool(rawv("charger_online")), "online_raw": rawv("charger_online"),
            "online_errno": iv("charger_online_errno"),
            "present": _tri_bool(rawv("vbus_present")), "status_raw": rawv("vbus_status_raw"),
            "source": rawv("vbus_source"), "charging_type": rawv("charger_online_source"),
            "fod_stat": rawv("fod_stat"), "error": iv("vbus_error"),
        },
        "usb": {"status1": rawv("usb_status1"), "type_code": iv("usb_type_code"),
                "type": rawv("usb_type"), "source": rawv("usb_status_source"),
                "error": iv("usb_status_error")},
        "charger": {"state": rawv("charge_state"), "state_name": rawv("charge_state_name"),
                    "vbat_lvl": iv("vbat_lvl"), "status": rawv("chg_stat"),
                    "source": rawv("chg_source"), "error": iv("chg_stat_error")},
        "attach_attempts": iv("attach_attempts"), "last_error": iv("last_error"),
    }
    out = {"kind": "mt6360", "summary": summary}
    out.update(gen)
    return out


_TOUCH_STAGES = tuple("T%02d" % i for i in range(18))


def _touch_ladder_from_raw(text):
    steps = []
    norm = re.sub(r"[ \t]+", " ", text or "")
    seen = set()
    # An alternate, test-co-authored flat format places one record per line.
    # The production driver instead emits colon-style records that are later
    # flattened into one whitespace-normalized string by this decoder.  Keep
    # that distinction: flat-format regression vectors must not be presented
    # as captures from the production driver.
    inline = re.compile(r"^\s*ladder\s+(T\d\d):\s+(\S+)\s+status=(\S+)\s+errno=(\S+)\s+at_ns=(\S+)\s+first_ns=(\S+)\s+reason=(.*?)\s*$")
    matches = [m for line in norm.splitlines() if (m := inline.match(line))]
    if not matches:
        # Flattened legacy records or older colon-style records are not
        # line-delimited; retain the bounded multi-row fallback.
        pat = re.compile(r"\bladder\s+(T\d\d):\s+(\S+)\s+status=(\S+)\s+errno=(\S+)\s+at_ns=(\S+)\s+first_ns=(\S+)\s+reason=(.*?)(?=\s+ladder\s+T\d\d:|\s+spi:|\s+ladder_clock:|\s+pinctrl:|\s+regulators:|\s+reset_gpio:|\s+irq:|\s+chip:|\s+firmware|\s+events:|\s+last_frame:|\s+last_coords:|\s*$)")
        matches = list(pat.finditer(norm))
    for m in matches:
        stage = m.group(1)
        if stage in seen:
            continue
        seen.add(stage)
        errno_raw = m.group(4)
        status = m.group(3)
        name = m.group(2)
        errno_i = _as_sint(errno_raw)
        ok = (errno_i == 0 and status.lower() in ("ok", "success", "done", "ready", "pass", "passed", "valid"))
        if not ok and status.lower() in ("ok", "success", "done", "ready", "pass", "passed", "valid") and errno_i is None:
            ok = True
        steps.append({"stage": stage, "name": name, "status": status,
                      "errno": errno_i, "errno_raw": errno_raw,
                      "at_ns": _as_uint(m.group(5)), "first_ns": _as_uint(m.group(6)),
                      "reason": m.group(7).strip(), "ok": bool(ok)})
    return steps


def _touch_stages_from_raw(text):
    # The driver's legacy stage records occupy separate lines.  Parse those
    # first so the last T17 record does not depend on a following marker.
    norm = re.sub(r"[ \t]+", " ", text or "")
    row = re.compile(r"^\s*stage (T\d\d): (\S+) state=(\S+) rc=(-?\d+) attempts=(\d+) deferred=(\d+) errors=(\d+) first_error=(-?\d+) last_error=(-?\d+) at_ns=(\S+) first_error_ns=(\S+) last_error_ns=(\S+) detail=(.*?)\s*$")
    matches = [m for line in norm.splitlines() if (m := row.match(line))]
    if not matches:
        # Older tests flatten the records into one whitespace-normalized line.
        flat = re.compile(r"stage\s+(T\d\d):\s+(\S+)\s+state=(\S+)\s+rc=(-?\d+)\s+attempts=(\d+)\s+deferred=(\d+)\s+errors=(\d+)\s+first_error=(-?\d+)\s+last_error=(-?\d+)\s+at_ns=(\S+)\s+first_error_ns=(\S+)\s+last_error_ns=(\S+)\s+detail=(.*?)(?=\s+stage\s+T\d\d:|\s+ladder\s+T\d\d:|\s+ladder_clock:|\s+spi:|\s+pinctrl:|\s+regulators:|\s+reset_gpio:|\s+irq:|\s+chip:|\s+chip_id:|\s+firmware|\s+events:|\s+last_frame:|\s+last_coords:|\s+probe:|\s+pipeline_error:|\s+touch:|\s+position:|\s+diagnostic:|\s+driver|\s+handler:|\s+input_registered:|\s*$)")
        matches = list(flat.finditer(norm))
    stages = []
    for m in matches:
        stages.append({"stage": m.group(1), "name": m.group(2), "state": m.group(3),
                       "rc": _as_sint(m.group(4)), "attempts": _as_uint(m.group(5)),
                       "deferred": _as_uint(m.group(6)), "errors": _as_uint(m.group(7)),
                       "first_error": _as_sint(m.group(8)), "last_error": _as_sint(m.group(9)),
                       "at_ns": _as_uint(m.group(10)), "first_error_ns": _as_uint(m.group(11)),
                       "last_error_ns": _as_uint(m.group(12)), "detail": m.group(13).strip()})
    return stages


def decode_touch(text, ctx=None):
    gen = _generic_decoded(text)
    t = text or ""
    norm = re.sub(r"[ \t]+", " ", t)
    lines = [ln.strip() for ln in t.replace("\r", "\n").split("\n") if ln.strip()]

    def find_line(prefix):
        for ln in lines:
            if ln.startswith(prefix):
                return ln
        return None

    def grab(pattern, group=1):
        m = re.search(pattern, norm)
        return m.group(group) if m else None

    def grab_all(pattern):
        return [m.groups() for m in re.finditer(pattern, norm)]

    info = {"driver": None, "driver_bound": None, "driver_bound_rc": None,
            "input_registered": None, "handler": None, "handler_connected": None,
            "firmware": None}
    m = re.search(r"(?:^|\s)driver:\s*(\S+)", norm)
    if m:
        info["driver"] = m.group(1)
    m = re.search(r"driver_bound:\s*(\S+)\s+\(rc=(-?\d+)\)", norm)
    if m:
        info["driver_bound"] = m.group(1)
        info["driver_bound_rc"] = _as_sint(m.group(2))
    m = re.search(r"input_registered:\s*(\S+)", norm)
    if m:
        info["input_registered"] = m.group(1)
    m = re.search(r"handler:\s*(\S+)\s+\(rc=(-?\d+)\)\s+connected=(\S+)", norm)
    if m:
        info["handler"] = {"name": m.group(1), "rc": _as_sint(m.group(2)), "connected": m.group(3)}
        info["handler_connected"] = m.group(3)
    else:
        m = re.search(r"handler:\s*(.*?)\s+connected=(\S+)", norm)
        if m:
            info["handler"] = {"name": m.group(1).strip(), "rc": None,
                               "connected": m.group(2), "rc_reported": False}
            info["handler_connected"] = m.group(2)
    m = re.search(r"firmware:\s*(\S+)\s+\(([^)]*?)\s+rc=(-?\d+)\)", norm)
    if m:
        info["firmware"] = {"name": m.group(1), "detail": m.group(2), "rc": _as_sint(m.group(3))}
    else:
        m = re.search(r"firmware:\s*(\S+)", norm)
        if m:
            # Older/simple touch diag builds may print just a firmware name
            # (or "none"/"unavailable") with no structured rc annotation.
            info["firmware"] = {"name": m.group(1), "detail": None, "rc": None,
                                "rc_reported": False}
    chip = None
    chip_id_read = None
    m = re.search(r"chip_id:\s*(0x[0-9A-Fa-f]+|[0-9A-Fa-f]+)\s+valid=(yes|no)\s+attempts=(\d+)\s+rc=(-?\d+)", norm)
    if m:
        chip_id_read = m.group(1)
        chip = {"raw": m.group(1), "source": "chip_id", "valid": m.group(2) == "yes",
                "attempts": _as_uint(m.group(3)), "rc": _as_sint(m.group(4))}
    m = re.search(r"chip:\s*raw=([0-9A-Fa-f]+)\s+valid=(\S+)\s+trim_entry=(\S+)\s+id_gate=(\S+)\s+attempts=(\d+)\s+rc=(-?\d+)", norm)
    if m:
        tr = {"raw": m.group(1), "valid": m.group(2) in ("yes", "true", "1"),
              "valid_raw": m.group(2), "trim_entry": _as_sint(m.group(3)),
              "id_gate": m.group(4), "attempts": _as_uint(m.group(5)), "rc": _as_sint(m.group(6))}
        if chip is None:
            chip = dict(tr)
            chip["source"] = "chip"
        chip["trim"] = tr
    chip_state = None
    if chip and chip.get("raw"):
        raw = chip["raw"].lower()
        if raw and all(c == "f" for c in raw):
            chip_state = "all_ff"
        elif raw and all(c == "0" for c in raw):
            chip_state = "all_00"
        elif chip.get("valid"):
            chip_state = "valid"
        elif raw:
            chip_state = "invalid_nonzero"
    ladder = _touch_ladder_from_raw(t)
    ladder_seen = {s["stage"] for s in ladder}
    ladder = sorted(ladder, key=lambda s: s["stage"])
    probe = None
    m = re.search(r"probe:\s*state=(\S+)\s+active=(\S+)\s+attempts=(\d+)\s+rc=(-?\d+)\s+started_ns=(\S+)\s+finished_ns=(\S+)\s+deferred=(\d+)", norm)
    if m:
        probe = {"state": m.group(1), "active": _tri_bool(m.group(2)), "attempts": _as_uint(m.group(3)),
                 "rc": _as_sint(m.group(4)), "started_ns": _as_uint(m.group(5)),
                 "finished_ns": _as_uint(m.group(6)), "deferred": _as_uint(m.group(7))}
    stages = _touch_stages_from_raw(t)
    irq = None
    m = re.search(r"irq:\s*number=(-?\d+)\s+trigger=(\S+?)\s+requested=(\S+)\s+enabled=(\S+)", norm)
    if m:
        irq = {"number": _as_sint(m.group(1)), "trigger": m.group(2),
               "requested": _tri_bool(m.group(3)), "requested_raw": m.group(3),
               "enabled": _tri_bool(m.group(4)), "enabled_raw": m.group(4)}
    touch = None
    events = None
    m = re.search(r"(?:^|\s)touch:\s*(\S+)\s+points=(\d+)\s+events=(\d+)\s+down=(\d+)\s+up=(\d+)", norm)
    if m:
        touch = {"state": m.group(1), "points": _as_uint(m.group(2)), "events": _as_uint(m.group(3)),
                 "down": _as_uint(m.group(4)), "up": _as_uint(m.group(5))}
    m = re.search(r"events:\s*frames=(\d+)\s+touches=(\d+)\s+errors=(\d+)\s+crc_errors=(\d+)\s+short_reads=(\d+)\s+timeouts=(\d+)\s+transfers=(\d+)", norm)
    if m:
        events = {"frames": _as_uint(m.group(1)), "touches": _as_uint(m.group(2)),
                  "errors": _as_uint(m.group(3)), "crc_errors": _as_uint(m.group(4)),
                  "short_reads": _as_uint(m.group(5)), "timeouts": _as_uint(m.group(6)),
                  "transfers": _as_uint(m.group(7))}
        m_irq = re.search(r"events:\s*frames=\d+\s+touches=\d+.*?\birq=(\d+)", norm)
        if m_irq:
            events["irq_count"] = _as_uint(m_irq.group(1))
    for extra_key in ("irq_count", "irq_fired", "irq_events"):
        m = re.search(r"\b%s=(\d+)" % extra_key, norm)
        if m and events is not None and extra_key not in events:
            events[extra_key] = _as_uint(m.group(1))
    position = None
    m = re.search(r"position:\s*x=(-?\d+)\s+y=(-?\d+)", norm)
    if m:
        position = {"x": _as_sint(m.group(1)), "y": _as_sint(m.group(2))}
    last_coords = None
    m = re.search(r"last_coords:\s*x=(\d+)\s+y=(\d+)\s+points=(\d+)", norm)
    if m:
        last_coords = {"x": _as_uint(m.group(1)), "y": _as_uint(m.group(2)),
                       "points": _as_uint(m.group(3)), "none": False}
    else:
        m = re.search(r"last_coords:\s*none\s+\(last_points=(\d+)\)", norm)
        if m:
            last_coords = {"x": None, "y": None, "points": None,
                           "last_points": _as_uint(m.group(1)), "none": True}
    fw_select = None
    m = re.search(r"firmware_select:\s*name=(\S+)\s+reason=(\S+)\s+cfg_index=(-?\d+)\s+configs=(\d+)", norm)
    if m:
        fw_select = {"name": m.group(1), "reason": m.group(2), "cfg_index": _as_sint(m.group(3)),
                     "configs": _as_uint(m.group(4))}
    fw_request = None
    m = re.search(r"firmware_request:\s*name=(\S+)\s+tried=(\S+)\s+loaded=(\S+)\s+rc=(-?\d+)\s+search=(\S+)", norm)
    if m:
        fw_request = {"name": m.group(1), "tried": m.group(2), "loaded": m.group(3),
                      "loaded_bool": m.group(3) in ("yes", "true", "1"), "rc": _as_sint(m.group(4)),
                      "search": m.group(5)}
    spi = None
    m = re.search(r"spi:\s*valid=(\S+)\s+controller_bus=(\S+)\s+chip_select=(\S+)\s+mode=(\S+)\s+max_frequency=(\S+)\s+bits_per_word=(\S+)\s+node=(\S+)\s+compatible=(\S+)\s+controller_node=(\S+)\s+controller_compatible=(\S+)", norm)
    if m:
        spi = {"valid": _tri_bool(m.group(1)), "valid_raw": m.group(1),
               "controller_bus": _as_sint(m.group(2)), "chip_select": _as_uint(m.group(3)),
               "mode": m.group(4), "max_frequency": _as_uint(m.group(5)),
               "bits_per_word": _as_uint(m.group(6)), "node": m.group(7),
               "compatible": m.group(8), "controller_node": m.group(9),
               "controller_compatible": m.group(10)}
    reset_gpio = None
    m = re.search(r"reset_gpio:\s*gpio=(-?\d+)\s+claimed=(\S+)\s+polarity=(\S+)\s+driver=(\S+)", norm)
    if m:
        reset_gpio = {"gpio": _as_sint(m.group(1)), "claimed": _tri_bool(m.group(2)),
                      "claimed_raw": m.group(2), "polarity": m.group(3), "driver": m.group(4)}
    regulators = None
    m = re.search(r"regulators:\s*vddi=(\S+)\s+enabled=(\S+)\s+uV=(-?\d+)\s+rc=(-?\d+)\s+avdd=(\S+)\s+enabled=(\S+)\s+uV=(-?\d+)\s+rc=(-?\d+)", norm)
    if m:
        regulators = {"vddi": {"name": m.group(1), "enabled": _tri_bool(m.group(2)),
                               "enabled_raw": m.group(2), "uV": _as_sint(m.group(3)), "rc": _as_sint(m.group(4))},
                      "avdd": {"name": m.group(5), "enabled": _tri_bool(m.group(6)),
                               "enabled_raw": m.group(6), "uV": _as_sint(m.group(7)), "rc": _as_sint(m.group(8))}}
    id_gate = None
    m = re.search(r"id_gate:\s*result=(\S+)\s+valid=(\S+)\s+attempts=(\d+)\s+rc=(-?\d+)", norm)
    if m:
        id_gate = {"result": m.group(1), "valid": _tri_bool(m.group(2)),
                   "attempts": _as_uint(m.group(3)), "rc": _as_sint(m.group(4))}
    last_frame = None
    m = re.search(r"last_frame:\s*len=(\d+)\s+hex=([0-9A-Fa-f]*)\s+decode_ok=(\S+)", norm)
    if m:
        last_frame = {"len": _as_uint(m.group(1)), "hex": m.group(2), "decode_ok": _tri_bool(m.group(3))}
    diag_init = None
    m = re.search(r"diagnostic:\s*initialized=(\S+)\s+at_ns=(\S+)", norm)
    if m:
        diag_init = {"initialized": _tri_bool(m.group(1)), "at_ns": _as_uint(m.group(2))}
    driver_registration = None
    m = re.search(r"driver_registration:\s*registered=(\S+)\s+rc=(-?\d+)", norm)
    if m:
        driver_registration = {"registered": _tri_bool(m.group(1)), "rc": _as_sint(m.group(2))}
    pipeline_error = None
    m = re.search(r"pipeline_error:\s*count=(\d+)\s+first_stage=(T\d\d|\S+)\s+first_rc=(-?\d+)\s+first_ns=(\S+)\s+last_stage=(T\d\d|\S+)\s+last_rc=(-?\d+)\s+last_ns=(\S+)", norm)
    if m:
        pipeline_error = {"count": _as_uint(m.group(1)), "first_stage": m.group(2),
                          "first_rc": _as_sint(m.group(3)), "first_ns": _as_uint(m.group(4)),
                          "last_stage": m.group(5), "last_rc": _as_sint(m.group(6)),
                          "last_ns": _as_uint(m.group(7))}
    ladder_clock = None
    m = re.search(r"ladder_clock:\s*source=(\S+)\s+initialized_ns=(\S+)\s+valid=(\S+)", norm)
    if m:
        ladder_clock = {"source": m.group(1), "initialized_ns": _as_uint(m.group(2)),
                        "valid": _tri_bool(m.group(3))}
    pinctrl = None
    m = re.search(r"pinctrl:\s*devm_acquired=(\S+)\s+active_state=(\S+)\s+suspend_state=(\S+)", norm)
    if m:
        pinctrl = {"devm_acquired": _tri_bool(m.group(1)), "active_state": m.group(2),
                   "suspend_state": m.group(3)}

    # Derived phase classification strictly from raw evidence above.
    state = "unknown"
    evidence = []
    if info["driver_bound"] in ("no", "false", "0"):
        if probe and ((probe.get("attempts") or 0) > 0 or (probe.get("state") or "").lower() not in ("", "none", "idle", "deferred", "not_started")):
            state = "probe_failed"
            evidence.append("driver_bound=no with probe attempts/state")
            if (probe.get("deferred") or 0) > 0 and (probe.get("attempts") or 0) > 0 and probe.get("rc") in (-517,):
                state = "deferred"
                evidence[-1] = "driver_bound=no probe deferred (-EPROBE_DEFER)"
        else:
            state = "unbound"
            evidence.append("driver_bound=no without probe attempt")
    if chip_state == "all_ff":
        if state == "unknown":
            state = "all_ff"
        evidence.append("chip raw is all FF")
    elif chip_state == "all_00":
        if state == "unknown":
            state = "all_00"
        evidence.append("chip raw is all 00")
    fw_loaded = None
    if fw_request is not None:
        fw_loaded = fw_request.get("loaded_bool")
    fw_name = (fw_select or {}).get("name") or (info.get("firmware") or {}).get("name")
    if state == "unknown" and (fw_loaded is False or (fw_name in ("none", "(null)", "unavailable")) or
                               ((info.get("firmware") or {}).get("rc") not in (None, 0))):
        state = "no_firmware"
        evidence.append("firmware not loaded/absent")
    if state == "unknown" and probe is not None:
        if probe.get("active") is True or (probe.get("finished_ns") in (None, 0) and probe.get("active") is True):
            state = "probe_active"
            evidence.append("probe active")
        elif probe.get("rc") not in (None, 0) and probe.get("active") is False:
            state = "probe_failed"
            evidence.append("probe finished with nonzero rc")
    if state == "unknown":
        touches = (events or {}).get("touches")
        irq_count = None
        if events:
            irq_count = events.get("irq_count")
        if touches is not None and touches > 0:
            state = "real_touch"
            evidence.append("events.touches=%d" % touches)
        elif (touch or {}).get("events", 0) and (touch.get("down", 0) or touch.get("up", 0) or touch.get("points", 0)):
            state = "real_touch"
            evidence.append("touch events/down/up/points nonzero")
        elif irq is not None and irq.get("requested") is False:
            state = "irq_not_requested"
            evidence.append("irq requested=no")
        elif irq is not None and irq.get("enabled") is False:
            state = "irq_disabled"
            evidence.append("irq enabled=no")
        elif irq_count is not None and irq_count == 0:
            state = "irq_not_triggered"
            evidence.append("events.irq_count=0")
        elif touches == 0 or (touch is not None and touch.get("points") == 0 and (touch.get("events") == 0)):
            state = "no_touch_irq_zero"
            evidence.append("touch events/touches zero with no failing probe evidence")
    summary = {
        "state": state, "state_derived": True, "state_evidence": evidence,
        "chip_state": chip_state,
        "driver": info["driver"], "driver_bound": _tri_bool(info["driver_bound"]),
        "driver_bound_raw": info["driver_bound"], "driver_bound_rc": info["driver_bound_rc"],
        "input_registered": info["input_registered"], "handler": info["handler"],
        "firmware": info["firmware"],
        "firmware_selected": fw_select, "firmware_request": fw_request,
        "firmware_loaded": fw_loaded,
        "chip": chip, "trim": (
            str(chip["trim"]["trim_entry"])
            if isinstance((chip or {}).get("trim"), dict)
            and chip["trim"].get("trim_entry") is not None else None),
        "chip_id": chip_id_read if chip_id_read is not None else (chip or {}).get("raw"),
        "chip_valid": (chip or {}).get("valid"),
        "probe": probe, "stages": stages, "pipeline_error": pipeline_error,
        "ladder_steps": ladder, "ladder_seen": sorted(ladder_seen),
        "ladder_missing": [s for s in _TOUCH_STAGES if s not in ladder_seen],
        "ladder_clock": ladder_clock,
        "spi": spi, "pinctrl": pinctrl, "regulators": regulators,
        "reset_gpio": reset_gpio, "irq": irq,
        "id_gate": id_gate, "driver_registration": driver_registration,
        "diagnostic_init": diag_init, "last_frame": last_frame,
        "touch": touch, "events": events,
        "position": position, "last_coords": last_coords,
        "real_touch": state == "real_touch",
    }
    out = {"kind": "touch", "summary": summary}
    out.update(gen)
    return out


def _tab_cells(line):
    return line.split("\t")


def decode_android_obs(text, ctx=None):
    gen = _generic_decoded(text or "")
    meta = {}
    stages = []
    schema = None
    life = []
    recs = []
    read_complete = {}
    tab_lines = 0
    raw_lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for ln_no, ln in enumerate(raw_lines, 1):
        if "\t" not in ln:
            continue
        tab_lines += 1
        cells = _tab_cells(ln)
        first = cells[0] if cells else ""
        if first == "META" and len(cells) >= 3:
            meta[cells[1]] = cells[2]
        elif first == "#AOBS" and len(cells) >= 2:
            kind = cells[1]
            if kind == "SCHEMA" and len(cells) >= 3:
                schema = _as_uint(cells[2])
            elif kind == "STAGE":
                # #AOBS STAGE STAGE <name> marker=... executed=...
                name = cells[3] if len(cells) > 3 else None
                kv = {}
                for c in cells[4:]:
                    if "=" in c:
                        k, v = c.split("=", 1)
                        kv[k] = v
                stages.append({"name": name, "marker": kv.get("marker"),
                               "executed": _as_uint(kv.get("executed")),
                               "exited": _as_uint(kv.get("exited")),
                               "exited_nonzero": _as_uint(kv.get("exited_nonzero")),
                               "crashed": _as_uint(kv.get("crashed")),
                               "mounts_ok": _as_uint(kv.get("mounts_ok")),
                               "mounts_fail": _as_uint(kv.get("mounts_fail")),
                               "last_pid": _as_sint(kv.get("last_pid")),
                               "last_ret": _as_sint(kv.get("last_ret")),
                               "last_ns": _as_uint(kv.get("last_ns")),
                               "raw_cells": cells})
            elif kind == "READ_COMPLETE":
                kv = {}
                for c in cells[2:]:
                    if "=" in c:
                        k, v = c.split("=", 1)
                        kv[k] = v
                read_complete = {"ring_stored": _as_uint(kv.get("ring_stored")),
                                 "life_used": _as_uint(kv.get("life_used")),
                                 "window_overwritten": _as_uint(kv.get("window_overwritten")),
                                 "raw_cells": cells}
            elif kind == "LIFE":
                life.append(cells)
            elif kind == "REC":
                recs.append(cells)
            else:
                recs.append(cells)
    summary = {
        "schema": schema, "meta": meta,
        "stage_count": len(stages), "stages": stages,
        "records": recs, "records_count": len(recs), "life_count": len(life),
        "read_complete": read_complete, "tab_line_count": tab_lines,
        "format": "AOBS" if (meta or schema is not None or stages or recs) else "unparsed_or_empty",
        "note": "Android observer rows are copied verbatim; UNKNOWN/executed=0/etc are kept as reported, no boot state is invented",
    }
    out = {"kind": "android_obs", "summary": summary}
    out.update(gen)
    return out


DECODERS = {
    "WDT_DETAIL": decode_wdt,
    "REGULATOR_DETAIL": decode_regulator,
    "BATTERY_DETAIL": decode_battery,
    "VBIF": decode_vbif,
    "MT6360": decode_mt6360,
    "TOUCH_DETAIL": decode_touch,
    "ANDROID_OBS": decode_android_obs,
    # legacy text commands share the same decoders where the raw shape matches
    "REGULATOR": decode_regulator,
    "BATTERY": decode_battery,
    "TOUCH": decode_touch,
    "WATCHDOG": decode_wdt,
}


def decode_domain(command, text, ctx=None):
    fn = DECODERS.get(str(command or ""))
    if fn is None:
        return None
    try:
        return fn(text or "", ctx or {})
    except Exception as exc:  # decoder bugs must never break raw evidence
        return {"kind": str(command), "error": "%s: %s" % (type(exc).__name__, exc), "summary": None}


def _decode_legacy_watchdog(fields):
    """Old init WATCHDOG frame: state identity timeout timeleft keepalive."""
    f = {k: str(v) for k, v in (fields or {}).items()}
    timeout_raw = f.get("timeout")
    timeleft_raw = f.get("timeleft")
    timeout_s = _as_uint(timeout_raw) if timeout_raw not in (None, "?", "UNKNOWN", "unknown") else None
    timeleft_s = _as_uint(timeleft_raw) if timeleft_raw not in (None, "?", "UNKNOWN", "unknown") else None
    summary = {
        "source": "legacy WATCHDOG frame (sysfs snapshot, no detail meta)", "binding": None,
        "registered": None, "registered_count": None,
        "state": f.get("state"), "identity": f.get("identity"),
        "timeout_s": timeout_s, "timeout_state": ("real" if timeout_s is not None else "unknown"),
        "timeout_raw": timeout_raw, "timeout_source": f.get("identity"),
        "timeleft_s": timeleft_s, "timeleft_state": ("real" if timeleft_s is not None else "unknown"),
        "timeleft_raw": timeleft_raw, "timeleft_source": None,
        "ping_count": None, "ping_count_state": "unknown", "ping_count_source": None,
        "last_ping_ms": None, "last_ping_state": "unknown",
        "keepalive": f.get("keepalive"),
        "explanations": {"legacy": "legacy WATCHDOG has no detail meta/ping fields; UNKNOWN/? are not zeros"},
    }
    return {"kind": "wdt_legacy", "summary": summary, "fields": f}


# ---------------------------------------------------------------------------
# Detail stream state machine
# ---------------------------------------------------------------------------

def _stub_record(key, command=None, transport="detail"):
    return {
        "name": key, "command": command or key, "transport": transport,
        "domain": {"WDT_DETAIL": "watchdog", "REGULATOR_DETAIL": "regulator", "BATTERY_DETAIL": "battery",
                   "VBIF": "vbif", "MT6360": "mt6360", "TOUCH_DETAIL": "touch", "ANDROID_OBS": "android_obs",
                   "WATCHDOG": "watchdog_legacy", "REGULATOR": "regulator_legacy",
                   "BATTERY": "battery_legacy", "TOUCH": "touch_legacy"}.get(key, key),
        "state": "not_requested", "complete": False, "assembled": False,
        "raw_available": False, "truncated": None,
        "source": None, "requested_source": None, "present": None, "errno": None,
        "device_timestamp_ms": None, "timestamp_unit": None, "timestamp_clock": None,
        "started_ms": None, "ended_ms": None,
        "host_first_rx_utc": None, "host_last_rx_utc": None,
        "validity": {"flag": None, "valid": None, "capture_complete": None},
        "chunks": {"declared_total": None, "chunk_size": None, "received": 0, "valid": 0,
                   "missing": [], "missing_count": None, "duplicates": [], "out_of_order": 0,
                   "bad_crc": [], "rejected": 0, "declared_bytes": None, "received_bytes": 0,
                   "assembled_bytes": 0, "crc32_declared": None, "crc32_computed": None,
                   "whole_crc_ok": None, "per_chunk": []},
        "decoded_records": {"received": 0, "expected": None, "skipped": None, "seq_gaps": [],
                            "duplicates": 0, "wire_records_preview": None},
        "raw": None, "raw_length": 0, "raw_sha256": None, "raw_encoding": None,
        "decoded": None, "errors": [], "warnings": [], "unsupported": None,
        "simulated": False,
    }


class DetailStream:
    """Bounded reassembler for one new-command export (META/CHUNK*/DECODED*/END)."""

    def __init__(self, command, simulated=False):
        self.command = command
        self.simulated = bool(simulated)
        self.reset()

    def reset(self):
        self.meta = None            # normalised META dict
        self.meta_fields = {}
        self.end_fields = {}
        self.end = None
        self.ended = False
        self.expected_proto = None
        self.errors = []
        self.warnings = []
        self.oversize = False
        self.chunks = {}            # seq -> raw bytes (only valid unique chunks)
        self.chunk_info = {}        # seq -> per-chunk record
        self.bad_crc = set()
        self.duplicate_seqs = []
        self.rejected_chunks = 0
        self.out_of_order = 0
        self.last_chunk_seq = -1
        self.any_chunk = False
        self.decoded_after_chunks = False
        self.decoded = []           # bounded list of decoded records
        self.decoded_seen_seq = set()
        self.decoded_received = 0
        self.decoded_seq_gaps = 0
        self.decoded_dup = 0
        self.decoded_limit_drops = 0
        self.decoded_last_seq = -1
        self.decoded_phase_started = False
        self.first_rx_utc = None
        self.last_rx_utc = None
        self.host_utc = _utc_now()
        self.unsupported = None
        self.final_reason = None
        self.assembled = False
        self.assembled_bytes = b""
        self.whole_crc_computed = None
        self.whole_crc_ok = None
        self.complete = False
        self.missing_cache = None

    # -- helpers ---------------------------------------------------------
    def _err(self, message):
        if message not in self.errors:
            self.errors.append(message)
            if len(self.errors) > 64:
                del self.errors[1:33]

    def _warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)
            if len(self.warnings) > 64:
                del self.warnings[1:33]

    def _touch_rx(self, host_utc):
        if self.first_rx_utc is None:
            self.first_rx_utc = host_utc
        self.last_rx_utc = host_utc

    def _on_meta(self, fields, frame, host_utc):
        self._touch_rx(host_utc)
        if self.meta is not None:
            self._err("duplicate_meta")
            return
        if self.unsupported:
            self._err("meta_after_unsupported")
        expected_proto = "3" if frame.get("v3") else "2"
        self.expected_proto = expected_proto
        m = {}
        # validation of required fields
        if fields.get("proto") != expected_proto:
            self._err("proto_mismatch:%s!=%s" % (fields.get("proto"), expected_proto))
        if fields.get("readonly") != "1":
            self._err("readonly_not_1")
        xfer = fields.get("xfer")
        if not xfer:
            self._err("meta_xfer_missing")
        m["xfer"] = xfer
        m["proto"] = fields.get("proto")
        try:
            m["source"] = percent_decode_text(fields.get("source", ""))
            m["requested"] = percent_decode_text(fields.get("requested", ""))
        except ValueError as exc:
            self._err("meta_source_encoding:%s" % exc)
            m["source"] = fields.get("source")
            m["requested"] = fields.get("requested")
        for key in ("fallback_used", "present", "capture_complete", "truncated"):
            if not _is_bit(fields.get(key)):
                self._err("meta_bad_bit:%s" % key)
            m[key] = _bit(fields.get(key))
        errno = _as_sint(fields.get("errno"))
        if errno is None:
            self._err("meta_bad_errno")
        m["errno"] = errno
        for key in ("started_ms", "ended_ms", "total_len", "chunks", "chunk_size"):
            val = _as_uint(fields.get(key))
            if val is None:
                self._err("meta_bad_uint:%s" % key)
            m[key] = val
        validity = fields.get("validity")
        if validity not in VALIDITY_VALUES:
            self._err("meta_bad_validity:%s" % validity)
        m["validity"] = validity
        total_crc = fields.get("total_crc32")
        if not _hex8(total_crc):
            self._err("meta_bad_total_crc32")
        m["total_crc32"] = total_crc.lower() if isinstance(total_crc, str) else total_crc
        m["timestamp_unit"] = fields.get("timestamp_unit")
        m["timestamp_clock"] = fields.get("timestamp_clock")
        m["encoding"] = fields.get("encoding")
        m["decoded_encoding"] = fields.get("decoded_encoding")
        m["raw"] = dict(fields)
        if m["encoding"] != "base64":
            self._err("meta_encoding_not_base64")
        if m.get("decoded_encoding") not in (None, "percent"):
            self._err("meta_decoded_encoding_not_percent")
        total_len = m.get("total_len")
        chunks = m.get("chunks")
        chunk_size = m.get("chunk_size")
        if total_len is not None and total_len > DETAIL_MAX_RAW_BYTES:
            self.oversize = True
            self._err("declared_oversize:total_len=%d>%d" % (total_len, DETAIL_MAX_RAW_BYTES))
        if chunks is not None and chunks > DETAIL_MAX_CHUNKS:
            self.oversize = True
            self._err("declared_oversize:chunks=%d>%d" % (chunks, DETAIL_MAX_CHUNKS))
        if chunk_size is not None and not (1 <= chunk_size <= DETAIL_MAX_CHUNK_BYTES):
            self.oversize = True
            self._err("meta_chunk_size_out_of_range:%s" % chunk_size)
        if not self.oversize and total_len is not None and chunks is not None and chunk_size:
            expect_chunks = (total_len + chunk_size - 1) // chunk_size
            if chunks != expect_chunks:
                self._err("meta_chunks_mismatch:declared=%d expected=%d" % (chunks, expect_chunks))
            if total_len == 0 and total_crc is not None and str(total_crc).lower() != "00000000":
                self._err("meta_zero_len_crc_not_zero")
        if m.get("present") == 0 and total_len not in (None, 0):
            self._err("meta_absent_with_bytes")
        if validity == "ABSENT" and m.get("present") == 1:
            self._warn("meta_absent_validity_with_present_1")
        self.meta = m
        self.meta_fields = dict(fields)

    def _on_chunk(self, fields, frame, host_utc):
        self._touch_rx(host_utc)
        if self.meta is None:
            self.rejected_chunks += 1
            self._err("chunk_before_meta")
            return
        if self.ended:
            self.rejected_chunks += 1
            self._err("frame_after_end:chunk")
            return
        if self.oversize:
            self.rejected_chunks += 1
            return
        if self.decoded_phase_started:
            self._err("chunk_after_decoded")
        m = self.meta
        f = fields
        if f.get("xfer") != m.get("xfer"):
            self.rejected_chunks += 1
            self._err("chunk_xfer_mismatch")
            return
        if f.get("proto") != self.expected_proto:
            self.rejected_chunks += 1
            self._err("chunk_proto_mismatch")
            return
        if f.get("readonly") != "1":
            self._err("chunk_readonly_not_1")
        if f.get("encoding") != "base64":
            self.rejected_chunks += 1
            self._err("chunk_encoding_not_base64")
            return
        seq = _as_uint(f.get("seq"))
        count = _as_uint(f.get("count"))
        offset = _as_uint(f.get("offset"))
        dlen = _as_uint(f.get("len"))
        crc_decl = f.get("crc32")
        total_len = _as_uint(f.get("total_len"))
        total_crc = f.get("total_crc32")
        if seq is None or count is None or offset is None or dlen is None:
            self.rejected_chunks += 1
            self._err("chunk_bad_numeric_field")
            return
        if not _hex8(crc_decl) or total_crc is None or not _hex8(total_crc):
            self.rejected_chunks += 1
            self._err("chunk_bad_crc_field")
            return
        crc_decl = crc_decl.lower()
        total_crc_l = total_crc.lower()
        chunk_size = m.get("chunk_size") or 0
        declared_chunks = m.get("chunks")
        # repeated declaration checks
        if declared_chunks is not None and count != declared_chunks:
            self.rejected_chunks += 1
            self._err("chunk_count_mismatch:seq=%d count=%d meta=%d" % (seq, count, declared_chunks))
            return
        if m.get("total_len") is not None and total_len != m.get("total_len"):
            self.rejected_chunks += 1
            self._err("chunk_total_len_mismatch:seq=%d" % seq)
            return
        if total_crc_l != m.get("total_crc32"):
            self.rejected_chunks += 1
            self._err("chunk_total_crc_mismatch:seq=%d" % seq)
            return
        if declared_chunks is None or seq >= declared_chunks:
            self.rejected_chunks += 1
            self._err("chunk_seq_out_of_range:%d" % seq)
            return
        if chunk_size and offset != seq * chunk_size:
            self.rejected_chunks += 1
            self._err("chunk_offset_mismatch:seq=%d offset=%d expected=%d" % (seq, offset, seq * chunk_size))
            return
        if dlen > chunk_size or dlen > DETAIL_MAX_CHUNK_BYTES:
            self.rejected_chunks += 1
            self._err("chunk_len_exceeds_chunk_size:seq=%d" % seq)
            return
        is_last = bool(declared_chunks and seq == declared_chunks - 1)
        if declared_chunks and not is_last and dlen != chunk_size:
            self.rejected_chunks += 1
            self._err("chunk_nonfinal_len_mismatch:seq=%d" % seq)
            return
        if is_last and m.get("total_len") is not None and offset + dlen != m["total_len"]:
            self.rejected_chunks += 1
            self._err("chunk_final_len_mismatch:seq=%d" % seq)
            return
        data_text = f.get("data")
        if not isinstance(data_text, str) or not data_text:
            self.rejected_chunks += 1
            self._err("chunk_data_missing:seq=%d" % seq)
            return
        try:
            raw = base64.b64decode(data_text.encode("ascii"), validate=True)
        except (binascii.Error, ValueError, UnicodeEncodeError):
            self.rejected_chunks += 1
            self._err("chunk_base64_invalid:seq=%d" % seq)
            return
        if len(raw) != dlen:
            self.rejected_chunks += 1
            self._err("chunk_decoded_len_mismatch:seq=%d decoded=%d declared=%d" % (seq, len(raw), dlen))
            return
        crc_computed = _crc32(raw)
        crc_ok = (crc_computed == crc_decl)
        v3 = frame.get("v3") or {}
        info = {"seq": seq, "offset": offset, "declared_len": dlen, "actual_len": len(raw),
                "declared_crc32": crc_decl, "computed_crc32": crc_computed, "crc_ok": crc_ok,
                "v3_seq": v3.get("seq"), "v3_crc_ok": v3.get("crc_ok") if v3 else None,
                "host_utc": host_utc, "accepted": False}
        self.chunk_info[seq] = info
        if seq in self.chunks or seq in self.bad_crc or any(d.get("seq") == seq for d in self.duplicate_seqs if isinstance(d, dict)):
            self.duplicate_seqs.append({"seq": seq, "host_utc": host_utc,
                                        "crc_ok": crc_ok, "same_bytes_as_first": (self.chunks.get(seq) == raw)})
            self._err("duplicate_chunk:%d" % seq)
            # keep the first bytes; duplicate is never silently dropped from diagnostics
            self.rejected_chunks += 1
            return
        if not crc_ok:
            self.bad_crc.add(seq)
            self._err("chunk_crc_mismatch:seq=%d declared=%s computed=%s" % (seq, crc_decl, crc_computed))
            self.rejected_chunks += 1
            return
        # order diagnostics; reassembly by seq is supported and CRC-verified
        if self.last_chunk_seq >= 0 and seq < self.last_chunk_seq:
            self.out_of_order += 1
            self._warn("chunk_out_of_order:seq=%d after=%d (reordered by seq)" % (seq, self.last_chunk_seq))
        if seq > self.last_chunk_seq:
            self.last_chunk_seq = seq
        self.chunks[seq] = raw
        info["accepted"] = True
        self.any_chunk = True
        if len(self.chunks) > DETAIL_MAX_CHUNKS:
            self.oversize = True
            self._err("too_many_chunks")
            self.chunks.clear()

    def _on_decoded(self, fields, frame, host_utc):
        self._touch_rx(host_utc)
        if self.meta is None:
            self._err("decoded_before_meta")
            return
        if self.ended:
            self._err("frame_after_end:decoded")
            return
        self.decoded_phase_started = True
        f = fields
        if f.get("xfer") != self.meta.get("xfer"):
            self._err("decoded_xfer_mismatch")
            return
        if f.get("proto") != self.expected_proto:
            self._err("decoded_proto_mismatch")
            return
        seq = _as_uint(f.get("seq"))
        if seq is None:
            self._err("decoded_bad_seq")
            return
        if seq in self.decoded_seen_seq:
            self.decoded_dup += 1
            self._warn("decoded_duplicate_seq:%d" % seq)
            return
        if len(self.decoded_seen_seq) >= DETAIL_MAX_DECODED_RECORDS:
            # Bound both the seen-seq set and the record list: an untrusted
            # stream cannot grow host memory via ever-new sequence numbers.
            self.decoded_limit_drops += 1
            if self.decoded_limit_drops == 1 or self.decoded_limit_drops % 1024 == 0:
                self._warn("decoded_record_limit_reached:%d dropped=%d" % (
                    DETAIL_MAX_DECODED_RECORDS, self.decoded_limit_drops))
            return
        if seq != self.decoded_last_seq + 1:
            self.decoded_seq_gaps += 1
            self._warn("decoded_seq_gap:expected=%d got=%d" % (self.decoded_last_seq + 1, seq))
        self.decoded_seen_seq.add(seq)
        self.decoded_last_seq = max(self.decoded_last_seq, seq)
        self.decoded_received += 1
        if len(self.decoded) >= DETAIL_MAX_DECODED_RECORDS:
            self._warn("decoded_record_limit_reached:%d" % DETAIL_MAX_DECODED_RECORDS)
            return
        kind = f.get("kind")
        line = _as_uint(f.get("line"))
        offset = _as_uint(f.get("offset"))
        rec = {"seq": seq, "kind": kind, "line": line, "offset": offset}
        try:
            if kind == "KV":
                key = percent_decode_text(f.get("key", ""))
                value = percent_decode_text(f.get("value", ""))
                rec.update({"key": key, "value": value,
                            "availability": f.get("availability"),
                            "availability_valid": f.get("availability") in DECODED_AVAILABILITY})
            elif kind == "LADDER_STEP":
                rec["stage"] = f.get("stage")
                for k in ("name", "status", "errno", "at_ns", "first_ns", "reason"):
                    rec[k] = percent_decode_text(f.get(k, ""))
            elif kind == "TAB":
                cells = _as_uint(f.get("cells"))
                if cells is None or cells < 1 or cells > 4096:
                    self._warn("decoded_tab_bad_cells:seq=%d" % seq)
                    rec["error"] = "bad_cells"
                else:
                    rec["cells_count"] = cells
                    arr = []
                    for i in range(cells):
                        k = "cell%d" % i
                        if k not in f:
                            self._warn("decoded_tab_missing_%s:seq=%d" % (k, seq))
                            arr.append(None)
                        else:
                            arr.append(percent_decode_text(f[k]))
                    rec["cells"] = arr
            else:
                rec["raw_fields"] = {k: v for k, v in f.items() if k not in (
                    "proto", "readonly", "xfer", "seq", "kind", "line", "offset")}
                self._warn("decoded_unknown_kind:%s:seq=%d" % (kind, seq))
        except ValueError as exc:
            self._warn("decoded_percent_invalid:seq=%d:%s" % (seq, exc))
            rec["error"] = str(exc)
        self.decoded.append(rec)

    def _on_end(self, fields, frame, host_utc):
        self._touch_rx(host_utc)
        if self.ended:
            self._err("duplicate_end")
            return
        if self.meta is None:
            self._err("end_before_meta")
            self.ended = True
            self.end_fields = dict(fields)
            self.expected_proto = "3" if frame.get("v3") else "2"
            return
        f = fields
        m = self.meta
        self.ended = True
        self.end_fields = dict(fields)
        if f.get("xfer") != m.get("xfer"):
            self._err("end_xfer_mismatch")
        if f.get("proto") != self.expected_proto:
            self._err("end_proto_mismatch")
        if f.get("readonly") != "1":
            self._err("end_readonly_not_1")
        # repeated capture declaration must be identical to META
        try:
            end_source = percent_decode_text(f.get("source", ""))
        except ValueError:
            end_source = f.get("source")
        repeated = {"source": end_source, "present": _bit(f.get("present")),
                    "errno": _as_sint(f.get("errno")),
                    "started_ms": _as_uint(f.get("started_ms")),
                    "ended_ms": _as_uint(f.get("ended_ms")),
                    "validity": f.get("validity"),
                    "capture_complete": _bit(f.get("capture_complete")),
                    "truncated": _bit(f.get("truncated")),
                    "chunks": _as_uint(f.get("chunks")),
                    "total_len": _as_uint(f.get("total_len")),
                    "total_crc32": (f.get("total_crc32") or "").lower(),
                    "chunk_size": _as_uint(f.get("chunk_size")),
                    "encoding": f.get("encoding")}
        for k, v in repeated.items():
            if m.get(k) != v:
                self._err("end_meta_mismatch:%s:meta=%r end=%r" % (k, m.get(k), v))
        end_complete = _bit(f.get("complete"))
        if end_complete is None:
            self._err("end_bad_complete_bit")
        chunks_sent = _as_uint(f.get("chunks_sent"))
        if chunks_sent is None:
            self._err("end_bad_chunks_sent")
        decoded_records = _as_uint(f.get("decoded_records"))
        decoded_skipped = _as_uint(f.get("decoded_skipped"))
        if decoded_records is None or decoded_skipped is None:
            self._err("end_bad_decoded_counters")
        self.end = {"complete": end_complete, "chunks_sent": chunks_sent,
                    "decoded_records": decoded_records, "decoded_skipped": decoded_skipped,
                    "raw": dict(f)}
        if m.get("chunks") is not None and chunks_sent is not None and chunks_sent != m.get("chunks"):
            self._err("end_chunks_sent_mismatch:declared=%d sent=%d" % (m.get("chunks"), chunks_sent))
        if decoded_records is not None and decoded_records != self.decoded_received:
            self._warn("decoded_records_count_mismatch:end=%d received=%d" % (decoded_records, self.decoded_received))

    # -- evaluation ------------------------------------------------------
    def evaluate(self):
        m = self.meta
        self.assembled = False
        self.assembled_bytes = b""
        self.whole_crc_computed = None
        self.whole_crc_ok = None
        self.complete = False
        self.missing_cache = None
        if m is None:
            return
        total_chunks = m.get("chunks")
        missing = []
        missing_count = None
        if isinstance(total_chunks, int) and 0 <= total_chunks <= DETAIL_MAX_CHUNKS and not self.oversize:
            missing = [i for i in range(total_chunks) if i not in self.chunks]
            missing_count = len(missing)
        elif isinstance(total_chunks, int):
            missing_count = max(0, total_chunks - len(self.chunks))
        self.missing_cache = (missing, missing_count)
        if self.oversize:
            return
        coverage_ok = (isinstance(total_chunks, int) and len(self.chunks) == total_chunks
                       and missing_count == 0 and not self.duplicate_seqs and not self.bad_crc
                       and self.rejected_chunks == 0)
        if not coverage_ok:
            return
        data = b"".join(self.chunks[i] for i in range(total_chunks))
        self.assembled_bytes = data
        self.whole_crc_computed = _crc32(data)
        self.whole_crc_ok = (self.whole_crc_computed == m.get("total_crc32"))
        length_ok = (len(data) == m.get("total_len"))
        if not self.whole_crc_ok:
            self._err("whole_crc_mismatch:declared=%s computed=%s" % (m.get("total_crc32"), self.whole_crc_computed))
        if not length_ok:
            self._err("whole_len_mismatch:declared=%s assembled=%d" % (m.get("total_len"), len(data)))
        end_ok = (self.ended and not self.errors)
        if end_ok:
            # Every chunk offset/len/crc was already validated on arrival.
            # A capture explicitly marked TRUNCATED/READ_ERROR may still show
            # its CRC-verified partial raw bytes, always with complete=false.
            # A capture that merely claims VALID in META but has END complete=0
            # is inconsistent: keep it visibly incomplete and withhold raw.
            endc = (getattr(self, "end", None) or {}).get("complete")
            validity = m.get("validity")
            if endc == 1 or validity in ("TRUNCATED", "READ_ERROR"):
                self.assembled = True
        if self.assembled:
            endc = (getattr(self, "end", None) or {}).get("complete")
            validity = m.get("validity")
            self.complete = bool(endc == 1 and validity in ("VALID", "EMPTY")
                                 and m.get("capture_complete") == 1 and m.get("truncated") == 0
                                 and m.get("present") == 1)

    def finalize(self, reason="session_end"):
        self.final_reason = reason
        if not self.ended and self.meta is not None:
            self._err("missing_end:%s" % reason)
        elif not self.ended and self.meta is None and not self.unsupported:
            self._err("no_meta_before_close:%s" % reason)
        # The transport closed: even without an END frame the stream is now
        # final, so a missing_end diagnostic must surface as invalid rather
        # than leaving the live view in "receiving" forever.
        self.ended = True
        self.evaluate()

    def mark_unsupported(self, code, raw=None):
        self.unsupported = {"code": code or "UNSUPPORTED_COMMAND", "raw": raw,
                            "host_utc": _utc_now()}
        self._touch_rx(self.unsupported["host_utc"])

    def record(self, now_utc=None, mono=None):
        m = self.meta or {}
        ended = self.ended
        missing, missing_count = self.missing_cache if self.missing_cache is not None else ([], None)
        total_chunks = m.get("chunks")
        if not ended:
            # live partial view: valid unique chunks stored so far
            if isinstance(total_chunks, int) and 0 <= total_chunks <= DETAIL_MAX_CHUNKS and not self.oversize:
                missing = [i for i in range(total_chunks) if i not in self.chunks]
                missing_count = len(missing)
        validity = m.get("validity")
        raw_text = None
        raw_sha = None
        decoded = None
        if self.assembled:
            raw_text = self.assembled_bytes.decode("utf-8", errors="replace")
            raw_sha = hashlib.sha256(self.assembled_bytes).hexdigest()
            if validity not in ("ABSENT",):
                decoded = decode_domain(self.command, raw_text, {"capture_ended_ms": m.get("ended_ms")})
        # state
        if self.unsupported and self.meta is None:
            state = "unsupported"
        elif self.oversize:
            state = "oversize"
        elif self.meta is None:
            state = "invalid" if self.ended else "awaiting"
        elif not self.ended:
            state = "receiving" if (self.any_chunk or self.decoded_received) else "meta_received"
        elif self.errors:
            # partial captures with a device-declared non-clean validity are
            # still tagged by their validity, not hidden as protocol errors
            if (validity in ("TRUNCATED", "READ_ERROR") and self.assembled and
                    not any(not e.startswith("missing_end") for e in self.errors if e not in ())):
                state = "truncated" if validity == "TRUNCATED" else "read_error"
            else:
                state = "invalid"
        elif not self.assembled and (validity == "ABSENT" or m.get("present") == 0):
            state = "absent"
        elif not self.assembled:
            state = "incomplete"
        elif validity == "ABSENT" or m.get("present") == 0:
            state = "absent"
        elif validity == "TRUNCATED":
            state = "truncated"
        elif validity == "READ_ERROR":
            state = "read_error"
        elif validity == "EMPTY":
            state = "empty"
        elif self.complete:
            state = "complete"
        else:
            state = "incomplete"
        # For a TRUNCATED/READ_ERROR capture the only "errors" may be the
        # informative missing_end; assembled already reflects raw validity.
        if state == "invalid" and self.assembled and validity in ("TRUNCATED", "READ_ERROR") and not self.oversize:
            real_errors = [e for e in self.errors if e not in ("whole_crc_mismatch", "whole_len_mismatch")
                           and not e.startswith("end_meta_mismatch") and not e.startswith("end_")]
            if not real_errors and self.ended:
                state = "truncated" if validity == "TRUNCATED" else "read_error"
        per_chunk = [self.chunk_info[k] for k in sorted(self.chunk_info)]
        rec = _stub_record(self.command, self.command, "detail")
        rec.update({
            "state": state,
            "complete": bool(self.complete),
            "assembled": bool(self.assembled),
            "raw_available": bool(self.assembled),
            "truncated": (m.get("truncated") if self.meta is not None else None),
            "source": m.get("source"), "requested_source": m.get("requested"),
            "present": m.get("present"), "errno": m.get("errno"),
            "device_timestamp_ms": m.get("ended_ms"),
            "timestamp_unit": m.get("timestamp_unit"), "timestamp_clock": m.get("timestamp_clock"),
            "started_ms": m.get("started_ms"), "ended_ms": m.get("ended_ms"),
            "host_first_rx_utc": self.first_rx_utc, "host_last_rx_utc": self.last_rx_utc,
            "validity": {"flag": validity,
                         "valid": (True if validity in ("VALID", "EMPTY") and self.assembled and not self.errors else
                                   (False if validity is not None else None)),
                         "capture_complete": (True if m.get("capture_complete") == 1 else
                                              (False if m.get("capture_complete") == 0 else None)),
                         "raw_bytes_complete": bool(self.assembled),
                         "device_complete": (True if (getattr(self, "end", None) or {}).get("complete") == 1 else
                                             (False if self.ended else None))},
            "chunks": {"declared_total": total_chunks, "chunk_size": m.get("chunk_size"),
                       "received": len(self.chunk_info),
                       "valid": len(self.chunks), "missing": missing, "missing_count": missing_count,
                       "duplicates": list(self.duplicate_seqs), "out_of_order": self.out_of_order,
                       "bad_crc": sorted(self.bad_crc), "rejected": self.rejected_chunks,
                       "declared_bytes": m.get("total_len"),
                       "received_bytes": sum(len(v) for v in self.chunks.values()),
                       "assembled_bytes": len(self.assembled_bytes) if self.assembled else 0,
                       "crc32_declared": m.get("total_crc32"),
                       "crc32_computed": self.whole_crc_computed,
                       "whole_crc_ok": self.whole_crc_ok,
                       "per_chunk": per_chunk},
            "decoded_records": {"received": self.decoded_received,
                                "expected": (getattr(self, "end", None) or {}).get("decoded_records"),
                                "skipped": (getattr(self, "end", None) or {}).get("decoded_skipped"),
                                "seq_gaps": self.decoded_seq_gaps, "duplicates": self.decoded_dup,
                                "limit_dropped": self.decoded_limit_drops,
                                "limit": DETAIL_MAX_DECODED_RECORDS,
                                "wire_records_preview": self.decoded[:DETAIL_MAX_TELEMETRY_DECODED],
                                "wire_records_total_buffered": len(self.decoded),
                                "wire_records_truncated_for_telemetry": len(self.decoded) > DETAIL_MAX_TELEMETRY_DECODED},
            "raw": raw_text, "raw_length": len(self.assembled_bytes) if self.assembled else 0,
            "raw_sha256": raw_sha, "raw_encoding": "utf-8 with replacement for display; raw bytes are preserved in raw.bin/detail_raw files",
            "decoded": decoded,
            "errors": list(self.errors), "warnings": list(self.warnings),
            "unsupported": self.unsupported, "simulated": self.simulated,
            "xfer": m.get("xfer"),
            "meta_raw": self.meta_fields if self.meta_fields else None,
            "end_raw": self.end_fields if self.end_fields else None,
        })
        rec["chunks"]["received"] = len(self.chunk_info)
        if len(self.decoded) > DETAIL_MAX_TELEMETRY_DECODED:
            rec["decoded_records"]["wire_records_preview"] = self.decoded[:DETAIL_MAX_TELEMETRY_DECODED]
        return rec


class LegacyDiagStream:
    """Bounded compatibility reassembler for legacy REGULATOR/BATTERY/TOUCH/WATCHDOG frames.

    Legacy frames carry no CRC32.  They are clearly marked transport=legacy_text
    with validity.legacy_no_crc=True and never claim the new protocol's integrity.
    """

    def __init__(self, event_type):
        self.event_type = event_type
        self.chunks = {}
        self.total_chunks = None
        self.truncated = None
        self.present = None
        self.source = None
        self.raw_len = None
        self.total_chars = None
        self.duplicates = []
        self.errors = []
        self.warnings = []
        self.first_rx_utc = None
        self.last_rx_utc = None
        self.structured = None
        self.ordered_last = -1
        self.out_of_order = 0
        self.final_reason = None

    def ingest(self, fields, host_utc):
        if self.first_rx_utc is None:
            self.first_rx_utc = host_utc
        self.last_rx_utc = host_utc
        f = dict(fields or {})
        if "present" in f:
            self.present = f.get("present")
        if "source" in f:
            self.source = f.get("source")
        if "len" in f and _as_uint(f.get("len")) is not None:
            self.raw_len = _as_uint(f.get("len"))
        if "truncated" in f and _is_bit(f.get("truncated")):
            self.truncated = _bit(f.get("truncated"))
        if "text" not in f and "chunks" not in f:
            self.structured = f
            return
        n = _as_uint(f.get("chunks")) if "chunks" in f else None
        idx = _as_uint(f.get("chunk")) if "chunk" in f else None
        if n is None:
            if "text" in f:
                if "TEXT" in self.chunks or 0 in self.chunks:
                    self.duplicates.append({"seq": 0, "host_utc": host_utc})
                    self.errors.append("legacy_duplicate_frame")
                    return
                self.chunks[0] = f.get("text", "")
            return
        if idx is None or n < 1 or n > 256 or idx >= n:
            self.errors.append("legacy_bad_chunk_header")
            return
        if self.total_chunks is None:
            self.total_chunks = n
        elif self.total_chunks != n:
            self.errors.append("legacy_chunks_mismatch")
        if "total_chars" in f and _as_uint(f.get("total_chars")) is not None:
            self.total_chars = _as_uint(f.get("total_chars"))
        if idx in self.chunks:
            self.duplicates.append({"seq": idx, "host_utc": host_utc})
            self.errors.append("legacy_duplicate_chunk:%d" % idx)
            return
        if self.ordered_last >= 0 and idx < self.ordered_last:
            self.out_of_order += 1
            self.warnings.append("legacy_chunk_out_of_order:%d" % idx)
        if idx > self.ordered_last:
            self.ordered_last = idx
        self.chunks[idx] = f.get("text", "")

    def finalize(self, reason):
        self.final_reason = reason
        if self.total_chunks is not None and len(self.chunks) < self.total_chunks:
            self.warnings.append("legacy_missing_chunks:%s" % ([i for i in range(self.total_chunks) if i not in self.chunks],))

    def assembled_text(self):
        if self.structured is not None and not self.chunks:
            return None
        if self.total_chunks is None:
            if not self.chunks:
                return None
            return self.chunks[0]
        if self.errors:
            return None
        if any(i not in self.chunks for i in range(self.total_chunks)):
            return None
        return "".join(self.chunks[i] for i in range(self.total_chunks))

    def record(self, ctx=None):
        text = self.assembled_text()
        is_structured = self.structured is not None and not self.chunks
        total = self.total_chunks if self.total_chunks is not None else (1 if self.chunks else None)
        have = len(self.chunks)
        complete = False
        state = "not_requested"
        if is_structured:
            complete = True
            state = "complete"
        elif self.chunks or self.total_chunks is not None:
            if self.errors:
                state = "invalid"
            elif self.truncated == 1:
                state = "truncated"
            elif text is None:
                state = "receiving"
            elif self.present == "0":
                state = "unavailable"
            else:
                complete = True
                state = "complete"
        elif self.present == "0":
            state = "unavailable"
        validity_flag = None
        if is_structured:
            validity_flag = "LEGACY_STRUCTURED"
        elif text is not None or self.chunks:
            validity_flag = "LEGACY_TEXT"
        rec = _stub_record(self.event_type, self.event_type, "legacy_structured" if is_structured else "legacy_text")
        decoded = None
        raw_text = text
        raw_bytes = text.encode("utf-8", errors="replace") if isinstance(text, str) else b""
        if is_structured:
            if self.event_type == "WATCHDOG":
                decoded = _decode_legacy_watchdog(self.structured)
            else:
                decoded = {"kind": self.event_type.lower(), "summary": None, "fields": dict(self.structured)}
            raw_text = None
        elif text is not None:
            if self.event_type == "WATCHDOG":
                decoded = decode_wdt(text, ctx or {})
            elif self.event_type in DECODERS:
                decoded = decode_domain(self.event_type, text, ctx or {})
        rec.update({
            "state": state, "complete": bool(complete and self.event_type != "WATCHDOG" or (complete and is_structured)),
            "assembled": bool(complete), "raw_available": bool(raw_text is not None and complete),
            "truncated": (True if self.truncated == 1 else (False if self.truncated == 0 else None)),
            "source": self.source, "present": (None if self.present is None else str(self.present) == "1"),
            "errno": None, "host_first_rx_utc": self.first_rx_utc, "host_last_rx_utc": self.last_rx_utc,
            "validity": {"flag": validity_flag, "valid": None, "capture_complete": None,
                         "legacy_no_crc": True, "raw_bytes_complete": bool(complete)},
            "chunks": {"declared_total": total, "chunk_size": None, "received": have, "valid": have,
                       "missing": ([i for i in range(total) if i not in self.chunks] if total is not None else []),
                       "missing_count": (len([i for i in range(total) if i not in self.chunks]) if total is not None else None),
                       "duplicates": list(self.duplicates), "out_of_order": self.out_of_order,
                       "bad_crc": [], "rejected": 0,
                       "declared_bytes": self.raw_len, "declared_chars": self.total_chars,
                       "received_bytes": len(raw_bytes), "assembled_bytes": len(raw_bytes),
                       "crc32_declared": None, "crc32_computed": None, "whole_crc_ok": None,
                       "per_chunk": [{"seq": k, "chars": len(v)} for k, v in sorted(self.chunks.items())]},
            # A legacy "present=0 text=unavailable" reply is evidence too:
            # keep its literal raw token for display, while complete/assembled
            # stay false and decoded stays None.
            "raw": (raw_text if raw_text is not None and (complete or state == "unavailable") else None),
            "raw_length": len(raw_bytes) if complete or is_structured or (raw_text is not None and state == "unavailable") else 0,
            "raw_sha256": (hashlib.sha256(raw_bytes).hexdigest() if raw_text is not None and (complete or state == "unavailable") else None),
            "decoded": decoded if (complete or is_structured) else None,
            "errors": list(self.errors), "warnings": list(self.warnings),
            "structured_fields": self.structured,
        })
        return rec


class DetailTracker:
    """Owns all P3-C.29 detail/legacy diagnostic telemetry for one session."""

    def __init__(self, simulated=False):
        self.simulated = bool(simulated)
        self.streams = collections.OrderedDict()
        self.legacy = collections.OrderedDict()
        # Command name of the most recent *validated stream progress* frame
        # (new accepted raw chunk, accepted unique DECODED record, or first
        # META).  Used by the collector's adaptive timeout; never persisted.
        self.last_progress = None
        self.revision = 0
        self.last_update_utc = None
        self.last_update_mono = None

    def _new_stream(self, cmd):
        return DetailStream(cmd, simulated=self.simulated)

    def expect(self, command):
        """Record that a detail command was sent (awaiting state)."""
        cmd = str(command or "")
        if cmd not in DETAIL_COMMANDS:
            return False
        if cmd not in self.streams:
            if len(self.streams) >= DETAIL_MAX_STREAMS:
                # only seven commands are whitelisted; guard against abuse
                return False
            self.streams[cmd] = self._new_stream(cmd)
        else:
            st = self.streams[cmd]
            if st.ended and st.meta is None and st.unsupported and not st.errors:
                # a retry after an explicit unsupported reply: clear the stub so
                # a later firmware answer can still be collected
                self.streams[cmd] = self._new_stream(cmd)
        self._bump()
        return True

    def mark_unsupported(self, command, code="UNSUPPORTED_COMMAND", raw=None):
        cmd = str(command or "")
        if cmd not in DETAIL_COMMANDS:
            return False
        if cmd not in self.streams:
            self.streams[cmd] = self._new_stream(cmd)
        else:
            st = self.streams[cmd]
            if st.ended and st.meta is not None:
                return False
        self.streams[cmd].mark_unsupported(code, raw)
        self._bump()
        return True

    def _bump(self):
        self.revision += 1
        self.last_update_utc = _utc_now()
        self.last_update_mono = _mono()

    def ingest(self, parsed, host=None):
        """Feed one parsed protocol frame. Returns True when telemetry changed."""
        typ = parsed.get("type") if isinstance(parsed, dict) else None
        fields = parsed.get("fields") or {}
        host_utc = (host or {}).get("host_time") or _utc_now()
        role = detail_frame_role(typ)
        changed = False
        self.last_progress = None
        if role is not None:
            cmd, kind = role
            if self.simulated or str(fields.get("simulated", "")) in ("1", "true", "yes"):
                self.simulated = True
            st = self.streams.get(cmd)
            if st is not None and st.ended and kind == "META":
                # A new META after an ended export begins a new export; keep
                # the old record bounded in history on the stream object.
                old = st.record()
                hist = getattr(st, "history", None)
                if hist is None:
                    hist = st.history = []
                hist.append(old)
                del hist[:-4]
                st = self._new_stream(cmd)
                self.streams[cmd] = st
            if st is None:
                if len(self.streams) >= DETAIL_MAX_STREAMS:
                    return False
                st = self._new_stream(cmd)
                self.streams[cmd] = st
            had_meta = st.meta is not None
            had_chunks = len(st.chunks)
            had_decoded = st.decoded_received
            if kind == "META":
                st._on_meta(fields, parsed, host_utc)
            elif kind == "CHUNK":
                st._on_chunk(fields, parsed, host_utc)
            elif kind == "DECODED":
                st._on_decoded(fields, parsed, host_utc)
            elif kind == "END":
                st._on_end(fields, parsed, host_utc)
            if st.ended:
                st.evaluate()
            # Only validated, newly accepted stream content extends a host
            # response deadline.  Bad CRC/length/duplicates/rejected frames
            # and out-of-window END do not count as progress.
            valid_progress = (
                (kind == "META" and st.meta is not None and not had_meta)
                or (kind == "CHUNK" and len(st.chunks) > had_chunks)
                or (kind == "DECODED" and st.decoded_received > had_decoded)
            )
            if valid_progress and not st.ended:
                self.last_progress = cmd
            self._bump()
            return True
        if typ in LEGACY_DIAG_TYPES:
            ls = self.legacy.get(typ)
            if ls is None:
                if len(self.legacy) >= 8:
                    return False
                ls = self.legacy[typ] = LegacyDiagStream(typ)
            # New telemetry generation per new command invocation is not
            # needed for legacy; chunks of one legacy text response arrive
            # consecutively.  A new single frame resets a completed stream.
            if ls.assembled_text() is not None and "chunks" not in fields and "chunk" not in fields and ls.chunks:
                ls = self.legacy[typ] = LegacyDiagStream(typ)
            ls.ingest(fields, host_utc)
            self._bump()
            return True
        return False

    def finalize(self, reason="session_end"):
        for st in self.streams.values():
            st.finalize(reason)
        for ls in self.legacy.values():
            ls.finalize(reason)
        self._bump()

    def telemetry(self, updated_utc=None, updated_mono_s=None, simulated=None):
        now_utc = updated_utc or _utc_now()
        now_mono = updated_mono_s if updated_mono_s is not None else round(_mono(), 3)
        ifaces = {}
        for key in LEGACY_DIAG_TYPES:
            ls = self.legacy.get(key)
            if ls is not None:
                ifaces[key] = ls.record({"capture_ended_ms": None})
        for cmd in DETAIL_COMMANDS:
            st = self.streams.get(cmd)
            if st is None:
                stub = _stub_record(cmd, cmd, "detail")
                stub["simulated"] = bool(self.simulated)
                ifaces[cmd] = stub
            else:
                ifaces[cmd] = st.record(now_utc, now_mono)
        # stable order: detail commands first then legacy keys that exist
        ordered = {}
        for key in DETAIL_COMMANDS:
            ordered[key] = ifaces[key]
        for key in LEGACY_DIAG_TYPES:
            if key in ifaces:
                ordered[key] = ifaces[key]
        states = {k: v.get("state") for k, v in ordered.items()}
        sim = bool(self.simulated if simulated is None else simulated)
        return {
            "schema": DETAIL_SCHEMA,
            "revision": self.revision,
            "updated_utc": now_utc,
            "updated_mono_s": now_mono,
            "simulated": sim,
            "interfaces": ordered,
            "states": states,
            "counters": {
                "available": sum(1 for v in ordered.values() if v.get("state") in ("complete", "empty")),
                "complete": sum(1 for v in ordered.values() if v.get("complete")),
                "assembled": sum(1 for v in ordered.values() if v.get("assembled")),
                "invalid": sum(1 for v in ordered.values() if v.get("state") in ("invalid", "oversize")),
                "incomplete": sum(1 for v in ordered.values() if v.get("state") in ("incomplete", "receiving", "meta_received", "awaiting")),
                "unsupported": sum(1 for v in ordered.values() if v.get("state") == "unsupported"),
                "not_requested": sum(1 for v in ordered.values() if v.get("state") == "not_requested"),
            },
        }


def empty_telemetry(simulated=False, updated_utc=None):
    """Stable no-session telemetry document (all interfaces not_requested)."""
    return DetailTracker(simulated=simulated).telemetry(updated_utc=updated_utc)


def make_latest_telemetry(telemetry, *, mode, out_dir, finished=False, exit_reason=None,
                          exit_code=None, active_session=None, updated_utc=None,
                          updated_mono_s=None, run_simulated=False, session=None,
                          session_state=None, connected=False):
    """Build the fixed-schema latest_telemetry.json document."""
    tel = telemetry if isinstance(telemetry, dict) and telemetry.get("schema") == DETAIL_SCHEMA else empty_telemetry(run_simulated, updated_utc)
    sim = bool(run_simulated or tel.get("simulated"))
    now_utc = updated_utc or _utc_now()
    mono = updated_mono_s if updated_mono_s is not None else round(_mono(), 3)
    return {
        "schema": LATEST_TELEMETRY_SCHEMA,
        "tool": "begonia-usbdiag-collector",
        "version": None,  # caller fills collector VERSION
        "mode": mode,
        "out_dir": str(out_dir),
        "updated_utc": now_utc,
        "updated_mono_s": mono,
        "updated_unix_ms": int(time.time() * 1000),
        "finished": bool(finished),
        "exit_reason": exit_reason,
        "exit_code": exit_code,
        "active_session": active_session,
        "session": session,
        "session_state": session_state,
        "connected": bool(connected),
        "simulated": sim,
        "evidence_class": "SIMULATED" if sim else "REAL_DEVICE",
        "telemetry": tel,
        "interfaces": tel.get("interfaces", {}),
        "note": "Derived collector telemetry from real device frames; SIMULATED marks fixture/simulated runs only. raw/decoded are present only after complete validated capture (truncated/read_error captures keep validity flags).",
    }
