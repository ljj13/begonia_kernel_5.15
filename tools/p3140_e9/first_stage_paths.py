#!/usr/bin/env python3
"""Check Begonia first-stage AVB file references, not signatures or trust.

Read the boot header and ramdisk only. No device access or archive extraction.
Exit 1 means literal paths absent; 2 means unsupported/ambiguous input.
"""
import argparse
import gzip
import io
import json
from pathlib import Path
import re
import stat
import sys

if __package__:
    from .data_contract import header_layout, parse_cpio_newc, parse_header
else:
    from data_contract import header_layout, parse_cpio_newc, parse_header


LOGICAL = {'system': 'avb=vbmeta', 'product': 'avb', 'system_ext': 'avb',
           'vendor': 'avb=vbmeta', 'odm': 'avb'}


def read_boot(path):
    with path.open('rb') as src:
        h = parse_header(src.read(2048))
        if (h['header_version'], h['page_size']) != (2, 2048):
            raise ValueError('unsupported boot geometry')
        start, end = header_layout(h)['ramdisk']
        if not 2048 <= start < end <= 64 << 20 or end - start > 8 << 20:
            raise ValueError('ramdisk bounds')
        src.seek(start)
        payload = src.read(end - start)
        if len(payload) != end - start:
            raise ValueError('short ramdisk')
    cmd = b' '.join(h[k].split(b'\0', 1)[0] for k in ('cmdline_raw', 'extra_raw')).decode('ascii')
    names = [v.partition('=')[2] for v in cmd.split() if v.partition('=')[0] == 'androidboot.super_partition']
    if set(names) != {'system'}:
        raise ValueError('missing or conflicting retrofit super_partition')
    return payload, names


def unpack(payload):
    with gzip.GzipFile(fileobj=io.BytesIO(payload)) as src:
        raw = src.read((16 << 20) + 1)
    if len(raw) > 16 << 20:
        raise ValueError('oversize ramdisk')
    entries, end = parse_cpio_newc(raw)
    if any(raw[end:]):
        raise ValueError('unexpected trailing archive')
    return entries


def inspect(entries):
    files = {}
    for entry in entries:
        name = entry['name'].removeprefix('./')
        if name in ('.', 'TRAILER!!!'):
            continue
        if any(part in ('', '.', '..') for part in name.split('/')) or '/' + name in files:
            raise ValueError('noncanonical or duplicate cpio name')
        files['/' + name] = entry
    if not stat.S_ISDIR(files.get('/avb', {}).get('mode', 0)):
        raise ValueError('expected real /avb directory')

    def regular(name):
        entry = files.get(name)
        if not entry or not stat.S_ISREG(entry['mode']) or entry['nlink'] != 1 or not entry['data']:
            raise ValueError('missing, empty or indirect file: ' + name)
        return entry['data']

    inventory = {n: len(regular(n)) for n in sorted(files) if n.startswith('/avb/')}
    fstab = regular('/fstab.mt6785').decode('utf-8')
    logical, missing = {}, []
    for line, text in enumerate(fstab.splitlines(), 1):
        fields = text.partition('#')[0].split()
        if not fields:
            continue
        if len(fields) != 5:
            raise ValueError(f'bad fstab row {line}')
        src, mount, fs, opts, manager = fields
        flags = manager.split(',')
        if mount not in {'/' + name for name in LOGICAL} and 'logical' not in flags:
            continue
        avb = [f for f in flags if f.partition('=')[0] == 'avb']
        keys = [f.partition('=')[2] for f in flags if f.partition('=')[0] == 'avb_keys']
        if (src not in LOGICAL or src in logical or mount != '/' + src or fs != 'erofs'
                or opts != 'ro' or avb != [LOGICAL[src]] or len(flags) != len(set(flags))
                or not {'wait', 'logical', 'first_stage_mount'} <= set(flags)
                or len(keys) != int(src == 'system')):
            raise ValueError(f'unreviewed logical mount at line {line}')
        paths = keys[0].split(':') if keys else []
        if len(paths) != len(set(paths)) or any(not re.fullmatch(r'/avb/[\w.-]+\.avbpubkey', p, re.ASCII) for p in paths):
            raise ValueError('noncanonical or duplicate key references')
        missing.extend(p for p in paths if p not in inventory)
        logical[src] = dict(line=line, avb=avb[0], key_paths=paths)
    if set(logical) != set(LOGICAL):
        raise ValueError('incomplete logical mount set')
    return dict(logical=logical, avb_files_bytes=inventory, missing=missing,
                init_has_avb_keys_literal=b'avb_keys=' in regular('/init'),
                result='RAMDISK_PATH_GAP' if missing else 'LITERAL_PATHS_ONLY',
                unverified=['runtime_fstab_selection', 'liblp_mapping', 'key_identity',
                            'root_vbmeta_chain', 'runtime_key_usage', 'verity_setup'])


def compare(stock, candidate=None):
    payload, names = read_boot(stock)
    report = inspect(unpack(payload))
    report['header_super_partition'] = names
    if candidate:
        other, other_names = read_boot(candidate)
        if payload != other:
            raise ValueError('candidate does not preserve stock compressed ramdisk')
        report.update(candidate_ramdisk_identical=True, candidate_header_super_partition=other_names)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stock', type=Path)
    parser.add_argument('candidate', nargs='?', type=Path)
    args = parser.parse_args()
    try:
        report = compare(args.stock, args.candidate)
    except (ValueError, OSError, EOFError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))
    return int(bool(report['missing']))


if __name__ == '__main__':
    sys.exit(main())
