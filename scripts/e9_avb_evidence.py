#!/usr/bin/env python3
"""Offline E9 evidence boundary. Never signs, writes or authorizes boot images."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

STOCK = '4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84'
# AOSP platform/external/avb android-16.0.0_r1/avbtool.py
TOOL = 'e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inspect(tool, image, directory):
    name = directory / 'boot.img'
    name.write_bytes(image)
    result = dict(sha256=digest(image), size=len(image), footer=image[-64:-60] == b'AVBf')
    if not result['footer']:
        return dict(result, state='NO_AVB_FOOTER')

    def run(command):
        return subprocess.run([sys.executable, '-I', str(tool), command, '--image', str(name)],
                              cwd=directory, text=True, capture_output=True, timeout=30)

    info = run('info_image')
    if info.returncode:
        raise ValueError('avbtool info_image failed')

    def field(label):
        values = re.findall(r'^\s*' + re.escape(label) + r':[ \t]+(.+)$', info.stdout, re.M)
        if len(values) != 1:
            raise ValueError('ambiguous or absent ' + label)
        return values[0].strip()

    if (field('Partition Name') != 'boot' or field('Hash Algorithm') != 'sha256'
            or info.stdout.count('Hash descriptor:') != 1):
        raise ValueError('not a single boot SHA256 descriptor')
    length = int(field('Image Size').split()[0])
    original = int(field('Original image size').split()[0])
    if not 0 < length <= original <= int(field('VBMeta offset')) < len(image):
        raise ValueError('invalid descriptor bounds')
    computed = digest(bytes.fromhex(field('Salt')) + image[:length])
    match = computed == field('Digest')
    verify = run('verify_image')
    if verify.returncode and 'does not match digest in descriptor' not in verify.stderr:
        raise ValueError('avbtool verification failed for a different reason')
    if match != (verify.returncode == 0):
        raise ValueError('independent and official checks disagree')
    return dict(result, algorithm=field('Algorithm'), original=original, covered=length,
                computed=computed, expected=field('Digest'), tool_rc=verify.returncode,
                state='DESCRIPTOR_MATCH_ONLY' if match else 'DESCRIPTOR_MISMATCH')


def main():
    parser = argparse.ArgumentParser()
    for key in ('avbtool', 'stock', 'candidate'):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    tool = args.avbtool.read_bytes()
    stock = args.stock.read_bytes()
    candidate = args.candidate.read_bytes()
    if digest(tool) != TOOL or digest(stock) != STOCK or not candidate.startswith(b'ANDROID!'):
        raise ValueError('tool, stock identity or candidate format rejected')
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        program = root / 'avbtool.py'
        program.write_bytes(tool)
        report = dict(tool=TOOL, stock=inspect(program, stock, root),
                      candidate=inspect(program, candidate, root),
                      root_chain='NOT_ESTABLISHED', flash_allowed=False)
    print(json.dumps(report, indent=2))
    return 2  # Evidence only: root vbmeta and trusted key not established.


if __name__ == '__main__':
    sys.exit(main())
