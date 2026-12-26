"""Competing real OS processes; no hardware, real credentials or machine ledger."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CHILD = '''
import sys
from pathlib import Path
from e5_experiment import ledger
from e5_experiment.common import E5Error
ledger.machine_root = lambda: Path(sys.argv[1])
try:
    ledger.consume(sys.argv[2],dict(nonce='a'*64, sha256='b'*64),
                   dict(session_nonce='c'*64, boot_sha256='d'*64))
except E5Error as err:
    if err.code!='already_exists': raise
    sys.exit(7)
'''


class LedgerRace(unittest.TestCase):
    def test_independent_ledger_processes(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
            for mode in ('experiment','recovery'):
                workers = []
                for i in range(5):
                    out = root / (mode + str(i))
                    out.mkdir()
                    env['ProgramData'] = str(out)
                    workers.append(subprocess.Popen([sys.executable,'-B','-c',CHILD,str(root/'state'),mode],
                                                    env=env,cwd=out))
                self.assertEqual(sorted(w.wait(30) for w in workers), [0,7,7,7,7])
                self.assertEqual(len(list((root/'state'/mode).iterdir())),1)
