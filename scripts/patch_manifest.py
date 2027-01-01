#!/usr/bin/env python3
"""Cache only local patch digests, never device images or recovery evidence."""
import argparse
import hashlib
import os
from pathlib import Path
import sqlite3
import sys


def stamp(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def manifest(root, cache, fresh=False):
    root = root.resolve()
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(cache / 'patches.sqlite', timeout=30)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS digests(path TEXT PRIMARY KEY, stamp TEXT, digest TEXT)')
        lines = []
        hits = 0
        for path in sorted((root / 'patches').glob('*.patch')):
            if path.is_symlink() or not path.is_file() or any(c in path.name for c in '\r\n\\'):
                raise ValueError(path)
            before = stamp(path.stat())
            row = db.execute('SELECT digest FROM digests WHERE path=? AND stamp=?',
                             (str(path), repr(before))).fetchone()
            if not fresh and row and before[1] and before[3] and before[4]:
                digest = row[0]
                hits += 1
            else:
                with path.open('rb') as f:
                    if stamp(os.fstat(f.fileno())) != before:
                        raise RuntimeError(f'changed before read: {path}')
                    digest = hashlib.sha256(f.read()).hexdigest()
                if stamp(path.stat()) != before:
                    raise RuntimeError(f'changed during read: {path}')
                db.execute('INSERT OR REPLACE INTO digests VALUES(?,?,?)',
                           (str(path), repr(before), digest))
            lines.append(f'{digest}  patches/{path.name}\n')
        if not lines:
            raise ValueError('empty patch series')
        db.commit()
        print(f'patches: {hits} cached, {len(lines)-hits} read', file=sys.stderr)
        return ''.join(lines).encode()
    finally:
        db.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', type=Path)
    parser.add_argument('--fresh', action='store_true')
    args = parser.parse_args()
    data = manifest(Path(__file__).resolve().parents[1],
                    Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'begonia-gki',
                    args.fresh)
    if args.check:
        if args.check.read_bytes() != data:
            raise SystemExit('patch manifest mismatch')
    else:
        sys.stdout.buffer.write(data)
