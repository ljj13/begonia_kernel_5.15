#!/usr/bin/env node
// Dependency-free evidence runner for the begonia read-only dashboard.
// Node >= 22 (native WebSocket + fetch). It drives a real Chrome/Edge through
// CDP, never paints a PNG itself: bytes come from Page.captureScreenshot.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import crypto from "node:crypto";
import { spawn } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

export const RUNNER_VERSION = "1.0.3";
// Monotonic clocks have unrelated epochs on Windows, WSL and separate boots.
// An elapsed reading is usable only when it also agrees with the HELLO's UTC
// wall time as observed by this runner. Five seconds allows normal polling,
// round-trip and sub-second cross-host time-sync jitter.
export const CLOCK_SKEW_TOLERANCE_S = 5;
export const MANIFEST_SCHEMA = "begonia-usbdiag-capture-manifest/1";
export const ARTIFACT_SCHEMA = "begonia-usbdiag-capture-artifact/1";
export const MILESTONES = [
  { id: "hello", offset_s: 0, label: "first valid HELLO" },
  { id: "t30", offset_s: 30, label: "T+30s" },
  { id: "t60", offset_s: 60, label: "T+60s" },
  { id: "t120", offset_s: 120, label: "T+120s" },
  { id: "t300", offset_s: 300, label: "T+300s" },
  { id: "t600", offset_s: 600, label: "T+600s" },
  { id: "end", offset_s: null, label: "experiment end" }
];

const here = path.dirname(fileURLToPath(import.meta.url));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const nowUtc = () => new Date().toISOString();
const round3 = (n) => Math.round(Number(n) * 1000) / 1000;
const sha256 = (data) => crypto.createHash("sha256").update(data).digest("hex");

export function parseArgs(argv) {
  const out = {
    out: null, evidence: null, chrome: null, serverUrl: null, python: process.env.PYTHON || "python",
    width: 1600, height: 1100, pollMs: 500, lateGraceS: 15, maxWaitHelloS: 120,
    maxDurationS: 720, label: process.env.USB_DIAG_CAPTURE_LABEL || "capture",
    simulated: false, replay: false, keepBrowser: false, help: false
  };
  const keymap = {
    "--out": ["out", String], "--evidence": ["evidence", String], "--chrome": ["chrome", String],
    "--server-url": ["serverUrl", String], "--python": ["python", String],
    "--width": ["width", Number], "--height": ["height", Number], "--poll-ms": ["pollMs", Number],
    "--late-grace-s": ["lateGraceS", Number], "--max-wait-hello-s": ["maxWaitHelloS", Number],
    "--max-duration-s": ["maxDurationS", Number], "--label": ["label", String]
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--help" || arg === "-h") { out.help = true; continue; }
    if (arg === "--simulated") { out.simulated = true; continue; }
    if (arg === "--replay") { out.replay = true; continue; }
    if (arg === "--keep-browser-data") { out.keepBrowser = true; continue; }
    const spec = keymap[arg];
    if (!spec) throw new Error("unknown argument: " + arg);
    if (i + 1 >= argv.length) throw new Error("missing value for " + arg);
    const value = spec[1](argv[++i]);
    if (spec[1] === Number && !Number.isFinite(value)) throw new Error("not a number for " + arg);
    out[spec[0]] = value;
  }
  if (out.width < 800 || out.width > 3840 || out.height < 600 || out.height > 3000) {
    throw new Error("viewport must be between 800..3840 wide and 600..3000 tall");
  }
  if (out.pollMs < 100 || out.lateGraceS < 0 || out.maxWaitHelloS <= 0 || out.maxDurationS < 30) {
    throw new Error("invalid polling, grace or deadline value");
  }
  return out;
}

