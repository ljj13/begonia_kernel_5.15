#!/usr/bin/env python3
"""Decode only masked DIS lines from a private boot-state capture. No device I/O."""
import argparse
from pathlib import Path
import re

ROW = re.compile(rb'dis_ro_v1 n=([01]) sta=([0-9a-f]{8})/([0-9a-f]{8}) ctl=([0-9a-f]{4}) mux=([0-9a-f]{4}) axi=([0-9a-f]+)/([0-9a-f]+) ext=([0-9a-f]+)/([0-9a-f]+) mm=([0-9a-f]+)/([0-9a-f]+) way=([0-9a-f]+)')
PEERS = {25:'CAM', 5:'ISP', 31:'VDEC', 21:'VENC'}
DOMAINS = 8 | sum(1 << b for b in PEERS)
MASKS = (DOMAINS, DOMAINS, 0x111f, 0x8700, 0xc40, 0xc40, 0x30000, 0x30000, 0x3b, 0x3b, 0x60)


def classify(data):
    lines = [line for line in data.splitlines() if line.startswith(b'dis_ro_v1')]
    if not lines:
        return 'missing'
    if len(lines) == 1 and re.fullmatch(rb'dis_ro_v1 error=-[0-9]+', lines[0]):
        return lines[0].decode('ascii')
    if len(lines) != 2:
        return 'incomplete-or-duplicate'
    rows = []
    for n, line in enumerate(lines):
        match = ROW.fullmatch(line)
        if not match or int(match[1]) != n:
            return 'invalid-row'
        values = tuple(int(item, 16) for item in match.groups()[1:])
        if any(v & ~mask for v, mask in zip(values, MASKS)):
            return 'unexpected-bits'
        rows.append(values)
    if rows[0] != rows[1]:
        return 'changed-between-reads'
    sta, sta2, ctl, mux, req, ack, ext, ext_ack, mm, mm_ack, way = rows[0]
    if sta != sta2:
        return 'split-power-status'
    # STA1 can remain asserted across separate observations. A single pair
    # cannot distinguish an in-flight transition from shared protection.
    differences = [f'{name}:req-only={r & ~a:#x},sta1-only={a & ~r:#x}'
                   for name, r, a in (('axi', req, ack), ('ext', ext, ext_ack), ('mm', mm, mm_ack))
                   if r != a]
    if differences:
        return 'protection-mismatch ' + ' '.join(differences)
    peers = ','.join(name for bit, name in PEERS.items() if sta & (1 << bit)) or 'none'
    if sta & 8 and ctl == 0xd and not (req | ext | mm) and way == 0x60:
        state = 'on-open-axi' if mux < 0x600 else 'on-invalid-or-gated-mux'
    elif not sta & 8 and ctl == 0x1112 and (req, ext, mm, way) == (0xc40, 0x30000, 0x3b, 0):
        state = 'off-isolated-axi'
    else:
        state = 'mixed'
    return f'{state} peers={peers} clamp=unknown ownership=unknown'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    print(classify(parser.parse_args().capture.read_bytes()))
