#!/usr/bin/env node
// Node >=22. One collector run per fresh evidence directory. No USB access.
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {pathToFileURL} from 'node:url';
import {setTimeout as wait} from 'node:timers/promises';
import {captureElapsed, screenProvenance, parseArgs} from './capture_runner.mjs';
import {browsers, digest, listen, screenshot} from './p332_browser.mjs';

const utc = () => new Date().toISOString();
export function slots() {
  return Object.fromEntries([0,30,60,120,300,600,900,null].map(offset => {
    const id = offset === null ? 'end' : offset ? `t${offset}` : 'hello';
    return [id, {id,scheduled_offset_s:offset,state:'pending'}];
  }));
}

export function provenance(m, opts) {
  const s = m.source;
  if (m.schema !== 'begonia-usbdiag-dashboard/3' || !s || s.readonly !== true || s.hardware_commands !== false ||
      path.resolve(s.out_dir) !== path.resolve(opts.out)) throw Error('wrong dashboard schema, permissions or collector path');
  if (opts.simulated && m.state !== 'SIMULATED' || opts.replay && m.state !== 'REPLAY') throw Error('fixture mode mismatch');
  if (m.state === 'LIVE' || s.live) {
    if (m.state !== 'LIVE' || s.live !== true || s.simulated !== false || s.replay !== false || s.auto_replay !== false ||
        s.label !== 'LIVE_COLLECTOR' || s.has_live_status !== true || s.collector_tool !== 'begonia-usbdiag-collector' ||
        s.collector_mode !== 'collect-live' || /simulat|synthetic|replay/i.test(s.collector_version) ||
        !Number.isFinite(s.heartbeat_age_s) || s.heartbeat_age_s < 0 || !(s.heartbeat_age_s <= s.stale_after_s) ||
        m.fresh !== true || m.stale !== false || m.experiment_finished !== false || m.collector?.finished !== false ||
        !Number.isFinite(m.generated_unix_ms) || Math.abs(Date.now()-m.generated_unix_ms)>5000) throw Error('rejected unverified LIVE');
    // A partial publish may expose a new heartbeat before latest_telemetry.
    // Do not infer hardware from a dashboard badge or from a version alone.
    const hb = JSON.parse(fs.readFileSync(path.join(opts.out,'live_status.json'),'utf8'));
    if (hb.schema !== 'begonia-usbdiag-live-status/1' || hb.tool !== s.collector_tool || hb.mode !== 'collect-live' ||
        hb.simulated !== false || hb.synthetic || hb.replay || hb.finished !== false || hb.active !== true ||
        !Number.isFinite(hb.updated_unix_ms) || hb.updated_unix_ms > Date.now()+5000 ||
        Date.now()-hb.updated_unix_ms > s.stale_after_s*1000) throw Error('rejected LIVE heartbeat');
  }
  return screenProvenance(m);
}

export function due(all, elapsed, finished, grace) {
  const actions = [];
  for (const slot of Object.values(all)) {
    if (slot.state !== 'pending') continue;
    const t = slot.scheduled_offset_s;
    if (t === null) { if (finished) actions.push(slot); continue; }
    if (elapsed >= t && elapsed <= t + grace) actions.push(slot);
    else if (elapsed > t + grace || finished) Object.assign(slot, {state:'missed', reason:elapsed < t ? 'finished_before_due' : 'outside_window'});
  }
  return actions;
}

function atomic(file, data) {
  fs.writeFileSync(file + '.part', data);
  // Windows indexers can briefly hold the previous manifest open.
  for (let retry=0;;retry++) {
    try { fs.renameSync(file + '.part', file); return; }
    catch (err) {
      if (retry >= 8 || !['EPERM','EACCES','EBUSY'].includes(err.code)) throw err;
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,10*(retry+1));
    }
  }
}

async function read(url) {
  const r = await fetch(url, {signal:AbortSignal.timeout(5000),redirect:'error',cache:'no-store'});
  if (!r.ok) throw Error(`HTTP ${r.status}`);
  return r.text();
}

