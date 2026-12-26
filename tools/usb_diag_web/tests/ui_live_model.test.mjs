// P3-C.30 pure live-view model tests. Run: node tools/usb_diag_web/tests/ui_live_model.test.mjs
// No DOM, no network, no devices. Each refresh below is a different payload.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const LM = require("../ui_live_model.js");

let passed = 0;
function check(name, fn) { fn(); passed += 1; console.log("ok " + passed + " - " + name); }

const CMD = ["WDT_DETAIL", "REGULATOR_DETAIL", "BATTERY_DETAIL", "VBIF", "MT6360", "TOUCH_DETAIL", "ANDROID_OBS"];
function lastGood(seed) {
  return { kind: "periodic", round: 1, sample_seq: seed, attempt_seq: seed + 1,
    host_receive_utc: "2026-12-26T10:00:0" + (seed % 9) + ".000Z", host_first_rx_utc: "2026-12-26T10:00:00.000Z",
    host_last_rx_utc: "2026-12-26T10:00:01.000Z", device_timestamp_ms: 1234, started_ms: 10, ended_ms: 20,
    source: "/proc/test", present: true, errno: 0, validity: { flag: "VALID", valid: true, capture_complete: true },
    state: "complete", complete: true, assembled: true, raw: "SECRET_RAW_SHOULD_NOT_SURVIVE", decoded: { summary: { secret: "SECRET_DECODED" } },
    chunks: { secret: "SECRET_CHUNKS" }, raw_length: 123, raw_sha256: "sha_" + seed, errors: [], warnings: [] };
}
function row(cmd, i, over = {}) {
  const success = over.success_count === undefined ? 2 : over.success_count;
  return Object.assign({ key: cmd, command: cmd, interface: cmd, kind: cmd.toLowerCase(), section: "x", label: cmd,
    reported: true, enabled: cmd !== "ANDROID_OBS", state: cmd === "ANDROID_OBS" ? "disabled" : "queued",
    freshness: cmd === "ANDROID_OBS" ? "disabled" : "fresh", display_freshness: cmd === "ANDROID_OBS" ? "DISABLED" : "FRESH",
    current: cmd !== "ANDROID_OBS", tracked: cmd !== "ANDROID_OBS", usable: cmd !== "ANDROID_OBS",
    has_value: cmd !== "ANDROID_OBS", age_s: cmd === "ANDROID_OBS" ? null : 0.4 + i * 0.1,
    period_s: 5 + i, stale_after_s: 12.5 + i * 2.5, sample_seq: 2, attempt_seq: 2, attempt_count: 2, queued_count: 2,
    success_count: success, failure_count: 0, timeout_count: 0, unsupported_count: 0, write_failed_count: 0,
    invalid_sample_count: 0, cancelled_count: 0, deferred_count: 0, coalesced_count: 0,
    last_attempt_result: cmd === "ANDROID_OBS" ? null : "ok", last_attempt_success: cmd === "ANDROID_OBS" ? null : true,
    last_attempt: cmd === "ANDROID_OBS" ? null : { kind: "periodic", attempt_seq: 2, result: "ok", success: true, failure_reason: null },
    last_success_utc: cmd === "ANDROID_OBS" ? null : "2026-12-26T10:00:00.000Z",
    last_success: cmd === "ANDROID_OBS" ? null : lastGood(2), stale_reason: null }, over);
}
function metric(key, value, state = "REAL", display) {
  return { key, value, state, display: display === undefined ? String(value) : display };
}
function model(rows, sections, session = 1, extra = {}) {
  return Object.assign({ state: "SIMULATED",
    diagnostics: { sections }, sampling: { schema: "begonia-usbdiag-sampling-view/1", validated: true, available: true,
      origin: "latest_telemetry", session, enabled: true, mode: "on", finished: false, as_of_utc: "2026-12-26T10:00:00.000Z",
      sources: rows, summary: { stale: 999 }, notice: "fixture" } }, extra);
}
function rowsDefault(overrides = {}) { return CMD.map((cmd, i) => Object.assign(row(cmd, i), overrides[cmd] || {})); }
function baseSections(w, t) {
  const pts = t.points === undefined ? 1 : t.points;
  return {
    watchdog: { metrics: [metric("pings", w.pings), metric("last_ping_ms", w.lastPing), metric("timeout_s", w.timeout === undefined ? 30 : w.timeout),
      metric("timeleft_s", w.timeleft === undefined ? 7 : w.timeleft), metric("registered_count", 0)] },
    touch: { classification: t.classification || "REAL_TOUCH", irq_info: { number: "45", requested: t.requested || "yes", enabled: t.enabled || "yes" },
      touch_info: { state: t.phase || "DOWN", points: t.points === undefined ? 1 : t.points },
      metrics: [metric("irq_count", t.irq), metric("irq_fired", t.fired === undefined ? t.irq - 2 : t.fired),
        metric("irq_events", t.events === undefined ? t.irq + 1 : t.events), metric("frames", t.frames), metric("touches", t.touches),
        metric("errors", 0), metric("crc_errors", 0), metric("short_reads", 0), metric("timeouts", 0), metric("transfers", t.frames),
        metric("coords", "x=" + t.x + ", y=" + t.y + " · points=" + pts, "REAL", "x=" + t.x + ", y=" + t.y + " · points=" + pts)] }
  };
}

