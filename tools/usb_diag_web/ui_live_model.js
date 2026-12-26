/*
 * P3-C.30 pure live-view model (no DOM, no network, no collector access).
 * Loaded by the dashboard as /ui_live_model.js and by Node tests via require().
 *
 * Freshness authority is the collector's periodic_detail, normalized by the
 * Python dashboard. This module is deliberately conservative: it can only
 * downgrade a claimed freshness (never promote one), and it never copies raw
 * bytes into the view model. Deltas are between two browser refreshes of the
 * SAME collector session; unobserved values are null, never a fabricated 0.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.UsbDiagLiveModel = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var FRESHNESS = { FRESH: 1, STALE: 1, DISABLED: 1, UNKNOWN: 1 };
  var VALUE_STATES = { REAL: 1, ESTIMATED: 1, NOMINAL: 1, VALID: 1 };
  var COUNTER_KEYS = ["sample_seq", "attempt_seq", "attempt_count", "success_count", "failure_count",
    "timeout_count", "unsupported_count", "write_failed_count", "invalid_sample_count",
    "cancelled_count", "deferred_count", "coalesced_count", "queued_count"];
  var EXPECTED = [
    ["WDT_DETAIL", "watchdog", "Watchdog"],
    ["REGULATOR_DETAIL", "regulator", "Regulator"],
    ["BATTERY_DETAIL", "battery", "Battery"],
    ["VBIF", "analog", "VBIF / NTC / ADC"],
    ["MT6360", "mt6360", "MT6360"],
    ["TOUCH_DETAIL", "touch", "Touch"],
    ["ANDROID_OBS", "android", "Android obs"]
  ];

  function isObj(v) { return !!v && typeof v === "object" && !Array.isArray(v); }
  function str(v) { return typeof v === "string" && v ? v : null; }
  function num(v) { return typeof v === "number" && isFinite(v) ? v : null; }
  function bool(v) { return typeof v === "boolean" ? v : null; }
  function knownFreshness(v) { return typeof v === "string" && FRESHNESS[v] === 1 ? v : "UNKNOWN"; }

  function fmtAge(sec) {
    var s = num(sec);
    if (s === null) return "no sample";
    if (s < 0) s = 0;
    if (s < 1) return Math.round(s * 1000) + " ms";
    if (s < 120) return s.toFixed(1) + " s";
    var m = Math.floor(s / 60), r = Math.round(s - m * 60);
    if (r === 60) { m += 1; r = 0; }
    return m + "m " + r + "s";
  }

  function emptySampling(notice, s) {
    s = isObj(s) ? s : {};
    return {
      schema: "begonia-usbdiag-live-model/1", validated: false, available: false,
      origin: str(s.origin), session: s.session === undefined ? null : s.session,
      enabled: bool(s.enabled), mode: str(s.mode), finished: bool(s.finished),
      as_of_utc: str(s.as_of_utc), as_of_mono_s: num(s.as_of_mono_s),
      report_stale_after_periods: num(s.stale_after_periods), rows: [],
      summary: { total: 0, reported: 0, tracked: 0, with_value: 0, fresh: 0, stale: 0, disabled: 0, unknown: 0 },
      notice: notice
    };
  }

  function normalizeLastSuccess(g) {
    if (!isObj(g)) return null;
    if (g.assembled !== true || (g.state !== "complete" && g.state !== "empty")) return null;
    if (!isObj(g.validity) || g.validity.valid !== true) return null;
    if (typeof g.raw_sha256 !== "string" || !g.raw_sha256) return null;
    // Strict whitelist: raw / decoded / chunks never enter the browser view model.
    return {
      kind: str(g.kind), round: num(g.round), sample_seq: num(g.sample_seq), attempt_seq: num(g.attempt_seq),
      host_receive_utc: str(g.host_receive_utc), host_first_rx_utc: str(g.host_first_rx_utc),
      host_last_rx_utc: str(g.host_last_rx_utc), device_timestamp_ms: num(g.device_timestamp_ms),
      raw_length: num(g.raw_length), raw_sha256: g.raw_sha256, state: g.state,
      complete: bool(g.complete), present: bool(g.present), errno: num(g.errno), source: str(g.source),
      validity_flag: str(g.validity.flag), capture_complete: bool(g.validity.capture_complete)
    };
  }

  function normalizeLastAttempt(a) {
    if (!isObj(a)) return null;
    return {
      kind: str(a.kind), round: num(a.round), attempt_seq: num(a.attempt_seq), result: str(a.result),
      success: bool(a.success), sample_state: str(a.sample_state), failure_reason: str(a.failure_reason),
      validity: str(a.validity), errno: num(a.errno), present: bool(a.present),
      resolved_utc: str(a.resolved_utc), raw_length_present: typeof a.raw_sha256 === "string" && !!a.raw_sha256
    };
  }

  function normalizeRow(r, index) {
    var key = str(r.key) || str(r.command) || ("source_" + index);
    var enabled = r.enabled === true;
    var freshness = str(r.freshness) || "unknown";
    var current = r.current === true;
    var tracked = r.tracked === true;
    var hasValue = r.has_value === true;
    var lastGood = normalizeLastSuccess(r.last_success);
    var display = knownFreshness(r.display_freshness);
    // Never paint FRESH from an inconsistent or unvalidated combination.
    if (display === "FRESH" && !(freshness === "fresh" && current && enabled && tracked && hasValue && lastGood)) display = "UNKNOWN";
    if (display === "DISABLED" && enabled) display = "UNKNOWN";
    var row = {
      key: key, command: str(r.command) || key, interface: str(r.interface) || str(r.command) || key,
      kind: str(r.kind), section: str(r.section), label: str(r.label) || key,
      reported: r.reported !== false, enabled: enabled, tracked: tracked, usable: r.usable === true,
      has_value: hasValue, last_success_rejected: r.last_success_rejected === true,
      state: str(r.state) || "unknown", freshness: freshness, display_freshness: display,
      current: current, age_s: num(r.age_s), period_s: num(r.period_s), stale_after_s: num(r.stale_after_s),
      fresh_until_mono_s: num(r.fresh_until_mono_s), invalidated_mono_s: num(r.invalidated_mono_s),
      invalidation_reason: str(r.invalidation_reason),
      next_due_mono_s: num(r.next_due_mono_s), stale_reason: str(r.stale_reason),
      last_success_utc: str(r.last_success_utc) || (lastGood ? lastGood.host_receive_utc : null),
      last_success_mono_s: num(r.last_success_mono_s), last_success: lastGood,
      last_attempt_utc: str(r.last_attempt_utc), last_attempt_mono_s: num(r.last_attempt_mono_s),
      last_attempt_result: str(r.last_attempt_result), last_attempt_success: bool(r.last_attempt_success),
      last_attempt: normalizeLastAttempt(r.last_attempt),
      raw_length: num(r.raw_length), raw_sha256: str(r.raw_sha256)
    };
    COUNTER_KEYS.forEach(function (k) { row[k] = num(r[k]); });
    return row;
  }

  function samplingSource(m) {
    if (isObj(m) && isObj(m.sampling)) return m.sampling;
    if (isObj(m) && isObj(m.diagnostics) && isObj(m.diagnostics.sampling)) return m.diagnostics.sampling;
    return null;
  }

  function normalizeSampling(m) {
    var s = samplingSource(m);
    if (!isObj(s)) return emptySampling("Periodic detail sampling is unavailable in this snapshot. Legacy values stay labelled by their original evidence; freshness is UNKNOWN.", null);
    if (s.validated !== true || s.available !== true) {
      var why = str(s.unavailable_reason) || str(s.notice) || "periodic detail was not validated";
      var e = emptySampling("Periodic detail not shown: " + why, s);
      e.unavailable_reason = str(s.unavailable_reason);
      return e;
    }
    if (!Array.isArray(s.sources)) return emptySampling("Periodic detail carried no validated source table.", s);
    var rows = [];
    s.sources.forEach(function (r, i) { if (isObj(r)) rows.push(normalizeRow(r, i)); });
    // Preserve collector order, then append unknown extras deterministically.
    var order = {};
    EXPECTED.forEach(function (x, i) { order[x[0]] = i; });
    rows.forEach(function (r, i) { r._i = i; });
    rows.sort(function (a, b) {
      var ao = order[a.key] === undefined ? 999 : order[a.key], bo = order[b.key] === undefined ? 999 : order[b.key];
      return ao === bo ? a._i - b._i : ao - bo;
    });
    rows.forEach(function (r) { delete r._i; });
    var sum = { total: rows.length, reported: 0, tracked: 0, with_value: 0, fresh: 0, stale: 0, disabled: 0, unknown: 0 };
    rows.forEach(function (r) {
      if (r.reported) sum.reported += 1;
      if (r.tracked) sum.tracked += 1;
      if (r.has_value && r.last_success) sum.with_value += 1;
      sum[r.display_freshness.toLowerCase()] += 1;
    });
    var notice = str(s.notice);
    if (!notice) notice = sum.stale ? ("STALE periodic samples: " + rows.filter(function (r) { return r.display_freshness === "STALE"; }).map(function (r) { return r.key; }).join(", ") + ". Last-good values are historical, never current.") : "Periodic detail: " + sum.fresh + " fresh, " + sum.stale + " stale, " + sum.disabled + " disabled, " + sum.unknown + " unknown.";
    return {
      schema: "begonia-usbdiag-live-model/1", validated: true, available: true,
      origin: str(s.origin), session: s.session === undefined ? null : s.session,
      enabled: bool(s.enabled), mode: str(s.mode), enable_reason: str(s.enable_reason),
      finished: bool(s.finished), finish_reason: str(s.finish_reason),
      started_utc: str(s.started_utc), started_mono_s: num(s.started_mono_s),
      as_of_utc: str(s.as_of_utc), as_of_mono_s: num(s.as_of_mono_s),
      finished_utc: str(s.finished_utc), finished_mono_s: num(s.finished_mono_s),
      report_stale_after_periods: num(s.stale_after_periods),
      battery_diag_consistency: isObj(s.battery_diag_consistency) ? s.battery_diag_consistency : null,
      rows: rows, summary: sum, notice: notice
    };
  }

  function badgeText(row) {
    if (!isObj(row)) return "UNKNOWN";
    var d = knownFreshness(row.display_freshness);
    if (d === "FRESH" || d === "STALE") {
      if (num(row.age_s) === null) return d + (d === "STALE" ? " · no successful sample yet" : "");
      return d + " · " + fmtAge(row.age_s);
    }
    return d;
  }

  function badgeClass(row) {
    var d = isObj(row) ? knownFreshness(row.display_freshness) : "UNKNOWN";
    return d.toLowerCase();
  }

  /* A section is FRESH only if every contributing source is genuinely fresh.
     Mixed fresh/stale stays STALE; mixed fresh/disabled or fresh/unknown is
     UNKNOWN. VBIF and BATTERY_DETAIL both contribute to parse_analog(). */
  function sectionFreshness(sec) {
    if (!isObj(sec) || !Array.isArray(sec.sample_members) || !sec.sample_members.length) return "UNKNOWN";
    var shows = sec.sample_members.map(function (m) {
      if (!isObj(m)) return "UNKNOWN";
      var d = knownFreshness(m.display_freshness);
      if (d === "FRESH" && !(m.freshness === "fresh" && m.current === true && m.enabled === true && m.has_value === true)) d = "UNKNOWN";
      if (d === "DISABLED" && m.enabled === true) d = "UNKNOWN";
      return d;
    });
    if (shows.some(function (x) { return x === "STALE"; })) return "STALE";
    if (shows.every(function (x) { return x === "FRESH"; })) return "FRESH";
    if (shows.every(function (x) { return x === "DISABLED"; })) return "DISABLED";
    return "UNKNOWN";
  }

  function metricEntry(sec, key) {
    if (!isObj(sec) || !Array.isArray(sec.metrics)) return null;
    for (var i = 0; i < sec.metrics.length; i += 1) {
      var m = sec.metrics[i];
      if (isObj(m) && m.key === key) return m;
    }
    return null;
  }

  /* Numeric, quality-accepted metric value only. Missing/errno/UNKNOWN text and
     formatted display strings never become numbers here; 0 is a real value. */
  function metricNumber(sec, key) {
    var m = metricEntry(sec, key);
    if (!m || VALUE_STATES[String(m.state || "")] !== 1) return null;
    return num(m.value);
  }

  function touchMetrics(m) {
    var sec = isObj(m) && isObj(m.diagnostics) && isObj(m.diagnostics.sections) ? m.diagnostics.sections.touch : null;
    if (!isObj(sec)) return null;
    var out = {};
    ["irq_count", "irq_fired", "irq_events", "frames", "touches", "errors", "crc_errors", "short_reads",
      "timeouts", "transfers", "touch_events", "touch_down", "touch_up"].forEach(function (k) {
        out[k] = metricNumber(sec, k);
      });
    // The parser also exposes raw-only IRQ counters structurally. Metrics are
    // preferred (they carry state); the structural value is numeric-only.
    if (isObj(sec.irq_counts)) {
      ["irq_count", "irq_fired", "irq_events"].forEach(function (k) {
        if (out[k] === null && num(sec.irq_counts[k]) !== null) out[k] = sec.irq_counts[k];
      });
    }
    out.irqEnabled = null; out.irqRequested = null;
    var info = isObj(sec.irq_info) ? sec.irq_info : null;
    if (info) {
      out.irqEnabled = str(info.enabled) ? String(info.enabled).toLowerCase() : null;
      out.irqRequested = str(info.requested) ? String(info.requested).toLowerCase() : null;
    } else {
      var em = metricEntry(sec, "irq_enabled"), rm = metricEntry(sec, "irq_requested");
      if (em && VALUE_STATES[String(em.state || "")] === 1 && str(em.value)) out.irqEnabled = String(em.value).toLowerCase();
      if (rm && VALUE_STATES[String(rm.state || "")] === 1 && str(rm.value)) out.irqRequested = String(rm.value).toLowerCase();
    }
    out.coords = null;
    var cm = metricEntry(sec, "coords");
    if (cm && VALUE_STATES[String(cm.state || "")] === 1) {
      var tm = /x=(-?\d+)\s*,\s*y=(-?\d+)\D+points=(\d+)/.exec(String(cm.display !== undefined ? cm.display : cm.value || ""));
      if (tm) out.coords = { x: parseInt(tm[1], 10), y: parseInt(tm[2], 10), points: parseInt(tm[3], 10) };
    }
    out.phase = isObj(sec.touch_info) && str(sec.touch_info.state) ? sec.touch_info.state : null;
    out.classification = str(sec.classification) ? sec.classification : null;
    return out;
  }

  function watchdogMetrics(m) {
    var sec = isObj(m) && isObj(m.diagnostics) && isObj(m.diagnostics.sections) ? m.diagnostics.sections.watchdog : null;
    if (!isObj(sec)) return null;
    return {
      pings: metricNumber(sec, "pings"), last_ping_ms: metricNumber(sec, "last_ping_ms"),
      timeout_s: metricNumber(sec, "timeout_s"), timeleft_s: metricNumber(sec, "timeleft_s")
    };
  }

  function deltaNum(cur, prev) { return num(cur) !== null && num(prev) !== null ? cur - prev : null; }
  function eqObj(a, b) {
    if (!isObj(a) || !isObj(b)) return null;
    return a.x === b.x && a.y === b.y && a.points === b.points;
  }

  /*
   * step(previousState, model) -> {state, sampling, deltas}
   * Feed the returned state into the next call. A changed/missing collector
   * session discards the prior state: no delta is ever computed across
   * sessions, and the new session starts from zero with null first deltas.
   */
  function step(previousState, m) {
    var sampling = normalizeSampling(m);
    var prev = isObj(previousState) ? previousState : null;
    var sessionKey = sampling.validated && sampling.session !== null && sampling.session !== undefined ? String(sampling.session) : null;
    var same = !!(prev && prev.sessionKey && sessionKey && prev.sessionKey === sessionKey);
    var freshNow = {}, freshPrev = (prev && isObj(prev.freshNow)) ? prev.freshNow : {};
    sampling.rows.forEach(function (r) { freshNow[r.key] = r.display_freshness === "FRESH"; });
    var sourcesDelta = {};
    sampling.rows.forEach(function (r) {
      var pr = same && prev.sources && isObj(prev.sources[r.key]) ? prev.sources[r.key] : null;
      var d = {};
      COUNTER_KEYS.forEach(function (k) { d[k] = pr ? deltaNum(r[k], pr[k]) : null; });
      sourcesDelta[r.key] = d;
    });
    var curSnap = { watchdog: watchdogMetrics(m), touch: touchMetrics(m) };
    var prevSnap = same && isObj(prev.snapshot) ? prev.snapshot : null;
    var wdtLive = freshNow.WDT_DETAIL === true && (prev ? freshPrev.WDT_DETAIL === true : false);
    var touchLive = freshNow.TOUCH_DETAIL === true && (prev ? freshPrev.TOUCH_DETAIL === true : false);
    var cw = curSnap.watchdog, pw = wdtLive && prevSnap ? prevSnap.watchdog : null;
    var watchdog = {
      current: cw,
      comparable: !!(cw && pw),
      pings: cw ? cw.pings : null, previousPings: pw ? pw.pings : null,
      pingsDelta: cw && pw ? deltaNum(cw.pings, pw.pings) : null,
      lastPingMs: cw ? cw.last_ping_ms : null, previousLastPingMs: pw ? pw.last_ping_ms : null,
      lastPingChanged: cw && pw && num(cw.last_ping_ms) !== null && num(pw.last_ping_ms) !== null ? cw.last_ping_ms !== pw.last_ping_ms : null,
      timeleftDelta: cw && pw ? deltaNum(cw.timeleft_s, pw.timeleft_s) : null
    };
    var ct = curSnap.touch, pt = touchLive && prevSnap ? prevSnap.touch : null;
    var touch = { current: ct, previous: pt, comparable: !!(ct && pt) };
    if (touch.comparable) {
      ["irq_count", "irq_fired", "irq_events", "frames", "touches", "errors", "crc_errors", "short_reads", "timeouts", "transfers", "touch_events", "touch_down", "touch_up"].forEach(function (k) {
        touch[k + "Delta"] = deltaNum(ct[k], pt[k]);
      });
      touch.irqDelta = touch.irq_countDelta;
      touch.coordsChanged = ct.coords && pt.coords ? !eqObj(ct.coords, pt.coords) : null;
      touch.coords = { current: ct.coords, previous: pt.coords, changed: touch.coordsChanged };
      touch.irqEnabledChanged = ct.irqEnabled !== null && pt.irqEnabled !== null ? ct.irqEnabled !== pt.irqEnabled : null;
      touch.irqEnabled = { current: ct.irqEnabled, previous: pt.irqEnabled, changed: touch.irqEnabledChanged };
      touch.irqRequested = { current: ct.irqRequested, previous: pt.irqRequested, changed: ct.irqRequested !== null && pt.irqRequested !== null ? ct.irqRequested !== pt.irqRequested : null };
      touch.phaseChanged = ct.phase !== null && pt.phase !== null ? ct.phase !== pt.phase : null;
      touch.phase = { current: ct.phase, previous: pt.phase, changed: touch.phaseChanged };
      touch.classificationChanged = ct.classification !== null && pt.classification !== null ? ct.classification !== pt.classification : null;
      touch.classification = { current: ct.classification, previous: pt.classification, changed: touch.classificationChanged };
    } else {
      ["irq_count", "irq_fired", "irq_events", "frames", "touches", "errors", "crc_errors", "short_reads", "timeouts", "transfers", "touch_events", "touch_down", "touch_up"].forEach(function (k) { touch[k + "Delta"] = null; });
      touch.irqDelta = null;
      touch.coordsChanged = null;
      touch.phaseChanged = null;
      touch.classificationChanged = null;
      touch.irqEnabledChanged = null;
      touch.coords = { current: ct ? ct.coords : null, previous: null, changed: null };
      touch.irqEnabled = { current: ct ? ct.irqEnabled : null, previous: null, changed: null };
      touch.irqRequested = { current: ct ? ct.irqRequested : null, previous: null, changed: null };
      touch.phase = { current: ct ? ct.phase : null, previous: null, changed: null };
      touch.classification = { current: ct ? ct.classification : null, previous: null, changed: null };
    }
    var state = {
      schema: "begonia-usbdiag-live-state/1", sessionKey: sessionKey, validated: sampling.validated,
      freshNow: freshNow, sources: {}, snapshot: curSnap
    };
    sampling.rows.forEach(function (r) {
      var o = {}; COUNTER_KEYS.forEach(function (k) { o[k] = r[k]; });
      state.sources[r.key] = o;
    });
    var sessionChanged = !!(prev && prev.sessionKey && sessionKey && prev.sessionKey !== sessionKey);
    return {
      state: state, sampling: sampling,
      deltas: { comparable: same, sessionChanged: sessionChanged, reason: same ? "same_session" : (sessionChanged ? "session_changed" : "no_prior_same_session_sample"),
        sources: sourcesDelta, watchdog: watchdog, touch: touch }
    };
  }

  return {
    FRESHNESS: FRESHNESS, COUNTER_KEYS: COUNTER_KEYS, EXPECTED: EXPECTED,
    normalizeSampling: normalizeSampling, normalizeRow: normalizeRow, normalizeLastSuccess: normalizeLastSuccess,
    sectionFreshness: sectionFreshness, badgeText: badgeText, badgeClass: badgeClass, fmtAge: fmtAge,
    metricNumber: metricNumber, touchMetrics: touchMetrics, watchdogMetrics: watchdogMetrics, step: step
  };
});
