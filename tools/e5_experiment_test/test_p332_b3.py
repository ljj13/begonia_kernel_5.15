"""Offline, generated-only fixtures. Never access a device or archive."""
import base64
from collections import Counter
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zlib

from e5_experiment import collector_evidence as ce, b3_evidence as b3
from e5_experiment.common import E5Error


def crc(data):
    return f'{zlib.crc32(data):08x}'


def envelope(i, ms, kind, data):
    return f'B3|3|deadbeef|{i}|{ms}|{kind}|{len(data)}|{crc(data)}|{base64.b64encode(data).decode()}'


def jsonl(rows):
    return b''.join(json.dumps(r).encode()+b'\n' for r in rows)


def exchange(s, kinds=None, fault=None):
    session = s['session']
    simulated = s['simulated']
    raw, chunks, events, commands, ka, lines = [], [], [], [], [], []
    periodic = {'enabled': True, 'finished': True, 'sources': {}, 'counts': {}}
    telemetry = {'simulated': simulated, 'interfaces': {}, 'periodic_detail': periodic}
    zeros = dict.fromkeys(('failure_count', 'timeout_count', 'unsupported_count', 'write_failed_count',
                           'invalid_sample_count', 'cancelled_count', 'stale_capture_count'), 0)
    repeated = kinds and kinds.count('HELLO') > 1
    ms = 0

    def chunk(direction, data):
        chunks.append(dict(direction=direction, session=session, bytes=len(data), b64=base64.b64encode(data).decode()))

    def tx(name):
        chunk('tx', (name+'\n').encode())

    def rx(kind, text):
        nonlocal ms
        ms += 1000
        i = len(events)+1
        stamp = f'2026-12-26T00:{ms//60000:02d}:{ms//1000%60:02d}.000Z'
        payload = (text+'\n').encode()
        frame = envelope(i, ms, kind, payload)
        if i == 2 and fault == 'crc':
            frame = frame.replace(crc(payload), '00000000')
        if i == 2 and fault == 'nonce':
            frame = frame.replace('deadbeef', 'abcd1234')
        if i == 2 and fault == 'seq':
            frame = frame.replace('|2|', '|3|')
        lines.append(f'[{stamp}] [session {session}] {frame}\n')
        raw.append((frame+'\n').encode())
        chunk('rx', raw[-1][:13])
        chunk('rx', raw[-1][13:])
        events.append(dict(raw=frame, session=session, line_no=i, host_time=stamp, event=kind, protocol=3,
                           frame=dict(crc_ok=True, seq=str(i), session_id='deadbeef', type=kind, timestamp_ms=str(ms),
                                      proto='3', payload_len=str(len(payload)), crc32=crc(payload))))
        return stamp

    tx('HELLO')
    hello = 'BEGONIA-DIAG ' + ' '.join(f'{k}={v}' for k, v in s['identity'].items())
    rx('HELLO', hello + (' simulated=1' if fault == 'sim' else ''))
    if repeated:
        rx('HELLO', hello)
    plan = () if kinds == ['HELLO'] else b3.COMMANDS + b3.DETAIL
    data = b'a'*2049
    digest = hashlib.sha256(data).hexdigest()
    for index, cmd in enumerate(plan, 1):
        if index == 24:
            tx('PING')
            ka.append(dict(event='ping_sent', ping_index=1, interval_s=10, pong_timeout_s=5, host_time=stamp))
            stamp = rx('PONG', f'PONG uptime_ms={ms}')
            ka.append(dict(event='pong_ok', pings_ok=1, rtt_ms=1000, host_time=stamp))
            if fault != 'early':
                ms = 850000
        tx(cmd)
        sent = events[-1]['host_time']
        commands.append(dict(event='command_sent', session=session, index=index, command=cmd, sent=True, sent_utc=sent))
        if cmd not in b3.DETAIL:
            extra = f' uptime_ms={ms}' if cmd in ('HEARTBEAT', 'UPTIME', 'USB', 'SUMMARY') else ''
            if cmd == 'HEARTBEAT':
                extra += ' seq=1'
            if cmd in b3.TEXT:
                extra += ' readonly=1 reason=cmd present=0 source=/proc/test len=0 text=unavailable'
            extra += {'VERSION': ' readonly=1 version='+s['identity']['version'], 'USB': ' reason=cmd_usb',
                      'UFS': ' state=bound', 'WATCHDOG': ' state=bound', 'ERROR': ' errors=0 warnings=0',
                      'SUMMARY': ' errors=0 warnings=0'}.get(cmd, '')
            event = cmd
            stamp = rx(cmd, cmd+' proto=3'+extra)
        else:
            x = index-16
            header = f'proto=3 readonly=1 xfer={x}'
            common = f'total_len=2049 total_crc32={crc(data)} encoding=base64'
            end = ms
            meta = (f'{header} source=/proc/test present=1 errno=0 started_ms={end-1} ended_ms={end} validity=VALID '
                    f'capture_complete=1 truncated=0 chunks=2 chunk_size=2048 {common}')
            rx(cmd+'_META', cmd+'_META '+meta)
            for j, part in enumerate((data[:2048], data[2048:])):
                if fault == 'missing' and j == 1:
                    continue
                off = 1 if fault == 'offset' else j*2048
                ck = 'aaaaaaaa' if fault == 'inner_crc' else crc(part)
                rx(cmd+'_CHUNK', f'{cmd}_CHUNK {header} seq={j} count=2 offset={off} len={len(part)} crc32={ck} '
                   f'{common} data={base64.b64encode(part).decode()}')
            event = cmd+'_END'
            body = f'{event} {meta} complete=1 chunks_sent=2 decoded_records=0'
            stamp = rx(event, body)
            if fault == 'duplicate':
                rx(event, body)
            sample = dict(device_timestamp_ms=end, raw_sha256=digest, complete=True, simulated=simulated)
            periodic['sources'][cmd] = dict(command=cmd, enabled=True, state='finished', attempt_count=2, success_count=2,
                queued_count=1, sample_seq=1, attempt_seq=2, last_attempt_success=True, **zeros,
                last_success=dict(kind='periodic', sample_seq=1, **sample))
            telemetry['interfaces'][cmd] = dict(xfer=str(x), raw=data.decode(), assembled=True, state='complete', **sample)
        commands.append(dict(event='command_response', session=session, index=index, command=cmd, sent=True,
            sent_utc=sent, received=True, result='response', response_event=event, received_utc=stamp,
            periodic=index>23, periodic_round=index-23, stage='periodic_detail' if index>23 else 'initial'))
    if plan:
        tx('PING')
        ka.append(dict(event='ping_sent', ping_index=2, interval_s=10, pong_timeout_s=5, host_time=stamp))
        if fault != 'no_pong':
            stamp = rx('PONG', f'PONG uptime_ms={ms}')
        ka.append(dict(event='pong_ok', pings_ok=2, rtt_ms=1000, host_time=stamp))
        ms = 920000
        rx('HEARTBEAT', f'HEARTBEAT proto=3 seq=2 uptime_ms={1 if fault == "uptime" else ms}')
        if fault == 'double_end':
            rx('END', f'END proto=3 uptime_ms={ms}')
            rx('END', f'END proto=3 uptime_ms={ms}')
    periodic['counts'] = dict(attempt_count=14, success_count=14, queued_count=7, **zeros)
    s['handshake'].update(hello_challenges=1, hello_challenge_bytes=6)
    s.update(event_counts=dict(Counter(e['event'] for e in events)), frames_received=len(events), line_count=len(events),
             v3_frames=len(events), terminal_partial_frames=0, rx_bytes=sum(map(len, raw)), telemetry=telemetry,
             tx_bytes=sum(c['bytes'] for c in chunks if c['direction']=='tx'), periodic_detail=periodic,
             frames_sent=sum(c['direction']=='tx' for c in chunks),
             keepalive=dict(enabled=True, command='PING', pending_ping=False, pings_sent=2, pongs_received=2,
                 pongs_ok=2, ping_write_failures=0, pongs_late=0, unsolicited_pongs=0, pong_timeouts=0,
                 interval_s=10, pong_timeout_s=5),
             commands=dict(finished=True, completed=True, total=30, sent_count=30, responded_count=30,
                 timed_out_count=0, unsupported_count=0, without_response_count=0, not_sent_count=0,
                 awaiting_count=0, cancelled_count=0, write_failed_count=0, periodic_items_dropped=0,
                 periodic_items_retained=7, results={'response':30}, detail_progress_frames=42,
                 periodic_history_limit=128, commands=commands[1::2]))
    if fault == 'no_reply':
        commands.pop()
    if fault == 'no_ping':
        ka.pop(0)
    if fault == 'stale':
        periodic['sources']['VBIF']['last_success']['device_timestamp_ms'] = 1
    if fault == 'truncated':
        raw[-1] = raw[-1][:-1]
        chunks.pop()
        chunk('rx', raw[-1][13:])
    return {'raw.bin': b''.join(raw), 'raw_chunks.jsonl': jsonl(chunks), 'events.jsonl': jsonl(events),
            'status.csv': b'a,b\n', 'diagnostics.log': ''.join(lines).encode(), 'keepalive.jsonl': jsonl(ka),
            'commands.jsonl': jsonl(commands), 'telemetry.json': json.dumps(telemetry).encode(), 'telemetry.jsonl': b'{}\n'}


