#!/usr/bin/env python3
"""Verify a single isolated QEMU B3 transfer and compare it with independent ADB bytes."""
import base64
import hashlib
import re
import sys
import zlib
from pathlib import Path


def require(ok, what):
    if not ok:
        raise ValueError(what)


def decode(data):
    raw = base64.b64decode(data, validate=True)
    require(base64.b64encode(raw) == data, 'noncanonical base64')
    return raw


def captures(log):
    log = log.replace(b'\r\n', b'\n')
    for tag in (b'C97_WIRE', b'C97_PULL', b'C97_STOP'):
        require(log.count(b'\n'+tag+b'\n') == 1, 'missing or duplicate marker')
    section = log.split(b'\nC97_WIRE\n')[1].split(b'\nC97_STOP\n')[0]
    wire, pull = section.split(b'\nC97_PULL\n')
    return decode(wire.replace(b'\n', b'')), decode(pull.replace(b'\n', b''))


def crc(data):
    return f'{zlib.crc32(data):08x}'


def verify(wire, pull):
    require(wire.endswith(b'\n') and pull, 'partial stream')
    frames = wire[:-1].split(b'\n')
    joined = bytearray()
    chunks = records = 0
    for seq, line in enumerate(frames, 1):
        version, proto, sid, number, stamp, tag, size, checksum, text = line.split(b'|')
        if seq == 1:
            session = sid
            require(re.fullmatch(rb'[a-f0-9]{8}', sid) and int(sid, 16), 'session id')
        require(version == b'B3' and proto == b'3' and sid == session and
                number == str(seq).encode() and stamp.isdigit(), 'session/sequence')
        data = decode(text)
        require(str(len(data)).encode() == size and crc(data).encode() == checksum and
                data.startswith(tag+b' ') and data.count(b'\n') == 1 and data.endswith(b'\n'), 'frame')
        pairs = [x.split('=', 1) for x in data.decode('ascii').split()[1:]]
        f = dict(pairs)
        require(len(f) == len(pairs) and f['proto'] == '3' and f['readonly'] == '1'
                and f['xfer'] == '1', 'record identity')
        if seq == 1 or seq == len(frames):
            require(f['source'] == '/proc/begonia_touch_diag' and f['present'] == '1' and
                    f['errno'] == '0' and f['validity'] == 'VALID' and f['capture_complete'] == '1'
                    and f['truncated'] == '0' and f['total_len'] == str(len(pull))
                    and f['total_crc32'] == crc(pull) and f['encoding'] == 'base64', 'snapshot')
            if seq == 1:
                require(tag == b'TOUCH_DETAIL_META' and f['fallback_used'] == '0' and
                        f['requested'] == f['source'], 'META')
                meta = f
            else:
                require(tag == b'TOUCH_DETAIL_END' and f['complete'] == '1' and
                        f['chunks_sent'] == f['chunks'] == meta['chunks'] == str(chunks) and
                        f['decoded_records'] == str(records) and f['started_ms'] == meta['started_ms']
                        and f['ended_ms'] == meta['ended_ms'], 'END')
        elif tag == b'TOUCH_DETAIL_CHUNK':
            part = decode(f['data'].encode())
            require(not records and f['seq'] == str(chunks) and f['offset'] == str(len(joined))
                    and f['count'] == meta['chunks'] and f['len'] == str(len(part)) and part
                    and f['crc32'] == crc(part) and f['total_len'] == meta['total_len']
                    and f['total_crc32'] == meta['total_crc32'] and f['encoding'] == 'base64', 'chunk')
            chunks += 1
            joined.extend(part)
        else:
            require(tag == b'TOUCH_DETAIL_DECODED' and f['seq'] == str(records), 'decoded')
            records += 1
    require(chunks and records and joined == pull, 'cross-channel mismatch')
    return len(frames), chunks, records, len(joined), hashlib.sha256(joined).hexdigest()


def challenge(log):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'usb_diag_collector'))
    import usb_diag_collector as collector
    log = log.replace(b'\r\n', b'\n')
    start, end = b'\nC98_BEGIN\n', b'\nC98_END\n'
    require(log.count(start) == log.count(end) == 1, 'challenge markers')
    data = decode(log.split(start)[1].split(end)[0].replace(b'\n', b''))
    a, b, separator, c, d, e, f, tail = data.split(b'\n')
    require(not separator and not tail, 'reopen boundary')
    reasons = ['cmd_hello','cmd_hello_'+'1234567890abcdef'*2,'cmd_hello_'+'0123456789abcdef'*2]
    for seq, line in enumerate((a,b,c,d,e,f), 1):
        event = collector.parse_protocol_line(line.decode('ascii'))
        header = event['v3']
        if seq == 1:
            sid = header['session_id']
        require(header['crc_ok'] and header['seq'] == str(seq) and
                sid == header['session_id'], 'B3 integrity')
        if seq % 2:
            require(collector.validate_hello(event)[0] and
                    event['fields']['session'] == ('1' if seq == 1 else '2') and
                    event['fields']['reason'] == reasons[seq//2], 'challenge identity')
        else:
            require(event['type'] == 'VERSION', 'command after challenge')
    import tempfile
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as tmp:
        writer = collector.SessionWriter(Path(tmp), 1, 'QEMU', 115200)
        try:
            with patch.object(collector.os, 'urandom', return_value=bytes.fromhex('0123456789abcdef'*2)):
                writer.require_fresh_hello()
            writer.note_challenge(1)
            stale = b'fragment\n'+c+b'\n'+d+b'\nB3|3|bad\n'+b'cut'+e+b'\n'
            writer.feed(stale+e[:-1])
            require(not writer.accepted and not list(Path(tmp).iterdir()), 'premature publication')
            writer.feed(e[-1:]+b'\n'+f+b'\n')
            require(writer.accepted and writer.handshake_status()['quarantined_bytes']==len(stale), 'fresh gate')
            writer.finalize('test_eof')
            require((Path(tmp)/'session_001/raw.bin').read_bytes()==e+b'\n'+f+b'\n', 'stale raw')
        finally:
            writer.discard()
    print('C99_CHALLENGE_PASS gadget_opens=2 host_opens=2 frames=6')


if __name__ == '__main__':
    log = Path(sys.argv[1]).read_bytes()
    challenge(log)
    print('C97_DUAL_PASS', *verify(*captures(log)))