check("validated rows normalized in collector order; raw/decoded/chunks never enter the view model", () => {
  const rows = rowsDefault();
  rows.reverse();
  const s = LM.normalizeSampling(model(rows, baseSections({ pings: 0, lastPing: 0 }, { irq: 0, frames: 0, touches: 0, x: 1, y: 2 })));
  assert.equal(s.validated, true);
  assert.deepEqual(s.rows.map(r => r.key), CMD);
  assert.equal(s.rows[0].display_freshness, "FRESH");
  assert.equal(s.rows[6].display_freshness, "DISABLED");
  assert.equal(s.summary.total, 7);
  assert.equal(s.summary.tracked, 6);
  assert.equal(s.summary.with_value, 6);
  assert.equal(s.summary.fresh, 6);
  assert.ok(s.rows[0].fresh_until_mono_s === null && s.rows[0].invalidated_mono_s === null && s.rows[0].invalidation_reason === null);
  const dump = JSON.stringify(s);
  assert.equal(dump.includes("SECRET_RAW"), false);
  assert.equal(dump.includes("SECRET_DECODED"), false);
  assert.equal(dump.includes("SECRET_CHUNKS"), false);
  assert.equal(dump.includes("raw_sha256\":\"sha_2"), true); // digest is view metadata, not raw bytes
  const st = LM.step(null, model(rows, baseSections({ pings: 0, lastPing: 0 }, { irq: 0, frames: 0, touches: 0, x: 1, y: 2 })));
  assert.equal(JSON.stringify(st).includes("SECRET_RAW"), false);
});

check("inconsistent freshness is only downgraded, never promoted", () => {
  const rows = rowsDefault({
    WDT_DETAIL: { display_freshness: "FRESH", current: false },
    REGULATOR_DETAIL: { display_freshness: "FRESH", has_value: false, last_success: null },
    BATTERY_DETAIL: { display_freshness: "FRESH", freshness: "stale", current: true },
    VBIF: { display_freshness: "FRESH", last_success: Object.assign(lastGood(2), { assembled: false }) },
    MT6360: { display_freshness: "DISABLED", enabled: true, current: false },
    TOUCH_DETAIL: { display_freshness: "STALE", freshness: "stale", current: false, age_s: 17.8, stale_reason: "last validated sample is overdue" },
    ANDROID_OBS: { display_freshness: "FRESH", enabled: false, freshness: "disabled", current: true }
  });
  const s = LM.normalizeSampling(model(rows, {}));
  assert.deepEqual(s.rows.map(r => r.display_freshness), ["UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", "STALE", "UNKNOWN"]);
  assert.equal(s.summary.fresh, 0);
  assert.deepEqual(s.summary.stale, 1);
  assert.equal(LM.badgeText(s.rows[5]), "STALE · 17.8 s");
  assert.equal(LM.badgeText(s.rows[4]), "UNKNOWN");
  assert.equal(LM.badgeText({ display_freshness: "STALE", age_s: null }), "STALE · no successful sample yet");
  assert.equal(LM.badgeClass(s.rows[5]), "stale");
  assert.equal(LM.fmtAge(0), "0 ms");
  assert.equal(LM.fmtAge(null), "no sample");
});

