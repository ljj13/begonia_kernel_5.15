# SPDX-License-Identifier: Apache-2.0
import re
import sys
from pathlib import Path
from mt_frames import frames


def main(log):
    lines = Path(log).read_text(errors='replace').splitlines()
    rows = [s for s in lines[lines.index('C113_MT_BEGIN')+1:lines.index('C113_MT_END')]
            if not s.startswith('+ ')]
    assert len(rows) == 14, rows
    dev = int(re.search(r'/event(\d+):', rows[0])[1])
    a, b, c = frames(rows, dev, 2, reports=3)
    for count in (0, 2, 4, 65536):
        try:
            list(frames(rows, dev, 2, reports=count))
        except ValueError:
            continue
        raise AssertionError('accepted inconsistent report count')
    print('C129_COUNT_PASS matched 3; rejected invalid counts, early EOF and surplus')
    assert a['observed'] == [dict(slot=0, id=10, x=350, y=800), dict(slot=1, id=11, x=351, y=801)]
    assert b['observed'] == [a['observed'][0], dict(slot=1, id=11, x=420, y=801)]
    assert not c['observed'] and c['released'] == [dict(slot=1, id=11), dict(slot=0, id=10)]
    for bad in (rows[:-1], [rows[0].split(': ')[0]+': 0000 0003 00000000'],
                [rows[0].replace(f'event{dev}:','event128:')]+rows[1:]):
        try:
            list(frames(bad, dev, 2))
        except ValueError:
            continue
        raise AssertionError('accepted invalid evdev capture')
    print('C113_MT_PASS 2 contacts, 3 reports, delta and release, 3 rejects')


if __name__ == '__main__':
    main(sys.argv[1])