export function usage() {
  return [
    "Usage: node tools/usb_diag_web/capture_runner.mjs --out <collector-dir> --evidence <dir> [options]",
    "",
    "Spawns the production Python dashboard on loopback, opens it in real headless Chrome/Edge",
    "and saves real PNG screenshots plus the exact /api/status model rendered at that moment.",
    "",
    "Required: --out <collector output directory> --evidence <evidence output directory>",
    "Options:",
    "  --chrome <exe>             Chrome/Edge executable (auto-detected on Windows if omitted)",
    "  --python <exe>             Python interpreter for server.py (default: python)",
    "  --server-url <url>         attach to an already-running loopback dashboard instead of spawning",
    "  --simulated                pass --simulated to server.py (fixture only; labels SIMULATED)",
    "  --replay                   pass --replay to server.py (archived capture)",
    "  --width / --height         viewport CSS pixels (default 1600 x 1100); PNG is full page",
    "  --label <name>             output file prefix (default capture)",
    "  --late-grace-s <n>         lateness before a slot is labelled captured_late/missed (15)",
    "  --poll-ms <n>              API/progress polling interval (500)",
    "  --max-wait-hello-s <n>     initial no-anchor deadline from runner start (120)",
    "  --max-duration-s <n>       final safety deadline from anchor, for live runs (720)",
    "  --keep-browser-data        keep temporary Chrome profile for diagnostics",
    "Schedule: first valid HELLO, T+30/60/120/300/600s, end. Always rerun the same command",
    "with the same --evidence directory to resume; captured/missed slots never duplicate.",
    "Slots already past by more than --late-grace-s: only the newest due slot is captured as",
    "captured_late at its actual offset; older ones are recorded missed. End is distinct from t600."
  ].join("\n");
}

export function screenProvenance(m) {
  const src = (m && m.source) || {};
  const state = String((m && m.state) || "NO_DATA").toUpperCase();
  if (state === "SIMULATED" || src.simulated === true) return "SIMULATED";
  if (state === "REPLAY") return "REPLAY_ARCHIVE";
  if (state === "LIVE" && src.live === true && src.simulated !== true) return "LIVE";
  return "OFFLINE";
}

/**
 * Return the server's anchored elapsed time only if it is consistent with the
 * runner's own UTC wall clock for that same accepted HELLO. A raw monotonic
 * difference from another host (or another boot) returns null, never a slot.
 */
export function captureElapsed(anchor, nowMs = Date.now(), toleranceS = CLOCK_SKEW_TOLERANCE_S) {
  if (!anchor || anchor.valid !== true || anchor.status !== "ANCHORED") return null;
  const helloMs = Date.parse(anchor.hello_utc);
  const reported = anchor.elapsed_s === null || anchor.elapsed_s === undefined ? NaN : Number(anchor.elapsed_s);
  if (!Number.isFinite(helloMs) || !Number.isFinite(reported) || reported < -0.001) return null;
  if (!Number.isFinite(Number(nowMs)) || !Number.isFinite(Number(toleranceS)) || toleranceS < 0) return null;
  const wallElapsed = Math.max(0, (nowMs - helloMs) / 1000);
  if (Math.abs(reported - wallElapsed) > toleranceS) return null;
  return round3(Math.max(0, reported));
}

/**
 * The no-hello deadline applies only until the first accepted anchor is seen.
 * A later transient unavailability of /api/status must not be mistaken for a
 * run that never started, nor permanently mark future slots missed.
 */
export function missingAnchorDeadlineReached({ anchored, firstAnchorAt, startedAt, now, maxWaitMs }) {
  if (anchored || firstAnchorAt !== null) return false;
  return Number(now) - Number(startedAt) > Number(maxWaitMs);
}

export function initialManifest(opts) {
  const slots = {};
  for (const ms of MILESTONES) {
    slots[ms.id] = { id: ms.id, label: ms.label, scheduled_offset_s: ms.offset_s, state: "pending" };
  }
  return {
    schema: MANIFEST_SCHEMA, runner_version: RUNNER_VERSION, created_utc: nowUtc(), updated_utc: nowUtc(),
    label: opts.label, anchor: null, provenance: null, collector_state: null,
    slots, captures: [], events: [], out_dir: path.resolve(opts.out), evidence_dir: path.resolve(opts.evidence)
  };
}