export async function run(opts, render = screenshot) {
  const dir = path.resolve(opts.evidence), out = path.resolve(opts.out);
  // The collector exclusively creates its output. Never pre-create it.
  const until = performance.now()+opts.maxWaitHelloS*1000;
  while (!fs.existsSync(out) && performance.now()<until) await wait(100);
  if (!fs.statSync(out).isDirectory()) throw Error('not a collector directory');
  fs.mkdirSync(dir, {recursive:true});
  if (fs.readdirSync(dir).length) throw Error('use a fresh evidence directory');
  const file = path.join(dir,'capture-manifest.json');
  const manifest = {schema:'begonia-usbdiag-p332/1',started_utc:utc(),out_dir:out,slots:slots(),errors:[]};
  fs.writeFileSync(file, JSON.stringify(manifest), {flag:'wx'});
  const save = () => atomic(file, JSON.stringify(manifest,null,2)+'\n');
  const jobs = [], engines = browsers(opts.chrome);
  let server, url = opts.serverUrl, stop, assets;
  const report = reason => { manifest.errors.push({utc:utc(),reason}); manifest.errors = manifest.errors.slice(-30); save(); };
  const interrupt = () => { stop = 'signal'; };
  process.once('SIGINT',interrupt); process.once('SIGTERM',interrupt);
  async function draw(slot, raw) {
    slot.attempts = [];
    for (const exe of engines) {
      const attempt = {exe,started_utc:utc()}; slot.attempts.push(attempt);
      try {
        if (!assets) {
          const [html, js] = await Promise.all([read(url+'/'),read(url+'/ui_live_model.js')]);
          assets = [['/', ['text/html; charset=utf-8',html]], ['/ui_live_model.js',['application/javascript; charset=utf-8',js]]];
        }
        const {png,...info} = await render(exe,dir,assets,raw);
        const name = slot.id+'.png';
        atomic(path.join(dir,name),png);
        Object.assign(slot,info,{state:'captured',png:name,sha256_png:digest(png)});
        return;
      } catch (err) { attempt.error = err.message; console.warn(slot.id,err.message); }
      finally { attempt.ended_utc = utc(); save(); }
    }
    Object.assign(slot,{state:'json_only',reason:engines.length ? 'screenshot_failed':'browser_not_found'}); save();
  }
  try {
    if (!url) {
      const reservation = http.createServer();
      url = await listen(reservation);
      await new Promise(resolve => reservation.close(resolve));
      server = spawn(opts.python,['-B',path.join(import.meta.dirname,'server.py'),'--out',out,'--port',new URL(url).port,
        ...(opts.simulated ? ['--simulated'] : opts.replay ? ['--replay'] : [])],{windowsHide:true,stdio:['ignore','ignore','pipe']});
      server.stderr.on('data', chunk => { manifest.server_log_tail = ((manifest.server_log_tail || '') + chunk).slice(-600); });
      server.on('error',e => { stop = e.message; });
      server.on('exit',code => { stop ||= `server_exit_${code}`; });
    }
    if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(url)) throw Error('expected http://127.0.0.1:<port>');
    manifest.server_url = url; save();
    let deadline = performance.now()+opts.maxWaitHelloS*1000;
    while (!stop && performance.now()<deadline) {
      let raw, m, elapsed, origin;
      try {
        raw = await read(url+'/api/status'); m = JSON.parse(raw);
        origin = provenance(m,opts);
        elapsed = captureElapsed(m.capture_clock);
        if (elapsed === null || Date.parse(m.capture_clock.hello_utc) > Date.now()+5000) throw Error('no compatible HELLO clock');
        if (!manifest.anchor) {
          manifest.anchor = m.capture_clock;
          deadline = performance.now()+opts.maxDurationS*1000;
        }
        if (manifest.anchor.hello_utc !== m.capture_clock.hello_utc || manifest.anchor.session !== m.capture_clock.session) throw Error('HELLO changed');
      } catch (err) { report(err.message); await wait(opts.pollMs); continue; }
      const finished = m.experiment_finished === true;
      const ready = due(manifest.slots,elapsed,finished,opts.lateGraceS);
      for (const slot of ready) {
        // If the last timed slot and end coincide, fetch end independently.
        if (slot.id === 'end' && ready.length > 1) continue;
        const json = slot.id+'.json';
        atomic(path.join(dir,json),raw);
        Object.assign(slot,{state:'rendering',json,sha256_json:digest(raw),actual_offset_s:elapsed,capture_utc:utc(),
          provenance:origin,dashboard_state:m.state});
        save(); console.log(`${slot.id} +${elapsed}s ${origin} ${m.state}`);
        jobs.push(draw(slot,raw).catch(err => {
          slot.state = 'json_only'; slot.reason = err.message;
        })); // never await a browser in the sampling loop
      }
      save();
      if (finished && manifest.slots.end.state !== 'pending') { stop = 'experiment_finished'; break; }
      await wait(opts.pollMs);
    }
    stop ||= manifest.anchor ? 'deadline':'no_valid_hello';
  } catch (err) { stop = err.message; report(stop); }
  finally {
    for (const slot of Object.values(manifest.slots)) if (slot.state === 'pending') Object.assign(slot,{state:'missed',reason:stop});
    manifest.stop = stop; save();
    await Promise.allSettled(jobs);
    server?.kill();
    process.off('SIGINT',interrupt); process.off('SIGTERM',interrupt);
  }
  manifest.finished_utc = utc();
  manifest.exit_code = Object.values(manifest.slots).every(s=>s.state === 'captured') ? 0 : 2;
  save(); return manifest;
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  const opts = parseArgs(['--max-duration-s','1100','--max-wait-hello-s','180',...process.argv.slice(2)]);
  if (opts.help || !opts.out || !opts.evidence) {
    console.log('node p332_capture.mjs --out DIR --evidence EMPTY_DIR [--chrome EXE] [--server-url http://127.0.0.1:PORT] [--simulated | --replay] [--max-duration-s 1100] [--max-wait-hello-s 180] [--late-grace-s 15] [--poll-ms 500]');
    process.exitCode = opts.help ? 0 : 1;
  } else {
    if (opts.simulated && opts.replay) throw Error('choose only one fixture mode');
    process.exitCode = (await run(opts)).exit_code;
  }
}
