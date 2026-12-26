"""Independent verification of init.c acm_proto_send and the staged E5 exchange.

The B3 session id is not the host run nonce. CRC covers the decoded inner
line including LF, not its base64, header or outer LF. A successful replay
of these checks alone makes no attestation of live hardware.
"""
from __future__ import annotations

import base64
from collections import Counter
from contextlib import closing
import hashlib
import json
import re
import zlib

from .common import is_int, is_num, read_json, require, refuse

BASE = ('VERSION', 'UPTIME', 'HEARTBEAT', 'BOOT_STAGE', 'USB', 'UFS', 'WATCHDOG', 'RTC',
        'REGULATOR', 'BATTERY', 'THERMAL', 'TOUCH', 'DRIVER_STATUS', 'REBOOT_REASON', 'ERROR', 'SUMMARY')
DETAIL = ('WDT_DETAIL', 'REGULATOR_DETAIL', 'BATTERY_DETAIL', 'MT6360', 'VBIF', 'TOUCH_DETAIL', 'ANDROID_OBS')
COMMANDS = BASE + DETAIL
TEXT = {'BOOT_STAGE', 'RTC', 'REGULATOR', 'BATTERY', 'THERMAL', 'TOUCH', 'DRIVER_STATUS', 'REBOOT_REASON'}
CODE = 'collector_b3_evidence'
HEADER = re.compile(r'B3\|3\|([0-9a-f]{8})\|([1-9][0-9]{0,19})\|(0|[1-9][0-9]{0,19})\|([A-Z0-9_-]{1,31})\|([1-9][0-9]{0,3})\|([a-f0-9]{8})\|([^|]+)')


def check(ok, what):
    require(ok, CODE, what)


def exact(doc, **fields):
    for k, v in fields.items():
        check(type(doc.get(k)) is type(v) and doc[k] == v, 'mismatch: ' + k)


def decode(text):
    data = base64.b64decode(text, validate=True)
    check(base64.b64encode(data).decode('ascii') == text, 'noncanonical base64')
    return data


def crc(data):
    return '%08x' % zlib.crc32(data)


def parse_frame(frame, index, nonce):
    m = HEADER.fullmatch(frame)
    check(m is not None, 'header')
    sid, seq, ms, kind, size, checksum, encoded = m.groups()
    check(sid != '00000000' and sid == (nonce or sid) and int(seq) == index, 'nonce/sequence')
    data = decode(encoded)
    check(len(data) == int(size) <= 6144 and crc(data) == checksum, 'length/CRC32')
    check(data.endswith(b'\n') and data.count(b'\n') == 1 and b'\x00' not in data, 'inner line')
    text = data.decode('utf-8')[:-1]
    if kind in TEXT:
        text, sep, body = text.partition(' text=')
        check(sep and body, 'missing text response')
    words = text.split()
    check(words and words[0] == ('BEGONIA-DIAG' if kind == 'HELLO' else kind), 'payload type')
    fields = {}
    for word in words[1:]:
        if '=' in word:
            k, v = word.split('=', 1)
            if kind != 'LOG':
                check(k not in fields, 'duplicate field')
            fields[k] = v
    if kind in TEXT:
        exact(fields, reason='cmd', readonly='1')
        check(fields['present'] in ('0', '1') and fields['source'], 'text source')
        if 'chunks' in fields:
            total, number = int(fields['total_chars']), int(fields['chunk'])
            check(0 <= number and 1000 < total <= 16000 and int(fields['chunks']) == (total+999)//1000
                  and len(body.encode()) == min(1000, total-1000*number), 'legacy chunk size')
    return sid, int(ms), kind, fields


def rows(path):
    with path.open('rb') as stream:
        for line in stream:
            check(line.endswith(b'\n'), 'truncated ' + path.name)
            row = json.loads(line)
            check(isinstance(row, dict), path.name)
            yield row


