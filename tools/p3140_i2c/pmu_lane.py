#!/usr/bin/env python3
"""Classify one /proc/begonia_touch_diag snapshot, without touching a device.

A c102_match identifies the *software pre-START rejection* only. The trace
has no register index/data, so cannot prove a DEV_INFO value or wire state.
"""
import argparse
import json
import re
import sys
from pathlib import Path

EXIT = {'c102_match': 0, 'insufficient': 2, 'malformed': 3,
        'other_fault': 4, 'no_fault_observed': 5}
HEADER = re.compile(r'bus_trace lane=3 retained=([0-9]{1,2}) lost=([0-9]{1,10})')
SAMPLE = re.compile(r'bus_sample lane=3 seq=([0-9]{1,2}) ns=([0-9]{1,20}) stage=pmu (.+)')
# begonia_touch_diag.c:e71_show supplies the outer stage=pmu. Only parse
# the second stage after consuming that envelope (never flatten both).
SCHEMAS = {
    'plan': 'stage dt_hz hs_exhausted plan_hz rc idiv h l hs ext sda',
    'pre_dma': 'stage rc ref plan_ref raw_div h l hs ext sda diff',
    'c102_id_only': 'stage diff budget',
    'controller': ('addr stage rc op len start irqn irq ackerr hs_nack arb_lost '
                   'done requested_hz main_ref div idiv dt_scl_sda pp'),
}
REGS = ('raw_div', 'h', 'l', 'hs', 'ext', 'sda')
PLAN = (0, 0x19, 0x25, 0, 0x1301, 0x1009)
OBSERVED = (0, 0x19, 0x25, 0x8000, 0x1301, 9)
REF = 124800000


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def number(key, value):
    if key == 'stage':
        return value
    if key in ('ref', 'len', 'dt_scl_sda'):
        pair = value.split('/')
        require(len(pair) == 2, key)
        return [number('unsigned', x) for x in pair]
    if key in REGS + ('diff', 'irq'):
        require(re.fullmatch('0|0x[0-9a-f]{1,4}', value), key)
        return int(value, 16)
    if key == 'addr':  # %x, unlike %#x for register values
        require(re.fullmatch('[0-9a-f]{1,2}', value), key)
        return int(value, 16)
    require(re.fullmatch(r'-?[0-9]{1,10}' if key == 'rc' else r'[0-9]{1,10}', value), key)
    n = int(value)
    require((-4095 <= n <= 0) if key == 'rc' else n < 2**32, key)
    return n


def payload(text):
    require(len(text) < 351, 'oversized PMU record')
    controller = text.startswith('Begonia PMU ')
    fields = text.removeprefix('Begonia PMU ').split(' ')
    parts = [f.partition('=') for f in fields]
    kind = 'controller' if controller else parts[0][2]
    require(controller or kind != 'controller', 'missing controller prefix')
    schema = SCHEMAS.get(kind, '')
    if controller and any(k == 'pmic_ref' for k, _, _ in parts):
        schema = schema.replace('main_ref', 'pmic_ref')
    require([k for k, _, v in parts] == schema.split(), 'unexpected fields or order')
    row = {k: number(k, v) for k, _, v in parts}
    row['kind'] = kind
    if controller:
        stage = row['stage']
        require(stage in ('clock', 'pre_dma', 'buffer', 'dma', 'timeout', 'nack', 'ok'), 'controller stage')
        started = stage in ('timeout', 'nack', 'ok')
        require(row['start'] == int(started) and (row['op'] in (1, 2, 3) if started else
                row['op'] == row['irq'] == row['len'][1] == 0), 'inconsistent START')
        require((row['rc'] == 0) == (stage == 'ok'), 'controller rc')
        require(row['pp'] in (0, 1) and row['addr'] < 128, 'invalid bus identity')
        for bit, field in enumerate(('done', 'ackerr', 'hs_nack', 'arb_lost')):
            require(row[field] == (row['irq'] >> bit) & 1, 'irq flags')
        if stage == 'ok':
            require(not row['irq'] & 6 and row['irq'] & 0x11, 'completion evidence')
        if stage == 'nack':
            require(row['rc'] == -6 and row['irq'] & 6, 'NACK evidence')
        if stage == 'timeout':
            require(row['rc'] == -110, 'timeout errno')
    return row