/** Pure planner. A late due slot never masquerades as its nominal checkpoint. */
export function planDue(slots, elapsedS, graceS = 15) {
  if (!Number.isFinite(elapsedS)) return [];
  const due = [];
  for (const ms of MILESTONES) {
    if (ms.offset_s === null) continue;
    const slot = slots[ms.id];
    if (!slot || slot.state !== "pending") continue;
    if (elapsedS + 0.25 >= ms.offset_s) due.push(slot);
  }
  const late = due.filter((s) => elapsedS - s.scheduled_offset_s > graceS);
  const lateKeep = late.length ? late[late.length - 1] : null;
  const actions = [];
  for (const s of due) {
    if (late.includes(s) && s !== lateKeep) actions.push({ id: s.id, kind: "missed", reason: "late_before_capture_window" });
    else actions.push({ id: s.id, kind: s === lateKeep ? "captured_late" : "captured" });
  }
  return actions;
}

export function finishPlan(slots, elapsedS) {
  const actions = [];
  for (const ms of MILESTONES) {
    if (ms.offset_s === null) continue;
    const slot = slots[ms.id];
    if (slot && slot.state === "pending") actions.push({ id: slot.id, kind: "missed", reason: "experiment_finished_before_due" });
  }
  return actions;
}

function atomicWrite(file, data) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = file + ".tmp-" + process.pid + "-" + Date.now();
  fs.writeFileSync(tmp, data);
  fs.renameSync(tmp, file);
}

function saveManifest(manifest, dir) {
  manifest.updated_utc = nowUtc();
  atomicWrite(path.join(dir, "capture-manifest.json"), JSON.stringify(manifest, null, 2) + "\n");
}

function recordEvent(manifest, kind, data, dir) {
  manifest.events.push({ utc: nowUtc(), kind, ...data });
  if (manifest.events.length > 500) manifest.events = manifest.events.slice(-500);
  saveManifest(manifest, dir);
}

function detectChrome(explicit) {
  const candidates = [
    explicit, process.env.CHROME_PATH,
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
    "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser"
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  throw new Error("Chrome/Edge not found; pass --chrome <absolute executable path>");
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const port = server.address().port;
      server.close((err) => err ? reject(err) : resolve(port));
    });
  });
}

function spawnLogged(exe, args, stderrRing) {
  const child = spawn(exe, args, { windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  const capture = (chunk) => {
    for (const line of chunk.toString("utf8").split(/\r?\n/)) {
      if (!line.trim()) continue;
      stderrRing.push(line.slice(0, 500));
      if (stderrRing.length > 20) stderrRing.shift();
    }
  };
  child.stdout.on("data", capture);
  child.stderr.on("data", capture);
  child.on("error", (err) => stderrRing.push(String(err)));
  return child;
}

async function waitHttp(url, timeoutMs, predicate = (r) => r.ok) {
  const until = Date.now() + timeoutMs;
  let last = "no response";
  while (Date.now() < until) {
    try {
      const response = await fetch(url, { cache: "no-store" });
      if (predicate(response)) return response;
      last = "HTTP " + response.status;
    } catch (err) { last = String(err.message || err); }
    await sleep(150);
  }
  throw new Error("timed out waiting for " + url + ": " + last);
}

class Cdp {
  constructor(ws) {
    this.ws = ws;
    this.next = 1;
    this.pending = new Map();
    this.closed = false;
    this.closeReason = null;
    ws.addEventListener("message", (event) => {
      let message;
      try { message = JSON.parse(typeof event.data === "string" ? event.data : Buffer.from(event.data).toString("utf8")); }
      catch { return; }
      if (!message.id) return;
      const waiter = this.pending.get(message.id);
      if (!waiter) return;
      this.pending.delete(message.id);
      clearTimeout(waiter.timer);
      if (message.error) waiter.reject(new Error(waiter.method + ": " + (message.error.message || JSON.stringify(message.error))));
      else waiter.resolve(message.result || {});
    });
    ws.addEventListener("close", () => {
      this.closed = true;
      this.closeReason = "CDP socket closed (browser page exited or was closed)";
      for (const waiter of this.pending.values()) { clearTimeout(waiter.timer); waiter.reject(new Error(this.closeReason)); }
      this.pending.clear();
    });
    ws.addEventListener("error", () => { this.closeReason = "CDP socket error"; });
  }
  static async connect(url) {
    const ws = new WebSocket(url);
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("CDP WebSocket connect timeout")), 10000);
      ws.addEventListener("open", () => { clearTimeout(timer); resolve(); }, { once: true });
      ws.addEventListener("error", () => { clearTimeout(timer); reject(new Error("CDP WebSocket connection failed")); }, { once: true });
    });
    return new Cdp(ws);
  }
  send(method, params = {}, timeoutMs = 120000) {
    if (this.closed) return Promise.reject(new Error(this.closeReason || "CDP closed"));
    return new Promise((resolve, reject) => {
      const id = this.next++;
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error("CDP timeout: " + method)); }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer, method });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression, awaitPromise = false) {
    const result = await this.send("Runtime.evaluate", { expression, awaitPromise, returnByValue: true });
    if (result.exceptionDetails) {
      throw new Error("page evaluation failed: " + (result.exceptionDetails.exception?.description || result.exceptionDetails.text || expression));
    }
    return result.result?.value;
  }
  close() {
    try { if (!this.closed) this.ws.close(); } catch { /* already gone */ }
  }
}

