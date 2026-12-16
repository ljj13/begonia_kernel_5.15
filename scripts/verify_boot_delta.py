#!/usr/bin/env python3
"""verify_boot_delta.py - compare two boot images: only kernel payload/kernel_size/id may differ.

Usage:
  verify_boot_delta.py --base A.img --new B.img [--labels v6,v7] \
      [--image-gz Image.gz] [--dtb BOARD.dtb] [--json OUT.json]
"""
import argparse, hashlib, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pack_boot_offline as P


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True)
    ap.add_argument('--new', required=True)
    ap.add_argument('--labels', default='base,new')
    ap.add_argument('--image-gz', default='')
    ap.add_argument('--dtb', default='')
    ap.add_argument('--json', default='')
    a = ap.parse_args()

    labels = (a.labels.split(',') + ['base', 'new'])[:2]
    bl, nl = labels[0].strip(), labels[1].strip()

    b0 = P.parse_boot(a.base)
    b1 = P.parse_boot(a.new)
    pk = ['kernel', 'ramdisk', 'second', 'recovery', 'dtb']
    payloads = {n: {k: {'size': len(d['payloads'][k]), 'sha256': sha(d['payloads'][k])} for k in pk}
                for n, d in ((bl, b0), (nl, b1))}
    others_equal = all(payloads[bl][k]['sha256'] == payloads[nl][k]['sha256'] for k in pk if k != 'kernel')
    kernel_changed = payloads[bl]['kernel']['sha256'] != payloads[nl]['kernel']['sha256']

    compose = {}
    if a.image_gz and a.dtb:
        gz = open(a.image_gz, 'rb').read()
        dtb = open(a.dtb, 'rb').read()
        expect = gz + dtb
        compose = {
            'image_gz_bytes': len(gz),
            'image_gz_sha256': sha(gz),
            'dtb_bytes': len(dtb),
            'dtb_sha256': sha(dtb),
            'expected_kernel_payload_bytes': len(expect),
            'expected_kernel_payload_sha256': sha(expect),
            '%s_matches' % nl: b1['payloads']['kernel'] == expect,
        }

    fields = ['kernel_size', 'kernel_addr', 'ramdisk_size', 'ramdisk_addr', 'second_size', 'second_addr',
              'tags_addr', 'page_size', 'header_version', 'os_version_raw', 'name', 'extra_cmdline',
              'recovery_dtbo_size', 'recovery_dtbo_offset', 'header_size', 'dtb_size', 'dtb_addr', 'id']
    allowed = {'kernel_size', 'id'}
    fdiffs = {}
    for f in fields:
        if b0[f] != b1[f]:
            fdiffs[f] = {
                bl: b0[f] if f != 'id' else b0[f][:16] + '...',
                nl: b1[f] if f != 'id' else b1[f][:16] + '...',
            }
    bad = [f for f in fdiffs if f not in allowed]
    cmd_equal = b0['cmdline'] == b1['cmdline']

    ok = (others_equal and kernel_changed and cmd_equal and not bad
          and compose.get('%s_matches' % nl, True))
    out = {
        'verdict': 'PASS' if ok else 'FAIL',
        bl: {'file_size': len(b0['raw_data']), 'sha256': sha(b0['raw_data']), 'cmdline': b0['cmdline']},
        nl: {'file_size': len(b1['raw_data']), 'sha256': sha(b1['raw_data']), 'cmdline': b1['cmdline']},
        'payloads': payloads,
        'others_equal': others_equal,
        'kernel_changed': kernel_changed,
        'cmdline_equal': cmd_equal,
        'field_diffs': fdiffs,
        'unexpected_field_diffs': bad,
        'kernel_payload_composition': compose,
    }
    print('VERDICT=%s' % out['verdict'])
    print('OTHER_PAYLOADS_EQUAL=%s KERNEL_CHANGED=%s CMDLINE_EQUAL=%s'
          % (others_equal, kernel_changed, cmd_equal))
    print('UNEXPECTED_FIELD_DIFFS=%s' % bad)
    print('FIELD_DIFFS=%s' % json.dumps(fdiffs, ensure_ascii=False))
    print('COMPOSE=%s' % json.dumps(compose, ensure_ascii=False))
    print('%s_SHA=%s %s_SHA=%s' % (bl.upper(), out[bl]['sha256'], nl.upper(), out[nl]['sha256']))
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            f.write(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())