check("unvalidated/missing sampling never fabricates rows or freshness", () => {
  for (const m of [{}, { sampling: { validated: false, available: true, sources: rowsDefault() } }, { sampling: { validated: true, available: false, sources: rowsDefault() } }]) {
    const s = LM.normalizeSampling(m);
    assert.equal(s.validated, false);
    assert.equal(s.available, false);
    assert.deepEqual(s.rows, []);
    assert.equal(s.summary.fresh, 0);
    assert.match(s.notice, /not shown|unavailable/i);
  }
});

check("section freshness requires every contributing member", () => {
  const mk = d => ({ display_freshness: d, freshness: d.toLowerCase(), current: d === "FRESH", enabled: d !== "DISABLED", has_value: d === "FRESH" || d === "STALE" });
  assert.equal(LM.sectionFreshness({ sample_members: [mk("FRESH"), mk("FRESH")] }), "FRESH");
  assert.equal(LM.sectionFreshness({ sample_members: [mk("FRESH"), mk("STALE")] }), "STALE");
  assert.equal(LM.sectionFreshness({ sample_members: [mk("FRESH"), mk("DISABLED")] }), "UNKNOWN");
  assert.equal(LM.sectionFreshness({ sample_members: [mk("DISABLED"), mk("DISABLED")] }), "DISABLED");
  assert.equal(LM.sectionFreshness({ sample_members: [mk("STALE"), mk("UNKNOWN")] }), "STALE");
  assert.equal(LM.sectionFreshness({ sample_members: [mk("UNKNOWN"), mk("UNKNOWN")] }), "UNKNOWN");
  assert.equal(LM.sectionFreshness({}), "UNKNOWN");
  assert.equal(LM.sectionFreshness({ sample_members: [{ display_freshness: "FRESH", freshness: "stale", current: true, enabled: true, has_value: true }] }), "UNKNOWN");
});

check("numeric zero is real; missing, errno/UNKNOWN text and null are not coerced", () => {
  const sec = { metrics: [metric("pings", 0), metric("last_ping_ms", null, "UNKNOWN"), metric("timeout_s", 30, "NOMINAL"), metric("timeleft_s", 0, "REAL"),
    metric("active", "0", "REAL"), metric("missing", null, "UNAVAILABLE"), metric("str", "online", "REAL"), metric("numstr", "0", "REAL")] };
  assert.strictEqual(LM.metricNumber(sec, "pings"), 0);
  assert.strictEqual(LM.metricNumber(sec, "last_ping_ms"), null);
  assert.strictEqual(LM.metricNumber(sec, "timeout_s"), 30);
  assert.strictEqual(LM.metricNumber(sec, "timeleft_s"), 0);
  assert.strictEqual(LM.metricNumber(sec, "active"), null);
  assert.strictEqual(LM.metricNumber(sec, "missing"), null);
  assert.strictEqual(LM.metricNumber(sec, "str"), null);
  assert.strictEqual(LM.metricNumber(sec, "numstr"), null);
  assert.strictEqual(LM.metricNumber(sec, "absent"), null);
  const m = model(rowsDefault(), { touch: { irq_info: { enabled: "no", requested: "yes" }, metrics: [metric("irq_count", 0), metric("irq_fired", 0), metric("errors", 0),
    metric("crc_errors", null, "UNAVAILABLE"), metric("coords", "x=0, y=0 · points=0", "REAL"), metric("timeouts", "-19 (-ENODEV)", "INVALID")] } });
  const t = LM.touchMetrics(m);
  assert.strictEqual(t.irq_count, 0);
  assert.strictEqual(t.errors, 0);
  assert.strictEqual(t.crc_errors, null);
  assert.strictEqual(t.timeouts, null);
  assert.deepEqual(t.coords, { x: 0, y: 0, points: 0 });
  assert.equal(t.irqEnabled, "no");
  assert.equal(t.irqRequested, "yes");
  // Raw-only IRQ counters are a fallback, but still numeric only.
  assert.strictEqual(LM.touchMetrics({ diagnostics: { sections: { touch: { irq_counts: { irq_count: 0, irq_fired: 1, irq_bogus: 2 } } } } }).irq_count, 0);
});

