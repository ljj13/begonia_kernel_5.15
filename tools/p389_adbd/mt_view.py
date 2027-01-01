#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Visualize selected getevent lines from stdin. Never opens ADB or a device."""
import argparse
import shutil
import sys
from mt_frames import frames


def plot(frame, xmax, ymax, width, height):
    if min(xmax, ymax, width-1, height-1) <= 0:
        raise ValueError('invalid axis or grid size')
    grid = [[' '] * width for _ in range(height)]
    rows = []
    for point in frame['observed']:
        slot, x, y = point['slot'], point['x'], point['y']
        for v, limit in ((x, xmax), (y, ymax)):
            if v is not None and not 0 <= v <= limit:
                raise ValueError(f'slot {slot}: coordinate outside declared axes')
        mark = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz@%'[slot]
        rows.append(f'{mark}  slot {slot}  id {point["id"]}  x {x if x is not None else "?"}  y {y if y is not None else "?"}')
        if x is None or y is None:
            continue
        col = round(x*(width-1)/xmax)
        row = round(y*(height-1)/ymax)
        grid[row][col] = mark if grid[row][col] == ' ' else '*'
    border = '+' + '-'*width + '+'
    released = ', '.join(str(p['slot']) for p in frame['released']) or '-'
    return '\n'.join([f"event{frame['event']}  #{frame['frame']}  {frame['time_us']} us",
                      f'X 0..{xmax}   Y 0..{ymax}   * shared cell', border,
                      *('|' + ''.join(line) + '|' for line in grid), border,
                      f'Observed {len(rows)}   Released slots: {released}', *rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__ + ' Start idle. Use zero-based capabilities from getevent -p.')
    for name in ('event', 'slots', 'xmax', 'ymax', 'reports'):
        parser.add_argument('--'+name, type=int, required=True)
    parser.add_argument('--source', choices=('replay','synthetic','stdin'), default='stdin')
    parser.add_argument('--plain', action='store_true', help='append each report without terminal controls')
    a = parser.parse_args()
    if not (0 < a.xmax <= 2147483647 and 0 < a.ymax <= 2147483647):
        parser.error('invalid axes')
    redraw = sys.stdout.isatty() and not a.plain
    label = f'BEGONIA / {a.source.upper()} / source not authenticated by viewer'
    try:
        for frame in frames(sys.stdin, a.event, a.slots, a.reports):
            cols, lines = shutil.get_terminal_size((80, 32))
            h = max(4, min(44, lines-9-len(frame['observed'])))
            w = max(4, min(96, cols-3, round(2*h*a.xmax/a.ymax)))
            view = plot(frame, a.xmax, a.ymax, w, h)
            print(('\033[H\033[2J' if redraw else '') + label + '\n' + view, flush=True)
    except ValueError as exc:
        print('INVALID STREAM: ' + str(exc), file=sys.stderr)
        return 2
    print(f'EOF / {a.reports} reports verified / display stopped', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
