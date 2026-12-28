#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run from Linux/WSL; compile the production probe and existing DVFS tests."""
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

here = Path(__file__).resolve().parent
src = here.parents[1] / 'kernel/src/drivers/gpu/drm/panfrost'
text = (src / 'panfrost_devfreq.c').read_text()
start = text.index('static const struct devfreq_dev_profile')
end = text.index('/* Android 5.15', start)
with TemporaryDirectory(dir=here) as tmp:
    tmp = Path(tmp)
    (tmp / 'probe.inc').write_text(text[start:end])
    for case in (here, here.parent / 'panfrost_mt6785_test'):
        run(['cc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
             '-I', str(tmp), '-I', str(src), str(case / 'test.c'),
             '-o', str(tmp / 'test')], check=True)
        run([tmp / 'test'], check=True)