check("dynamic same-session deltas: WDT ping growth, Touch IRQ/frames/coords/enabled/state changes", () => {
  const mk = (w, t, sess = 1) => model(rowsDefault(), baseSections(w, t), sess);
  const m0 = mk({ pings: 45, lastPing: 1000, timeleft: 7 }, { irq: 10, fired: 8, events: 11, frames: 20, touches: 5, x: 100, y: 200, points: 1, enabled: "yes", phase: "DOWN" });
  const a = LM.step(null, m0);
  assert.equal(a.deltas.comparable, false);
  assert.equal(a.deltas.watchdog.pingsDelta, null);
  assert.equal(a.deltas.touch.irqDelta, null);
  assert.equal(a.deltas.touch.coords.changed, null);
  assert.strictEqual(a.deltas.watchdog.pings, 45);
  const m1 = mk({ pings: 48, lastPing: 1010, timeleft: 4 }, { irq: 13, fired: 10, events: 14, frames: 23, touches: 7, x: 105, y: 210, points: 1, enabled: "no", phase: "MOVE" });
  const b = LM.step(a.state, m1);
  assert.equal(b.deltas.comparable, true);
  assert.equal(b.deltas.sessionChanged, false);
  assert.equal(b.deltas.reason, "same_session");
  assert.deepEqual({ cur: b.deltas.watchdog.pings, prev: b.deltas.watchdog.previousPings, d: b.deltas.watchdog.pingsDelta, changed: b.deltas.watchdog.lastPingChanged, tl: b.deltas.watchdog.timeleftDelta },
    { cur: 48, prev: 45, d: 3, changed: true, tl: -3 });
  assert.equal(b.deltas.sources.WDT_DETAIL.sample_seq, 0); // fresh report has same seq in this fixture
  assert.equal(b.deltas.touch.irqDelta, 3);
  assert.equal(b.deltas.touch.irq_countDelta, 3);
  assert.equal(b.deltas.touch.irq_firedDelta, 2);
  assert.equal(b.deltas.touch.irq_eventsDelta, 3);
  assert.equal(b.deltas.touch.framesDelta, 3);
  assert.equal(b.deltas.touch.touchesDelta, 2);
  assert.equal(b.deltas.touch.coordsChanged, true);
  assert.deepEqual(b.deltas.touch.coords.previous, { x: 100, y: 200, points: 1 });
  assert.deepEqual(b.deltas.touch.coords.current, { x: 105, y: 210, points: 1 });
  assert.equal(b.deltas.touch.irqEnabledChanged, true);
  assert.deepEqual([b.deltas.touch.irqEnabled.previous, b.deltas.touch.irqEnabled.current], ["yes", "no"]);
  assert.equal(b.deltas.touch.irqRequested.changed, false);
  assert.equal(b.deltas.touch.phaseChanged, true);
  assert.equal(b.deltas.touch.phase.current, "MOVE");
  assert.equal(b.deltas.touch.classificationChanged, false);
});