class Transfers:
    """init.c send_detail_command: one in-flight transfer, no implicit END."""
    def __init__(self):
        self.active = None
        self.latest = {}
        self.initial = {}
        self.count = Counter()
        self.progress = 0

    def feed(self, cmd, role, f, ms):
        exact(f, proto='3', readonly='1')
        if role == 'META':
            check(self.active is None and int(f['xfer']) == sum(self.count.values()) + 1, 'xfer')
            exact(f, truncated='0', capture_complete='1', present='1', errno='0', chunk_size='2048', encoding='base64')
            size = int(f['total_len'])
            check(size > 0 and (size + 2047) // 2048 == int(f['chunks']), 'chunk count')
            check(0 <= int(f['started_ms']) <= int(f['ended_ms']) <= ms, 'capture clock')
            if cmd in self.latest:
                check(int(f['started_ms']) > self.latest[cmd][0], 'stale detail capture')
            self.active, self.meta, self.raw = cmd, f, bytearray()
            self.chunks = self.records = 0
        check(self.active == cmd and f['xfer'] == self.meta['xfer'], 'orphan or interleaved fragment')
        if role != 'END':
            self.progress += 1
        if role == 'META':
            return
        if role == 'DECODED':
            check(self.chunks == int(self.meta['chunks']) and int(f['seq']) == self.records, 'decoded sequence')
            self.records += 1
            return
        exact(f, total_len=self.meta['total_len'], total_crc32=self.meta['total_crc32'], encoding='base64')
        if role == 'CHUNK':
            data = decode(f['data'])
            exact(f, seq=str(self.chunks), count=self.meta['chunks'], offset=str(len(self.raw)),
                  len=str(len(data)), crc32=crc(data))
            check(0 < len(data) == min(2048, int(f['total_len']) - len(self.raw)), 'chunk length')
            self.raw.extend(data)
            self.chunks += 1
            return
        check(role == 'END', 'unknown transfer role')
        for key in ('source', 'present', 'errno', 'started_ms', 'ended_ms', 'validity', 'capture_complete',
                    'truncated', 'chunks', 'chunk_size'):
            check(f[key] == self.meta[key], 'END ' + key)
        exact(f, complete='1', chunks_sent=str(self.chunks), chunks=str(self.chunks),
              total_len=str(len(self.raw)), total_crc32=crc(self.raw), decoded_records=str(self.records))
        self.latest[cmd] = (int(f['ended_ms']), hashlib.sha256(self.raw).hexdigest(), f['xfer'])
        self.initial.setdefault(cmd, int(f['ended_ms']))
        self.count[cmd] += 1
        self.active = None

    def verify(self, s, span_ms):
        periodic = s['periodic_detail']
        exact(periodic, enabled=True, finished=True)
        check(set(periodic['sources']) == set(DETAIL), 'periodic sources')
        for cmd in DETAIL:
            n = self.count[cmd]
            check(n >= 2, 'missing periodic refresh: ' + cmd)
            source = periodic['sources'][cmd]
            exact(source, command=cmd, enabled=True, state='finished', attempt_count=n, success_count=n,
                  queued_count=n-1, sample_seq=n-1, attempt_seq=n, last_attempt_success=True)
            ms, digest, xfer = self.latest[cmd]
            # Backpressure coalesces ticks. Require coverage on both sides of
            # the run, not an exact count based on the configured period.
            check(ms - self.initial[cmd] >= span_ms / 2, 'periodic coverage: ' + cmd)
            exact(source['last_success'], kind='periodic', sample_seq=n-1, device_timestamp_ms=ms,
                  raw_sha256=digest, complete=True, simulated=s['simulated'])
            item = s['telemetry']['interfaces'][cmd]
            exact(item, xfer=xfer, raw_sha256=digest, device_timestamp_ms=ms, complete=True,
                  assembled=True, state='complete', simulated=s['simulated'])
            check(hashlib.sha256(item['raw'].encode()).hexdigest() == digest, 'final sample')
        n = sum(self.count.values())
        exact(periodic['counts'], attempt_count=n, success_count=n, queued_count=n-len(DETAIL))
        for key in ('failure_count', 'timeout_count', 'unsupported_count', 'write_failed_count',
                    'invalid_sample_count', 'cancelled_count', 'stale_capture_count'):
            for doc in [periodic['counts'], *periodic['sources'].values()]:
                exact(doc, **{key: 0})
        check(s['telemetry']['periodic_detail'] == periodic, 'periodic snapshot')


def wire(path, s):
    """Reconstruct the ordered duplex exchange, not one frame per USB read."""
    buf = bytearray()
    rx = tx = sent = 0
    with (path / 'raw.bin').open('rb') as raw:
        for row in rows(path / 'raw_chunks.jsonl'):
            data = decode(row['b64'])
            exact(row, session=s['session'], bytes=len(data))
            check(data, 'empty chunk')
            if row['direction'] == 'tx':
                sent += 1
                tx += len(data)
                check(data.endswith(b'\n'), 'TX truncated')
                yield 'tx', data[:-1].decode('ascii')
            else:
                check(row['direction'] == 'rx' and raw.read(len(data)) == data, 'raw RX mismatch')
                rx += len(data)
                buf.extend(data)
                while b'\n' in buf:
                    end = buf.index(10)
                    yield 'rx', buf[:end].decode('ascii')
                    del buf[:end+1]
                check(len(buf) < 9000, 'oversized B3')
        check(not buf and not raw.read(1), 'truncated or unlogged RX')
    exact(s, rx_bytes=rx, tx_bytes=tx, frames_sent=sent)


def commands(path, s, replies, progress):
    sent = None
    resolved = []
    for r in rows(path / 'commands.jsonl'):
        if r['event'] in ('command_queued', 'periodic_queued', 'stage_begin', 'stage_complete', 'command_plan'):
            continue
        i = len(resolved)
        cmd, first, last = replies[i]
        exact(r, session=s['session'], index=i+1, command=cmd, sent=True)
        if r['event'] == 'command_sent':
            check(sent is None and r['sent_utc'] <= first, 'send ordering')
            sent = r['sent_utc']
            continue
        event = cmd + '_END' if cmd in DETAIL else cmd
        exact(r, event='command_response', sent_utc=sent, result='response', received=True, response_event=event)
        check(sent and last <= r['received_utc'], 'response ordering')
        if i >= len(COMMANDS):
            exact(r, periodic=True, periodic_round=i+1-len(COMMANDS), stage='periodic_detail')
        resolved.append(r)
        sent = None
    check(not sent and len(resolved) == len(replies), 'command without response')
    doc = s['commands']
    limit = doc['periodic_history_limit']
    check(is_int(limit) and limit > 0, 'history limit')
    dropped = max(0, len(resolved)-len(COMMANDS)-limit)
    retained = resolved[:len(COMMANDS)] + resolved[len(COMMANDS)+dropped:]
    n = len(retained)
    exact(doc, finished=True, completed=True, total=n, sent_count=n, responded_count=n,
          timed_out_count=0, unsupported_count=0, without_response_count=0, not_sent_count=0,
          awaiting_count=0, cancelled_count=0, write_failed_count=0, periodic_items_dropped=dropped,
          periodic_items_retained=n-len(COMMANDS), results={'response': n}, detail_progress_frames=progress)
    for item, r in zip(doc['commands'], retained, strict=True):
        exact(item, **{k: r[k] for k in ('index', 'command', 'sent', 'received', 'result', 'response_event',
                                         'sent_utc', 'received_utc')})
    return dropped


def keepalive(path, s, pongs):
    doc = s['keepalive']
    n = len(pongs)
    check(n > 0 and is_num(doc['pong_timeout_s']) and doc['pong_timeout_s'] > 0, 'keepalive absent')
    exact(doc, enabled=True, command='PING', pending_ping=False, pings_sent=n, pongs_received=n,
          pongs_ok=n, ping_write_failures=0, pongs_late=0, unsolicited_pongs=0, pong_timeouts=0)
    records = list(rows(path / 'keepalive.jsonl'))
    check(len(records) == 2*n, 'keepalive log count')
    for i, stamp in enumerate(pongs):
        ping, pong = records[2*i:2*i+2]
        exact(ping, event='ping_sent', ping_index=i+1, interval_s=doc['interval_s'], pong_timeout_s=doc['pong_timeout_s'])
        exact(pong, event='pong_ok', pings_ok=i+1)
        check(ping['host_time'] <= stamp <= pong['host_time'] and is_num(pong['rtt_ms'])
              and 0 <= pong['rtt_ms'] <= 1000*doc['pong_timeout_s'], 'PONG timing')


def audit(path, s, frames):
    try:
        return _audit(path, s, frames)
    except (KeyError, ValueError, TypeError, IndexError, AttributeError, OSError, OverflowError):
        refuse(CODE, 'malformed B3 or sidecar')


def _audit(path, s, frames):
    with closing(rows(path / 'events.jsonl')) as events, closing(wire(path, s)) as stream:
        return _exchange(path, s, frames, events, stream)


def _exchange(path, s, frames, events, stream):
    nonce = pending = first = None
    pings = challenges = heartbeat = 0
    pongs, replies = [], []
    transfers = Transfers()
    i = uptime = previous = 0
    legacy = {}
    ended = False
    first_ms = first_pong = last_pong = first_beat = last_beat = None
    for direction, value in stream:
        check(not ended, 'traffic after END')
        if direction == 'tx':
            if value == 'HELLO':
                check(i == 0, 'late HELLO challenge')
                challenges += 1
            elif value == 'PING':
                check(pings == len(pongs), 'unanswered PING')
                pings += 1
            else:
                check(pending is None and value in (DETAIL if len(replies) >= len(COMMANDS) else COMMANDS), 'TX command')
                pending = value
            continue
        i += 1
        frame, stamp = next(frames, (None, None))
        check(value == frame, 'raw vs diagnostics')
        nonce, ms, kind, f = parse_frame(value, i, nonce)
        if i == 1:
            first_ms = ms
            check(kind == 'HELLO', 'missing initial HELLO')
        event = next(events, None)
        exact(event, raw=value, session=s['session'], line_no=i, host_time=stamp, event=kind, protocol=3)
        header = value.split('|', 8)
        exact(event['frame'], crc_ok=True, seq=str(i), session_id=nonce, type=kind, timestamp_ms=str(ms),
              proto='3', payload_len=header[6], crc32=header[7])
        check(previous <= ms < 2**64, 'device clock')
        previous = ms
        if kind == 'HELLO':
            for k in ('proto', 'version', 'serial', 'vid', 'pid', 'transport'):
                check(f[k] == s['identity'][k], 'HELLO identity')
        if not s['simulated']:
            check(f.get('simulated', '0').lower() in ('0', 'false', 'no') and
                  f.get('evidence_class', 'REAL_DEVICE') == 'REAL_DEVICE' and
                  not f.get('kernel', '').endswith('-sim') and '/fixture/' not in f.get('source', ''), 'simulation marker')
        if kind in ('UPTIME', 'HEARTBEAT', 'PONG', 'USB', 'SUMMARY', 'STATUS', 'END'):
            check(uptime <= int(f['uptime_ms']) <= ms, 'uptime')
            uptime = int(f['uptime_ms'])
        if kind == 'HEARTBEAT':
            check(int(f['seq']) == heartbeat + 1, 'heartbeat sequence')
            heartbeat = int(f['seq'])
            first_beat = uptime if first_beat is None else first_beat
            last_beat = uptime
        if kind == 'END':
            ended = True
        if kind == 'PONG':
            check(len(pongs) < pings, 'unsolicited PONG')
            pongs.append(stamp)
            first_pong = ms if first_pong is None else first_pong
            last_pong = ms
        cmd, _, role = kind.rpartition('_')
        if cmd in DETAIL:
            check(cmd == pending, 'unexpected detail')
            transfers.feed(cmd, role, f, ms)
            if role == 'META':
                first = stamp
            if role != 'END':
                continue
        elif kind in BASE:
            exact(f, proto='3')
            if kind == 'VERSION':
                exact(f, version=s['identity']['version'], readonly='1')
            if kind == 'USB':
                exact(f, reason='cmd_usb')
            if kind in ('UFS', 'WATCHDOG'):
                check(f['state'], 'command state')
            if kind in ('ERROR', 'SUMMARY'):
                check(int(f['errors']) >= 0 and int(f['warnings']) >= 0, 'error counters')
            if 'chunks' in f:
                number, total = legacy.get(kind, (0, int(f['chunks'])))
                check(number < total and int(f['chunk']) == number and int(f['chunks']) == total, 'legacy chunks')
                legacy[kind] = (number+1, total)
                if number:
                    continue
            if kind != pending:
                check(kind == 'HEARTBEAT', 'unexpected command reply')
                continue
            first = stamp
        else:
            check(kind in ('HELLO', 'PONG', 'STATUS', 'LOG', 'LOG_REPLAY_DONE', 'SCREEN', 'END'), 'unknown frame')
            continue
        replies.append((pending, first, stamp))
        pending = first = None
    check(next(events, None) is None and next(frames, None) is None, 'extra records')
    check(pending is None and transfers.active is None and all(a == b for a, b in legacy.values()), 'truncated response')
    check(pings == len(pongs), 'missing PONG')
    check(ended == (s['close_reason'] == 'end_frame'), 'terminal END mismatch')
    exact(s, v3_frames=i, frames_received=i, terminal_partial_frames=0)
    exact(s['handshake'], hello_challenges=challenges, hello_challenge_bytes=6*challenges)
    if i == 1 and not replies:
        return {}
    check(tuple(r[0] for r in replies[:len(COMMANDS)]) == COMMANDS, 'full command set')
    dropped = commands(path, s, replies, transfers.progress)
    keepalive(path, s, pongs)
    span = previous - first_ms
    check(last_pong - first_pong >= span / 2, 'keepalive coverage')
    transfers.verify(s, span)
    check(read_json(path / 'telemetry.json', CODE) == s['telemetry'], 'sealed telemetry')
    return {'verified_frames': i, 'commands_responded': len(replies), 'command_types': len(COMMANDS),
            'history_evicted': dropped, 'pongs': len(pongs), 'detail_samples': dict(transfers.count),
            'periodic_refreshes': sum(transfers.count.values()) - len(DETAIL), 'uptime_ms': uptime,
            'heartbeat_coverage_s': (last_beat - first_beat) / 1000}