class B3Tests(unittest.TestCase):
    def test_schema(self):
        with tempfile.TemporaryDirectory() as d:
            for value in [ce.COLLECTOR_MANIFEST_SCHEMA, 'wrong', None, 1, [], {}, False, ...]:
                with self.subTest(schema=value):
                    doc = {} if value is ... else {'schema': value}
                    (Path(d)/'manifest.json').write_text(json.dumps(doc))
                    with self.assertRaises(E5Error) as ctx:
                        ce.evaluate_collector_run(run_dir=Path(d), binding=None, binding_sha256=None, now_utc='')
                    self.assertEqual(ctx.exception.code, 'collector_identity_mismatch' if value == ce.COLLECTOR_MANIFEST_SCHEMA
                                     else 'collector_manifest_schema')

    def run_exchange(self, fault):
        s = dict(session=1, simulated=False, close_reason='duration_reached', handshake={}, identity=dict(proto='3', version='v', serial='test',
                 vid='v', pid='p', transport='test'))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'session_001'
            path.mkdir()
            for name, content in exchange(s, fault=fault).items():
                (path/name).write_bytes(content)
            if fault == 'counts':
                s['commands']['responded_count'] -= 1
            if fault == 'periodic':
                s['periodic_detail']['sources']['VBIF']['queued_count'] = 0
            return ce._check_diagnostics(Path(d), s)['b3']

    def test_positive(self):
        result = self.run_exchange(None)
        self.assertEqual(result['command_types'], 23)
        self.assertEqual(result['periodic_refreshes'], 7)

    def test_rejection(self):
        for fault in ('crc', 'nonce', 'seq', 'sim', 'missing', 'offset', 'inner_crc', 'duplicate', 'truncated',
                      'uptime', 'no_pong', 'no_ping', 'no_reply', 'stale', 'counts', 'periodic', 'double_end', 'early'):
            with self.subTest(fault=fault), self.assertRaises(E5Error):
                self.run_exchange(fault)