def classify(rows):
    plan = next((r for r in rows if r['kind'] == 'plan'), None)
    reads = [r for r in rows if r['kind'] == 'pre_dma']
    attempts = [r for r in rows if r['kind'] == 'controller' and r['addr'] == 0x34]
    if plan and not plan['rc']:
        expected = (plan['idiv'] - 1, *(plan[k] for k in REGS[1:]))
        for r in reads:
            actual = tuple(r[k] for k in REGS)
            diff = sum((a != b) << bit for bit, (a, b) in enumerate(zip(actual, expected)))
            require(diff == r['diff'], 'inconsistent register diff')
    if not attempts:
        if plan and plan['rc']:
            return 'other_fault', 'timing plan failed'
        return 'insufficient', 'no controller attempt for address 0x34'
    if any(r['stage'] == 'pre_dma' and r['rc'] == -5 for r in attempts):
        if not plan or not reads:
            return 'insufficient', 'missing timing plan or pre-DMA readback'
        if [r['kind'] for r in rows] != ['plan', 'pre_dma', 'controller']:
            return 'insufficient', 'ambiguous or mixed attempts'
        p, r, a = rows
        require(r['rc'] == a['rc'] and not p['rc'], 'contradictory status')
        require(r['diff'] and r['ref'] == [r['plan_ref']] * 2, 'inconsistent EIO')
        if (p['dt_hz'] == 3400000 and p['hs_exhausted'] == 1 and
                p['plan_hz'] == a['requested_hz'] == 400000 and expected == PLAN and
                r['plan_ref'] == a.get('main_ref') == REF and r['diff'] == 0x28 and
                tuple(r[k] for k in REGS) == OBSERVED and a['len'] == [1, 0] and
                a['div'] == 5 and a['idiv'] == 1 and a['dt_scl_sda'] == [28, 29] and a['pp'] == 1):
            return 'c102_match', 'HS/SDA mismatch 0x28, -EIO before START; not a NACK'
        return 'other_fault', 'pre-DMA EIO differs from C102 signature'
    if any(r['rc'] or r['irq'] & 0x0e for r in attempts):
        return 'other_fault', 'controller error or IRQ fault outside C102 signature'
    return 'no_fault_observed', 'controller only; no proof of device identity'


def analyze(data):
    raw = [s for s in data.splitlines(keepends=True)
           if re.match(rb'bus_(?:trace|sample) lane=3(?![0-9])', s)]
    rows = []
    result = {'raw': [s.decode('latin1') for s in raw], 'records': rows}

    def finish(status, reason):
        return dict(result, status=status, reason=reason)

    if not raw:
        return finish('insufficient', 'lane 3 absent')
    if not raw[-1].endswith(b'\n'):
        return finish('insufficient', 'truncated final row')
    try:
        lines = [s.decode('ascii').removesuffix('\n').removesuffix('\r') for s in raw]
        header = HEADER.fullmatch(lines[0])
        if not header and SAMPLE.fullmatch(lines[0]):
            return finish('insufficient', 'missing header')
        require(header, 'invalid lane header')
        retained, lost = map(int, header.groups())
        require(retained <= 16 and lost < 2**32, 'lane capacity')
        result.update(retained=retained, lost=lost)
        for line in lines[1:]:
            sample = SAMPLE.fullmatch(line)
            require(sample, 'malformed or repeated lane')
            seq, ns, body = sample.groups()
            require(int(seq) == len(rows) + 1, 'sequence discontinuity')
            require(int(ns) < 2**64 and (not rows or int(ns) >= rows[-1]['ns']), 'timestamp')
            rows.append(dict(payload(body), seq=int(seq), ns=int(ns)))
        require(len(rows) <= retained, 'too many records')
        if lost or len(rows) < retained:
            return finish('insufficient', 'dropped or missing records')
        return finish(*classify(rows))
    except ValueError as exc:
        return finish('malformed', str(exc))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', nargs='?', default='-')
    path = parser.parse_args().file
    report = analyze(sys.stdin.buffer.read() if path == '-' else Path(path).read_bytes())
    print(json.dumps(report, indent=2))
    sys.exit(EXIT[report['status']])
