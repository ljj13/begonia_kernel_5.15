#!/usr/bin/env python3
"""Check independently built fast + E81 artifacts without rebuilding any archive."""
from pathlib import Path
import subprocess as sp
import sys
import tempfile

if len(sys.argv) != 4:
    raise SystemExit('usage: test_fast_e81.py COMBINED_DIR FAST_ONLY_DIR E81_ONLY_DIR')
combined, fast, power = map(Path, sys.argv[1:])
here = Path(__file__).resolve().parent
for name, enabled, disabled, marker in (
    ('adbd', fast, power, b'reboot:bootloader\0'),
    ('diag-service', power, fast, b'/sys/class/power_supply/begonia-fg-lab/device/ntc_sample\0'),
):
    blob = (combined / name).read_bytes()
    if blob != (enabled / name).read_bytes() or marker not in blob or marker in (disabled / name).read_bytes():
        raise SystemExit('profile mismatch: ' + name)

with tempfile.TemporaryDirectory() as td:
    out = Path(td) / 'unused'
    for flags in (['--e81'] * 2, ['--fast-lab'] * 2, ['--fast-lab', '--unknown']):
        p = sp.run([sys.executable, here / 'build.py', 'unused', out, *flags], capture_output=True)
        if p.returncode == 0 or not p.stderr.startswith(b'usage:') or out.exists():
            raise SystemExit('invalid flags not rejected before extraction: ' + repr(flags))

sp.run([sys.executable, here / 'test_e81.py', combined / 'diag-service', fast / 'diag-service'], check=True)
print('PASS fast + E81: exact binaries, independent feature markers, invalid option rejection')
