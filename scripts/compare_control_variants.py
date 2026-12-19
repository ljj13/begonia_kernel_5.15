#!/usr/bin/env python3
"""compare_control_variants.py - verify two boot images differ only in ramdisk payload
(plus derived header id / ramdisk_size). Used to prove v20.1-control and
v20.1-android-control share identical kernel, dtb and cmdline."""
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
    ap.add_argument('--json', required=True)
    ap.add_argument('--labels', default='control,android-control')
    a = ap.parse_args()
    labels = (a.labels.split(',') + ['base', 'new'])[:2]
    bl, nl = labels[0].strip(), labels[1].strip()
    b0 = P.parse_boot(a.base)
    b1 = P.parse_boot(a.new)
    pk = ['kernel', 'ramdisk', 'second', 'recovery', 'dtb']
    payloads = {n: {k: {'size': len(d['payloads'][k]), 'sha256': sha(d['payloads'][k])} for k in pk}
                for n, d in ((bl, b0), (nl, b1))}
    fields = ['kernel_size', 'kernel_addr', 'ramdisk_addr', 'second_size', 'second_addr', 'tags_addr',
              'page_size', 'header_version', 'os_version_raw', 'name', 'extra_cmdline',
              'recovery_dtbo_size', 'recovery_dtbo_offset', 'header_size', 'dtb_size', 'dtb_addr']
    fdiffs = {}
    for f in fields:
        if b0[f] != b1[f]:
            fdiffs[f] = {bl: b0[f], nl: b1[f]}
    ramdisk_differs = payloads[bl]['ramdisk']['sha256'] != payloads[nl]['ramdisk']['sha256']
    others_equal = all(payloads[bl][k]['sha256'] == payloads[nl][k]['sha256'] for k in pk if k != 'ramdisk')
    ramdisk_size_matches = (b0['ramdisk_size'] == len(b0['payloads']['ramdisk'])
                            and b1['ramdisk_size'] == len(b1['payloads']['ramdisk']))
    cmd_equal = b0['cmdline'] == b1['cmdline']
    id_differs = b0['id'] != b1['id']
    ok = (ramdisk_differs and others_equal and ramdisk_size_matches and cmd_equal
          and not fdiffs and id_differs)
    out = {
        'verdict': 'PASS' if ok else 'FAIL',
        bl: {'file_size': len(b0['raw_data']), 'sha256': sha(b0['raw_data']), 'cmdline': b0['cmdline'],
             'ramdisk_size': b0['ramdisk_size'], 'id': b0['id'][:16] + '...'},
        nl: {'file_size': len(b1['raw_data']), 'sha256': sha(b1['raw_data']), 'cmdline': b1['cmdline'],
             'ramdisk_size': b1['ramdisk_size'], 'id': b1['id'][:16] + '...'},
        'payloads': payloads,
        'ramdisk_differs': ramdisk_differs,
        'other_payloads_equal': others_equal,
        'ramdisk_size_matches_payload': ramdisk_size_matches,
        'cmdline_equal': cmd_equal,
        'id_differs': id_differs,
        'field_diffs_excluding_ramdisk_size_and_id': fdiffs,
    }
    with open(a.json, 'w') as f:
        json.dump(out, f, indent=2)
    print('VERDICT=%s RAMDISK_DIFFERS=%s OTHER_PAYLOADS_EQUAL=%s CMDLINE_EQUAL=%s ID_DIFFERS=%s FIELD_DIFFS=%s'
          % (out['verdict'], ramdisk_differs, others_equal, cmd_equal, id_differs, fdiffs))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())