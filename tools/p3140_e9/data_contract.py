#!/usr/bin/env python3
"""Read-only Begonia ramdisk /data vs. E9 built-in feature regression check.

This inspects only boot header/ramdisk and .config, never a data partition.
It does not establish vendor fstab selection, runtime key access or bootability.
"""
import argparse
import gzip
import io
import json
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from verify_diag_boot_image import header_layout, parse_cpio_newc, parse_header


def read_fstab(boot):
    with boot.open('rb') as stream:
        header = parse_header(stream.read(2048))
        if (header['header_version'], header['page_size']) != (2, 2048):
            raise ValueError('expected Begonia boot v2 / 2048')
        start, end = header_layout(header)['ramdisk']
        if not 0 < end - start <= 8 << 20 or end > 64 << 20:
            raise ValueError('invalid ramdisk range')
        stream.seek(start)
        payload = stream.read(end - start)
        if len(payload) != end - start:
            raise ValueError('truncated ramdisk')
    with gzip.GzipFile(fileobj=io.BytesIO(payload)) as compressed:
        raw = compressed.read((16 << 20) + 1)
    if len(raw) > 16 << 20:
        raise ValueError('oversized ramdisk')
    entries, used = parse_cpio_newc(raw)
    matches = [e for e in entries if e['name'].removeprefix('./') == 'fstab.mt6785']
    if (any(raw[used:]) or len(matches) != 1 or not stat.S_ISREG(matches[0]['mode'])
            or matches[0]['nlink'] != 1):
        raise ValueError('expected one regular fstab.mt6785 and no other archive')
    return matches[0]['data'].decode('utf-8')


def parse_config(text):
    values = {}
    for line in text.splitlines():
        match = re.fullmatch(r'CONFIG_(\w+)=(.*)', line)
        if match:
            name, value = match.groups()
        else:
            match = re.fullmatch(r'# CONFIG_(\w+) is not set', line)
            if not match:
                continue
            name, value = match[1], 'n'
        if name in values:
            raise ValueError('duplicate CONFIG_' + name)
        values[name] = value
    return values


def inspect(fstab, config):
    values = parse_config(config)
    rows = {}
    for number, line in enumerate(fstab.splitlines(), 1):
        fields = line.partition('#')[0].split()
        if not fields:
            continue
        if len(fields) != 5:
            raise ValueError(f'unrecognized fstab line {number}')
        source, target, fs, mount, manager = fields
        if target != '/data':
            continue
        if fs not in ('ext4', 'f2fs') or fs in rows:
            raise ValueError('ambiguous /data filesystem alternatives')
        if source != '/dev/block/platform/bootdevice/by-name/userdata':
            raise ValueError('unrecognized /data source')
        flags = manager.split(',')
        policies = [flag for flag in flags if flag.partition('=')[0] == 'fileencryption']
        if policies != ['fileencryption=aes-256-xts:aes-256-cts:v1']:
            raise ValueError('missing, conflicting or unreviewed fileencryption policy')
        if ('inlinecrypt' not in mount.split(',') or not {'quota', 'latemount'} <= set(flags)
                or (fs == 'f2fs' and 'fsverity' not in flags)):
            raise ValueError('expected stock inlinecrypt, quota, latemount and F2FS fsverity')
        # A mount succeeding does not imply SB_INLINECRYPT was set.  Both
        # super.c parsers accept inlinecrypt even when compiled without it.
        required = {'FS_ENCRYPTION', 'FS_ENCRYPTION_ALGS', 'CRYPTO_XTS', 'CRYPTO_AES',
                    'CRYPTO_CBC', 'CRYPTO_CTS', 'FS_ENCRYPTION_INLINE_CRYPT',
                    'BLK_INLINE_ENCRYPTION', 'QUOTA', 'QUOTACTL', fs.upper() + '_FS',
                    fs.upper() + '_FS_SECURITY'}
        if 'fsverity' in flags:
            required.add('FS_VERITY')
        rows[fs] = {'line': number, 'required_count': len(required),
                    'not_builtin': {'CONFIG_' + k: values.get(k, 'absent')
                                    for k in sorted(required) if values.get(k) != 'y'}}
    if set(rows) != {'ext4', 'f2fs'}:
        raise ValueError('expected both stock /data alternatives')
    return {'scope': 'ramdisk_fstab_only', 'alternatives': rows,
            'result': 'BUILTIN_GAP' if any(r['not_builtin'] for r in rows.values()) else 'STATIC_MATCH',
            'optional_paths': {'CONFIG_' + k: values.get(k, 'absent') for k in
                               ('SCSI_UFS_CRYPTO', 'BLK_INLINE_ENCRYPTION_FALLBACK')},
            'unverified': ['vendor_fstab', 'selected_filesystem', 'ufs_keyslots',
                           'vold_keymaster', 'policy_on_disk', 'mount', 'avb']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stock_boot', type=Path)
    parser.add_argument('e9_config', type=Path)
    args = parser.parse_args()
    try:
        result = inspect(read_fstab(args.stock_boot), args.e9_config.read_text(encoding='utf-8'))
    except (OSError, EOFError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0 if result['result'] == 'STATIC_MATCH' else 1


if __name__ == '__main__':
    sys.exit(main())
