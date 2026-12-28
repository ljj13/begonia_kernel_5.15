import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const page = readFileSync(new URL('../ui.html', import.meta.url), 'utf8');
const context = vm.createContext({failures: 0});
for (const name of ['esc', 'diagTouch']) {
  const start = page.indexOf('  function ' + name + '(');
  vm.runInContext(page.slice(start, page.indexOf('\n  function ', start + 1)), context);
}
const lines = ['bus_trace lane=2 retained=1 lost=1', 'bus_sample lane=2 seq=1 ns=123 stage=spi tx=' + 'a'.repeat(390) + ' end=<&>'];
const sec = {bus_trace: {lines, state: 'INCOMPLETE', warnings: ['lane 2: lost=1'], sample_count: 1},
  sample_freshness: 'FRESH', ev: {meta: {current: true, source_kind: 'collector_periodic_last_success'}}};
const render = () => context.diagTouch(sec, {source: {live: true}, state: 'LIVE', fresh: true});
assert.ok(render().includes(lines.join('\n').replace('<&>', '&lt;&amp;&gt;')));
assert.match(render(), /INCOMPLETE/);
assert.match(render(), /FRESH snapshot/);
context.failures = 1;
assert.doesNotMatch(render(), /FRESH snapshot/);
assert.match(render(), /STALE/);
context.failures = 0;
sec.bus_trace.simulated = true;
assert.match(render(), /SIMULATED · NOT LIVE/);
assert.doesNotMatch(render(), /FRESH snapshot/);
