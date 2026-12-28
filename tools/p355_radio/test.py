# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess
import tempfile

here = Path(__file__).resolve().parent
src = here.parents[1] / 'kernel/src'
drv = src / 'drivers/soc/mediatek'
axi = (drv / 'begonia-wlan-axi.c').read_text()
bt = (drv / 'begonia-btif.c').read_text()
with tempfile.TemporaryDirectory() as tmp:
    checks = axi[axi.index('static bool bwa_flag('):axi.index('static void bwa_release(')]
    checks += bt[bt.index('static bool bb_handoff('):bt.index('static int bb_probe(')]
    (Path(tmp) / 'axi-checks.inc').write_text(checks)
    exe = Path(tmp) / 'test'
    for test in (here / 'test.c', here.parent / 'btif_loop_test/test.c'):
        subprocess.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2',
                        '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                        '-no-pie', '-I', drv, '-I', tmp, test, '-o', exe], check=True)
        subprocess.run([exe], check=True)
subprocess.run(['python3', here.parent / 'wlan_axi_test/test.py', src], check=True)
