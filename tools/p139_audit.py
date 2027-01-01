#!/usr/bin/env python3
"""Offline C139 evidence check. Does not issue or authorize device commands."""
import argparse, base64, hashlib, json, re, zlib
from pathlib import Path

FAULT = re.compile(rb'(?i)\b(?:Kernel panic - not syncing|BUG:|Oops:|watchdog: BUG:|Unable to handle kernel|Call trace:|FASTBOOT_PREFLIGHT denied|Fatal exception|soft lockup - CPU|hard LOCKUP|Internal error:)')

def audit(root):
    session = root/'collector/session_001'
    meta = json.loads((session/'session_summary.json').read_bytes())
    raw = (session/'raw.bin').read_bytes()
    if not raw or not raw.endswith(b'\n') or meta['simulated']:
        raise ValueError('incomplete or simulated session')
    sid = None
    for n, line in enumerate(raw[:-1].split(b'\n'), 1):
        b, v, s, i, t, kind, length, crc, encoded = line.split(b'|')
        payload = base64.b64decode(encoded, validate=True)
        sid = sid or s
        if not (b == b'B3' and v == b'3' and sid == s and i == str(n).encode()
                and t.isdigit() and len(payload) == int(length) and zlib.crc32(payload) == int(crc, 16)
                and payload.endswith(b'\n') and (n != 1 or kind == b'HELLO')):
            raise ValueError(f'invalid frame {n}')
    if n != meta['frames_received'] or len(raw) != meta['rx_bytes']:
        raise ValueError('summary mismatch')
    if not (root/'sample').read_bytes() == (root/'returned').read_bytes() or (root/'sample').stat().st_size != 65537:
        raise ValueError('file roundtrip')
    logs = list(root.glob('dmesg*.out'))
    if not logs or any(p.stat().st_size < 1000 or FAULT.search(p.read_bytes()) for p in logs):
        raise ValueError('missing or flagged dmesg; inspect manually')
    print(json.dumps(dict(frames=n, raw_bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                          dmesg_samples=len(logs), active_s=meta['active_duration_s'])))

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    audit(parser.parse_args().root)