class EvidenceSession {
  constructor(opts, manifest, evidenceDir) {
    this.opts = opts;
    this.manifest = manifest;
    this.dir = evidenceDir;
    this.clockIssue = null;
  }
  updateModel(m) {
    const anchor = m && m.capture_clock;
    if (anchor && anchor.valid === true && anchor.status === "ANCHORED" && captureElapsed(anchor) !== null) {
      if (!this.manifest.anchor) {
        this.manifest.anchor = JSON.parse(JSON.stringify(anchor));
        recordEvent(this.manifest, "anchor_observed", { hello_utc: anchor.hello_utc, basis: anchor.basis_kind }, this.dir);
      }
      if (!this.manifest.run_label) {
        const stamp = String(anchor.hello_utc || nowUtc()).replace(/[^0-9A-Za-z]+/g, "").slice(0, 20);
        this.manifest.run_label = `${this.opts.label}-${stamp || "hello"}`;
      }
    }
    this.manifest.provenance = screenProvenance(m);
    this.manifest.collector_state = m && m.state || "NO_DATA";
  }
  markMissed(id, reason, elapsedS) {
    const slot = this.manifest.slots[id];
    if (!slot || slot.state !== "pending") return;
    slot.state = "missed";
    slot.reason = reason;
    slot.actual_offset_s = Number.isFinite(elapsedS) ? round3(elapsedS) : null;
    slot.decided_utc = nowUtc();
    recordEvent(this.manifest, "slot_missed", { slot: id, reason, actual_offset_s: slot.actual_offset_s }, this.dir);
  }
  async capture(cdp, m, id, kind) {
    const slot = this.manifest.slots[id];
    if (!slot || (slot.state !== "pending" && !(slot.state === "captured" && !fs.existsSync(path.join(this.dir, slot.json || "missing"))))) return null;
    if (slot.state === "captured" && slot.json && fs.existsSync(path.join(this.dir, slot.json))) return null;
    const runLabel = this.manifest.run_label || `${this.opts.label}-${Date.now()}`;
    this.manifest.run_label = runLabel;
    const evidence = this.manifest.provenance || screenProvenance(m);
    // Pull the final same-origin status + apply it to the DOM while polling is paused.
    const live = await cdp.evaluate("window.__usbdiagFreeze && window.__usbdiagFreeze()");
    if (live !== true) throw new Error("dashboard page did not expose its read-only capture hook");
    let model;
    try {
      await cdp.evaluate("window.__usbdiagRefreshNow()", true);
      model = await cdp.evaluate("window.__usbdiagModel");
      if (!model || typeof model !== "object" || !model.schema) throw new Error("no rendered /api/status model available");
      const layout = await cdp.send("Page.getLayoutMetrics");
      const size = layout.cssContentSize || layout.contentSize;
      const width = Math.ceil(size.width), height = Math.ceil(size.height);
      if (!(width >= 1 && height >= 1 && width <= 10000 && height <= 30000)) throw new Error(`unexpected full-page size ${width}x${height}`);
      const shot = await cdp.send("Page.captureScreenshot", {
        format: "png", fromSurface: true, captureBeyondViewport: true,
        clip: { x: 0, y: 0, width, height, scale: 1 }
      }, 120000);
      const png = Buffer.from(shot.data, "base64");
      const signature = "89504e470d0a1a0a";
      if (png.length < 33 || png.subarray(0, 8).toString("hex") !== signature || png.subarray(12, 16).toString("ascii") !== "IHDR") {
        throw new Error("Page.captureScreenshot did not return a PNG");
      }
      const pngWidth = png.readUInt32BE(16), pngHeight = png.readUInt32BE(20);
      if (pngWidth !== width || pngHeight !== height) throw new Error(`PNG dimensions ${pngWidth}x${pngHeight} differ from requested ${width}x${height}`);
      const stamp = nowUtc();
      const actual = captureElapsed(model.capture_clock, Date.parse(stamp));
      // A background poll may overlap a transiently unavailable or invalid
      // clock. Do not persist a PNG as a valid checkpoint in that case; leave
      // the pending slot eligible and retry on the next poll.
      if (actual === null) return null;
      const wallOffset = round3(Math.max(0, (Date.parse(stamp) - Date.parse(model.capture_clock.hello_utc)) / 1000));
      const scheduled = slot.scheduled_offset_s;
      const lateness = scheduled === null ? 0 : Math.max(0, round3(actual - scheduled));
      const filename = `${runLabel}__${id}`;
      const pngRel = filename + ".png", jsonRel = filename + ".json";
      const pngPath = path.join(this.dir, pngRel), jsonPath = path.join(this.dir, jsonRel);
      atomicWrite(pngPath, png);
      const pageInfo = await cdp.evaluate("({url:location.href,title:document.title})");
      const artifact = {
        schema: ARTIFACT_SCHEMA, runner_version: RUNNER_VERSION, milestone: id, milestone_label: slot.label,
        scheduled_offset_s: scheduled, actual_offset_s: actual, lateness_s: lateness,
        timeliness: kind, capture_utc: stamp,
        provenance: screenProvenance(model), simulated: screenProvenance(model) === "SIMULATED",
        basis: model.capture_clock?.basis_kind || null, capture_clock: model.capture_clock || null,
        clock_check: { basis: model.capture_clock?.basis_kind || null, reported_elapsed_s: actual,
                       runner_wall_elapsed_s: wallOffset, tolerance_s: CLOCK_SKEW_TOLERANCE_S, agrees: true },
        status: model, screenshot: {
          file: pngRel, media_type: "image/png", width: pngWidth, height: pngHeight, bytes: png.length, sha256: sha256(png)
        }, page: { ...pageInfo, viewport_css: { width: this.opts.width, height: this.opts.height }, full_page: true }
      };
      atomicWrite(jsonPath, JSON.stringify(artifact, null, 2) + "\n");
      const previous = slot.state === "captured" ? "repaired_missing_json" : null;
      Object.assign(slot, {
        state: kind, scheduled_offset_s: scheduled, actual_offset_s: actual, lateness_s: lateness,
        capture_utc: stamp, provenance: artifact.provenance, png: pngRel, json: jsonRel,
        width: pngWidth, height: pngHeight, sha256_png: artifact.screenshot.sha256, ...(previous ? { repaired: previous } : {})
      });
      delete slot.reason;
      this.manifest.captures.push({ milestone: id, timeliness: kind, actual_offset_s: actual, capture_utc: stamp, provenance: artifact.provenance, png: pngRel, json: jsonRel });
      saveManifest(this.manifest, this.dir);
      return artifact;
    } finally {
      try { await cdp.evaluate("window.__usbdiagResume && window.__usbdiagResume()"); } catch { /* closing browser: no resume needed */ }
    }
  }
}

