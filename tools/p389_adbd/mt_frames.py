#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Stream C112 selected evdev lines on stdin to observed type-B JSONL frames."""
import argparse
import json
import re
import sys

LINE = re.compile(r'\[([0-9]{1,19})\.([0-9]{6})\] /dev/input/event(0|[1-9][0-9]{0,2}): ([0-9a-f]{4}) ([0-9a-f]{4}) ([0-9a-f]{8})')


def frames(lines, event, slots, reports=None):
    if reports is not None and not 1 <= reports <= 65535:
        raise ValueError('invalid report count')
    if not (0 <= event < 128 and 1 <= slots <= 64):
        raise ValueError('bad device index or slot count')
    current = 0  # evdev may omit the first slot-0 selection
    active = {}
    released = []
    dirty = False
    count = 0
    for n, line in enumerate(lines, 1):
        if count == reports:
            raise ValueError(f'line {n}: data after requested report count')
        m = LINE.fullmatch(line.rstrip('\r\n'))
        if not m or int(m[3]) != event:
            raise ValueError(f'line {n}: malformed or foreign event')
        typ, code, value = (int(x, 16) for x in m.groups()[3:])
        dirty = True
        if typ == 0:
            if code == 3:
                raise ValueError(f'line {n}: SYN_DROPPED; restart from idle')
            if code != 0:
                raise ValueError(f'line {n}: not type B SYN_REPORT')
            count += 1
            yield dict(frame=count, event=event, time_us=int(m[1])*1000000+int(m[2]),
                       observed=[dict(slot=k, **v) for k, v in sorted(active.items())],
                       released=released)
            released = []
            dirty = False
        elif typ == 3:
            if code == 47:
                if value >= slots:
                    raise ValueError(f'line {n}: slot out of range')
                current = value
            elif code == 57:
                if value == 0xffffffff:
                    old = active.pop(current, None)
                    released.append(dict(slot=current, id=old['id'] if old else None))
                else:
                    if value > 65535 or any(v['id'] == value for v in active.values()):
                        raise ValueError(f'line {n}: invalid or duplicate tracking ID')
                    if current in active:
                        released.append(dict(slot=current, id=active[current]['id']))
                    active[current] = dict(id=value, x=None, y=None)
            elif code in (53, 54):
                if current not in active or value > 0x7fffffff:
                    raise ValueError(f'line {n}: coordinate without observed contact; restart from idle')
                active[current]['x' if code == 53 else 'y'] = value
    if dirty or not count:
        raise ValueError('empty capture or truncated frame; select more events')
    if reports is not None and count != reports:
        raise ValueError(f'early EOF: expected {reports} reports, received {count}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__ + ' Start at idle; unobserved axes stay null.')
    parser.add_argument('--event', required=True, type=int)
    parser.add_argument('--slots', required=True, type=int)
    parser.add_argument('--reports', type=int, help='require exactly this many SYN_REPORTs before EOF')
    args = parser.parse_args()
    try:
        for frame in frames(sys.stdin, args.event, args.slots, args.reports):
            print(json.dumps(frame, separators=(',', ':')), flush=True)
    except ValueError as exc:
        parser.error(str(exc))