check("stale snapshot breaks derived deltas; recovery requires two FRESH samples; numeric zero deltas survive", () => {
  const mk = (w, t, over = {}) => model(rowsDefault({ TOUCH_DETAIL: over }), baseSections(w, t));
  const a = LM.step(null, mk({ pings: 0, lastPing: 0, timeleft: 0 }, { irq: 0, frames: 0, touches: 0, x: 0, y: 0, points: 0 }));
  const b = LM.step(a.state, mk({ pings: 2, lastPing: 5, timeleft: 0 }, { irq: 3, frames: 4, touches: 1, x: 5, y: 6, points: 1 }));
  assert.equal(b.deltas.watchdog.pingsDelta, 2);
  assert.equal(b.deltas.touch.irqDelta, 3);
  assert.equal(b.deltas.touch.coordsChanged, true);
  assert.equal(b.deltas.watchdog.previousPings, 0, "numeric zero baseline is preserved");
  // A stale TOUCH row may carry newer-looking historical values; no derived delta is allowed.
  const stale = mk({ pings: 4, lastPing: 9, timeleft: 0 }, { irq: 99, frames: 88, touches: 77, x: 999, y: 999, points: 1 },
    { display_freshness: "STALE", freshness: "stale", current: false, age_s: 20, stale_reason: "last validated sample is overdue" });
  const c = LM.step(b.state, stale);
  assert.equal(c.deltas.comparable, true); // session is still comparable for source counters
  assert.equal(c.deltas.watchdog.pingsDelta, 2); // 2 -> 4 WDT still fresh
  assert.equal(c.deltas.touch.irqDelta, null);
  assert.equal(c.deltas.touch.coordsChanged, null);
  assert.equal(c.sampling.rows.find(r => r.key === "TOUCH_DETAIL").display_freshness, "STALE");
  // Next fresh touch is baseline again because previous refresh was not FRESH.
  const recovered = mk({ pings: 5, lastPing: 12, timeleft: 0 }, { irq: 101, frames: 90, touches: 78, x: 1000, y: 1001, points: 1 });
  const d = LM.step(c.state, recovered);
  assert.equal(d.deltas.touch.irqDelta, null);
  assert.equal(d.deltas.touch.coordsChanged, null);
  assert.equal(d.deltas.watchdog.pingsDelta, 1);
  const next = mk({ pings: 6, lastPing: 15, timeleft: 0 }, { irq: 102, frames: 91, touches: 78, x: 1000, y: 1001, points: 1 });
  const e = LM.step(d.state, next);
  assert.equal(e.deltas.touch.irqDelta, 1);
  assert.equal(e.deltas.touch.coordsChanged, false);
  assert.equal(e.deltas.touch.irqEnabled.changed, false);
});

check("new session clears prior live state; first zero-valued sample is not a delta from old session", () => {
  const mk = (pings, irq, x, session) => model(rowsDefault(), baseSections({ pings, lastPing: 1000 + pings, timeleft: 3 }, { irq, frames: 2, touches: 1, x, y: 20 }), session);
  const a = LM.step(null, mk(57, 45, 490, 1));
  const b = LM.step(a.state, mk(60, 48, 495, 1));
  assert.equal(b.deltas.watchdog.pingsDelta, 3);
  assert.equal(b.deltas.touch.irqDelta, 3);
  const c = LM.step(b.state, mk(0, 0, 0, 2));
  assert.equal(c.sampling.session, 2);
  assert.equal(c.state.sessionKey, "2");
  assert.equal(c.deltas.sessionChanged, true);
  assert.equal(c.deltas.comparable, false);
  assert.equal(c.deltas.watchdog.pingsDelta, null);
  assert.equal(c.deltas.touch.irqDelta, null);
  assert.equal(c.deltas.touch.coordsChanged, null);
  assert.equal(c.deltas.touch.irqEnabled.changed, null);
  assert.equal(c.state.snapshot.watchdog.pings, 0);
  assert.strictEqual(c.state.snapshot.touch.irq_count, 0);
  const d = LM.step(c.state, mk(1, 2, 7, 2));
  assert.equal(d.deltas.comparable, true);
  assert.equal(d.deltas.watchdog.pingsDelta, 1);
  assert.equal(d.deltas.touch.irqDelta, 2);
  assert.equal(d.deltas.touch.coordsChanged, true);
  // Missing session is never assumed equal to the prior session.
  const missing = mk(9, 9, 9, null);
  const e = LM.step(d.state, missing);
  assert.equal(e.deltas.comparable, false);
  assert.equal(e.deltas.watchdog.pingsDelta, null);
});

console.log("PASS " + passed + " ui_live_model tests");
