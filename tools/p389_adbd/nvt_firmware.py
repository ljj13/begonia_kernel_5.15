#!/usr/bin/env python3
"""Decode the two pinned stock G7 images. No device access or panel selection."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

REV = '0d2ec0ae973ec500b559e282fcafb544d295ba5d'
STOCK = (
    ('0000e304dc2848a6f5e3f9588f7cc2e0dd55c28e', '0b57dd62863f0f20ea285263a667af3fdd86f48473e23ac638efeba5c8f6ad03'),
    ('e04ae7f5ecbf45b98a12ad2f2a6743f2018299df', '3d7d13b496e6745ed57f0a92bfddc0cbefa74effeb7c5266312c57624ced4fad'),
)

def decode(text):
    buf = bytearray()
    base = 0
    eof = False
    for line in text.splitlines():
        if eof or not line.startswith(b':'):
            raise ValueError('unexpected record')
        record = bytes.fromhex(line[1:].decode('ascii'))
        if len(record) < 5 or len(record) != record[0]+5 or sum(record) % 256:
            raise ValueError('record size/checksum')
        addr = int.from_bytes(record[1:3], 'big')
        kind = record[3]
        payload = record[4:-1]
        if kind == 0 and base + addr == len(buf) and payload and len(buf)+len(payload)<=118784:
            buf.extend(payload)
        elif kind in (2,4) and not addr and len(payload)==2:
            base = int.from_bytes(payload,'big') << (4 if kind==2 else 16)
        elif kind == 1 and not addr and not payload:
            eof = True
        else:
            raise ValueError('unknown, overlapping or non-contiguous record')
    if not eof or len(buf)!=118784:
        raise ValueError('incomplete firmware')
    return bytes(buf)

def verify(blob, index):
    if len(blob)!=118784 or hashlib.sha256(blob).hexdigest()!=STOCK[index][1]:
        raise ValueError('firmware identity mismatch')
    end = next((n for n in range(len(blob),0,-4096) if blob[n-3:n] in (b'NVT',b'MOD')),0)
    if end!=110592 or blob[end-4096:end-4094]!=bytes([0x1a+index,0xe5-index]):
        raise ValueError('firmware version mismatch')
    return end

def main(src, out):
    out.mkdir(exist_ok=False)
    report = {}
    for index,(git_id,digest) in enumerate(STOCK):
        name = f'novatek_nt36672a_g7_fw0{index+1}.bin'
        path = src/(name+'.ihex')
        text = path.read_bytes()
        if hashlib.sha1(b'blob %d\0'%len(text)+text).hexdigest()!=git_id:
            raise ValueError('wrong Suzaku blob')
        raw = decode(text)
        end = verify(raw,index)
        subprocess.run(['aarch64-linux-gnu-objcopy','-I','ihex','-O','binary',path,out/name],check=True)
        if (out/name).read_bytes()!=raw:
            raise ValueError('objcopy disagreement')
        report[name]=dict(revision=REV,blob=git_id,sha256=digest,size=len(raw),sector_end=end,
                          version=raw[end-4096:end-4094].hex(),source='firmware/'+path.name)
    (out/'firmware.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report))

if __name__=='__main__':main(*map(Path,sys.argv[1:]))
