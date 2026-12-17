#!/usr/bin/env python3
"""verify_boot_delta.py - compare two boot images for controlled single-variable changes.

Modes:
  kernel-only (default): kernel payload/kernel_size/id may differ; other payloads and
                         cmdline must be equal.
  cmdline-only:          all payloads must be equal; cmdline may change only by appending
                         --expect-append tokens; header id may differ.

Usage:
  verify_boot_delta.py --base A.img --new B.img [--labels v6,v7] [--mode kernel-only]
      [--image-gz Image.gz] [--dtb BOARD.dtb] [--json OUT.json]
  verify_boot_delta.py --base A.img --new B.img --labels v7,v8 --mode cmdline-only \
      --expect-append "cpuidle.off=1" [--json OUT.json]
"""
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pack_boot_offline as P


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True)
    ap.add_argument('--new', required=True)
    ap.add_argument('--labels', default='base,new')
    ap.add_argument('--mode', choices=('kernel-only', 'cmdline-only'), default='kernel-only')
    ap.add_argument('--expect-append', default='')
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
    kernel_equal = payloads[bl]['kernel']['sha256'] == payloads[nl]['kernel']['sha256']
    kernel_changed = not kernel_equal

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
    fdiffs = {}
    for f in fields:
        if b0[f] != b1[f]:
            fdiffs[f] = {
                bl: b0[f] if f != 'id' else b0[f][:16] + '...',
                nl: b1[f] if f != 'id' else b1[f][:16] + '...',
            }
    cmd_equal = b0['cmdline'] == b1['cmdline']
    append_check = None
    if a.mode == 'kernel-only':
        allowed = {'kernel_size', 'id'}
        kernel_ok = kernel_changed
        payloads_ok = others_equal
        cmd_ok = cmd_equal
    else:
        allowed = {'id'}
        kernel_ok = kernel_equal
        payloads_ok = others_equal and kernel_equal
        cmd_ok = not cmd_equal
        if a.expect_append:
            expect = (b0['cmdline'] + ' ' + a.expect_append).strip()
            matches = b1['cmdline'] == expect
            append_check = {
                'base_cmdline': b0['cmdline'],
                'expect_append': a.expect_append,
                'new_cmdline': b1['cmdline'],
                'matches': matches,
            }
            cmd_ok = cmd_ok and matches
    bad = [f for f in fdiffs if f not in allowed]

    ok = (payloads_ok and kernel_ok and cmd_ok and not bad
          and compose.get('%s_matches' % nl, True))
    out = {
        'verdict': 'PASS' if ok else 'FAIL',
        'mode': a.mode,
        bl: {'file_size': len(b0['raw_data']), 'sha256': sha(b0['raw_data']), 'cmdline': b0['cmdline']},
        nl: {'file_size': len(b1['raw_data']), 'sha256': sha(b1['raw_data']), 'cmdline': b1['cmdline']},
        'payloads': payloads,
        'others_equal': others_equal,
        'kernel_changed': kernel_changed,
        'kernel_equal': kernel_equal,
        'cmdline_equal': cmd_equal,
        'cmdline_append_check': append_check,
        'field_diffs': fdiffs,
        'unexpected_field_diffs': bad,
        'kernel_payload_composition': compose,
    }
    print('VERDICT=%s MODE=%s' % (out['verdict'], a.mode))
    print('OTHER_PAYLOADS_EQUAL=%s KERNEL_CHANGED=%s KERNEL_EQUAL=%s CMDLINE_EQUAL=%s'
          % (others_equal, kernel_changed, kernel_equal, cmd_equal))
    print('UNEXPECTED_FIELD_DIFFS=%s' % bad)
    print('FIELD_DIFFS=%s' % json.dumps(fdiffs, ensure_ascii=False))
    print('CMD_APPEND=%s' % json.dumps(append_check, ensure_ascii=False))
    print('COMPOSE=%s' % json.dumps(compose, ensure_ascii=False))
    print('%s_SHA=%s %s_SHA=%s' % (bl.upper(), out[bl]['sha256'], nl.upper(), out[nl]['sha256']))
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            f.write(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
