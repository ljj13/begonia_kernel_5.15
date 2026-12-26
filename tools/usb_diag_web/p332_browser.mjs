// A single disposable browser and a loopback mirror of one immutable dashboard
// sample. No access to future samples, user profiles or the collector directory.
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import {spawn} from 'node:child_process';
import {setTimeout as wait} from 'node:timers/promises';
import {once} from 'node:events';
import {createHash} from 'node:crypto';

export const digest = data => createHash('sha256').update(data).digest('hex');
export async function listen(server) {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return `http://127.0.0.1:${server.address().port}`;
}

export function browsers(explicit) {
  if (explicit) return [explicit];
  return [...new Set([process.env.CHROME_PATH,
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'
  ].filter(p => p && fs.existsSync(p)))];
}

// Commands are strictly serial. A single AbortSignal bounds startup, CDP,
// renderer hangs and screenshot transfer, including a missing close event.
async function commandSocket(ws, signal) {
  await once(ws, 'open', {signal});
  let n = 0;
  return async (method, params = {}) => {
    const id = ++n;
    ws.send(JSON.stringify({id, method, params}));
    for (;;) {
      const [event] = await once(ws, 'message', {signal});
      const reply = JSON.parse(event.data);
      if (reply.id !== id) continue;
      if (reply.error) throw Error(`${method}: ${reply.error.message}`);
      return reply.result;
    }
  };
}

export async function screenshot(exe, dir, assets, raw, timeoutMs = 20000) {
  const files = new Map([...assets, ['/api/status', ['application/json', raw]]]);
  const server = http.createServer((req, res) => {
    const file = files.get(req.url);
    if (!file) return res.writeHead(404).end();
    res.writeHead(200, {'Content-Type':file[0], 'Cache-Control':'no-store',
      'Content-Security-Policy':"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'"}).end(file[1]);
  });
  const profile = fs.mkdtempSync(path.join(dir, '.profile-'));
  const abort = new AbortController(), {signal} = abort;
  let child, ws, stage = 'launch', log = '';
  const fail = message => abort.abort(Error(message));
  const timer = setTimeout(() => fail('browser timeout'), timeoutMs);
  try {
    const url = await listen(server);
    child = spawn(exe, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
      '--no-first-run', '--no-default-browser-check', '--disable-gpu', '--disable-background-networking',
      '--disable-component-update', '--disable-extensions', '--disable-sync', '--hide-scrollbars',
      '--force-device-scale-factor=1', '--window-size=1600,1100', url + '/'],
      {windowsHide:true, stdio:['ignore','ignore','pipe']});
    child.stderr.on('data', data => { log = (log + data).slice(-1200); });
    child.on('error', err => abort.abort(err));
    child.on('exit', (code, why) => fail(`browser exited ${code}/${why}`));
    const portFile = path.join(profile, 'DevToolsActivePort');
    let target;
    while (!target) {
      await wait(75, null, {signal});
      if (!fs.existsSync(portFile)) continue;
      const port = parseInt(fs.readFileSync(portFile, 'utf8'), 10);
      if (!port) continue;
      const targets = await fetch(`http://127.0.0.1:${port}/json/list`, {signal, redirect:'error'}).then(r => r.json());
      target = targets.find(t => t.type === 'page' && t.url === url + '/');
    }
    stage = 'connect';
    ws = new WebSocket(target.webSocketDebuggerUrl);
    ws.onclose = e => fail(`CDP closed ${e.code} ${e.reason}`);
    ws.onerror = e => fail(`CDP error ${e.message}`);
    const send = await commandSocket(ws, signal);
    const evaluate = async expression => {
      const r = await send('Runtime.evaluate', {expression, returnByValue:true, awaitPromise:true});
      if (r.exceptionDetails) throw Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
      return r.result.value;
    };
    stage = 'render';
    await send('Emulation.setDeviceMetricsOverride', {width:1600,height:1100,deviceScaleFactor:1,mobile:false});
    while (!await evaluate('!!window.__usbdiagModel && window.__usbdiagFreeze()')) await wait(75, null, {signal});
    // Avoid transferring large models back over CDP; compare the actual painted model.
    const page = await evaluate(`(async () => {
      await document.fonts.ready;
      const bytes = new TextEncoder().encode(JSON.stringify(window.__usbdiagModel));
      const hash = await crypto.subtle.digest('SHA-256', bytes);
      return {sha256:Array.from(new Uint8Array(hash), n=>n.toString(16).padStart(2,'0')).join(''),
        badge:document.getElementById('state-badge').dataset.state, ua:navigator.userAgent};
    })()`);
    const model = JSON.parse(raw);
    if (page.sha256 !== digest(JSON.stringify(model)) || page.badge !== model.state) throw Error('rendered model/state mismatch');
    stage = 'Page.captureScreenshot';
    // Bound raster memory even with long diagnostic logs. JSON retains all sections.
    const width = 1600, height = 1100;
    const shot = await send(stage, {format:'png', fromSurface:true, captureBeyondViewport:false});
    const png = Buffer.from(shot.data, 'base64');
    if (png.subarray(0,8).toString('hex') !== '89504e470d0a1a0a' || png.readUInt32BE(16) !== width ||
        png.readUInt32BE(20) !== height || png.subarray(-8).toString('hex') !== '49454e44ae426082') throw Error('invalid PNG');
    return {png,width,height,page,viewport_only:true,rendered_utc:new Date().toISOString()};
  } catch (err) {
    throw Error(`${stage}: ${(signal.reason || err).message}\n${log}`);
  } finally {
    clearTimeout(timer);
    ws?.close();
    if (child?.pid && child.exitCode === null && child.signalCode === null) child.kill();
    server.close();
    server.closeAllConnections();
    await fs.promises.rm(profile, {recursive:true, force:true, maxRetries:6, retryDelay:100}).catch(err => console.warn(err.message));
  }
}
