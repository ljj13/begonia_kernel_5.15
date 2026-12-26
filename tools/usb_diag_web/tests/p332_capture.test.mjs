import assert from 'node:assert/strict';
import {test} from 'node:test';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {setTimeout as wait} from 'node:timers/promises';
import {slots,due,run,provenance} from '../p332_capture.mjs';
import {listen,digest} from '../p332_browser.mjs';

function scratch(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(),'p332-'));
  t.after(()=>fs.rmSync(root,{recursive:true,force:true,maxRetries:5}));
  return root;
}

test('eight slots are distinct; no early or late substitution', () => {
  const all = slots();
  assert.deepEqual(Object.keys(all),['hello','t30','t60','t120','t300','t600','t900','end']);
  for (const s of Object.values(all)) {
    const offset = s.scheduled_offset_s;
    if (offset !== null) assert.deepEqual(due(all,offset-0.001,false,15),[]);
    assert.deepEqual(due(all,offset ?? 901,offset === null,15),[s]);
    s.state = 'captured';
  }
  const late = slots();
  assert.deepEqual(due(late,900,true,15).map(s=>s.id),['t900','end']);
  assert.equal(late.t600.state,'missed');
});

test('a LIVE badge cannot override simulated, stale or finished evidence', t => {
  const out = scratch(t);
  const source = {out_dir:out,readonly:true,hardware_commands:false,live:true,label:'LIVE_COLLECTOR',
    simulated:false,replay:false,auto_replay:false,has_live_status:true,collector_mode:'collect-live',
    collector_tool:'begonia-usbdiag-collector',collector_version:'1.4.0',heartbeat_age_s:1,stale_after_s:15};
  const m = {schema:'begonia-usbdiag-dashboard/3',source,state:'LIVE',fresh:true,stale:false,
    generated_unix_ms:Date.now(),collector:{finished:false},experiment_finished:false};
  for (const patch of [{simulated:true},{replay:true},{heartbeat_age_s:60},{live:false}]) {
    assert.throws(()=>provenance({...m,source:{...source,...patch}},{out}),/unverified LIVE/);
  }
  for (const patch of [{simulated:true},{finished:true},{active:false},{updated_unix_ms:0}]) {
    fs.writeFileSync(path.join(out,'live_status.json'),JSON.stringify({schema:'begonia-usbdiag-live-status/1',
      tool:source.collector_tool,mode:'collect-live',simulated:false,finished:false,active:true,updated_unix_ms:Date.now(),...patch}));
    assert.throws(()=>provenance(m,{out}),/LIVE heartbeat/);
  }
});

test('hung HELLO screenshot cannot delay end JSON; each failure remains local',async t => {
  const out = scratch(t), evidence = path.join(out,'evidence');
  const hello_utc = new Date().toISOString();
  let reads = 0, attempts = 0, endSeen = false;
  const fake = http.createServer((req,res)=>{
    if (req.url !== '/api/status') return res.end('unused');
    res.end(JSON.stringify({schema:'begonia-usbdiag-dashboard/3',state:'SIMULATED',
      source:{out_dir:out,simulated:true,readonly:true,hardware_commands:false},
      capture_clock:{valid:true,status:'ANCHORED',hello_utc,elapsed_s:1},
      experiment_finished:++reads > 1}));
  });
  const serverUrl = await listen(fake);
  t.after(()=>fake.close());
  const result = await run({out,evidence,serverUrl,chrome:'test',pollMs:100,lateGraceS:15,
    maxWaitHelloS:2,maxDurationS:3,simulated:true},async ()=>{
    if (++attempts === 1) {
      await wait(600);
      endSeen = fs.existsSync(path.join(evidence,'end.json'));
    }
    throw Error('injected CDP close');
  });
  assert.equal(endSeen,true);
  assert.equal(attempts,2);
  assert.equal(result.exit_code,2);
  for (const s of [result.slots.hello,result.slots.end]) {
    assert.equal(s.state,'json_only');
    assert.equal(s.provenance,'SIMULATED');
    assert.equal(s.sha256_json,digest(fs.readFileSync(path.join(evidence,s.json))));
    assert.equal(fs.existsSync(path.join(evidence,s.id+'.png')),false);
  }
  assert.notEqual(result.slots.hello.sha256_json,result.slots.end.sha256_json);
  await assert.rejects(run({out,evidence}),/fresh evidence/);
});