async function main(argv = process.argv.slice(2)) {
  const opts = parseArgs(argv);
  if (opts.help) { process.stdout.write(usage() + "\n"); return 0; }
  if (!opts.out || !opts.evidence) { process.stderr.write(usage() + "\n"); return 2; }
  if (!fs.existsSync(opts.out) || !fs.statSync(opts.out).isDirectory()) {
    process.stderr.write("collector output directory does not exist: " + path.resolve(opts.out) + "\n"); return 2;
  }
  const evidenceDir = path.resolve(opts.evidence);
  fs.mkdirSync(evidenceDir, { recursive: true });
  const manifestPath = path.join(evidenceDir, "capture-manifest.json");
  let manifest;
  if (fs.existsSync(manifestPath)) {
    manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
    if (manifest.schema !== MANIFEST_SCHEMA) throw new Error("unrecognized capture manifest schema");
    if (path.resolve(manifest.out_dir).toLowerCase() !== path.resolve(opts.out).toLowerCase()) {
      throw new Error("evidence directory belongs to a different collector out dir; use a fresh --evidence dir");
    }
    manifest.label = manifest.label || opts.label;
  } else manifest = initialManifest(opts);
  manifest.runner = { version: RUNNER_VERSION, node: process.version, platform: process.platform };
  if (!manifest.run_label) manifest.run_label = null;
  const session = new EvidenceSession(opts, manifest, evidenceDir);
  const stderrRing = [];
  let serverChild = null, chromeChild = null, chromeDir = null, cdp = null, exitCode = 3;
  let stopSignal = false;
  const onSignal = () => { stopSignal = true; if (chromeChild) { try { chromeChild.kill(); } catch { /* gone */ } } };
  process.once("SIGINT", onSignal); process.once("SIGTERM", onSignal);
  try {
    fs.accessSync(opts.out, fs.constants.R_OK);
    recordEvent(manifest, "runner_started", { simulated_flag: opts.simulated, server_url: opts.serverUrl ? "attached" : "spawned" }, evidenceDir);
    let serverUrl = opts.serverUrl ? opts.serverUrl.replace(/\/+$/, "") : null;
    if (serverUrl) {
      if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(serverUrl)) throw new Error("--server-url must be a loopback http://127.0.0.1:<port> URL");
      await waitHttp(serverUrl + "/api/health", 10000);
    } else {
      const port = await freePort();
      // One-second sampling makes a full evidence-rich page refresh
      // sustainable. Captures explicitly wait for a fresh forced render.
      const serverArgs = [path.join(here, "server.py"), "--out", path.resolve(opts.out), "--port", String(port), "--poll-ms", "1000"];
      if (opts.simulated) serverArgs.push("--simulated");
      if (opts.replay) serverArgs.push("--replay");
      serverChild = spawnLogged(opts.python, serverArgs, stderrRing);
      serverUrl = `http://127.0.0.1:${port}`;
      await waitHttp(serverUrl + "/api/health", 20000);
    }
    manifest.server_url = serverUrl;
    const browser = detectChrome(opts.chrome);
    const debugPort = await freePort();
    chromeDir = fs.mkdtempSync(path.join(os.tmpdir(), "begonia-dashboard-capture-"));
    const browserArgs = [
      "--headless=new", `--remote-debugging-port=${debugPort}`, "--remote-allow-origins=*",
      `--user-data-dir=${chromeDir}`, "--no-first-run", "--no-default-browser-check", "--disable-gpu",
      "--disable-background-networking", "--disable-component-update", "--disable-extensions", "--disable-sync",
      "--hide-scrollbars", "--force-device-scale-factor=1", `--window-size=${opts.width},${opts.height}`, "about:blank"
    ];
    chromeChild = spawnLogged(browser, browserArgs, stderrRing);
    let targets;
    await waitHttp(`http://127.0.0.1:${debugPort}/json/version`, 20000);
    const deadline = Date.now() + 20000;
    for (;;) {
      try {
        const response = await fetch(`http://127.0.0.1:${debugPort}/json/list`);
        targets = await response.json();
        if (Array.isArray(targets) && targets.some((t) => t.type === "page" && t.webSocketDebuggerUrl)) break;
      } catch { /* browser still starting */ }
      if (Date.now() > deadline) throw new Error("Chrome did not expose a page target");
      await sleep(150);
    }
    const target = targets.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
    cdp = await Cdp.connect(target.webSocketDebuggerUrl);
    await cdp.send("Page.enable"); await cdp.send("Runtime.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: opts.width, height: opts.height, deviceScaleFactor: 1, mobile: false });
    await cdp.send("Page.navigate", { url: serverUrl + "/" });
    const hookDeadline = Date.now() + 20000;
    for (;;) {
      const ready = await cdp.evaluate("document.readyState === 'complete' && typeof window.__usbdiagRefreshNow === 'function' && !!window.__usbdiagModel").catch(() => false);
      if (ready === true) break;
      if (cdp.closed) throw new Error(cdp.closeReason || "page closed during load");
      if (Date.now() > hookDeadline) throw new Error("dashboard page did not load its read-only capture hook");
      await sleep(150);
    }
    const browserVersion = await cdp.evaluate("navigator.userAgent").catch(() => "unknown");
    manifest.browser = { executable: browser, user_agent: browserVersion, headless: true, cdp: "Page.captureScreenshot" };
    manifest.evidence_dir = evidenceDir;
    saveManifest(manifest, evidenceDir);
    process.stdout.write(`capture: ${browser} -> ${serverUrl}\n`);
    const started = Date.now();
    let firstAnchorAt = null;
    let anchorLog = null;
    for (;;) {
      if (stopSignal) {
        recordEvent(manifest, "runner_stopped", { reason: "signal_before_experiment_end" }, evidenceDir);
        exitCode = 4; break;
      }
      if (cdp.closed) throw new Error(cdp.closeReason || "browser page closed");
      let m;
      try {
        await cdp.evaluate("window.__usbdiagResume && window.__usbdiagResume()");
        await cdp.evaluate("window.__usbdiagRefreshNow()", true);
        m = await cdp.evaluate("window.__usbdiagModel");
      } catch (err) {
        if (cdp.closed) throw new Error("browser page closed while refreshing: " + (err.message || err));
        throw err;
      }
      if (!m || typeof m !== "object") throw new Error("dashboard did not return a model");
      session.updateModel(m);
      const anchor = m.capture_clock;
      const elapsed = captureElapsed(anchor, Date.now());
      const anchored = elapsed !== null;
      if (!anchored && anchor && anchor.valid === true && anchor.status === "ANCHORED") {
        const issue = `${anchor.basis_kind || "unknown"}:${anchor.elapsed_s}`;
        if (session.clockIssue !== issue) {
          session.clockIssue = issue;
          recordEvent(manifest, "anchor_clock_rejected", {
            reason: "server elapsed disagrees with runner UTC wall elapsed for the same HELLO",
            hello_utc: anchor.hello_utc, server_elapsed_s: anchor.elapsed_s,
            runner_wall_elapsed_s: round3((Date.now() - Date.parse(anchor.hello_utc)) / 1000),
            basis_kind: anchor.basis_kind || null, tolerance_s: CLOCK_SKEW_TOLERANCE_S
          }, evidenceDir);
          process.stderr.write("capture: rejected incompatible capture clock (" + issue + ")\n");
        }
      }
      if (anchored && firstAnchorAt === null) {
        firstAnchorAt = Date.now();
        anchorLog = { hello_utc: anchor.hello_utc, elapsed_s: anchor.elapsed_s, basis: anchor.basis_kind };
        process.stdout.write(`capture: anchored first valid HELLO ${anchor.hello_utc} (${anchor.basis_kind})\n`);
      }
      if (!anchored && firstAnchorAt !== null) {
        if (session.clockIssue !== "anchor-unavailable-after-first-hello") {
          session.clockIssue = "anchor-unavailable-after-first-hello";
          recordEvent(manifest, "anchor_unavailable_after_first_anchor", {
            action: "keep pending slots; wait for a valid same-domain anchor",
          }, evidenceDir);
        }
      } else if (missingAnchorDeadlineReached({
        anchored, firstAnchorAt, startedAt: started, now: Date.now(), maxWaitMs: opts.maxWaitHelloS * 1000,
      })) {
        for (const ms of MILESTONES) session.markMissed(ms.id, "no_valid_hello_anchor_before_deadline", null);
        recordEvent(manifest, "runner_deadline", { reason: "no_valid_hello_anchor" }, evidenceDir);
        exitCode = 2; break;
      }
      const finished = m.experiment_finished === true;
      let progress = false;
      for (const action of planDue(manifest.slots, elapsed, opts.lateGraceS)) {
        if (action.kind === "missed") {
          session.markMissed(action.id, action.reason, elapsed);
          process.stdout.write(`capture: ${action.id} missed (${action.reason}) at +${round3(elapsed)}s\n`);
          continue;
        }
        const artifact = await session.capture(cdp, m, action.id, action.kind);
        if (artifact) process.stdout.write(`capture: ${action.id} ${artifact.timeliness} +${artifact.actual_offset_s}s ${artifact.screenshot.width}x${artifact.screenshot.height} ${artifact.provenance} -> ${artifact.screenshot.file}\n`);
        progress = Boolean(artifact);
      }
      if (finished) {
        for (const action of finishPlan(manifest.slots, elapsed)) session.markMissed(action.id, action.reason, elapsed);
        if (manifest.slots.end.state === "pending") {
          const end = await session.capture(cdp, m, "end", "end");
          if (end) process.stdout.write(`capture: end +${end.actual_offset_s}s ${end.screenshot.width}x${end.screenshot.height} ${end.provenance} -> ${end.screenshot.file}\n`);
        }
        if (manifest.slots.end.state === "end") {
          recordEvent(manifest, "experiment_finished", { offset_s: elapsed, exit_reason: m.finish_reason || null }, evidenceDir);
          exitCode = 0; break;
        }
      }
      if (anchored && firstAnchorAt !== null && Date.now() - firstAnchorAt > opts.maxDurationS * 1000) {
        for (const action of finishPlan(manifest.slots, elapsed)) session.markMissed(action.id, "runner_deadline_before_due", elapsed);
        if (manifest.slots.end.state === "pending") {
          const end = await session.capture(cdp, m, "end", "runner_deadline");
          if (end) process.stdout.write(`capture: end ${end.timeliness} +${end.actual_offset_s}s -> ${end.screenshot.file}\n`);
        }
        recordEvent(manifest, "runner_deadline", { reason: "max_duration_s", elapsed_s: elapsed }, evidenceDir);
        exitCode = manifest.slots.end.state === "runner_deadline" ? 3 : 4; break;
      }
      if (!anchored && firstAnchorAt !== null && Date.now() - firstAnchorAt > opts.maxDurationS * 1000) {
        recordEvent(manifest, "runner_deadline", { reason: "anchor_unavailable_after_first_anchor", elapsed_s: null }, evidenceDir);
        exitCode = 6; break;
      }
      if (!progress) await sleep(opts.pollMs);
    }
  } catch (err) {
    const message = String(err && err.message || err);
    const pageClosed = /page closed|CDP socket closed|browser page exited|Target closed|connect timeout/i.test(message);
    const modal = pageClosed ? "page_closed" : "runner_error";
    if (manifest.slots.end && manifest.slots.end.state === "pending") {
      const elapsed = manifest.anchor && Number.isFinite(Number(manifest.anchor.elapsed_s)) ? Number(manifest.anchor.elapsed_s) : null;
      for (const action of finishPlan(manifest.slots, elapsed)) session.markMissed(action.id, pageClosed ? "page_closed_before_capture" : "runner_error_before_capture", elapsed);
      session.markMissed("end", modal + ": " + message.slice(0, 240), elapsed);
    }
    recordEvent(manifest, "runner_error", { reason: modal, message: message.slice(0, 500) }, evidenceDir);
    process.stderr.write("capture failed: " + message + "\n");
    exitCode = pageClosed ? 5 : 1;
  } finally {
    process.removeListener("SIGINT", onSignal); process.removeListener("SIGTERM", onSignal);
    try { if (cdp) cdp.close(); } catch { /* gone */ }
    try { if (chromeChild && chromeChild.exitCode === null) chromeChild.kill(); } catch { /* gone */ }
    try { if (serverChild && serverChild.exitCode === null) serverChild.kill(); } catch { /* gone */ }
    await sleep(100);
    try { if (chromeDir && !opts.keepBrowser) fs.rmSync(chromeDir, { recursive: true, force: true, maxRetries: 8, retryDelay: 120 }); } catch { /* harmless temp */ }
    if (manifest && fs.existsSync(evidenceDir)) {
      manifest.finished_utc = exitCode === 0 ? nowUtc() : manifest.finished_utc || null;
      manifest.exit_code = exitCode;
      if (exitCode !== 0 && stderrRing.length) manifest.last_child_log = stderrRing.slice(-8);
      try { saveManifest(manifest, evidenceDir); } catch { /* primary result already reported */ }
    }
  }
  return exitCode;
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().then((code) => { process.exitCode = code; }).catch((err) => { process.stderr.write(String(err && err.stack || err) + "\n"); process.exitCode = 1; });
}
