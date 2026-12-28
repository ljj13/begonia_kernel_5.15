"""Offline B3 audit: prints aggregates only; no payloads, identifiers or log excerpts."""
import argparse
import base64
import json
import zlib
from collections import Counter
from pathlib import Path

REG = 'REGULATOR_DETAIL'


def rows(folder, name):
    with (folder / (name + '.jsonl')).open(encoding='utf8') as stream:
        for line in stream:
            yield json.loads(line)


def check(line):
    parts = line.split(b'|', 8)
    if not line.startswith(b'B3|3|'):
        return 'unparsed'
    if len(parts) != 9:
        return 'structure'
    try:
        data = base64.b64decode(parts[8], validate=True)
    except ValueError:
        return 'base64_invalid'
    try:
        if len(data) != int(parts[6]):
            return 'length_mismatch'
        if zlib.crc32(data) != int(parts[7], 16):
            return 'crc_mismatch'
    except ValueError:
        return 'structure'
    return 'valid'


def complete(meta, chunks):
    buf = bytearray()
    if len(chunks) != int(meta['chunks']):
        return False
    for i, c in enumerate(chunks):
        data = base64.b64decode(c['data'], validate=True)
        if (c['xfer'] != meta['xfer'] or i != int(c['seq']) or len(buf) != int(c['offset'])
                or len(data) != int(c['len']) or zlib.crc32(data) != int(c['crc32'], 16)):
            return False
        buf.extend(data)
    return len(buf) == int(meta['total_len']) and zlib.crc32(buf) == int(meta['total_crc32'], 16)


def audit(folder):
    raw = (folder / 'raw.bin').read_bytes()
    if raw != b''.join(base64.b64decode(r['b64'], validate=True) for r in rows(folder, 'raw_chunks') if r['direction'] == 'rx'):
        raise ValueError('RX byte stream differs')
    lines = raw.splitlines()
    events = list(rows(folder, 'events'))
    if len(lines) != len(events) or any(i != r['line_no'] for i, r in enumerate(events, 1)):
        raise ValueError('Event alignment failed')
    t0 = events[0]['host_mono_ms']
    ts = [(r['host_mono_ms'] - t0) / 1000 for r in events]
    statuses = [check(line) for line in lines]
    bad = [i for i, s in enumerate(statuses) if s != 'valid']
    print('RX bytes matched:', len(raw), 'lines:', len(lines), 'span_s:', round(ts[-1], 3))
    print('wire:', Counter(statuses), 'collector:', Counter(r.get('frame', {}).get('error') or r['event'] for r in events if r['event'] in ('UNPARSED', 'BAD_FRAME')))
    if bad != [i for i, r in enumerate(events) if r.get('frame', {}).get('crc_ok') is not True]:
        raise ValueError('Wire validity disagrees with collector')
    seq = [int(r['frame']['seq']) if s == 'valid' else None for r,s in zip(events,statuses)]
    gaps = [i for i in range(1,len(seq)) if seq[i] is not None and seq[i-1] is not None and seq[i] != seq[i-1]+1]
    print('sequence jumps between adjacent valid lines:', len(gaps))
    context = Counter()
    for i in bad:
        tail = lines[i][lines[i].find(b'B3|3|',1):]
        embedded = 'none'
        if check(tail) == 'valid':
            header = tail.split(b'|',8)
            embedded = 'HELLO' if header[5] == b'HELLO' else 'other'
            if i and header[2] == lines[i-1].split(b'|',8)[2]:
                embedded += '_same_session'
        prev = events[i-1]['event'] if i else 'start'
        context[(prev if prev in ('KLOG',REG+'_DECODED') else 'other',embedded)] += 1
    print('previous event / embedded valid frame:', context)
    intervals = [(ts[b-1]-ts[a+1], ts[a+1], ts[b-1]) for a,b in zip([-1]+bad, bad+[len(lines)]) if b>a+1]
    print('longest valid seconds/start/end:', *map(lambda x: round(x,3), max(intervals)))
    print('last valid run_s:', round(intervals[-1][0],3), 'raw END markers:', raw.count(b'|REGULATOR_DETAIL_END|'))
    commands = [r for r in rows(folder, 'commands') if r.get('command') == REG]
    sends = [r for r in commands if r['event']=='command_sent']
    results = [r for r in commands if r['event'] in ('command_timeout','command_response','command_cancelled')]
    if len(sends) != len(results):
        raise ValueError('Unpaired commands')
    print('sent_s elapsed_s result chunks complete END errors embedded_B3 gap_sequences_at_errors')
    for send, result in zip(sends, results):
        start, stop = [(r['host_mono_ms']-t0)/1000 for r in (send,result)]
        group = [r for i,r in enumerate(events) if start <= ts[i] <= stop]
        meta, = [r['fields'] for r in group if r['event']==REG+'_META']
        chunks = [r['fields'] for r in group if r['event']==REG+'_CHUNK']
        errors = [i for i in bad if start <= ts[i] <= stop]
        missing = [int(events[i+1]['frame']['seq'])-int(events[i-1]['frame']['seq'])-1 for i in errors if 0<i<len(events)-1]
        print(round(start,3), round(stop-start,3), result['event'], len(chunks), complete(meta,chunks),
              sum(r['event']==REG+'_END' for r in group), len(errors), sum(lines[i].find(b'B3|3|',1)>0 for i in errors), missing)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session', type=Path)
    audit(parser.parse_args().session)
