// Run: node --test tools/usb_diag_web/tests/capture_runner.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import {
  captureElapsed, missingAnchorDeadlineReached, initialManifest, planDue, finishPlan, screenProvenance, parseArgs,
  CLOCK_SKEW_TOLERANCE_S, RUNNER_VERSION
} from "../capture_runner.mjs";

const opts = { label: "unit", out: "collector-out", evidence: "evidence-out" };
const anchorAt = (epoch) => ({
  valid: true, status: "ANCHORED", basis_kind: "monotonic",
  hello_utc: new Date(epoch * 1000).toISOString(), elapsed_s: 12.345
});

test("runner version and CLI defaults are explicit", () => {
  assert.equal(RUNNER_VERSION, "1.0.2");
  const parsed = parseArgs(["--out", "x", "--evidence", "y"]);
  assert.equal(parsed.pollMs, 500);
  assert.equal(parsed.lateGraceS, 15);
  assert.equal(parsed.simulated, false);
  assert.throws(() => parseArgs(["--bogus", "x"]), /unknown argument/);
});

test("cross-host WSL monotonic epoch is rejected using local UTC elapsed", () => {
  // Regression: the original live run reported elapsed_s=732828.988 and
  // marked hello/t30/... missed because it subtracted Windows performance time
  // from WSL's CLOCK_MONOTONIC. That value is seven orders of magnitude off.
  const epoch = 1798260774.952;
  const bad = {
    valid: true, status: "ANCHORED", basis_kind: "monotonic",
    hello_utc: "2026-12-26T04:52:54.952Z", hello_mono_s: 85490.898182809,
    elapsed_s: 732828.988
  };
  assert.equal(captureElapsed(bad), null);
  // Just over five minutes after HELLO, local UTC elapsed is ~300s, not ~8.5 days.
  assert.equal(captureElapsed(bad, (epoch + 300.5) * 1000), null);
  assert.ok(Math.abs(Date.parse(bad.hello_utc) - epoch * 1000) < 1);
});

test("same-domain anchor is accepted only within clock-skew tolerance", () => {
  const epoch = 1798260774.952;
  const anchor = anchorAt(epoch);
  const at = (wallElapsed) => epoch * 1000 + wallElapsed * 1000;
  assert.equal(captureElapsed(anchor, at(12.345)), 12.345);
  assert.equal(captureElapsed(anchor, at(12.345 + CLOCK_SKEW_TOLERANCE_S - 0.01)), 12.345);
  assert.equal(captureElapsed(anchor, at(12.345 + CLOCK_SKEW_TOLERANCE_S + 0.02)), null);
  assert.equal(captureElapsed({ ...anchor, elapsed_s: -1 }, at(12.345)), null);
  assert.equal(captureElapsed({ ...anchor, elapsed_s: null }, at(12.345)), null);
  assert.equal(captureElapsed({ ...anchor, valid: false }, at(12.345)), null);
  assert.equal(captureElapsed({ ...anchor, hello_utc: "not-a-date" }, at(12.345)), null);
});

test("wall-clock basis is usable when honest and marked by the server", () => {
  const epoch = 1798260774.952;
  const anchor = { ...anchorAt(epoch), basis_kind: "utc", elapsed_s: 300.5, hello_mono_s: null };
  assert.equal(captureElapsed(anchor, (epoch + 300.5) * 1000), 300.5);
});

test("first valid HELLO anchors the schedule, not runner start", () => {
  const manifest = initialManifest(opts);
  // Runner opening two minutes late cannot recapture hello as on-time.
  assert.deepEqual(planDue(manifest.slots, 120, 15), [
    { id: "hello", kind: "missed", reason: "late_before_capture_window" },
    { id: "t30", kind: "missed", reason: "late_before_capture_window" },
    { id: "t60", kind: "captured_late" },
    { id: "t120", kind: "captured" }
  ]);
  // Old untouched checkpoints are marked missed, never given the late PNG.
  assert.equal(manifest.slots.hello.state, "pending");
});

test("on-time thresholds are monotone and every checkpoint is distinct", () => {
  const slots = initialManifest(opts).slots;
  const seen = [];
  for (const elapsed of [0.1, 29.9, 30.1, 60.1, 120.1, 300.1, 600.1]) {
    for (const action of planDue(slots, elapsed, 15)) {
      if (action.kind === "missed") { slots[action.id].state = "missed"; continue; }
      seen.push(action.id);
      assert.notEqual(slots[action.id].state, "captured");
      slots[action.id].state = action.kind;
    }
  }
  assert.deepEqual(seen, ["hello", "t30", "t60", "t120", "t300", "t600"]);
  assert.equal(slots.end.state, "pending");
  assert.equal(planDue(slots, 5000, 15).length, 0);
});

test("finished before due marks remaining missed and captures end separately", () => {
  const manifest = initialManifest(opts);
  manifest.slots.hello.state = "captured";
  manifest.slots.t30.state = "captured";
  for (const action of finishPlan(manifest.slots, 45)) manifest.slots[action.id].state = action.kind;
  assert.equal(manifest.slots.t30.state, "captured");
  assert.equal(manifest.slots.t60.state, "missed");
  assert.equal(manifest.slots.t300.state, "missed");
  assert.equal(manifest.slots.t600.state, "missed");
  assert.equal(manifest.slots.end.state, "pending");
  assert.equal(finishPlan(manifest.slots, 45).length, 0);
});

test("T+600 capture followed by experiment end are not duplicates", () => {
  const manifest = initialManifest(opts);
  for (const s of Object.values(manifest.slots)) if (s.id !== "end") s.state = "captured";
  assert.equal(manifest.slots.t600.state, "captured");
  assert.equal(manifest.slots.end.state, "pending");
  assert.deepEqual(finishPlan(manifest.slots, 600), []);
});

test("screen provenance never promotes offline or simulated data to LIVE", () => {
  assert.equal(screenProvenance({ state: "LIVE", source: { live: true, simulated: false } }), "LIVE");
  assert.equal(screenProvenance({ state: "LIVE", source: { live: true, simulated: true } }), "SIMULATED");
  assert.equal(screenProvenance({ state: "SIMULATED", source: {} }), "SIMULATED");
  assert.equal(screenProvenance({ state: "STALE", source: { simulated: false } }), "OFFLINE");
  assert.equal(screenProvenance({ state: "DISCONNECTED", source: {} }), "OFFLINE");
  assert.equal(screenProvenance({ state: "REPLAY", source: {} }), "REPLAY_ARCHIVE");
  assert.equal(screenProvenance({}), "OFFLINE");
});

test("a later transient missing anchor never turns an already-started run into no-HELLO", () => {
  const base = { startedAt: 1_000_000, now: 1_000_000 + 451_000, maxWaitMs: 120_000 };
  assert.equal(missingAnchorDeadlineReached({ ...base, anchored: true, firstAnchorAt: 1_001_000 }), false);
  assert.equal(missingAnchorDeadlineReached({ ...base, anchored: false, firstAnchorAt: 1_001_000 }), false);
  // Only a runner which has never observed an anchor can hit the initial deadline.
  assert.equal(missingAnchorDeadlineReached({ ...base, anchored: false, firstAnchorAt: null }), true);
  assert.equal(missingAnchorDeadlineReached({ ...base, now: base.startedAt + 120_000, anchored: false, firstAnchorAt: null }), false);
});
