# SPDX-License-Identifier: GPL-2.0-only
"""Reuse the existing fake kernel, compiling the actual DVFS callbacks."""
import ast
from pathlib import Path
import subprocess
import sys
import tempfile

here = Path(__file__).resolve().parent
root = Path(sys.argv[1]) if len(sys.argv) > 1 else here.parents[1] / 'kernel/src'
driver = root / 'drivers/cpufreq'
source = (driver / 'begonia-dvfs.c').read_text()
callbacks = source[source.index('struct b43_cluster {'):source.index('static int b43_policy(')]
shim = ast.parse((here.parent / 'cpu_transition_test/test.py').read_text())
parts = {node.targets[0].id: ast.literal_eval(node.value) for node in shim.body
         if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
         and node.targets[0].id in ('pre', 'post')}
test = (here / 'fault.c').read_text()
hooks, cases = test.split('/* production callbacks */')
unit = parts['pre'] + hooks + callbacks + parts['post'].split('int main(void)')[0] + cases
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'fault'
    subprocess.run(['gcc', '-Wall', '-Wextra', '-Werror',
                    '-O1', '-I', driver, '-fsanitize=address,undefined',
                    '-fno-sanitize-recover=all', '-no-pie', '-x', 'c', '-', '-o', exe],
                   input=unit, text=True, check=True)
    subprocess.run([exe], check=True)
