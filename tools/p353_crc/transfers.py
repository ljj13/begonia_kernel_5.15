"""Validate the raw detail payloads independently of optional decoded lines."""
import collections
import sys
from pathlib import Path
from audit import complete, rows


def verify(folder):
    sources = {'WDT_DETAIL', 'REGULATOR_DETAIL', 'BATTERY_DETAIL', 'MT6360',
               'VBIF', 'TOUCH_DETAIL', 'ANDROID_OBS'}
    open_xfers = {}
    counts = collections.Counter()
    for row in rows(folder, 'events'):
        name, _, part = row['event'].rpartition('_')
        if name not in sources or part not in ('META', 'CHUNK', 'END'):
            continue
        fields = row['fields']
        key = name, fields['xfer']
        if row['frame'].get('crc_ok') is not True:
            raise ValueError('invalid detail frame')
        if part == 'META':
            if key in open_xfers:
                raise ValueError('duplicate META')
            open_xfers[key] = fields, []
        elif part == 'CHUNK':
            open_xfers[key][1].append(fields)
        else:
            meta, chunks = open_xfers.pop(key)
            if (not complete(meta, chunks) or any(fields[k] != meta[k] for k in
                    ('source', 'total_len', 'total_crc32', 'chunks', 'present', 'errno'))
                    or int(fields['chunks_sent']) != len(chunks) or fields['complete'] != '1'
                    or fields['truncated'] != '0'):
                raise ValueError('incomplete or inconsistent transfer')
            counts[name] += 1
    if open_xfers or set(counts) != sources:
        raise ValueError('missing source or END')
    print('verified raw transfers:', sum(counts.values()), dict(counts))


if __name__ == '__main__':
    verify(Path(sys.argv[1]))
